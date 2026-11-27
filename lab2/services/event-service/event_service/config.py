from __future__ import annotations

from dataclasses import dataclass

from microkit.config import BaseSettings, env_bool


@dataclass
class Settings(BaseSettings):
    seed_demo_data: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(**BaseSettings.base_from_env("event-service", 8003), seed_demo_data=env_bool("SEED_DEMO_DATA", False))
