"""Структурированные JSON-логи: timestamp, service, level, request_id, message (+ любые extra-поля)."""
from __future__ import annotations

import contextvars
import json
import logging
import sys
import traceback
from datetime import datetime, timezone

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
service_var: contextvars.ContextVar[str] = contextvars.ContextVar("service", default="-")

_STD = set(logging.LogRecord("x", 0, "x", 0, "x", (), None).__dict__) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    def __init__(self, default_service: str = "-"):
        super().__init__()
        self.default_service = default_service

    def format(self, record: logging.LogRecord) -> str:
        service = service_var.get()
        doc = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "service": service if service != "-" else self.default_service,
            "level": record.levelname,
            "request_id": request_id_var.get(),
            "message": record.getMessage(),
        }
        if record.name not in ("root",):
            doc["logger"] = record.name
        for k, v in record.__dict__.items():
            if k not in _STD and not k.startswith("_"):
                doc[k] = v
        if record.exc_info:
            doc["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            doc["exc"] = "".join(traceback.format_exception(*record.exc_info)).strip()
        return json.dumps(doc, ensure_ascii=False, default=str)


def setup_logging(service: str, level: str = "INFO", stream=None) -> None:
    """Подключает JSON-форматтер к корневому логгеру (повторный вызов безопасен)."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_microkit", False):
            root.removeHandler(h)
    h = logging.StreamHandler(stream or sys.stdout)
    h.setFormatter(JsonFormatter(service))
    h._microkit = True  # type: ignore[attr-defined]
    root.addHandler(h)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for noisy in ("werkzeug", "urllib3", "gunicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    service_var.set(service)
