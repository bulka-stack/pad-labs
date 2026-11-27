"""Единая OpenAPI-документация: собственные маршруты gateway + спецификации всех сервисов (без /internal, /health, /ready)."""
from __future__ import annotations

import json
import re
import time
from typing import Any

SHORT = {"auth-service": "auth", "user-service": "user", "event-service": "event", "booking-service": "booking",
         "payment-service": "payment", "notification-service": "notification"}


def merge_specs(own: dict[str, Any], parts: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    spec = json.loads(json.dumps(own))
    spec["info"]["title"] = "EventHub API"
    missing = [name for name, p in parts.items() if p is None]
    if missing:
        spec["info"]["description"] += f"\n\n⚠ Недоступна документация сервисов: {', '.join(missing)}."
    for service, part in parts.items():
        if not part:
            continue
        short = SHORT.get(service, service)
        names = set(part.get("components", {}).get("schemas", {}))
        text = json.dumps(part, ensure_ascii=False)
        text = re.sub(r"#/components/schemas/(\w+)", lambda m, short=short: m.group(0) if m.group(1) == "Error" else f"#/components/schemas/{short}_{m.group(1)}", text)
        part = json.loads(text)
        for path, ops in part.get("paths", {}).items():
            if path.startswith("/internal") or path in ("/health", "/ready"):
                continue
            for op in ops.values():
                op["tags"] = [t for t in op.get("tags", []) if t != "ops"] or [short]
            spec["paths"][path] = ops
        for name, schema in part.get("components", {}).get("schemas", {}).items():
            if name != "Error" and name in names:
                spec["components"]["schemas"][f"{short}_{name}"] = schema
    return spec


class SpecCache:
    def __init__(self, ttl_s: float = 30.0):
        self.ttl_s, self._at, self._val = ttl_s, 0.0, None

    def get(self, build) -> dict[str, Any]:
        if self._val is None or time.monotonic() - self._at > self.ttl_s:
            self._val, self._at = build(), time.monotonic()
        return self._val
