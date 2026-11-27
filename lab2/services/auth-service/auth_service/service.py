"""Service: правила регистрации и входа. Репозиторий и настройки приходят через DI."""
from __future__ import annotations

import logging
from typing import Any

from microkit.db import Database, IntegrityViolation
from microkit.errors import Conflict, NotFound, Unauthorized
from microkit.security import ROLE_ADMIN, ROLE_USER, hash_password, issue_token, verify_password
from microkit.util import new_id, utcnow_iso

from .config import Settings
from .repository import UserRepository
from .schemas import TokenOut, UserOut

log = logging.getLogger("auth")


def to_dto(row: dict[str, Any]) -> UserOut:
    return UserOut(id=row["id"], email=row["email"], full_name=row["full_name"], role=row["role"], created_at=row["created_at"])


class AuthService:
    def __init__(self, repo: UserRepository, db: Database, settings: Settings):
        self.repo, self.db, self.s = repo, db, settings
        # Фиктивный хеш: при неизвестном email тратим столько же времени, сколько при неверном пароле (защита от перебора email).
        self._dummy_hash = hash_password("dummy-password", settings.pbkdf2_iterations)

    def _create(self, email: str, password: str, full_name: str, role: str) -> dict[str, Any]:
        row = {"id": new_id(), "email": email.strip().lower(), "password_hash": hash_password(password, self.s.pbkdf2_iterations),
               "full_name": full_name.strip(), "role": role, "created_at": utcnow_iso()}
        with self.db.transaction() as tx:                          # пользователь и событие user.registered — атомарно (outbox)
            self.repo.insert(tx, row)
            tx.emit("user.registered", {"user_id": row["id"], "email": row["email"], "full_name": row["full_name"], "role": role})
        return row

    def register(self, email: str, password: str, full_name: str) -> UserOut:
        try:
            row = self._create(email, password, full_name, ROLE_USER)
        except IntegrityViolation:
            raise Conflict("Пользователь с таким email уже зарегистрирован", code="email_taken") from None
        log.info("пользователь зарегистрирован", extra={"user_id": row["id"]})
        return to_dto(row)

    def login(self, email: str, password: str) -> TokenOut:
        row = self.repo.find_by_email(email.strip().lower())
        ok = verify_password(password, row["password_hash"] if row else self._dummy_hash)
        if not row or not ok:
            log.warning("неудачная попытка входа")
            raise Unauthorized("Неверный email или пароль", code="invalid_credentials")
        token = issue_token(self.s.jwt_secret, sub=row["id"], role=row["role"], email=row["email"], ttl_s=self.s.jwt_ttl_s, issuer=self.s.jwt_issuer)
        log.info("успешный вход", extra={"user_id": row["id"]})
        return TokenOut(access_token=token, expires_in=self.s.jwt_ttl_s, user=to_dto(row))

    def me(self, user_id: str) -> UserOut:
        row = self.repo.find_by_id(user_id)
        if not row:
            raise NotFound("Учётная запись не найдена", code="user_not_found")
        return to_dto(row)

    def seed_admin(self) -> None:
        s = self.s
        if not (s.admin_email and s.admin_password):
            return
        if self.repo.find_by_email(s.admin_email.lower()):
            return
        try:
            self._create(s.admin_email, s.admin_password, "Администратор", ROLE_ADMIN)
            log.info("создан администратор", extra={"email": s.admin_email})
        except IntegrityViolation:
            pass  # другой экземпляр сервиса успел раньше
