from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    """UTC-время в ISO-8601 с микросекундами: строки сортируются так же, как моменты времени."""
    return utcnow().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_id() -> str:
    return str(uuid.uuid4())


def new_request_id() -> str:
    return uuid.uuid4().hex


def valid_request_id(value: str | None) -> bool:
    return bool(value and _REQ_ID_RE.match(value))
