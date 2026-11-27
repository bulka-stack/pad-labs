"""Repository: таблицы `events` и `reservations`. Здесь — весь SQL event-service.

Ключевые атомарные операции описаны в методах: `take_seats()` — условный UPDATE (нет перепродажи при гонке), `release_held()` — освобождение
ровно один раз.
"""
from __future__ import annotations

from typing import Any

from microkit.db import Database, Executor

from .schemas import EventsQuery

MIGRATIONS = [
    (1, [
        "CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, venue TEXT NOT NULL,"
        " starts_at TEXT NOT NULL, price_cents INTEGER NOT NULL, currency TEXT NOT NULL, capacity INTEGER NOT NULL,"
        " available INTEGER NOT NULL CHECK (available >= 0), status TEXT NOT NULL, created_by TEXT NOT NULL,"
        " created_at TEXT NOT NULL, updated_at TEXT NOT NULL, search_text TEXT NOT NULL DEFAULT '')",
        "CREATE INDEX IF NOT EXISTS events_starts ON events (status, starts_at)",
        "CREATE TABLE IF NOT EXISTS reservations (booking_id TEXT PRIMARY KEY, event_id TEXT NOT NULL, quantity INTEGER NOT NULL,"
        " state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS reservations_event ON reservations (event_id, state)",
    ]),
]


def search_key(title: str, venue: str) -> str:
    """Нормализованный текст для поиска: LOWER() в SQLite понимает только ASCII, поэтому приводим регистр в Python."""
    return f"{title} {venue}".casefold()


class EventRepository:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- events
    def find(self, event_id: str, ex: Executor | None = None) -> dict[str, Any] | None:
        return (ex or self.db).one("SELECT * FROM events WHERE id = ?", (event_id,))

    def any_event_exists(self) -> bool:
        return self.db.one("SELECT 1 AS x FROM events LIMIT 1") is not None

    def search(self, q: EventsQuery) -> tuple[list[dict[str, Any]], int]:
        conds: list[str] = []
        params: list[Any] = []
        if q.status != "all":
            conds.append("status = ?"); params.append(q.status)
        if q.q:
            conds.append("search_text LIKE ?"); params.append(f"%{q.q.strip().casefold()}%")
        if q.only_available:
            conds.append("available > 0")
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        total = self.db.one(f"SELECT COUNT(*) AS n FROM events{where}", params)["n"]
        rows = self.db.all(f"SELECT * FROM events{where} ORDER BY starts_at, id LIMIT ? OFFSET ?", [*params, q.limit, q.offset])
        return rows, total

    def insert(self, ex: Executor, *, id: str, title: str, description: str, venue: str, starts_at: str, price_cents: int, currency: str,
               capacity: int, created_by: str, now: str) -> None:
        ex.execute("INSERT INTO events (id, title, description, venue, starts_at, price_cents, currency, capacity, available, status,"
                   " created_by, created_at, updated_at, search_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'published', ?, ?, ?, ?)",
                   (id, title, description, venue, starts_at, price_cents, currency, capacity, capacity, created_by, now, now, search_key(title, venue)))

    def update(self, ex: Executor, event_id: str, *, title: str, description: str, venue: str, starts_at: str, price_cents: int, currency: str,
               capacity: int, available: int, now: str) -> None:
        ex.execute("UPDATE events SET title=?, description=?, venue=?, starts_at=?, price_cents=?, currency=?, capacity=?, available=?, updated_at=?,"
                   " search_text=? WHERE id=?",
                   (title, description, venue, starts_at, price_cents, currency, capacity, available, now, search_key(title, venue), event_id))

    def set_status(self, ex: Executor, event_id: str, status: str, now: str) -> None:
        ex.execute("UPDATE events SET status = ?, updated_at = ? WHERE id = ?", (status, now, event_id))

    def take_seats(self, ex: Executor, event_id: str, quantity: int, now: str) -> bool:
        """Атомарно уменьшает остаток; False — мест не хватило. Условие в WHERE исключает перепродажу при параллельных запросах."""
        return bool(ex.execute("UPDATE events SET available = available - ?, updated_at = ? WHERE id = ? AND available >= ?", (quantity, now, event_id, quantity)))

    def give_back_seats(self, ex: Executor, event_id: str, quantity: int, now: str) -> None:
        ex.execute("UPDATE events SET available = available + ?, updated_at = ? WHERE id = ?", (quantity, now, event_id))

    # ---------------------------------------------------------------- reservations
    def find_reservation(self, ex: Executor, booking_id: str) -> dict[str, Any] | None:
        return ex.one("SELECT * FROM reservations WHERE booking_id = ?", (booking_id,))

    def has_held_reservations(self, ex: Executor, event_id: str) -> bool:
        return ex.one("SELECT 1 AS x FROM reservations WHERE event_id = ? AND state = 'held' LIMIT 1", (event_id,)) is not None

    def insert_reservation(self, ex: Executor, booking_id: str, event_id: str, quantity: int, now: str) -> None:
        ex.execute("INSERT INTO reservations (booking_id, event_id, quantity, state, created_at, updated_at) VALUES (?, ?, ?, 'held', ?, ?)",
                   (booking_id, event_id, quantity, now, now))

    def release_held(self, ex: Executor, booking_id: str, now: str) -> bool:
        """held → released; True только для первого вызова (идемпотентность компенсации)."""
        return bool(ex.execute("UPDATE reservations SET state = 'released', updated_at = ? WHERE booking_id = ? AND state = 'held'", (now, booking_id)))
