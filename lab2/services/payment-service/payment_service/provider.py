"""Имитация внешнего платёжного провайдера (в проекте нет реальных денег).

Правила по токену способа оплаты:
  tok_declined*      — банк отклонил карту              → declined / card_declined
  tok_insufficient*  — недостаточно средств             → declined / insufficient_funds
  tok_error*         — сбой на стороне провайдера       → исключение ProviderError (событие будет обработано повторно)
  tok_*              — всё остальное                    → успех
  без префикса tok_  — некорректный токен               → declined / invalid_payment_token
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass


class ProviderError(Exception):
    """Временный сбой провайдера — платёж не был ни принят, ни отклонён."""


@dataclass
class ChargeResult:
    ok: bool
    provider_ref: str | None = None
    reason: str | None = None


def charge(token: str, amount_cents: int, *, max_amount_cents: int, latency_ms: int = 0) -> ChargeResult:
    if latency_ms:
        time.sleep(latency_ms / 1000)
    if not token.startswith("tok_"):
        return ChargeResult(False, reason="invalid_payment_token")
    if token.startswith("tok_error"):
        raise ProviderError("платёжный провайдер временно недоступен")
    if token.startswith("tok_declined"):
        return ChargeResult(False, reason="card_declined")
    if token.startswith("tok_insufficient"):
        return ChargeResult(False, reason="insufficient_funds")
    if amount_cents > max_amount_cents:
        return ChargeResult(False, reason="amount_limit_exceeded")
    return ChargeResult(True, provider_ref="ch_" + uuid.uuid4().hex[:16])
