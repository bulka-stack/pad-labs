"""Отказоустойчивость: падение сервиса, недоступный брокер, ретраи → DLQ → таймаут брони, лимиты запросов."""
from __future__ import annotations

import unittest
import uuid
from datetime import datetime, timedelta, timezone

from tests.harness import Stack, wait_until


def future(days=30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_event(st: Stack, admin: str, capacity=5) -> dict:
    r = st.call("POST", "/api/events", admin, json={"title": "Show", "description": "d", "venue": "V", "starts_at": future(),
                                                    "price_cents": 1000, "currency": "USD", "capacity": capacity})
    assert r.status_code == 201, r.text
    return r.json()


def book(st: Stack, tok: str, ev: dict, payment="tok_visa", qty=1):
    return st.call("POST", "/api/bookings", tok, json={"event_id": ev["id"], "quantity": qty, "payment_token": payment})


class DependencyFailureTests(unittest.TestCase):
    def test_event_service_down_gives_503_and_other_features_keep_working(self):
        with Stack("memory") as st:
            tok = st.user_token("down@example.com")
            ev = st.first_event()
            st.stop_service("event-service")
            r = book(st, tok, ev)
            self.assertIn(r.status_code, (502, 503), r.text)
            self.assertIn(r.json()["error"]["code"], ("service_unavailable", "bad_gateway"))
            self.assertNotIn("Traceback", r.text)
            self.assertEqual(st.call("GET", "/api/events").status_code, 503)
            self.assertEqual(st.call("GET", "/api/notifications", tok).status_code, 200)       # остальные сервисы живы
            status = st.call("GET", "/api/status").json()
            self.assertEqual(status["status"], "degraded")
            self.assertNotEqual(status["services"]["event-service"]["status"], "ok")
            self.assertEqual(status["services"]["auth-service"]["status"], "ok")
            st.restart_service("event-service")
            self.assertEqual(st.call("GET", "/api/events").status_code, 200)

    def test_booking_service_survives_event_service_outage_without_losing_seats(self):
        with Stack("memory") as st:
            tok, admin = st.user_token("o@example.com"), st.admin_token()
            ev = make_event(st, admin, capacity=3)
            st.stop_service("event-service")
            self.assertGreaterEqual(book(st, tok, ev).status_code, 500)
            self.assertEqual(st.call("GET", "/api/bookings", tok).json()["total"], 0)      # неудачная попытка не оставила «висящую» бронь
            st.restart_service("event-service")
            r = wait_until(lambda: (x := book(st, tok, ev)).status_code == 201 and x, 15, message="бронирование не восстановилось после рестарта")
            st.wait_status(tok, r.json()["id"], "confirmed")
            self.assertEqual(st.call("GET", f"/api/events/{ev['id']}").json()["available"], 2)

    def test_aggregation_degrades_gracefully(self):
        with Stack("memory") as st:
            tok = st.user_token("agg@example.com")
            bid = book(st, tok, st.first_event()).json()["id"]
            st.wait_status(tok, bid, "confirmed")
            st.stop_service("payment-service")
            r = st.call("GET", f"/api/bookings/{bid}/details", tok)
            self.assertEqual(r.status_code, 200)
            d = r.json()
            self.assertEqual(d["booking"]["id"], bid)
            self.assertIsNone(d["payment"])
            self.assertIn("payment", " ".join(d["degraded"]))
            self.assertIsNotNone(d["event"])
            st.stop_service("notification-service")
            o = st.call("GET", "/api/me/overview", tok)
            self.assertEqual(o.status_code, 200)
            self.assertTrue(o.json()["degraded"])

    def test_broker_outage_does_not_break_api_and_events_are_delivered_later(self):
        with Stack("memory") as st:
            bus = st.shared_bus
            bus.available = False
            email = f"b-{uuid.uuid4().hex[:8]}@example.com"
            st.register(email)                                            # API работает, событие лежит в outbox
            tok = st.login(email)
            ready = st.call("GET", "/ready", base=st.urls["auth-service"])
            self.assertEqual(ready.status_code, 503)
            self.assertEqual(ready.json()["checks"]["broker"].split(":")[0], "fail")
            self.assertEqual(st.call("GET", "/api/users/me", tok).status_code, 404)    # профиль ещё не создан
            bus.available = True
            wait_until(lambda: st.call("GET", "/api/users/me", tok).status_code == 200, 10, message="outbox не доставил событие после восстановления брокера")
            self.assertEqual(st.call("GET", "/ready", base=st.urls["auth-service"]).status_code, 200)


class DatabaseAndTimeoutErrorTests(unittest.TestCase):
    def test_database_failure_gives_503_without_leaking_details(self):
        from microkit.db import DatabaseUnavailable
        with Stack("memory") as st:
            tok = st.user_token("db@example.com")
            ev = st.first_event()
            db = st.served["event-service"].app.db
            real = db._connect

            def broken():
                raise DatabaseUnavailable("connection refused to postgres://event:SECRET@event-db:5432/event")
            db._connect = broken
            try:
                for path in (f"/api/events/{ev['id']}", "/api/events"):
                    r = st.call("GET", path)
                    self.assertEqual(r.status_code, 503, r.text)
                    self.assertEqual(r.json()["error"]["code"], "service_unavailable")
                    self.assertNotIn("SECRET", r.text)
                    self.assertNotIn("postgres://", r.text)
                self.assertEqual(st.call("GET", "/ready", base=st.urls["event-service"]).status_code, 503)
                self.assertEqual(st.call("GET", "/health", base=st.urls["event-service"]).status_code, 200)   # процесс жив
                self.assertEqual(st.call("GET", "/api/notifications", tok).status_code, 200)               # остальные сервисы не затронуты
            finally:
                db._connect = real
            self.assertEqual(st.call("GET", f"/api/events/{ev['id']}").status_code, 200)

    def test_slow_upstream_gives_504(self):
        import threading
        import time
        from werkzeug.serving import make_server
        from flask import Flask
        with Stack("memory") as st:
            st.stop_service("event-service")
            slow = Flask("slow")

            @slow.route("/<path:p>")
            def _slow(p):
                time.sleep(12)
                return "{}"
            srv = make_server("127.0.0.1", st.ports["event-service"], slow, threaded=True)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                t0 = time.monotonic()
                r = st.call("GET", "/api/events")
                took = time.monotonic() - t0
                self.assertEqual(r.status_code, 504, r.text)
                self.assertEqual(r.json()["error"]["code"], "upstream_timeout")
                self.assertLess(took, 10, "ожидание ограничено таймаутом×попытки, а не временем ответа сервиса")
                self.assertNotIn("Traceback", r.text)
            finally:
                srv.shutdown()


class PaymentProviderFailureTests(unittest.TestCase):
    def test_provider_error_is_retried_then_dead_lettered_and_booking_times_out(self):
        with Stack("memory", pending_ttl_s=1, bus_kwargs={"max_attempts": 3}) as st:
            tok, admin = st.user_token("err@example.com"), st.admin_token()
            ev = make_event(st, admin, capacity=4)
            bid = book(st, tok, ev, payment="tok_error", qty=2).json()["id"]
            wait_until(lambda: any("booking.created" in body and g == "payment-service" for g, body in st.shared_bus.dead_letters), 10,
                       message="событие не попало в dead-letter после повторных ошибок")
            self.assertEqual(st.booking(tok, bid)["status"], "pending")
            self.assertEqual(st.call("GET", f"/api/events/{ev['id']}").json()["available"], 2)
            import time; time.sleep(1.3)
            expire = st.served["booking-service"].app.expire_pending
            # бронь отменяет либо этот вызов, либо фоновая периодическая задача (она тоже срабатывает каждую секунду) —
            # важно, что ровно один раз: 0 или 1 здесь, а не 2
            self.assertIn(expire(), (0, 1))
            done = st.wait_status(tok, bid, "cancelled")
            self.assertEqual(done["cancel_reason"], "payment_timeout")
            wait_until(lambda: st.call("GET", f"/api/events/{ev['id']}").json()["available"] == 4, message="места не вернулись после таймаута брони")
            self.assertEqual(expire(), 0)


class RateLimitTests(unittest.TestCase):
    def test_global_rate_limit(self):
        with Stack("memory", rate_limit=5) as st:
            codes = [st.call("GET", "/api/events") for _ in range(8)]
            self.assertEqual([c.status_code for c in codes[:5]], [200] * 5)
            self.assertTrue(all(c.status_code == 429 for c in codes[5:]))
            limited = codes[-1]
            self.assertEqual(limited.json()["error"]["code"], "rate_limited")
            self.assertGreaterEqual(int(limited.headers["Retry-After"]), 1)
            self.assertEqual(codes[0].headers["X-RateLimit-Limit"], "5")
            self.assertEqual(codes[1].headers["X-RateLimit-Remaining"], "3")
            self.assertEqual(st.call("GET", "/health", base=st.urls["gateway"]).status_code, 200)     # служебные проверки не лимитируются

    def test_login_brute_force_limit(self):
        with Stack("memory", login_limit=3) as st:
            st.register("brute@example.com")
            codes = [st.call("POST", "/api/auth/login", json={"email": "brute@example.com", "password": "wrong-pass"}).status_code for _ in range(5)]
            self.assertIn(429, codes)
            self.assertEqual(codes[0], 401)
            self.assertEqual(st.call("POST", "/api/auth/login", json={"email": "brute@example.com", "password": "secret123"}).status_code, 429)


if __name__ == "__main__":
    unittest.main()
