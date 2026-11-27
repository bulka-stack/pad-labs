"""Тестовый стенд: все 6 сервисов + gateway поднимаются в одном процессе, но общаются по настоящему HTTP
(каждый на своём порту, со своей SQLite-БД). Брокер — настоящий Redis (redis-server) или InMemoryBus."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent.parent
for p in [ROOT / "libs" / "microkit", ROOT / "gateway", *sorted((ROOT / "services").glob("*"))]:
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from microkit.bus import InMemoryBus, RedisBus  # noqa: E402

SECRET = "test-secret-test-secret-test-secret-0123456789"
ADMIN = ("admin@eventhub.test", "Admin123!")
SERVICE_NAMES = ["auth-service", "user-service", "event-service", "booking-service", "payment-service", "notification-service"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_until(cond: Callable[[], Any], timeout: float = 8.0, interval: float = 0.05, message: str = "условие не выполнилось") -> Any:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = cond()
            if last:
                return last
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(interval)
    raise AssertionError(f"{message} за {timeout} с (последнее значение: {last!r})")


def redis_available() -> bool:
    return shutil.which("redis-server") is not None


class RedisProcess:
    def __init__(self):
        self.port = free_port()
        self.proc = subprocess.Popen(["redis-server", "--port", str(self.port), "--save", "", "--appendonly", "no", "--bind", "127.0.0.1"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"redis://127.0.0.1:{self.port}/0"
        wait_until(self._up, 5, message="redis-server не запустился")

    def _up(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                return True
        except OSError:
            return False

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@dataclass
class Served:
    name: str
    app: Any
    server: Any
    thread: threading.Thread
    url: str


class Stack:
    def __init__(self, broker: str = "memory", *, seed_events: bool = True, pending_ttl_s: int = 900, rate_limit: int = 1000,
                 login_limit: int = 1000, services: list[str] | None = None, redis_url: str | None = None, bus_kwargs: dict | None = None):
        self.tmp = Path(tempfile.mkdtemp(prefix="lab2-"))
        self.broker, self.seed_events, self.pending_ttl_s = broker, seed_events, pending_ttl_s
        self.rate_limit, self.login_limit = rate_limit, login_limit
        self.only = services or SERVICE_NAMES
        self.redis: RedisProcess | None = None
        self.redis_url = redis_url
        self.bus_kwargs = bus_kwargs or {}
        self.buses: list[Any] = []
        self.served: dict[str, Served] = {}
        self.ports = {n: free_port() for n in [*SERVICE_NAMES, "gateway"]}
        self.urls = {n: f"http://127.0.0.1:{p}" for n, p in self.ports.items()}
        self.http = requests.Session()

    # ------------------------------------------------------------------ жизненный цикл
    def _bus(self):
        if self.broker == "redis":
            b = RedisBus(self.redis_url, retry_idle_ms=400, claim_interval_s=0.2, block_ms=200, **self.bus_kwargs)
        else:
            b = self.shared_bus
        self.buses.append(b)
        return b

    def start(self) -> "Stack":
        if self.broker == "redis" and not self.redis_url:
            self.redis = RedisProcess()
            self.redis_url = self.redis.url
        if self.broker == "memory":
            self.shared_bus = InMemoryBus(retry_delay_s=0.05, **self.bus_kwargs)
        self._common = dict(jwt_secret=SECRET, http_timeout_s=3.0, log_level=os.environ.get("TEST_LOG_LEVEL", "CRITICAL"))
        for name in self.only:
            self._serve(name, self.build(name))
        import gateway_app.app as gw_app, gateway_app.config as gw_cfg
        common = self._common
        gw_settings = gw_cfg.Settings(**dict(common, service_name="gateway", database_url="", redis_url=self.redis_url or ""),
                                      internal_urls={n: self.urls[n] for n in SERVICE_NAMES},
                                      rate_limit_per_min=self.rate_limit, login_limit_per_min=self.login_limit, cors_origins="*")
        self._serve("gateway", gw_app.create_app(gw_settings))
        for name in [*self.only, "gateway"]:
            wait_until(lambda n=name: self.http.get(self.urls[n] + "/health", timeout=1).status_code == 200, 5, message=f"{name} не поднялся")
        return self

    def build(self, name: str):
        """Создаёт приложение сервиса (со своей SQLite-БД; при перезапуске БД сохраняется)."""
        import auth_service.app as auth_app, auth_service.config as auth_cfg
        import user_service.app as user_app, user_service.config as user_cfg
        import event_service.app as event_app, event_service.config as event_cfg
        import booking_service.app as booking_app, booking_service.config as booking_cfg
        import payment_service.app as payment_app, payment_service.config as payment_cfg
        import notification_service.app as notif_app, notification_service.config as notif_cfg
        kw = dict(self._common, service_name=name, database_url=f"sqlite:///{self.tmp}/{name}.db")
        if name == "auth-service":
            return auth_app.create_app(auth_cfg.Settings(**kw, admin_email=ADMIN[0], admin_password=ADMIN[1], pbkdf2_iterations=1000), bus=self._bus(), start_background=True)
        if name == "user-service":
            return user_app.create_app(user_cfg.Settings(**kw), bus=self._bus(), start_background=True)
        if name == "event-service":
            return event_app.create_app(event_cfg.Settings(**kw, seed_demo_data=self.seed_events), bus=self._bus(), start_background=True)
        if name == "booking-service":
            st = booking_cfg.Settings(**kw, pending_ttl_s=self.pending_ttl_s, internal_urls={"event-service": self.urls["event-service"]})
            return booking_app.create_app(st, bus=self._bus(), start_background=True)
        if name == "payment-service":
            return payment_app.create_app(payment_cfg.Settings(**kw, max_amount_cents=500_000), bus=self._bus(), start_background=True)
        if name == "notification-service":
            return notif_app.create_app(notif_cfg.Settings(**kw), bus=self._bus(), start_background=True)
        raise KeyError(name)

    def restart_service(self, name: str) -> None:
        self._serve(name, self.build(name))
        wait_until(lambda: self.http.get(self.urls[name] + "/health", timeout=1).status_code == 200, 5, message=f"{name} не поднялся")

    def _serve(self, name: str, app: Any) -> None:
        server = make_server("127.0.0.1", self.ports[name], app.flask, threaded=True)
        t = threading.Thread(target=server.serve_forever, name=f"srv-{name}", daemon=True)
        t.start()
        self.served[name] = Served(name, app, server, t, self.urls[name])

    def stop_service(self, name: str) -> None:
        sv = self.served.pop(name)
        sv.app.stop_background()
        sv.server.shutdown()
        sv.server.server_close()

    def serve_ui(self) -> str:
        """Раздаёт фронтенд (frontend/public) на свободном порту; config.js подменяется адресом gateway этого стенда."""
        from functools import partial
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        gw = self.gw

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?")[0] == "/config.js":
                    body = f'window.APP_CONFIG = {{ API_URL: "{gw}" }};'.encode()
                    self.send_response(200); self.send_header("Content-Type", "application/javascript"); self.send_header("Content-Length", str(len(body)))
                    self.end_headers(); self.wfile.write(body); return
                super().do_GET()

            def log_message(self, *a):
                pass
        self._ui = ThreadingHTTPServer(("127.0.0.1", free_port()), partial(Handler, directory=str(Path(__file__).resolve().parent.parent / "frontend" / "public")))
        threading.Thread(target=self._ui.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._ui.server_address[1]}"

    def stop(self) -> None:
        if getattr(self, "_ui", None):
            self._ui.shutdown(); self._ui.server_close()
        for name in list(self.served):
            self.stop_service(name)
        for b in self.buses:
            try:
                b.close()
            except Exception:  # noqa: BLE001
                pass
        if self.redis:
            self.redis.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self) -> "Stack":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # ------------------------------------------------------------------ клиентские помощники (всё через gateway)
    @property
    def gw(self) -> str:
        return self.urls["gateway"]

    def call(self, method: str, path: str, token: str | None = None, *, base: str | None = None, **kw: Any) -> requests.Response:
        headers = dict(kw.pop("headers", {}) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return self.http.request(method, (base or self.gw) + path, headers=headers, timeout=10, **kw)

    def register(self, email: str, password: str = "secret123", name: str = "Тест Тестов") -> dict:
        r = self.call("POST", "/api/auth/register", json={"email": email, "password": password, "full_name": name})
        assert r.status_code == 201, r.text
        return r.json()

    def login(self, email: str, password: str = "secret123") -> str:
        r = self.call("POST", "/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    def user_token(self, email: str = "anna@example.com") -> str:
        self.register(email)
        return self.login(email)

    def admin_token(self) -> str:
        return self.login(*ADMIN)

    def first_event(self) -> dict:
        return self.call("GET", "/api/events").json()["items"][0]

    def booking(self, token: str, booking_id: str) -> dict:
        return self.call("GET", f"/api/bookings/{booking_id}", token).json()

    def wait_status(self, token: str, booking_id: str, status: str, timeout: float = 8.0) -> dict:
        return wait_until(lambda: (b := self.booking(token, booking_id))["status"] == status and b, timeout, message=f"бронь не перешла в {status}")
