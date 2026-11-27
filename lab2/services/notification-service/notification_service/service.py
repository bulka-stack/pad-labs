"""Service: какие уведомления и с каким текстом создавать на каждое событие, плюс чтение ленты."""
from __future__ import annotations

from typing import Any

from microkit.bus import Event
from microkit.db import Database, Tx
from microkit.errors import NotFound
from microkit.security import Claims
from microkit.util import new_id, utcnow_iso

from .repository import NotificationRepository
from .schemas import NotificationOut, NotificationsQuery
from .sender import Sender

CANCEL_TEXT = {"user_cancelled": "по вашей просьбе", "payment_timeout": "потому что оплата не поступила вовремя",
               "refunded": "после возврата платежа", "payment_after_cancel": "(оплата пришла после отмены — деньги будут возвращены)"}
FAIL_TEXT = {"card_declined": "банк отклонил карту", "insufficient_funds": "недостаточно средств",
             "invalid_payment_token": "некорректный способ оплаты", "amount_limit_exceeded": "сумма превышает лимит"}


def money(cents: int, currency: str) -> str:
    return f"{cents / 100:.2f} {currency}"


def to_dto(r: dict[str, Any]) -> NotificationOut:
    return NotificationOut(id=r["id"], user_id=r["user_id"], recipient=r["recipient"], kind=r["kind"], subject=r["subject"], body=r["body"],
                           channel=r["channel"], is_read=bool(r["is_read"]), created_at=r["created_at"])


class NotificationService:
    def __init__(self, repo: NotificationRepository, sender: Sender, db: Database):
        self.repo, self.sender, self.db = repo, sender, db

    def _notify(self, tx: Tx, ev: Event, user_id: str, kind: str, subject: str, body: str) -> None:
        n = {"id": new_id(), "user_id": user_id, "recipient": self.repo.email_of(tx, user_id), "kind": kind, "subject": subject, "body": body,
             "channel": self.sender.channel, "event_id": ev.id, "created_at": utcnow_iso()}
        self.repo.insert(tx, n)
        self.sender.send(n)

    # ---- реакции на события
    def on_user_registered(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self.repo.upsert_user(tx, p["user_id"], p["email"], p["full_name"])
        self._notify(tx, ev, p["user_id"], "welcome", "Добро пожаловать в EventHub!",
                     f"Здравствуйте, {p['full_name']}! Аккаунт создан, можно бронировать билеты.")

    def on_profile_updated(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self.repo.upsert_user(tx, p["user_id"], p["email"], p["full_name"])

    def on_booking_created(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self._notify(tx, ev, p["user_id"], "booking_created", "Бронь принята, ожидаем оплату",
                     f"«{p['event_title']}», билетов: {p['quantity']}, к оплате {money(p['amount_cents'], p['currency'])}.")

    def on_booking_confirmed(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self._notify(tx, ev, p["user_id"], "booking_confirmed", "Бронь подтверждена",
                     f"Оплата получена. «{p['event_title']}», билетов: {p['quantity']}. Номер брони: {p['booking_id']}.")

    def on_payment_failed(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self._notify(tx, ev, p["user_id"], "payment_failed", "Оплата не прошла",
                     f"Платёж на {money(p['amount_cents'], p['currency'])} отклонён: {FAIL_TEXT.get(p.get('reason'), p.get('reason', 'неизвестная причина'))}. Бронь отменена.")

    def on_booking_cancelled(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        if p.get("reason") == "payment_failed":
            return                                   # пользователь уже получил «Оплата не прошла»
        self._notify(tx, ev, p["user_id"], "booking_cancelled", "Бронь отменена",
                     f"Бронь на «{p['event_title']}» отменена {CANCEL_TEXT.get(p.get('reason'), '')}".strip() + ".")

    def on_payment_refunded(self, tx: Tx, ev: Event) -> None:
        p = ev.payload
        self._notify(tx, ev, p["user_id"], "payment_refunded", "Возврат средств",
                     f"Мы вернули {money(p['amount_cents'], p['currency'])} за бронь {p['booking_id']}.")

    # ---- запросы
    def list_for(self, actor: Claims, q: NotificationsQuery) -> tuple[list[NotificationOut], int]:
        rows, total = self.repo.search(q, only_user=None if actor.is_admin else actor.sub)
        return [to_dto(r) for r in rows], total

    def mark_read(self, actor: Claims, notification_id: str) -> NotificationOut:
        with self.db.transaction() as tx:
            row = self.repo.find(tx, notification_id)
            if not row or (row["user_id"] != actor.sub and not actor.is_admin):
                raise NotFound("Уведомление не найдено", code="notification_not_found")
            self.repo.mark_read(tx, notification_id)
            row["is_read"] = 1
        return to_dto(row)
