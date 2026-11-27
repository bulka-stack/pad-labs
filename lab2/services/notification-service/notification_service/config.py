from __future__ import annotations

from dataclasses import dataclass

from microkit.config import BaseSettings


@dataclass
class Settings(BaseSettings):
    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("notification-service", 8006))
