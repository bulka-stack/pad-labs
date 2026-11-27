"""Юнит-тесты слоя Service с подменой зависимостей через DI: без HTTP, брокера и (где возможно) без БД.

Именно ради этого слои разделены: бизнес-правила проверяются быстро и точечно, подменяя репозиторий/адаптеры заглушками.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.harness import SECRET  # noqa: F401  (harness настраивает sys.path)

from booking_service.app import build_container as booking_container  # noqa: E402
from booking_service.config import Settings as BookingSettings  # noqa: E402
from booking_service.event_catalog import EventCatalog  # noqa: E402
from booking_service.repository import MIGRATIONS as BOOKING_MIGRATIONS  # noqa: E402
from booking_service.schemas import BookingIn  # noqa: E402
from booking_service.service import BookingService  # noqa: E402
from microkit.bus import Event  # noqa: E402
from microkit.db import Database  # noqa: E402
from microkit.errors import Conflict, NotFound  # noqa: E402
from microkit.security import Claims  # noqa: E402
from notification_service.app import build_container as notif_container  # noqa: E402
from notification_service.config import Settings as NotifSettings  # noqa: E402
from notification_service.repository import MIGRATIONS as NOTIF_MIGRATIONS  # noqa: E402
from notification_service.sender import Sender  # noqa: E402
from notification_service.service import NotificationService  # noqa: E402
from payment_service.config import Settings as PaySettings  # noqa: E402
from payment_service.service import PaymentService  # noqa: E402


def ev(id: str, type: str, payload: dict) -> Event:
    return Event(id=id, type=type, occurred_at="2026-01-01T00:00:00Z", producer="test", request_id="t", payload=payload)


class FakeTx:
    """Транзакция-заглушка: запоминает события, которые сервис кладёт в outbox."""

    def __init__(self):
        self.emitted: list[tuple[str, dict]] = []

    def emit(self, event_type: str, payload: dict) -> None:
        self.emitted.append((event_type, payload))


class FakePaymentRepo:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def find_by_booking(self, booking_id, ex=None):
        return self.rows.get(booking_id)

    def insert(self, ex, *, id, booking_id, user_id, amount_cents, currency, status, now):
        self.rows[booking_id] = {"id": id, "booking_id": booking_id, "user_id": user_id, "amount_cents": amount_cents, "currency": currency, "status": status}

    def mark_succeeded(self, ex, pid, ref, now):
        next(r for r in self.rows.values() if r["id"] == pid)["status"] = "succeeded"

    def mark_failed(self, ex, pid, reason, now):
        next(r for r in self.rows.values() if r["id"] == pid)["status"] = "failed"

    def mark_refunded(self, ex, pid, now):
        next(r for r in self.rows.values() if r["id"] == pid)["status"] = "refunded"


def pay_settings(**kw) -> PaySettings:
    return PaySettings(service_name="payment-service", **kw)


BOOKING = {"booking_id": "b1", "user_id": "u1", "amount_cents": 1000, "currency": "USD", "payment_token": "tok_visa", "event_title": "T"}


class PaymentServiceUnitTests(unittest.TestCase):
    def setUp(self):
        self.repo, self.tx = FakePaymentRepo(), FakeTx()
        self.svc = PaymentService(self.repo, pay_settings())          # зависимости передаём руками: DI не нужен для юнит-теста

    def test_success_emits_payment_succeeded(self):
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.assertEqual([e[0] for e in self.tx.emitted], ["payment.succeeded"])
        self.assertEqual(self.repo.rows["b1"]["status"], "succeeded")

    def test_decline_reason_is_reported(self):
        self.svc.charge_for_booking(self.tx, {**BOOKING, "payment_token": "tok_declined"})
        self.assertEqual(self.tx.emitted[0][0], "payment.failed")
        self.assertEqual(self.tx.emitted[0][1]["reason"], "card_declined")

    def test_duplicate_event_does_not_charge_twice(self):
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.assertEqual(len(self.tx.emitted), 1)

    def test_cancel_before_payment_voids_and_later_charge_is_skipped(self):
        self.svc.refund_for_cancelled_booking(self.tx, {**BOOKING, "reason": "user_cancelled"})
        self.assertEqual(self.repo.rows["b1"]["status"], "voided")
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.assertEqual(self.tx.emitted, [])                         # деньги не списаны

    def test_refund_only_for_succeeded_payment(self):
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.svc.refund_for_cancelled_booking(self.tx, {**BOOKING, "reason": "user_cancelled"})
        self.assertEqual([e[0] for e in self.tx.emitted], ["payment.succeeded", "payment.refunded"])

    def test_visibility_rules(self):
        self.svc.charge_for_booking(self.tx, BOOKING)
        self.repo.find_by_id = lambda pid: next((r for r in self.repo.rows.values() if r["id"] == pid), None)   # type: ignore[attr-defined]
        pid = self.repo.rows["b1"]["id"]
        stranger = Claims(sub="u2", role="user")
        with self.assertRaises(NotFound):
            self.svc.get(stranger, pid)


class FakeEvents(EventCatalog):
    """Заглушка event-service: без сети. Запоминает вызовы, чтобы проверить компенсации."""

    def __init__(self, seats=5, status="published"):
        self.seats, self.status, self.reserved, self.released = seats, status, [], []

    def get_event(self, event_id):
        if event_id == "missing":
            raise NotFound("Мероприятие не найдено", code="event_not_found")
        return {"id": event_id, "title": "Концерт", "price_cents": 700, "currency": "USD", "status": self.status, "starts_at": "2099-01-01T10:00:00Z"}

    def reserve(self, event_id, booking_id, quantity):
        if quantity > self.seats:
            raise Conflict("Недостаточно свободных мест", code="not_enough_seats")
        self.seats -= quantity
        self.reserved.append(booking_id)

    def release(self, booking_id):
        self.released.append(booking_id)


class BookingServiceUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db = Database(f"sqlite:///{Path(self.tmp.name) / 'b.db'}", service="booking-service")
        self.db.migrate(BOOKING_MIGRATIONS)
        self.events = FakeEvents()
        s = BookingSettings(service_name="booking-service")

        class AppStub:                                                # ServiceApp здесь не нужен — адаптер подменён overrides
            def client(self, name):
                raise AssertionError("реальный HTTP-клиент не должен создаваться")
        self.svc = booking_container(s, self.db, AppStub(), overrides={EventCatalog: self.events}).resolve(BookingService)
        self.user = Claims(sub="u1", role="user")

    def outbox(self):
        return [r["event_type"] for r in self.db.all("SELECT event_type FROM outbox ORDER BY created_at")]

    def test_create_computes_amount_and_emits_event_atomically(self):
        booking, created = self.svc.create(self.user, BookingIn(event_id="e1", quantity=3, payment_token="tok_visa"), None)
        self.assertTrue(created)
        self.assertEqual((booking.status, booking.amount_cents, booking.event_title), ("pending", 2100, "Концерт"))
        self.assertEqual(self.outbox(), ["booking.created"])
        self.assertEqual(self.events.reserved, [booking.id])

    def test_not_enough_seats_creates_nothing(self):
        with self.assertRaises(Conflict):
            self.svc.create(self.user, BookingIn(event_id="e1", quantity=9, payment_token="tok_visa"), None)
        self.assertEqual(self.db.all("SELECT id FROM bookings"), [])
        self.assertEqual(self.outbox(), [])

    def test_unavailable_event_is_rejected_before_reserving(self):
        self.events.status = "cancelled"
        with self.assertRaises(Conflict):
            self.svc.create(self.user, BookingIn(event_id="e1", quantity=1, payment_token="tok_visa"), None)
        self.assertEqual(self.events.reserved, [])

    def test_idempotency_key_replays_same_booking(self):
        b = BookingIn(event_id="e1", quantity=1, payment_token="tok_visa")
        first, c1 = self.svc.create(self.user, b, "k1")
        second, c2 = self.svc.create(self.user, b, "k1")
        self.assertEqual((c1, c2, first.id == second.id), (True, False, True))
        self.assertEqual(len(self.events.reserved), 1)

    def test_payment_events_drive_state_machine(self):
        booking, _ = self.svc.create(self.user, BookingIn(event_id="e1", quantity=1, payment_token="tok_visa"), None)
        with self.db.transaction() as tx:
            self.svc.on_payment_succeeded(tx, ev("1", "payment.succeeded", {"booking_id": booking.id, "payment_id": "p"}))
        self.assertEqual(self.svc.get_visible(self.user, booking.id).status, "confirmed")
        # поздний payment.failed не может отменить уже подтверждённую бронь
        with self.db.transaction() as tx:
            self.svc.on_payment_failed(tx, ev("2", "payment.failed", {"booking_id": booking.id, "reason": "x"}))
        self.assertEqual(self.svc.get_visible(self.user, booking.id).status, "confirmed")

    def test_payment_after_cancel_requests_refund(self):
        booking, _ = self.svc.create(self.user, BookingIn(event_id="e1", quantity=1, payment_token="tok_visa"), None)
        self.svc.cancel_by_user(self.user, booking.id)
        with self.db.transaction() as tx:
            self.svc.on_payment_succeeded(tx, ev("3", "payment.succeeded", {"booking_id": booking.id}))
        self.assertEqual(self.outbox().count("booking.cancelled"), 2)  # исходная отмена + повтор ради возврата денег

    def test_other_users_booking_is_not_found(self):
        booking, _ = self.svc.create(self.user, BookingIn(event_id="e1", quantity=1, payment_token="tok_visa"), None)
        with self.assertRaises(NotFound):
            self.svc.get_visible(Claims(sub="u2", role="user"), booking.id)


class RecordingSender:
    channel = "test"

    def __init__(self):
        self.sent: list[dict] = []

    def send(self, n):
        self.sent.append(n)


class NotificationServiceUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db = Database(f"sqlite:///{Path(self.tmp.name) / 'n.db'}", service="notification-service")
        self.db.migrate(NOTIF_MIGRATIONS)
        self.sender = RecordingSender()
        self.svc = notif_container(NotifSettings(service_name="notification-service"), self.db, overrides={Sender: self.sender}).resolve(NotificationService)

    def test_sender_is_replaceable_through_di(self):
        with self.db.transaction() as tx:
            self.svc.on_user_registered(tx, ev("e1", "user.registered", {"user_id": "u1", "email": "a@b.co", "full_name": "Анна"}))
        self.assertEqual(len(self.sender.sent), 1)
        self.assertEqual((self.sender.sent[0]["recipient"], self.sender.sent[0]["kind"], self.sender.sent[0]["channel"]), ("a@b.co", "welcome", "test"))

    def test_no_duplicate_cancel_message_after_payment_failure(self):
        with self.db.transaction() as tx:
            self.svc.on_booking_cancelled(tx, ev("e2", "booking.cancelled", {"user_id": "u1", "event_title": "T", "reason": "payment_failed"}))
        self.assertEqual(self.sender.sent, [])


if __name__ == "__main__":
    unittest.main()
