from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any
from urllib.parse import quote

import requests
from flask import Response, g, request
from pydantic import BaseModel

from microkit.errors import ApiError, BadRequest, NotFound, TooManyRequests, Unauthorized
from microkit.jsonlog import request_id_var
from microkit.redis_client import RedisClient
from microkit.security import decode_token
from microkit.web import Ctx, ServiceApp

from .config import SERVICES, Settings
from .docs import SpecCache, merge_specs
from .ratelimit import RateLimiter

log = logging.getLogger("gateway")

ROUTES = {"/api/auth": "auth-service", "/api/users": "user-service", "/api/events": "event-service",
          "/api/bookings": "booking-service", "/api/payments": "payment-service", "/api/notifications": "notification-service"}
PUBLIC = [("POST", re.compile(r"^/api/auth/(register|login)$")), ("GET", re.compile(r"^/api/events(/[^/]+)?$")), ("GET", re.compile(r"^/api/status$"))]
STRICT = re.compile(r"^/api/auth/(register|login)$")
FORWARD_REQ = ("Content-Type", "Accept", "Idempotency-Key")
FORWARD_RESP = ("Idempotent-Replay", "Retry-After", "WWW-Authenticate", "Location")


class ServiceState(BaseModel):
    status: str
    latency_ms: int | None = None


class StatusOut(BaseModel):
    status: str
    services: dict[str, ServiceState]


class BookingDetails(BaseModel):
    booking: dict[str, Any]
    event: dict[str, Any] | None = None
    payment: dict[str, Any] | None = None
    degraded: list[str] = []


class Overview(BaseModel):
    profile: dict[str, Any] | None = None
    recent_bookings: list[dict[str, Any]] = []
    unread_notifications: dict[str, Any] | None = None
    degraded: list[str] = []


