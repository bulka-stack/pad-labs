from __future__ import annotations

from dataclasses import dataclass

from microkit.bootstrap import base_urls
from microkit.config import BaseSettings, env_bool, env_int, env_str

SERVICES = {
    "auth-service": "http://localhost:8001",
    "user-service": "http://localhost:8002",
    "event-service": "http://localhost:8003",
    "booking-service": "http://localhost:8004",
    "payment-service": "http://localhost:8005",
    "notification-service": "http://localhost:8006",
}


@dataclass
class Settings(BaseSettings):
    rate_limit_per_min: int = 120          # общий лимит на пользователя (или IP, если токена нет)
    login_limit_per_min: int = 10          # лимит на попытки входа/регистрации с одного IP
    trust_forwarded_for: bool = False      # доверять X-Forwarded-For (только за своим reverse proxy)
    cors_origins: str = ""                 # через запятую; "*" — любые

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("gateway", 8000),
                   internal_urls=base_urls(**SERVICES),
                   rate_limit_per_min=env_int("RATE_LIMIT_PER_MIN", 120), login_limit_per_min=env_int("LOGIN_LIMIT_PER_MIN", 10),
                   trust_forwarded_for=env_bool("TRUST_FORWARDED_FOR", False), cors_origins=env_str("CORS_ORIGINS", ""))
