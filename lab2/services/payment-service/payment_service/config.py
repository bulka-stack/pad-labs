from __future__ import annotations

from dataclasses import dataclass

from microkit.config import BaseSettings, env_int


@dataclass
class Settings(BaseSettings):
    max_amount_cents: int = 500_000     # платёж больше лимита провайдер отклоняет
    latency_ms: int = 0                 # имитация задержки платёжного провайдера

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("payment-service", 8005),
                   max_amount_cents=env_int("PAYMENT_MAX_AMOUNT_CENTS", 500_000), latency_ms=env_int("PAYMENT_LATENCY_MS", 0))
