"""Repository: таблица `profiles` (SQL и только SQL)."""
from __future__ import annotations

from typing import Any

from microkit.db import Database, Executor

from .schemas import UsersQuery

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS profiles (user_id TEXT PRIMARY KEY, email TEXT NOT NULL, full_name TEXT NOT NULL, phone TEXT,"
        " role TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, search_text TEXT NOT NULL DEFAULT '')",
    ]),
]


def search_key(email: str, full_name: str) -> str:
    """Текст для поиска в нижнем регистре. LOWER() в SQLite понимает только ASCII, поэтому регистр приводим в Python."""
    return f"{email} {full_name}".casefold()


class ProfileRepository:
    def __init__(self, db: Database):
        self.db = db

    def find(self, user_id: str, ex: Executor | None = None) -> dict[str, Any] | None:
        return (ex or self.db).one("SELECT * FROM profiles WHERE user_id = ?", (user_id,))

    def insert_if_absent(self, ex: Executor, *, user_id: str, email: str, full_name: str, role: str, now: str) -> None:
        ex.execute("INSERT INTO profiles (user_id, email, full_name, phone, role, created_at, updated_at, search_text)"
                   " VALUES (?, ?, ?, NULL, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                   (user_id, email, full_name, role, now, now, search_key(email, full_name)))

    def update(self, ex: Executor, user_id: str, *, email: str, full_name: str, phone: str | None, now: str) -> None:
        ex.execute("UPDATE profiles SET full_name = ?, phone = ?, updated_at = ?, search_text = ? WHERE user_id = ?",
                   (full_name, phone, now, search_key(email, full_name), user_id))

    def search(self, q: UsersQuery) -> tuple[list[dict[str, Any]], int]:
        where, params = "", []
        if q.q:
            where, params = " WHERE search_text LIKE ?", [f"%{q.q.strip().casefold()}%"]
        total = self.db.one(f"SELECT COUNT(*) AS n FROM profiles{where}", params)["n"]
        rows = self.db.all(f"SELECT * FROM profiles{where} ORDER BY created_at, user_id LIMIT ? OFFSET ?", [*params, q.limit, q.offset])
        return rows, total
