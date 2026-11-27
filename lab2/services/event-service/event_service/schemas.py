from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator

from microkit.schemas import PageQuery


def _to_utc_iso(v: datetime) -> str:
    if v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
    return v.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200, examples=["Концерт симфонического оркестра"])
    description: str = Field("", max_length=2000)
    venue: str = Field(min_length=1, max_length=200, examples=["Национальный дворец"])
    starts_at: datetime = Field(description="Начало (ISO-8601). Для создания — в будущем", examples=["2027-03-01T19:00:00Z"])
    price_cents: int = Field(ge=0, le=100_000_00, description="Цена билета в минимальных единицах (центах)")
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    capacity: int = Field(ge=1, le=100_000, description="Всего мест")

    @field_validator("starts_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)

    def starts_iso(self) -> str:
        return _to_utc_iso(self.starts_at)


class EventOut(BaseModel):
    id: str
    title: str
    description: str
    venue: str
    starts_at: str
    price_cents: int
    currency: str
    capacity: int
    available: int
    status: str
    created_at: str


class EventsQuery(PageQuery):
    q: str | None = Field(None, max_length=100, description="Поиск по названию / месту (подстрока)")
    status: str = Field("published", pattern=r"^(published|cancelled|all)$")
    only_available: bool = Field(False, description="Только с свободными местами")


class ReservationIn(BaseModel):
    booking_id: str = Field(min_length=1, max_length=64)
    quantity: int = Field(ge=1, le=10)


class ReservationOut(BaseModel):
    booking_id: str
    event_id: str
    quantity: int
    state: str
    available: int
