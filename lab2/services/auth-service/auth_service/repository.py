"""Repository: доступ к таблице `auth_users`. Только SQL, никаких правил предметной области."""
from __future__ import annotations

from typing import Any

from microkit.db import Database, Executor

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS auth_users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,"
        " full_name TEXT NOT NULL, role TEXT NOT NULL, created_at TEXT NOT NULL)",
    ]),
]


class UserRepository:
    def __init__(self, db: Database):
        self.db = db

    def find_by_email(self, email: str) -> dict[str, Any] | None:
        return self.db.one("SELECT * FROM auth_users WHERE email = ?", (email,))

    def find_by_id(self, user_id: str) -> dict[str, Any] | None:
        return self.db.one("SELECT * FROM auth_users WHERE id = ?", (user_id,))

    def insert(self, ex: Executor, row: dict[str, Any]) -> None:
        """Нарушение уникальности email поднимает IntegrityViolation — решение о том, что это «email занят», принимает сервис."""
        ex.execute("INSERT INTO auth_users (id, email, password_hash, full_name, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                   (row["id"], row["email"], row["password_hash"], row["full_name"], row["role"], row["created_at"]))
