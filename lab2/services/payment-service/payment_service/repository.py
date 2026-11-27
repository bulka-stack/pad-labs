"""Repository: единственное место, где payment-service знает про SQL и таблицу `payments`.

Сервисный слой работает с методами вида `find_by_booking()` / `insert()`, а не с запросами. Методы принимают необязательный
`ex` — транзакцию (`Tx`): тогда запись идёт в той же транзакции, что и outbox/inbox; без `ex` — одиночный запрос через `Database`.
"""
from __future__ import annotations

from typing import Any

from microkit.db import Database, Executor

from .schemas import PaymentsQuery

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS payments (id TEXT PRIMARY KEY, booking_id TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL,"
        " amount_cents INTEGER NOT NULL, currency TEXT NOT NULL, status TEXT NOT NULL, failure_reason TEXT, provider_ref TEXT,"
        " created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS payments_user ON payments (user_id, created_at)",
    ]),
]


class PaymentRepository:
    def __init__(self, db: Database):
        self.db = db

    def find_by_booking(self, booking_id: str, ex: Executor | None = None) -> dict[str, Any] | None:
        return (ex or self.db).one("SELECT * FROM payments WHERE booking_id = ?", (booking_id,))

    def find_by_id(self, payment_id: str, ex: Executor | None = None) -> dict[str, Any] | None:
        return (ex or self.db).one("SELECT * FROM payments WHERE id = ?", (payment_id,))

    def insert(self, ex: Executor, *, id: str, booking_id: str, user_id: str, amount_cents: int, currency: str, status: str, now: str) -> None:
        ex.execute("INSERT INTO payments (id, booking_id, user_id, amount_cents, currency, status, created_at, updated_at)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (id, booking_id, user_id, amount_cents, currency, status, now, now))

    def mark_succeeded(self, ex: Executor, payment_id: str, provider_ref: str | None, now: str) -> None:
        ex.execute("UPDATE payments SET status = 'succeeded', provider_ref = ?, updated_at = ? WHERE id = ?", (provider_ref, now, payment_id))

    def mark_failed(self, ex: Executor, payment_id: str, reason: str | None, now: str) -> None:
        ex.execute("UPDATE payments SET status = 'failed', failure_reason = ?, updated_at = ? WHERE id = ?", (reason, now, payment_id))

    def mark_refunded(self, ex: Executor, payment_id: str, now: str) -> int:
        """Условный UPDATE: возврат выполнится один раз, даже если событие доставлено повторно."""
        return ex.execute("UPDATE payments SET status = 'refunded', updated_at = ? WHERE id = ? AND status = 'succeeded'", (now, payment_id))

    def search(self, q: PaymentsQuery, *, only_user: str | None) -> tuple[list[dict[str, Any]], int]:
        conds: list[str] = []
        params: list[Any] = []
        user_id = only_user or q.user_id
        if user_id:
            conds.append("user_id = ?"); params.append(user_id)
        for col, val in (("status", q.status), ("booking_id", q.booking_id)):
            if val:
                conds.append(f"{col} = ?"); params.append(val)
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        total = self.db.one(f"SELECT COUNT(*) AS n FROM payments{where}", params)["n"]
        rows = self.db.all(f"SELECT * FROM payments{where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?", [*params, q.limit, q.offset])
        return rows, total
