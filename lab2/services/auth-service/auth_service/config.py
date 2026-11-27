from __future__ import annotations

from dataclasses import dataclass

from microkit.config import BaseSettings, env_int, env_str


@dataclass
class Settings(BaseSettings):
    admin_email: str = ""
    admin_password: str = ""
    pbkdf2_iterations: int = 310_000

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("auth-service", 8001),
                   admin_email=env_str("ADMIN_EMAIL", ""), admin_password=env_str("ADMIN_PASSWORD", ""),
                   pbkdf2_iterations=env_int("PBKDF2_ITERATIONS", 310_000))
