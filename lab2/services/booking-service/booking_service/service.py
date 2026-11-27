"""Service: бронирование и сага. Содержит все правила переходов состояний брони.

Зависимости (репозиторий, адаптер event-service, БД, настройки) приходят через DI-конструктор.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from microkit.bus import Event
from microkit.db import Database, DatabaseUnavailable, IntegrityViolation, Tx
from microkit.errors import Conflict, NotFound
from microkit.security import Claims
from microkit.util import new_id, utcnow, utcnow_iso

from .config import Settings
from .event_catalog import EventCatalog
from .repository import BookingRepository
from .schemas import BookingIn, BookingOut, BookingsQuery

log = logging.getLogger("bookings")


def to_dto(row: dict[str, Any]) -> BookingOut:
    return BookingOut(**{k: row[k] for k in BookingOut.model_fields})


def event_payload(b: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"booking_id": b["id"], "user_id": b["user_id"], "event_id": b["event_id"], "event_title": b["event_title"],
            "quantity": b["quantity"], "amount_cents": b["amount_cents"], "currency": b["currency"], **extra}


class BookingService:
    def __init__(self, repo: BookingRepository, events: EventCatalog, db: Database, settings: Settings):
        self.repo, self.events, self.db, self.s = repo, events, db, settings

    # ------------------------------------------------------------------ создание брони
    def create(self, actor: Claims, b: BookingIn, idempotency_key: str | None) -> tuple[BookingOut, bool]:
        """Возвращает (бронь, создана_ли_сейчас). created=False — повтор запроса с тем же Idempotency-Key."""
        if idempotency_key:
            prior = self.repo.find_by_idempotency_key(actor.sub, idempotency_key)
            if prior:
                return to_dto(prior), False
        event = self.events.get_event(b.event_id)
        if event["status"] != "published" or event["starts_at"] <= utcnow_iso():
            raise Conflict("Мероприятие недоступно для бронирования", code="event_not_available")

        booking_id = new_id()
        self.events.reserve(b.event_id, booking_id, b.quantity)           # синхронный шаг саги: места нужны сразу

        now = utcnow_iso()
        row = {"id": booking_id, "user_id": actor.sub, "event_id": b.event_id, "event_title": event["title"], "quantity": b.quantity,
               "unit_price_cents": event["price_cents"], "amount_cents": event["price_cents"] * b.quantity, "currency": event["currency"],
               "status": "pending", "cancel_reason": None, "created_at": now, "updated_at": now}
        try:
            with self.db.transaction() as tx:                              # бронь + событие booking.created (outbox) — атомарно
                self.repo.insert(tx, row, idempotency_key)
                tx.emit("booking.created", event_payload(row, payment_token=b.payment_token))
        except IntegrityViolation:
            # гонка двух одинаковых запросов с одним Idempotency-Key: оставляем первую бронь, места второй возвращаем
            self.events.release(booking_id)
            prior = self.repo.find_by_idempotency_key(actor.sub, idempotency_key) if idempotency_key else None
            if prior:
                return to_dto(prior), False
            raise
        except DatabaseUnavailable:
            self.events.release(booking_id)
            raise
        log.info("бронь создана", extra={"booking_id": booking_id, "event_id": b.event_id, "amount_cents": row["amount_cents"]})
        return to_dto(row), True

    # ------------------------------------------------------------------ чтение и отмена
    def list_for(self, actor: Claims, q: BookingsQuery) -> tuple[list[BookingOut], int]:
        rows, total = self.repo.search(q, only_user=None if actor.is_admin else actor.sub)
        return [to_dto(r) for r in rows], total

    def get_visible(self, actor: Claims, booking_id: str) -> BookingOut:
        return to_dto(self._visible(actor, booking_id))

    def cancel_by_user(self, actor: Claims, booking_id: str) -> BookingOut:
        self._visible(actor, booking_id)
        with self.db.transaction() as tx:
            self._cancel(tx, booking_id, "user_cancelled", only_status=("pending", "confirmed"))
            row = self.repo.find(booking_id, tx)
        return to_dto(row)

    def _visible(self, actor: Claims, booking_id: str) -> dict[str, Any]:
        row = self.repo.find(booking_id)
        if not row or (row["user_id"] != actor.sub and not actor.is_admin):
            raise NotFound("Бронь не найдена", code="booking_not_found")        # чужую бронь не раскрываем
        return row

    def _cancel(self, tx: Tx, booking_id: str, reason: str, *, only_status: tuple[str, ...]) -> dict[str, Any] | None:
        """Атомарно переводит бронь в cancelled и кладёт booking.cancelled в outbox. None — если переход невозможен."""
        if not self.repo.cancel(tx, booking_id, reason, only_status, utcnow_iso()):
            return None
        row = self.repo.find(booking_id, tx)
        tx.emit("booking.cancelled", event_payload(row, reason=reason))
        return row

    # ------------------------------------------------------------------ шаги саги (реакции на события)
    def on_payment_succeeded(self, tx: Tx, ev: Event) -> None:
        bid = ev.payload["booking_id"]
        b = self.repo.find(bid, tx)
        if not b:
            log.warning("оплата для неизвестной брони", extra={"booking_id": bid}); return
        if b["status"] == "pending":
            self.repo.confirm(tx, bid, utcnow_iso())
            tx.emit("booking.confirmed", event_payload(b, payment_id=ev.payload.get("payment_id")))
            log.info("бронь подтверждена", extra={"booking_id": bid})
        elif b["status"] == "cancelled":
            # Оплата прошла уже после отмены: повторяем booking.cancelled, чтобы payment-service вернул деньги.
            tx.emit("booking.cancelled", event_payload(b, reason="payment_after_cancel"))
            log.warning("оплата пришла после отмены брони — запрошен возврат", extra={"booking_id": bid})

    def on_payment_failed(self, tx: Tx, ev: Event) -> None:
        bid, reason = ev.payload["booking_id"], ev.payload.get("reason", "unknown")
        if self._cancel(tx, bid, "payment_failed", only_status=("pending",)):
            log.info("бронь отменена: оплата не прошла", extra={"booking_id": bid, "reason": reason})

    def on_payment_refunded(self, tx: Tx, ev: Event) -> None:
        self._cancel(tx, ev.payload["booking_id"], "refunded", only_status=("pending", "confirmed"))

    # ------------------------------------------------------------------ уборка «зависших» броней
    def expire_pending(self) -> int:
        cutoff = (utcnow() - timedelta(seconds=self.s.pending_ttl_s)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        n = 0
        for bid in self.repo.pending_older_than(cutoff):
            with self.db.transaction() as tx:
                if self._cancel(tx, bid, "payment_timeout", only_status=("pending",)):
                    n += 1
                    log.warning("бронь отменена по таймауту оплаты", extra={"booking_id": bid})
        return n
