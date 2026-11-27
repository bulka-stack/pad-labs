"""Repository: таблица `bookings`. Переходы статусов — условные UPDATE (`... WHERE status IN (...)`), поэтому конкурентные
обработчики событий и повторные доставки не могут перевести бронь в недопустимое состояние."""
from __future__ import annotations

from typing import Any, Sequence

from microkit.db import Database, Executor

from .schemas import BookingsQuery

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS bookings (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, event_id TEXT NOT NULL, event_title TEXT NOT NULL,"
        " quantity INTEGER NOT NULL, unit_price_cents INTEGER NOT NULL, amount_cents INTEGER NOT NULL, currency TEXT NOT NULL,"
        " status TEXT NOT NULL, cancel_reason TEXT, idempotency_key TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
        " UNIQUE (user_id, idempotency_key))",
        "CREATE INDEX IF NOT EXISTS bookings_user ON bookings (user_id, created_at)",
        "CREATE INDEX IF NOT EXISTS bookings_pending ON bookings (status, created_at)",
    ]),
]


class BookingRepository:
    def __init__(self, db: Database):
        self.db = db

    def find(self, booking_id: str, ex: Executor | None = None) -> dict[str, Any] | None:
        return (ex or self.db).one("SELECT * FROM bookings WHERE id = ?", (booking_id,))

    def find_by_idempotency_key(self, user_id: str, key: str) -> dict[str, Any] | None:
        return self.db.one("SELECT * FROM bookings WHERE user_id = ? AND idempotency_key = ?", (user_id, key))

    def insert(self, ex: Executor, row: dict[str, Any], idempotency_key: str | None) -> None:
        """Нарушение UNIQUE (user_id, idempotency_key) поднимает IntegrityViolation."""
        ex.execute("INSERT INTO bookings (id, user_id, event_id, event_title, quantity, unit_price_cents, amount_cents, currency, status,"
                   " cancel_reason, idempotency_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (row["id"], row["user_id"], row["event_id"], row["event_title"], row["quantity"], row["unit_price_cents"], row["amount_cents"],
                    row["currency"], row["status"], row["cancel_reason"], idempotency_key, row["created_at"], row["updated_at"]))

    def confirm(self, ex: Executor, booking_id: str, now: str) -> bool:
        return bool(ex.execute("UPDATE bookings SET status = 'confirmed', updated_at = ? WHERE id = ? AND status = 'pending'", (now, booking_id)))

    def cancel(self, ex: Executor, booking_id: str, reason: str, only_status: Sequence[str], now: str) -> bool:
        marks = ", ".join("?" for _ in only_status)
        return bool(ex.execute(f"UPDATE bookings SET status = 'cancelled', cancel_reason = ?, updated_at = ? WHERE id = ? AND status IN ({marks})",
                               (reason, now, booking_id, *only_status)))

    def search(self, q: BookingsQuery, *, only_user: str | None) -> tuple[list[dict[str, Any]], int]:
        conds: list[str] = []
        params: list[Any] = []
        user_id = only_user or q.user_id
        if user_id:
            conds.append("user_id = ?"); params.append(user_id)
        if q.status:
            conds.append("status = ?"); params.append(q.status)
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        total = self.db.one(f"SELECT COUNT(*) AS n FROM bookings{where}", params)["n"]
        rows = self.db.all(f"SELECT * FROM bookings{where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?", [*params, q.limit, q.offset])
        return rows, total

    def pending_older_than(self, cutoff_iso: str, limit: int = 100) -> list[str]:
        rows = self.db.all("SELECT id FROM bookings WHERE status = 'pending' AND created_at < ? ORDER BY created_at LIMIT ?", (cutoff_iso, limit))
        return [r["id"] for r in rows]
