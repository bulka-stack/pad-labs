"""Сквозные тесты с настоящим Redis Streams (нужен бинарник redis-server; без него тесты пропускаются)."""
from __future__ import annotations

import threading
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from tests.harness import Stack, redis_available, wait_until  # noqa: I001  (harness настраивает sys.path)
from microkit.redis_client import RedisClient  # noqa: E402


def future(days=30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@unittest.skipUnless(redis_available(), "redis-server не установлен")
class RedisStreamsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.st = Stack("redis", bus_kwargs={"max_attempts": 3}).start()
        cls.admin = cls.st.admin_token()
        cls.redis = RedisClient(cls.st.redis_url)

    @classmethod
    def tearDownClass(cls):
        cls.st.stop()

    def user(self) -> str:
        return self.st.user_token(f"r-{uuid.uuid4().hex[:10]}@example.com")

    def event(self, capacity=5) -> dict:
        r = self.st.call("POST", "/api/events", self.admin, json={"title": "Redis show", "description": "d", "venue": "V", "starts_at": future(),
                                                                  "price_cents": 1500, "currency": "USD", "capacity": capacity})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def book(self, tok, ev, payment="tok_visa", qty=1):
        return self.st.call("POST", "/api/bookings", tok, json={"event_id": ev["id"], "quantity": qty, "payment_token": payment})

    def seats(self, ev) -> int:
        return self.st.call("GET", f"/api/events/{ev['id']}").json()["available"]

    def test_happy_path_goes_through_redis_streams(self):
        tok, ev = self.user(), self.event()
        before = self.redis.xlen("evt:booking.created")
        b = self.book(tok, ev, qty=2).json()
        self.st.wait_status(tok, b["id"], "confirmed")
        self.assertEqual(self.redis.xlen("evt:booking.created"), before + 1)
        self.assertGreaterEqual(self.redis.xlen("evt:payment.succeeded"), 1)
        self.assertEqual(self.seats(ev), 3)
        kinds = wait_until(lambda: (k := [n["kind"] for n in self.st.call("GET", "/api/notifications", tok).json()["items"]]) and "booking_confirmed" in k and k)
        self.assertIn("welcome", kinds)
        self.assertEqual(self.st.call("GET", "/ready", base=self.st.urls["booking-service"]).json()["checks"]["broker"], "ok")

    def test_consumer_catches_up_after_restart(self):
        """Платёжный сервис выключен — события ждут в потоке (consumer group), после старта обрабатываются."""
        tok, ev = self.user(), self.event()
        self.st.stop_service("payment-service")
        b = self.book(tok, ev).json()
        import time; time.sleep(0.5)
        self.assertEqual(self.st.booking(tok, b["id"])["status"], "pending")
        self.st.restart_service("payment-service")
        done = self.st.wait_status(tok, b["id"], "confirmed", timeout=15)
        self.assertEqual(done["status"], "confirmed")
        pays = self.st.call("GET", "/api/payments", tok, params={"booking_id": b["id"]}).json()
        self.assertEqual(pays["total"], 1)

    def test_poison_message_goes_to_dead_letter_stream(self):
        tok, ev = self.user(), self.event()
        before = self.redis.xlen("evt-dlq")
        b = self.book(tok, ev, payment="tok_error").json()
        wait_until(lambda: self.redis.xlen("evt-dlq") > before, 15, message="событие не попало в evt-dlq")
        self.assertEqual(self.st.booking(tok, b["id"])["status"], "pending")      # деньги не списаны, бронь ждёт таймаута
        self.assertEqual(self.st.call("GET", f"/api/payments/by-booking/{b['id']}", tok).status_code, 404)

    def test_concurrent_bookings_never_oversell(self):
        ev = self.event(capacity=4)
        tokens = [self.user() for _ in range(10)]
        codes: list[int] = []
        ts = [threading.Thread(target=lambda t=t: codes.append(self.book(t, ev).status_code)) for t in tokens]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual((codes.count(201), codes.count(409)), (4, 6))
        self.assertEqual(self.seats(ev), 0)

    def test_cancel_and_refund_flow(self):
        tok, ev = self.user(), self.event(capacity=3)
        b = self.book(tok, ev, qty=2).json()
        self.st.wait_status(tok, b["id"], "confirmed")
        self.assertEqual(self.st.call("POST", f"/api/bookings/{b['id']}/cancel", tok).status_code, 200)
        wait_until(lambda: self.seats(ev) == 3)
        wait_until(lambda: self.st.call("GET", f"/api/payments/by-booking/{b['id']}", tok).json()["status"] == "refunded")


@unittest.skipUnless(redis_available(), "redis-server не установлен")
class RedisRateLimitTests(unittest.TestCase):
    def test_limiter_state_is_shared_through_redis(self):
        with Stack("redis", rate_limit=4) as st:
            codes = [st.call("GET", "/api/events").status_code for _ in range(6)]
            self.assertEqual(codes, [200, 200, 200, 200, 429, 429])


if __name__ == "__main__":
    unittest.main()
