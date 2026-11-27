from __future__ import annotations

from dataclasses import dataclass

from microkit.config import BaseSettings, env_int


@dataclass
class Settings(BaseSettings):
    pending_ttl_s: int = 900          # сколько ждём оплату, прежде чем отменить бронь автоматически

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("booking-service", 8004),
                   pending_ttl_s=env_int("BOOKING_PENDING_TTL_S", 900))
