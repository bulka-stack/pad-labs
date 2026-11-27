from __future__ import annotations

from pydantic import BaseModel, Field

from microkit.schemas import PageQuery


class PaymentOut(BaseModel):
    id: str
    booking_id: str
    user_id: str
    amount_cents: int
    currency: str
    status: str
    failure_reason: str | None = None
    provider_ref: str | None = None
    created_at: str
    updated_at: str


class PaymentsQuery(PageQuery):
    status: str | None = Field(None, pattern=r"^(pending|succeeded|failed|refunded|voided)$")
    booking_id: str | None = Field(None, max_length=64)
    user_id: str | None = Field(None, max_length=64, description="Только для admin")
