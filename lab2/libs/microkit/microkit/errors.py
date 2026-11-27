"""Единая иерархия ошибок API. Клиент всегда получает JSON вида

    {"error": {"code": "not_found", "message": "...", "details": [...], "request_id": "..."}}

и никогда — stack trace: подробности пишутся только в лог сервиса.
"""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    status = 500
    code = "internal_error"
    default_message = "Внутренняя ошибка сервиса"

    def __init__(self, message: str | None = None, *, code: str | None = None, status: int | None = None,
                 details: Any = None, headers: dict[str, str] | None = None):
        super().__init__(message or self.default_message)
        self.message = message or self.default_message
        if code:
            self.code = code
        if status:
            self.status = status
        self.details = details
        self.headers = headers or {}


class BadRequest(ApiError):
    status, code, default_message = 400, "bad_request", "Некорректный запрос"


class Unauthorized(ApiError):
    status, code, default_message = 401, "unauthorized", "Требуется аутентификация"

    def __init__(self, message: str | None = None, **kw):
        kw.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(message, **kw)


class Forbidden(ApiError):
    status, code, default_message = 403, "forbidden", "Недостаточно прав"


class NotFound(ApiError):
    status, code, default_message = 404, "not_found", "Ресурс не найден"


class Conflict(ApiError):
    status, code, default_message = 409, "conflict", "Конфликт состояния ресурса"


class ValidationFailed(ApiError):
    status, code, default_message = 422, "validation_error", "Данные не прошли проверку"


class TooManyRequests(ApiError):
    status, code, default_message = 429, "rate_limited", "Слишком много запросов"


class BadGateway(ApiError):
    status, code, default_message = 502, "bad_gateway", "Некорректный ответ внешнего сервиса"


class ServiceUnavailable(ApiError):
    status, code, default_message = 503, "service_unavailable", "Сервис временно недоступен"


class GatewayTimeout(ApiError):
    status, code, default_message = 504, "upstream_timeout", "Внешний сервис не ответил вовремя"
