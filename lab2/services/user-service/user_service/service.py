"""Service: правила работы с профилями."""
from __future__ import annotations

import logging
from typing import Any

from microkit.db import Database, Tx
from microkit.errors import Forbidden, NotFound
from microkit.security import Claims
from microkit.util import utcnow_iso

from .repository import ProfileRepository
from .schemas import ProfileOut, ProfilePatch, UsersQuery

log = logging.getLogger("users")


class ProfileService:
    def __init__(self, repo: ProfileRepository, db: Database):
        self.repo, self.db = repo, db

    def create_from_registration(self, tx: Tx, p: dict[str, Any]) -> None:
        """Реакция на событие user.registered (идемпотентна: повтор события профиль не дублирует)."""
        self.repo.insert_if_absent(tx, user_id=p["user_id"], email=p["email"], full_name=p["full_name"], role=p.get("role", "user"), now=utcnow_iso())

    def get_own(self, user_id: str) -> ProfileOut:
        row = self.repo.find(user_id)
        if not row:
            raise NotFound("Профиль пока не создан или не существует", code="profile_not_found")
        return ProfileOut(**{k: row[k] for k in ProfileOut.model_fields})

    def get_for(self, actor: Claims, user_id: str) -> ProfileOut:
        if user_id != actor.sub and not actor.is_admin:
            raise Forbidden("Можно смотреть только свой профиль")
        return self.get_own(user_id)

    def update_own(self, user_id: str, patch: ProfilePatch) -> ProfileOut:
        with self.db.transaction() as tx:
            cur = self.repo.find(user_id, tx)
            if not cur:
                raise NotFound("Профиль не найден", code="profile_not_found")
            name = patch.full_name.strip() if patch.full_name is not None else cur["full_name"]
            phone = patch.phone if patch.phone is not None else cur["phone"]
            self.repo.update(tx, user_id, email=cur["email"], full_name=name, phone=phone, now=utcnow_iso())
            tx.emit("user.profile_updated", {"user_id": user_id, "email": cur["email"], "full_name": name})
            row = self.repo.find(user_id, tx)
        return ProfileOut(**{k: row[k] for k in ProfileOut.model_fields})

    def list_users(self, q: UsersQuery) -> tuple[list[ProfileOut], int]:
        rows, total = self.repo.search(q)
        return [ProfileOut(**{k: r[k] for k in ProfileOut.model_fields}) for r in rows], total
