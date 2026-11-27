"""Общие pydantic-схемы."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PageQuery(BaseModel):
    limit: int = Field(20, ge=1, le=100, description="Размер страницы (1–100)")
    offset: int = Field(0, ge=0, description="Сколько записей пропустить")


def page(items: list[Any], total: int, q: PageQuery) -> dict[str, Any]:
    return {"items": items, "total": total, "limit": q.limit, "offset": q.offset}
