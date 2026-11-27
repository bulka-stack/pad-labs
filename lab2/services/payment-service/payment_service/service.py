"""Service: бизнес-логика платежей. Не знает ни про HTTP (Flask), ни про SQL — только про репозиторий и провайдера.

Зависимости приходят через конструктор (DI): `PaymentService(repo, settings)`. В тестах репозиторий можно заменить
объектом-заглушкой и проверять правила без БД.
"""
from __future__ import annotations

import logging
from typing import Any

from microkit.db import Tx
from microkit.errors import NotFound
from microkit.security import Claims
from microkit.util import new_id, utcnow_iso

from .config import Settings
from .provider import charge
from .repository import PaymentRepository
from .schemas import PaymentOut, PaymentsQuery

log = logging.getLogger("payments")


def to_dto(row: dict[str, Any]) -> PaymentOut:
    return PaymentOut(**{k: row[k] for k in PaymentOut.model_fields})


class PaymentService:
    def __init__(self, repo: PaymentRepository, settings: Settings):
        self.repo, self.settings = repo, settings

    # ------------------------------------------------------------- реакции на события (вызываются внутри транзакции)
    def charge_for_booking(self, tx: Tx, p: dict[str, Any]) -> None:
        if self.repo.find_by_booking(p["booking_id"], tx):
            log.info("платёж для брони уже существует — пропуск", extra={"booking_id": p["booking_id"]})
            return
        now, pid = utcnow_iso(), new_id()
        self.repo.insert(tx, id=pid, booking_id=p["booking_id"], user_id=p["user_id"], amount_cents=p["amount_cents"],
                         currency=p["currency"], status="pending", now=now)
        # ProviderError не перехватываем: транзакция откатится (вместе с записью в inbox), брокер доставит событие повторно.
        result = charge(p.get("payment_token", ""), p["amount_cents"], max_amount_cents=self.settings.max_amount_cents,
                        latency_ms=self.settings.latency_ms)
        base = {"payment_id": pid, "booking_id": p["booking_id"], "user_id": p["user_id"], "amount_cents": p["amount_cents"], "currency": p["currency"]}
        if result.ok:
            self.repo.mark_succeeded(tx, pid, result.provider_ref, utcnow_iso())
            tx.emit("payment.succeeded", base)
            log.info("платёж принят", extra={"payment_id": pid, "booking_id": p["booking_id"]})
        else:
            self.repo.mark_failed(tx, pid, result.reason, utcnow_iso())
            tx.emit("payment.failed", {**base, "reason": result.reason})
            log.info("платёж отклонён", extra={"payment_id": pid, "booking_id": p["booking_id"], "reason": result.reason})

    def refund_for_cancelled_booking(self, tx: Tx, p: dict[str, Any]) -> None:
        pay = self.repo.find_by_booking(p["booking_id"], tx)
        now = utcnow_iso()
        if pay is None:
            # отмена обогнала booking.created: фиксируем «аннулированный» платёж, чтобы потом не списывать деньги
            self.repo.insert(tx, id=new_id(), booking_id=p["booking_id"], user_id=p["user_id"], amount_cents=p["amount_cents"],
                             currency=p["currency"], status="voided", now=now)
            log.info("платёж аннулирован до списания", extra={"booking_id": p["booking_id"]})
        elif pay["status"] == "succeeded":
            self.repo.mark_refunded(tx, pay["id"], now)
            tx.emit("payment.refunded", {"payment_id": pay["id"], "booking_id": pay["booking_id"], "user_id": pay["user_id"],
                                         "amount_cents": pay["amount_cents"], "currency": pay["currency"], "reason": p.get("reason")})
            log.info("выполнен возврат", extra={"payment_id": pay["id"], "booking_id": p["booking_id"]})

    # ------------------------------------------------------------- запросы (для REST)
    def list_payments(self, actor: Claims, q: PaymentsQuery) -> tuple[list[PaymentOut], int]:
        rows, total = self.repo.search(q, only_user=None if actor.is_admin else actor.sub)
        return [to_dto(r) for r in rows], total

    def get_for_booking(self, actor: Claims, booking_id: str) -> PaymentOut:
        return to_dto(self._visible(actor, self.repo.find_by_booking(booking_id)))

    def get(self, actor: Claims, payment_id: str) -> PaymentOut:
        return to_dto(self._visible(actor, self.repo.find_by_id(payment_id)))

    @staticmethod
    def _visible(actor: Claims, row: dict[str, Any] | None) -> dict[str, Any]:
        if not row or (row["user_id"] != actor.sub and not actor.is_admin):
            raise NotFound("Платёж не найден", code="payment_not_found")      # чужой платёж неотличим от несуществующего
        return row
