"""Конфигурация сервиса из переменных окружения (12-factor): у каждого сервиса свой набор и свои значения."""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from typing import Any

DEV_SECRET = "eventhub-dev-secret-change-in-production-0123456789"


def env_str(name: str, default: str | None = None, *, required: bool = False) -> str:
    v = os.environ.get(name)
    if v is None or v == "":
        if required and default is None:
            raise RuntimeError(f"Не задана обязательная переменная окружения {name}")
        return default or ""
    return v


def env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    try:
        return int(v) if v not in (None, "") else default
    except ValueError:
        raise RuntimeError(f"Переменная {name} должна быть целым числом, получено {v!r}") from None


def env_float(name: str, default: float) -> float:
    v = os.environ.get(name)
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        raise RuntimeError(f"Переменная {name} должна быть числом, получено {v!r}") from None


def env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v in (None, ""):
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def database_url_from_env(service_name: str) -> str:
    """DATABASE_URL целиком — или по частям (как принято в Kubernetes: адрес в ConfigMap, пароль в Secret).

    DATABASE_HOST, DATABASE_PORT, DATABASE_NAME, DATABASE_USER — из ConfigMap; DATABASE_PASSWORD — из Secret.
    Пароль экранируется, поэтому в нём допустимы любые символы.
    """
    url = env_str("DATABASE_URL", "")
    if url:
        return url
    host = env_str("DATABASE_HOST", "")
    if not host:
        return f"sqlite:///data/{service_name}.db"
    from urllib.parse import quote
    user = quote(env_str("DATABASE_USER", "postgres"), safe="")
    password = quote(env_str("DATABASE_PASSWORD", ""), safe="")
    auth = f"{user}:{password}@" if password else f"{user}@"
    return f"postgresql://{auth}{host}:{env_int('DATABASE_PORT', 5432)}/{env_str('DATABASE_NAME', service_name.replace('-service', ''))}"


def redis_url_from_env() -> str:
    """REDIS_URL целиком — или REDIS_HOST / REDIS_PORT / REDIS_DB (+ REDIS_PASSWORD из Secret)."""
    url = env_str("REDIS_URL", "")
    if url or not env_str("REDIS_HOST", ""):
        return url
    from urllib.parse import quote
    password = env_str("REDIS_PASSWORD", "")
    auth = f":{quote(password, safe='')}@" if password else ""
    return f"redis://{auth}{env_str('REDIS_HOST', '')}:{env_int('REDIS_PORT', 6379)}/{env_int('REDIS_DB', 0)}"


@dataclass
class BaseSettings:
    service_name: str = "service"
    env: str = "development"            # development | production | test
    port: int = 8000
    log_level: str = "INFO"
    jwt_secret: str = DEV_SECRET
    jwt_ttl_s: int = 3600
    jwt_issuer: str = "eventhub-auth"
    database_url: str = ""
    redis_url: str = ""
    http_timeout_s: float = 3.0
    internal_urls: dict[str, str] | None = None   # имя сервиса -> базовый URL (для сервисов, которые вызывают другие)

    @classmethod
    def base_from_env(cls, service_name: str, default_port: int) -> dict[str, Any]:
        return dict(
            service_name=service_name,
            env=env_str("ENV", "development"),
            port=env_int("PORT", default_port),
            log_level=env_str("LOG_LEVEL", "INFO"),
            jwt_secret=env_str("JWT_SECRET", DEV_SECRET),
            jwt_ttl_s=env_int("JWT_TTL_S", 3600),
            jwt_issuer=env_str("JWT_ISSUER", "eventhub-auth"),
            database_url=database_url_from_env(service_name),
            redis_url=redis_url_from_env(),
            http_timeout_s=env_float("HTTP_TIMEOUT_S", 3.0),
        )

    def validate(self) -> list[str]:
        """Возвращает список предупреждений; в production небезопасные значения — ошибка."""
        warns: list[str] = []
        if self.jwt_secret == DEV_SECRET or len(self.jwt_secret) < 32:
            msg = "JWT_SECRET небезопасен (значение по умолчанию или короче 32 символов)"
            if self.env == "production":
                raise RuntimeError(msg)
            warns.append(msg)
        return warns

    def public_dict(self) -> dict[str, Any]:
        """Настройки без секретов — для логов при старте."""
        out = {}
        for f in fields(self):
            v = getattr(self, f.name)
            if any(s in f.name for s in ("secret", "password", "token")):
                v = "***"
            elif f.name in ("database_url", "redis_url") and isinstance(v, str) and "@" in v:
                v = v.split("://", 1)[0] + "://***@" + v.rsplit("@", 1)[1]
            out[f.name] = v
        return out
