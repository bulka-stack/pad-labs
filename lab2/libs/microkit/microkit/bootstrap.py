"""Общая последовательность запуска сервиса: БД (ожидание + миграции) и брокер."""
from __future__ import annotations

from typing import Any, Sequence

from .bus import Bus, make_bus
from .config import BaseSettings
from .db import Database


def bootstrap(settings: BaseSettings, migrations: Sequence[tuple[int, Sequence[str]]], *, db: Database | None = None,
              bus: Bus | None = None, wait_for_db: float = 0) -> tuple[Database, Bus | None]:
    db = db or Database(settings.database_url, service=settings.service_name)
    if wait_for_db:
        db.wait_until_ready(wait_for_db)
    db.migrate(migrations)
    return db, (bus if bus is not None else make_bus(settings.redis_url))


def base_urls(**defaults: str) -> dict[str, str]:
    """Адреса других сервисов из окружения: EVENT_SERVICE_URL=http://event-service:8000 и т.п."""
    import os
    return {name: os.environ.get(name.upper().replace("-", "_") + "_URL", url) for name, url in defaults.items()}


def upstream_error(resp: Any) -> tuple[str, str]:
    """(code, message) из стандартного тела ошибки соседнего сервиса."""
    try:
        e = resp.json()["error"]
        return str(e.get("code", "upstream_error")), str(e.get("message", ""))
    except (ValueError, KeyError, TypeError):
        return "upstream_error", ""
