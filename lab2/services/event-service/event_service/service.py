"""Service: правила каталога и резервирования мест (без HTTP и SQL)."""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from microkit.db import Database, IntegrityViolation, Tx
from microkit.errors import BadRequest, Conflict, NotFound
from microkit.security import Claims
from microkit.util import new_id, utcnow, utcnow_iso

from .config import Settings
from .repository import EventRepository
from .schemas import EventIn, EventOut, EventsQuery, ReservationIn, ReservationOut

log = logging.getLogger("events")

DEMO_EVENTS = [
    ("Концерт симфонического оркестра", "Бетховен, Симфония № 9", "Национальный дворец", 30, 2500, 200),
    ("Конференция по микросервисам", "Доклады, воркшопы, нетворкинг", "Технопарк", 60, 8000, 120),
    ("Open-air кино", "Классика кино под открытым небом", "Парк Центральный", 90, 500, 500),
]


def to_dto(row: dict[str, Any]) -> EventOut:
    return EventOut(**{k: row[k] for k in EventOut.model_fields})


class EventService:
    def __init__(self, repo: EventRepository, db: Database, settings: Settings):
        self.repo, self.db, self.s = repo, db, settings

    # ---------------------------------------------------------------- каталог
    def list_events(self, q: EventsQuery) -> tuple[list[EventOut], int]:
        rows, total = self.repo.search(q)
        return [to_dto(r) for r in rows], total

    def get(self, event_id: str) -> EventOut:
        row = self.repo.find(event_id)
        if not row:
            raise NotFound("Мероприятие не найдено", code="event_not_found")
        return to_dto(row)

    def create(self, actor: Claims, b: EventIn) -> EventOut:
        if b.starts_at <= utcnow():
            raise BadRequest("Дата начала должна быть в будущем", code="starts_in_past")
        eid = new_id()
        self.repo.insert(self.db, id=eid, title=b.title.strip(), description=b.description, venue=b.venue.strip(), starts_at=b.starts_iso(),
                         price_cents=b.price_cents, currency=b.currency, capacity=b.capacity, created_by=actor.sub, now=utcnow_iso())
        log.info("мероприятие создано", extra={"event_id": eid})
        return to_dto(self.repo.find(eid))

    def update(self, event_id: str, b: EventIn) -> EventOut:
        with self.db.transaction() as tx:
            cur = self.repo.find(event_id, tx)
            if not cur:
                raise NotFound("Мероприятие не найдено", code="event_not_found")
            taken = cur["capacity"] - cur["available"]
            if b.capacity < taken:
                raise Conflict(f"Нельзя уменьшить вместимость ниже числа занятых мест ({taken})", code="capacity_below_reserved")
            self.repo.update(tx, event_id, title=b.title.strip(), description=b.description, venue=b.venue.strip(), starts_at=b.starts_iso(),
                             price_cents=b.price_cents, currency=b.currency, capacity=b.capacity, available=b.capacity - taken, now=utcnow_iso())
            return to_dto(self.repo.find(event_id, tx))

    def cancel(self, event_id: str) -> None:
        with self.db.transaction() as tx:
            if not self.repo.find(event_id, tx):
                raise NotFound("Мероприятие не найдено", code="event_not_found")
            if self.repo.has_held_reservations(tx, event_id):
                raise Conflict("Есть активные брони — сначала отмените их", code="event_has_bookings")
            self.repo.set_status(tx, event_id, "cancelled", utcnow_iso())

    # ---------------------------------------------------------------- резервирование (внутренний API)
    def reserve(self, event_id: str, b: ReservationIn) -> tuple[ReservationOut, bool]:
        """Возвращает (резервация, создана_ли_сейчас). Повторный вызов с тем же booking_id идемпотентен."""
        with self.db.transaction() as tx:
            ev = self.repo.find(event_id, tx)
            if not ev:
                raise NotFound("Мероприятие не найдено", code="event_not_found")
            existing = self.repo.find_reservation(tx, b.booking_id)
            if existing:
                if existing["state"] != "held" or existing["event_id"] != event_id:
                    raise Conflict("Резервация для этой брони уже закрыта", code="reservation_closed")
                return ReservationOut(booking_id=b.booking_id, event_id=event_id, quantity=existing["quantity"], state="held", available=ev["available"]), False
            if ev["status"] != "published" or ev["starts_at"] <= utcnow_iso():
                raise Conflict("Мероприятие недоступно для бронирования", code="event_not_available")
            if not self.repo.take_seats(tx, event_id, b.quantity, utcnow_iso()):
                raise Conflict(f"Недостаточно свободных мест (осталось {ev['available']})", code="not_enough_seats")
            self.repo.insert_reservation(tx, b.booking_id, event_id, b.quantity, utcnow_iso())
            left = self.repo.find(event_id, tx)["available"]
        log.info("места зарезервированы", extra={"event_id": event_id, "booking_id": b.booking_id, "quantity": b.quantity})
        return ReservationOut(booking_id=b.booking_id, event_id=event_id, quantity=b.quantity, state="held", available=left), True

    def release(self, tx: Tx, booking_id: str) -> bool:
        """Освобождает места брони. Идемпотентно: повторный вызов ничего не меняет."""
        res = self.repo.find_reservation(tx, booking_id)
        if not res or not self.repo.release_held(tx, booking_id, utcnow_iso()):
            return False
        self.repo.give_back_seats(tx, res["event_id"], res["quantity"], utcnow_iso())
        return True

    def release_in_new_tx(self, booking_id: str) -> None:
        with self.db.transaction() as tx:
            self.release(tx, booking_id)

    def on_booking_cancelled(self, tx: Tx, payload: dict[str, Any]) -> None:
        if self.release(tx, payload["booking_id"]):
            log.info("места освобождены", extra={"booking_id": payload["booking_id"], "reason": payload.get("reason")})

    # ---------------------------------------------------------------- демо-данные
    def seed_demo(self) -> None:
        if not self.s.seed_demo_data or self.repo.any_event_exists():
            return
        now, added = utcnow(), 0
        for title, desc, venue, days, price, cap in DEMO_EVENTS:
            starts = (now + timedelta(days=days)).replace(hour=19, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
            # id выводится из названия: если две реплики стартуют одновременно, вторая получит конфликт ключа, а не дубликат
            try:
                self.repo.insert(self.db, id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"eventhub-demo:{title}")), title=title, description=desc,
                                 venue=venue, starts_at=starts, price_cents=price, currency="USD", capacity=cap, created_by="seed", now=utcnow_iso())
                added += 1
            except IntegrityViolation:
                pass
        if added:
            log.info("добавлены демонстрационные мероприятия", extra={"count": added})