def create_app(settings: Settings | None = None, *, limiter: RateLimiter | None = None, start_background: bool = False) -> ServiceApp:
    s = settings or Settings.from_env()
    if s.internal_urls is None:
        s.internal_urls = dict(SERVICES)
    redis = RedisClient(s.redis_url, timeout=1.0) if s.redis_url else None
    limiter = limiter or RateLimiter(redis)
    app = ServiceApp(s, title="EventHub — API gateway", db=None, bus=None,
                     description="Единая точка входа: маршрутизация к микросервисам, проверка JWT, rate limiting, "
                                 "агрегирующие запросы. Ниже — объединённая документация всех сервисов.")
    pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="gw-agg")
    spec_cache = SpecCache()

    def client(name: str):
        return app.client(name, retries=1)

    # ------------------------------------------------------------------ CORS, аутентификация, rate limit
    origins = {o.strip() for o in s.cors_origins.split(",") if o.strip()}

    def cors_headers() -> dict[str, str]:
        origin = request.headers.get("Origin")
        if origin and ("*" in origins or origin in origins):
            return {"Access-Control-Allow-Origin": origin if "*" not in origins else "*", "Vary": "Origin",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, Idempotency-Key, X-Request-ID",
                    "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS", "Access-Control-Expose-Headers": "X-Request-ID, Retry-After, X-RateLimit-Remaining, X-Instance, X-Upstream-Instance"}
        return {}

    def client_ip() -> str:
        if s.trust_forwarded_for:
            fwd = request.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.remote_addr or "unknown"

    def bearer() -> str | None:
        h = request.headers.get("Authorization", "")
        return h[7:].strip() if h.lower().startswith("bearer ") and h[7:].strip() else None

    def is_public(method: str, path: str) -> bool:
        return any(m == method and rx.match(path) for m, rx in PUBLIC)

    @app.flask.before_request
    def gateway_guard():
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            return Response(status=204, headers=cors_headers())
        if not request.path.startswith("/api/"):
            return None
        # 1) rate limit: до проверки токена, чтобы перебор неверных токенов тоже ограничивался
        token = bearer()
        sub = None
        if token:
            try:
                sub = decode_token(s.jwt_secret, token, s.jwt_issuer).sub
            except ApiError:
                sub = None
        if STRICT.match(request.path) and request.method == "POST":
            d = limiter.hit(f"auth:{client_ip()}", s.login_limit_per_min)
        else:
            d = limiter.hit(f"user:{sub}" if sub else f"ip:{client_ip()}", s.rate_limit_per_min)
        g.rate = d
        if not d.allowed:
            log.warning("превышен лимит запросов", extra={"limit": d.limit})
            raise TooManyRequests(f"Превышен лимит {d.limit} запросов в минуту", headers={"Retry-After": str(d.reset_s)})
        # 2) аутентификация на границе: неавторизованные запросы не доходят до сервисов
        if not is_public(request.method, request.path):
            if not token:
                raise Unauthorized("Требуется заголовок Authorization: Bearer <token>")
            decode_token(s.jwt_secret, token, s.jwt_issuer)
        g.token = token
        return None

    @app.flask.after_request
    def gateway_headers(resp: Response) -> Response:
        d = g.get("rate")
        if d:
            resp.headers["X-RateLimit-Limit"] = str(d.limit)
            resp.headers["X-RateLimit-Remaining"] = str(d.remaining)
        for k, v in cors_headers().items():
            resp.headers[k] = v
        return resp

    # ------------------------------------------------------------------ вспомогательное
    def in_parallel(tasks: dict[str, Any]) -> dict[str, Any]:
        """Выполняет вызовы параллельно (каждый — в копии контекста, чтобы сохранить request_id)."""
        futures = {name: pool.submit(copy_context().run, fn) for name, fn in tasks.items()}
        out: dict[str, Any] = {}
        for name, f in futures.items():
            try:
                out[name] = f.result()
            except ApiError as e:
                log.warning("часть агрегата недоступна", extra={"part": name, "error": e.message})
                out[name] = e
        return out

    def json_or_none(resp: requests.Response) -> Any:
        try:
            return resp.json()
        except ValueError:
            return None

    def raise_upstream(resp: requests.Response):
        body = json_or_none(resp) or {}
        err = body.get("error", {}) if isinstance(body, dict) else {}
        raise ApiError(err.get("message", "Ошибка внешнего сервиса"), status=resp.status_code, code=err.get("code", "upstream_error"), details=err.get("details"))

    # ------------------------------------------------------------------ агрегирующие маршруты
    @app.route("GET", "/api/bookings/{booking_id}/details", summary="Бронь вместе с мероприятием и платежом", tags=["aggregation"], response=BookingDetails,
               auth="user", responses={404: "Бронь не найдена"},
               description="Агрегация: gateway собирает данные трёх сервисов параллельно. Если event/payment-service недоступны, "
                           "бронь всё равно возвращается, а в `degraded` перечислены недоступные части.")
    def booking_details(ctx: Ctx, booking_id: str):
        tok = g.token
        br = client("booking-service").get(f"/api/bookings/{quote(booking_id, safe='')}", bearer=tok)
        if br.status_code != 200:
            raise_upstream(br)
        booking = br.json()
        parts = in_parallel({
            "event-service": lambda: client("event-service").get(f"/api/events/{quote(booking['event_id'], safe='')}", service_token=False),
            "payment-service": lambda: client("payment-service").get(f"/api/payments/by-booking/{quote(booking_id, safe='')}", bearer=tok),
        })
        out = BookingDetails(booking=booking)
        for name, r in parts.items():
            if isinstance(r, ApiError):
                out.degraded.append(name)
            elif r.status_code == 200:
                setattr(out, "event" if name == "event-service" else "payment", r.json())
            elif r.status_code != 404:
                out.degraded.append(name)
        return out

    @app.route("GET", "/api/me/overview", summary="Сводка пользователя: профиль, последние брони, непрочитанные уведомления", tags=["aggregation"],
               response=Overview, auth="user")
    def overview(ctx: Ctx):
        tok = g.token
        parts = in_parallel({
            "user-service": lambda: client("user-service").get("/api/users/me", bearer=tok),
            "booking-service": lambda: client("booking-service").get("/api/bookings", params={"limit": 5}, bearer=tok),
            "notification-service": lambda: client("notification-service").get("/api/notifications", params={"limit": 5, "unread": "true"}, bearer=tok),
        })
        out = Overview()
        for name, r in parts.items():
            if isinstance(r, ApiError) or (r.status_code >= 400 and not (name == "user-service" and r.status_code == 404)):
                out.degraded.append(name); continue
            if r.status_code != 200:
                continue                      # профиль ещё не создан (регистрация обрабатывается асинхронно)
            data = r.json()
            if name == "user-service":
                out.profile = data
            elif name == "booking-service":
                out.recent_bookings = data["items"]
            else:
                out.unread_notifications = data
        return out

    @app.route("GET", "/api/status", summary="Состояние всех микросервисов", tags=["ops"], response=StatusOut, auth="public",
               description="Опрашивает `/ready` каждого сервиса. `degraded` — хотя бы один сервис недоступен.")
    def status(ctx: Ctx):
        def probe(name: str) -> ServiceState:
            t0 = time.perf_counter()
            try:
                r = client(name).session.get(s.internal_urls[name] + "/ready", timeout=1.5, headers={"X-Request-ID": request_id_var.get()})
                ok = r.status_code == 200
            except requests.RequestException:
                ok = False
            return ServiceState(status="ok" if ok else "down", latency_ms=int((time.perf_counter() - t0) * 1000))
        res = in_parallel({name: (lambda n=name: probe(n)) for name in SERVICES})
        services = {n: (v if isinstance(v, ServiceState) else ServiceState(status="down")) for n, v in res.items()}
        return StatusOut(status="ok" if all(v.status == "ok" for v in services.values()) else "degraded", services=services)

    # ------------------------------------------------------------------ прозрачное проксирование
    def resolve(path: str) -> str | None:
        for prefix, svc in ROUTES.items():
            if path == prefix or path.startswith(prefix + "/"):
                return svc
        return None

    @app.flask.route("/api/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def proxy(rest: str) -> Response:
        path = "/api/" + rest
        if any(seg in (".", "..") for seg in rest.split("/")) or "\\" in rest or any(ord(c) < 32 for c in rest):
            raise BadRequest("Недопустимый путь", code="invalid_path")
        service = resolve(path)
        if service is None:
            raise NotFound("Маршрут не найден", code="route_not_found")
        headers = {k: request.headers[k] for k in FORWARD_REQ if k in request.headers}
        headers["X-Forwarded-For"] = client_ip()
        data = request.get_data() if request.method in ("POST", "PUT", "PATCH") else None
        resp = client(service).request(request.method, quote(path, safe="/"), data=data or None, headers=headers,
                                       params=request.args.to_dict(flat=False), bearer=g.get("token"), service_token=False)
        out = Response(resp.content, status=resp.status_code, content_type=resp.headers.get("Content-Type", "application/json"))
        for h in FORWARD_RESP:
            if h in resp.headers:
                out.headers[h] = resp.headers[h]
        if "X-Instance" in resp.headers:
            out.headers["X-Upstream-Instance"] = resp.headers["X-Instance"]   # какая реплика сервиса обработала запрос
        return out

    # ------------------------------------------------------------------ объединённая документация
    def fetch_spec(name: str) -> dict[str, Any] | None:
        try:
            r = client(name).session.get(s.internal_urls[name] + "/openapi.json", timeout=2)
            return r.json() if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None

    def merged() -> dict[str, Any]:
        return spec_cache.get(lambda: merge_specs(ServiceApp.openapi(app), {n: fetch_spec(n) for n in SERVICES}))

    app.openapi = lambda include_internal=False: merged()      # type: ignore[method-assign]
    app.limiter = limiter                                       # type: ignore[attr-defined]
    return app
