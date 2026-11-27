from __future__ import annotations

from pydantic import BaseModel, Field

from microkit.schemas import PageQuery


class BookingIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=64)
    quantity: int = Field(ge=1, le=10, description="Число билетов (1–10)")
    payment_token: str = Field(min_length=1, max_length=64, examples=["tok_visa"],
                               description="Токен способа оплаты. Тестовые: tok_visa — успех, tok_declined — отказ, "
                                           "tok_insufficient — недостаточно средств, tok_error — сбой провайдера")


class BookingOut(BaseModel):
    id: str
    user_id: str
    event_id: str
    event_title: str
    quantity: int
    unit_price_cents: int
    amount_cents: int
    currency: str
    status: str
    cancel_reason: str | None = None
    created_at: str
    updated_at: str


class BookingsQuery(PageQuery):
    status: str | None = Field(None, pattern=r"^(pending|confirmed|cancelled)$")
    user_id: str | None = Field(None, max_length=64, description="Только для admin")
