"""ServiceApp — обёртка над Flask, одинаковая для всех сервисов и gateway.

Даёт: request_id (X-Request-ID) в каждом запросе и логе, access-лог, единый формат ошибок без stack trace,
проверку JWT и ролей на уровне маршрута, валидацию тела/query через pydantic, /health, /ready,
/openapi.json и /docs (Swagger UI), запуск фоновых потоков (outbox relay, подписчик на события, периодические задачи).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import socket
import time
from typing import Any, Callable

from flask import Flask, Response, g, request
from pydantic import BaseModel, ValidationError
from werkzeug.exceptions import HTTPException

from . import __version__ as KIT_VERSION
from .bus import Bus, Event, OutboxRelay, idempotent
from .config import BaseSettings
from .db import Database, DatabaseUnavailable, IntegrityViolation, Tx
from .errors import ApiError, BadRequest, Forbidden, Unauthorized, ValidationFailed
from .http import ServiceClient
from .jsonlog import request_id_var, service_var, setup_logging
from .openapi import SWAGGER_HTML, RouteInfo, build_spec
from .redis_client import RedisError, RedisUnavailable
from .security import Claims, ServiceTokenProvider, decode_token
from .util import new_request_id, valid_request_id

INSTANCE = socket.gethostname()
log = logging.getLogger("microkit.web")
QUIET_PATHS = ("/health", "/ready", "/docs", "/openapi.json")

AUTH_LEVELS = {
    "public": None,
    "user": {"user", "admin"},          # обычный пользователь или администратор
    "admin": {"admin"},
    "service": {"service"},             # межсервисные вызовы
    "any": {"user", "admin", "service"},
}


class Ctx:
    """Контекст обработчика: тело и query уже проверены, пользователь — из JWT."""

    def __init__(self, user: Claims | None, body: Any, query: Any):
        self.user, self.body, self.query = user, body, query

    @property
    def request_id(self) -> str:
        return request_id_var.get()

    @property
    def headers(self):
        return request.headers


def plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def json_response(data: Any, status: int = 200, headers: dict[str, str] | None = None) -> Response:
    resp = Response(json.dumps(plain(data), ensure_ascii=False, default=str), status=status, mimetype="application/json")
    for k, v in (headers or {}).items():
        resp.headers[k] = v
    return resp


class ServiceApp:
    def __init__(self, settings: BaseSettings, *, title: str, description: str = "", version: str = "1.0.0",
                 db: Database | None = None, bus: Bus | None = None, configure_logging: bool = True):
        self.settings, self.title, self.description, self.version = settings, title, description, version
        self.db, self.bus = db, bus
        self.name = settings.service_name
        if configure_logging:
            setup_logging(self.name, settings.log_level)
        self.flask = Flask(self.name)
        self.flask.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
        self.flask.json.ensure_ascii = False  # type: ignore[attr-defined]
        self.routes: list[RouteInfo] = []
        self._checks: list[tuple[str, Callable[[], None]]] = []
        self._subs: dict[str, Callable[[Tx, Event], None]] = {}
        self._periodic: list[tuple[str, float, Callable[[], None]]] = []
        self._threads_stop = threading.Event()
        self.relay: OutboxRelay | None = None
        self._consumer = None
        self._started_at = time.time()
        self._clients: dict[str, ServiceClient] = {}
        self.token_provider = ServiceTokenProvider(settings.jwt_secret, self.name, settings.jwt_issuer)
        self._install_hooks()
        self._install_ops_routes()
        if db:
            self.add_check("database", db.ping)
        if bus:
            self.add_check("broker", bus.ping)
        for w in settings.validate():
            log.warning(w)

    # ------------------------------------------------------------------ клиенты других сервисов
    def client(self, service: str, **kw: Any) -> ServiceClient:
        if service not in self._clients:
            url = (self.settings.internal_urls or {}).get(service)
            if not url:
                raise RuntimeError(f"Не задан адрес сервиса {service!r} (внутренние URL)")
            self._clients[service] = ServiceClient(service, url, token_provider=self.token_provider, timeout=self.settings.http_timeout_s, **kw)
        return self._clients[service]

    # ------------------------------------------------------------------ хуки Flask
    def _install_hooks(self) -> None:
        app = self.flask

        @app.before_request
        def _begin() -> None:
            rid = request.headers.get("X-Request-ID")
            rid = rid if valid_request_id(rid) else new_request_id()
            g.request_id, g.t0 = rid, time.perf_counter()
            request_id_var.set(rid)
            service_var.set(self.name)

        @app.after_request
        def _end(resp: Response) -> Response:
            resp.headers["X-Request-ID"] = g.get("request_id", "-")
            resp.headers["X-Instance"] = INSTANCE          # имя pod'а в Kubernetes: видно, какая реплика ответила
            dur = (time.perf_counter() - g.get("t0", time.perf_counter())) * 1000
            lvl = logging.DEBUG if request.path in QUIET_PATHS else logging.INFO
            log.log(lvl, "request", extra={"method": request.method, "path": request.path, "status": resp.status_code, "duration_ms": round(dur, 1)})
            return resp

        @app.errorhandler(ApiError)
        def _api_error(e: ApiError) -> Response:
            if e.status >= 500:
                log.error("ошибка API: %s", e.message, extra={"code": e.code, "status": e.status})
            return self._error(e.status, e.code, e.message, e.details, e.headers)

        @app.errorhandler(HTTPException)
        def _http_error(e: HTTPException) -> Response:
            mapping = {404: ("not_found", "Маршрут не найден"), 405: ("method_not_allowed", "Метод не поддерживается для этого маршрута"),
                       413: ("payload_too_large", "Слишком большое тело запроса"), 415: ("unsupported_media_type", "Неподдерживаемый тип содержимого")}
            code, msg = mapping.get(e.code or 500, ("http_error", e.name))
            headers = {"Allow": e.get_response().headers["Allow"]} if e.code == 405 and e.get_response().headers.get("Allow") else None
            return self._error(e.code or 500, code, msg, None, headers)

        @app.errorhandler(DatabaseUnavailable)
        def _db_error(e: DatabaseUnavailable) -> Response:
            log.error("БД недоступна: %s", str(e)[:300])
            return self._error(503, "database_unavailable", "База данных временно недоступна", None, {"Retry-After": "5"})

        @app.errorhandler(IntegrityViolation)
        def _integrity(e: IntegrityViolation) -> Response:
            log.warning("нарушение ограничения БД: %s", str(e)[:300])
            return self._error(409, "conflict", "Конфликт данных (ресурс уже существует или изменился)", None, None)

        @app.errorhandler(Exception)
        def _unhandled(e: Exception) -> Response:
            log.exception("необработанная ошибка")          # stack trace — только в лог
            return self._error(500, "internal_error", "Внутренняя ошибка сервиса", None, None)

    @staticmethod
    def _error(status: int, code: str, message: str, details: Any, headers: dict[str, str] | None) -> Response:
        body = {"error": {"code": code, "message": message, "request_id": request_id_var.get()}}
        if details is not None:
            body["error"]["details"] = details
        return json_response(body, status, headers)

    # ------------------------------------------------------------------ маршруты
    def route(self, method: str, path: str, *, summary: str, description: str = "", tags: list[str] | None = None,
              body: type[BaseModel] | None = None, query: type[BaseModel] | None = None, response: type[BaseModel] | None = None,
              responses: dict[int, str] | None = None, auth: str = "user", success: int = 200, internal: bool = False,
              headers: list[dict[str, Any]] | None = None):
        if auth not in AUTH_LEVELS:
            raise ValueError(f"unknown auth level {auth}")
        info = RouteInfo(method.upper(), path, summary, description, tags or [], body, query, response, responses or {}, auth, success, internal, headers or [])
        flask_path = re.sub(r"\{(\w+)\}", r"<\1>", path)

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            def view(**path_params: Any) -> Response:
                user = self._authenticate(auth)
                parsed_query = self._parse_query(query) if query else None
                parsed_body = self._parse_body(body) if body else None
                result = fn(Ctx(user, parsed_body, parsed_query), **path_params)
                return self._respond(result, success)

            self.flask.add_url_rule(flask_path, endpoint=f"{method.lower()}:{path}", view_func=view, methods=[method.upper()])
            self.routes.append(info)
            return fn

        return decorator

    def _authenticate(self, level: str) -> Claims | None:
        allowed = AUTH_LEVELS[level]
        if allowed is None:
            return None
        header = request.headers.get("Authorization", "")
        if not header.lower().startswith("bearer ") or not header[7:].strip():
            raise Unauthorized("Требуется заголовок Authorization: Bearer <token>")
        claims = decode_token(self.settings.jwt_secret, header[7:].strip(), self.settings.jwt_issuer)
        if claims.role not in allowed:
            raise Forbidden("Недостаточно прав для этого действия")
        return claims

    @staticmethod
    def _parse_body(model: type[BaseModel]) -> BaseModel:
        raw = request.get_data(cache=True)
        if not raw.strip():
            raise BadRequest("Требуется тело запроса в формате JSON")
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise BadRequest("Тело запроса не является корректным JSON", code="invalid_json") from None
        try:
            return model.model_validate(data)
        except ValidationError as e:
            raise ValidationFailed(details=_errors(e)) from None

    @staticmethod
    def _parse_query(model: type[BaseModel]) -> BaseModel:
        try:
            return model.model_validate(request.args.to_dict())
        except ValidationError as e:
            raise ValidationFailed("Некорректные параметры запроса", details=_errors(e)) from None

    @staticmethod
    def _respond(result: Any, success: int) -> Response:
        headers = None
        status = success
        if isinstance(result, tuple):
            value, status, *rest = result
            headers = rest[0] if rest else None
            result = value
        if result is None or status == 204:
            return Response(status=204)
        return json_response(result, status, headers)

    # ------------------------------------------------------------------ служебные маршруты
    def add_check(self, name: str, fn: Callable[[], None]) -> None:
        self._checks.append((name, fn))

    def _install_ops_routes(self) -> None:
        class Health(BaseModel):
            status: str
            service: str
            version: str
            uptime_s: int

        class Ready(BaseModel):
            status: str
            checks: dict[str, str]

        @self.route("GET", "/health", summary="Liveness: процесс жив", tags=["ops"], response=Health, auth="public")
        def health(_: Ctx):
            return {"status": "ok", "service": self.name, "version": self.version, "uptime_s": int(time.time() - self._started_at)}

        @self.route("GET", "/ready", summary="Readiness: зависимости (БД, брокер) доступны", tags=["ops"], response=Ready,
                    responses={503: "Зависимость недоступна"}, auth="public")
        def ready(_: Ctx):
            results: dict[str, str] = {}
            for name, fn in self._checks:
                try:
                    fn()
                    results[name] = "ok"
                except (DatabaseUnavailable, RedisUnavailable, RedisError, OSError, ApiError) as e:
                    log.warning("проверка готовности не пройдена", extra={"check": name, "error": str(e)[:200]})
                    results[name] = "fail"
                except Exception as e:  # noqa: BLE001
                    log.warning("проверка готовности не пройдена", extra={"check": name, "error": f"{type(e).__name__}: {e}"[:200]})
                    results[name] = "fail"
            ok = all(v == "ok" for v in results.values())
            return ({"status": "ready" if ok else "not_ready", "checks": results}, 200 if ok else 503)

        @self.flask.get("/openapi.json")
        def openapi_json() -> Response:
            return json_response(self.openapi())

        @self.flask.get("/docs")
        def docs() -> Response:
            return Response(SWAGGER_HTML.format(title=self.title), mimetype="text/html")

    def openapi(self, include_internal: bool = True) -> dict[str, Any]:
        routes = [r for r in self.routes if include_internal or not r.internal]
        return build_spec(title=self.title, version=self.version, description=self.description, routes=routes)

    # ------------------------------------------------------------------ события и фоновые задачи
    def on_event(self, event_type: str):
        def decorator(fn: Callable[[Tx, Event], None]):
            self._subs[event_type] = fn
            return fn

        return decorator

    def periodic(self, name: str, interval_s: float, fn: Callable[[], None]) -> None:
        self._periodic.append((name, interval_s, fn))

    def start_background(self) -> None:
        if self.db and self.bus and self.relay is None:
            self.relay = OutboxRelay(self.db, self.bus, service=self.name)
            self.relay.start()
        if self.bus and self.db and self._subs and self._consumer is None:
            handlers = {t: idempotent(self.db, self.name, fn) for t, fn in self._subs.items()}
            self._consumer = self.bus.subscribe(self.name, list(handlers), lambda ev: handlers[ev.type](ev), service=self.name)
            self._consumer.start()
        for name, interval, fn in self._periodic:
            threading.Thread(target=self._loop, args=(name, interval, fn), name=f"periodic-{name}", daemon=True).start()
        log.info("сервис запущен", extra={"settings": self.settings.public_dict(), "microkit": KIT_VERSION})

    def _loop(self, name: str, interval: float, fn: Callable[[], None]) -> None:
        service_var.set(self.name)
        while not self._threads_stop.wait(interval):
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("ошибка периодической задачи", extra={"task": name})

    def stop_background(self) -> None:
        self._threads_stop.set()
        if self.relay:
            self.relay.stop()
        if self._consumer:
            self._consumer.stop()


def _errors(e: ValidationError) -> list[dict[str, str]]:
    out = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        out.append({"field": loc or "body", "message": str(err.get("msg", "")), "type": str(err.get("type", ""))})
    return out
