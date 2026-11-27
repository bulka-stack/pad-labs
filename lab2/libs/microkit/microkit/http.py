"""Клиент для вызова других сервисов: таймауты, повторы для идемпотентных запросов, circuit breaker,
сквозной X-Request-ID и service-токен. Сетевые сбои превращаются в понятные ApiError (502/503/504)."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

import requests
import requests.adapters

from .errors import BadGateway, GatewayTimeout, ServiceUnavailable
from .jsonlog import request_id_var

log = logging.getLogger("microkit.http")


class CircuitBreaker:
    """Закрыт → N подряд сбоев → открыт на reset_s (запросы сразу отклоняются) → один пробный запрос."""

    def __init__(self, failure_threshold: int = 5, reset_s: float = 10.0):
        self.threshold, self.reset_s = failure_threshold, reset_s
        self._fails, self._opened_at, self._lock = 0, 0.0, threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._fails < self.threshold:
                return "closed"
            return "half-open" if time.monotonic() - self._opened_at >= self.reset_s else "open"

    def allow(self) -> bool:
        with self._lock:
            if self._fails < self.threshold:
                return True
            if time.monotonic() - self._opened_at >= self.reset_s:
                self._opened_at = time.monotonic()   # пропускаем один пробный запрос, остальные ждут
                return True
            return False

    def success(self) -> None:
        with self._lock:
            self._fails = 0

    def failure(self) -> None:
        with self._lock:
            self._fails += 1
            if self._fails >= self.threshold:
                self._opened_at = time.monotonic()


class ServiceClient:
    def __init__(self, name: str, base_url: str, *, token_provider: Callable[[], str] | None = None,
                 timeout: float = 3.0, retries: int = 1, breaker: CircuitBreaker | None = None):
        self.name, self.base_url = name, base_url.rstrip("/")
        self.token_provider, self.timeout, self.retries = token_provider, timeout, retries
        self.breaker = breaker or CircuitBreaker()
        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=64)   # потоков в gunicorn/werkzeug больше 10
        self.session.mount("http://", adapter); self.session.mount("https://", adapter)

    def request(self, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None,
                headers: dict[str, str] | None = None, bearer: str | None = None, data: bytes | None = None,
                retries: int | None = None, request_id: str | None = None, service_token: bool = True) -> requests.Response:
        """Возвращает ответ для любых статусов < 500; сетевые сбои и 5xx превращает в ApiError.

        Без `bearer` клиент представляется service-токеном; `service_token=False` — отправить запрос анонимно."""
        h = {"X-Request-ID": request_id or request_id_var.get(), "Accept": "application/json"}
        if bearer:
            h["Authorization"] = f"Bearer {bearer}"
        elif self.token_provider and service_token:
            h["Authorization"] = f"Bearer {self.token_provider()}"
        h.update(headers or {})
        idempotent = method.upper() in ("GET", "HEAD", "OPTIONS", "PUT", "DELETE")
        attempts = 1 + (self.retries if retries is None else retries) if idempotent else 1
        last: Exception | None = None
        for i in range(attempts):
            if not self.breaker.allow():
                raise ServiceUnavailable(f"Сервис {self.name} временно недоступен (circuit breaker открыт)", code="circuit_open")
            try:
                resp = self.session.request(method, self.base_url + path, json=json, data=data, params=params, headers=h, timeout=self.timeout)
            except requests.Timeout:
                self.breaker.failure(); last = GatewayTimeout(f"Сервис {self.name} не ответил за {self.timeout:g} с")
                log.warning("таймаут вызова сервиса", extra={"upstream": self.name, "path": path, "attempt": i + 1})
            except requests.RequestException as e:
                self.breaker.failure(); last = ServiceUnavailable(f"Сервис {self.name} недоступен")
                log.warning("сервис недоступен", extra={"upstream": self.name, "path": path, "attempt": i + 1, "error": type(e).__name__})
            else:
                if resp.status_code >= 500:
                    self.breaker.failure()
                    if resp.status_code == 503:        # сосед сам сообщает «временно недоступен» (например, упала его БД) — сохраняем смысл
                        last = ServiceUnavailable(f"Сервис {self.name} временно недоступен")
                    elif resp.status_code == 504:
                        last = GatewayTimeout(f"Сервис {self.name} не ответил вовремя")
                    else:
                        last = BadGateway(f"Сервис {self.name} вернул ошибку {resp.status_code}")
                    log.warning("ошибка сервиса", extra={"upstream": self.name, "path": path, "status": resp.status_code, "attempt": i + 1})
                    if i == attempts - 1:
                        resp.close()
                else:
                    self.breaker.success()
                    return resp
            if i < attempts - 1:
                time.sleep(0.1 * (2 ** i))
        assert last is not None
        raise last

    def get(self, path: str, **kw: Any) -> requests.Response:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> requests.Response:
        return self.request("POST", path, **kw)
