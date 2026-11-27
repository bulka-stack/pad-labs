"""Repository: таблицы `notifications` и `known_users` (локальная копия e-mail пользователей, наполняется событиями)."""
from __future__ import annotations

from typing import Any

from microkit.db import Database, Executor

from .schemas import NotificationsQuery

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS known_users (user_id TEXT PRIMARY KEY, email TEXT NOT NULL, full_name TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS notifications (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, recipient TEXT, kind TEXT NOT NULL,"
        " subject TEXT NOT NULL, body TEXT NOT NULL, channel TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0, event_id TEXT, created_at TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS notifications_user ON notifications (user_id, created_at)",
    ]),
]


class NotificationRepository:
    def __init__(self, db: Database):
        self.db = db

    # ---- known_users
    def email_of(self, ex: Executor, user_id: str) -> str | None:
        row = ex.one("SELECT email FROM known_users WHERE user_id = ?", (user_id,))
        return row["email"] if row else None

    def upsert_user(self, ex: Executor, user_id: str, email: str, full_name: str) -> None:
        changed = ex.execute("UPDATE known_users SET email = ?, full_name = ? WHERE user_id = ?", (email, full_name, user_id))
        if not changed:
            ex.execute("INSERT INTO known_users (user_id, email, full_name) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (user_id, email, full_name))

    # ---- notifications
    def insert(self, ex: Executor, n: dict[str, Any]) -> None:
        ex.execute("INSERT INTO notifications (id, user_id, recipient, kind, subject, body, channel, is_read, event_id, created_at)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                   (n["id"], n["user_id"], n["recipient"], n["kind"], n["subject"], n["body"], n["channel"], n["event_id"], n["created_at"]))

    def find(self, ex: Executor, notification_id: str) -> dict[str, Any] | None:
        return ex.one("SELECT * FROM notifications WHERE id = ?", (notification_id,))

    def mark_read(self, ex: Executor, notification_id: str) -> None:
        ex.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))

    def search(self, q: NotificationsQuery, *, only_user: str | None) -> tuple[list[dict[str, Any]], int]:
        conds: list[str] = []
        params: list[Any] = []
        user_id = only_user or q.user_id
        if user_id:
            conds.append("user_id = ?"); params.append(user_id)
        if q.unread:
            conds.append("is_read = 0")
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        total = self.db.one(f"SELECT COUNT(*) AS n FROM notifications{where}", params)["n"]
        rows = self.db.all(f"SELECT * FROM notifications{where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?", [*params, q.limit, q.offset])
        return rows, total
