"""Пароли (PBKDF2-HMAC-SHA256 из стандартной библиотеки) и JWT (HS256)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from dataclasses import dataclass

import jwt

from .errors import Unauthorized

ROLE_USER, ROLE_ADMIN, ROLE_SERVICE = "user", "admin", "service"


# --------------------------------------------------------------------------- пароли
def hash_password(password: str, iterations: int = 310_000) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(iterations, base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt_b64), int(iters))
        return hmac.compare_digest(dk, base64.b64decode(hash_b64))
    except (ValueError, TypeError):
        return False


# --------------------------------------------------------------------------- JWT
@dataclass(frozen=True)
class Claims:
    sub: str
    role: str
    email: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_service(self) -> bool:
        return self.role == ROLE_SERVICE


def issue_token(secret: str, *, sub: str, role: str, email: str | None = None, ttl_s: int = 3600,
                issuer: str = "eventhub-auth") -> str:
    now = int(time.time())
    payload = {"sub": sub, "role": role, "iss": issuer, "iat": now, "exp": now + ttl_s}
    if email:
        payload["email"] = email
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(secret: str, token: str, issuer: str = "eventhub-auth") -> Claims:
    try:
        data = jwt.decode(token, secret, algorithms=["HS256"], issuer=issuer,
                          options={"require": ["exp", "sub", "iss"]})
    except jwt.ExpiredSignatureError:
        raise Unauthorized("Срок действия токена истёк", code="token_expired") from None
    except jwt.PyJWTError:
        raise Unauthorized("Недействительный токен", code="invalid_token") from None
    role = data.get("role")
    if role not in (ROLE_USER, ROLE_ADMIN, ROLE_SERVICE):
        raise Unauthorized("Недействительный токен", code="invalid_token")
    return Claims(sub=str(data["sub"]), role=role, email=data.get("email"))


class ServiceTokenProvider:
    """Короткоживущие токены, которыми сервис представляется другим сервисам (роль service)."""

    def __init__(self, secret: str, service_name: str, issuer: str = "eventhub-auth", ttl_s: int = 60):
        self.secret, self.name, self.issuer, self.ttl_s = secret, service_name, issuer, ttl_s
        self._token: str | None = None
        self._exp = 0.0

    def __call__(self) -> str:
        now = time.time()
        if not self._token or now > self._exp - 10:
            self._token = issue_token(self.secret, sub=f"svc:{self.name}", role=ROLE_SERVICE, ttl_s=self.ttl_s, issuer=self.issuer)
            self._exp = now + self.ttl_s
        return self._token
