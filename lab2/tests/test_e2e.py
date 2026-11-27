"""Сквозные тесты через gateway: 6 сервисов + gateway работают как отдельные HTTP-серверы со своими БД,
события идут через брокер. Проверяются бизнес-сценарии, права доступа, ошибки и документация."""
from __future__ import annotations

import json
import logging
import threading
import uuid
import unittest
from datetime import datetime, timedelta, timezone

from tests.harness import Stack, wait_until

from microkit.jsonlog import JsonFormatter


def future(days=30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def event_body(**kw) -> dict:
    return {"title": "Тестовый концерт", "description": "d", "venue": "Зал", "starts_at": future(), "price_cents": 1000, "currency": "USD", "capacity": 10, **kw}


class SharedStackCase(unittest.TestCase):
    broker = "memory"

    @classmethod
    def setUpClass(cls):
        cls.st = Stack(cls.broker).start()
        cls.admin = cls.st.admin_token()

    @classmethod
    def tearDownClass(cls):
        cls.st.stop()

    def new_user(self, prefix="u"):
        email = f"{prefix}-{uuid.uuid4().hex[:12]}@example.com"
        self.st.register(email)
        return self.st.login(email)

    def new_event(self, **kw) -> dict:
        r = self.st.call("POST", "/api/events", self.admin, json=event_body(**kw))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def book(self, token, event, qty=1, payment="tok_visa", **kw):
        return self.st.call("POST", "/api/bookings", token, json={"event_id": event["id"], "quantity": qty, "payment_token": payment}, **kw)

    def seats(self, event) -> int:
        return self.st.call("GET", f"/api/events/{event['id']}").json()["available"]


class AuthAndProfileTests(SharedStackCase):
    def test_register_login_and_async_profile(self):
        user = self.st.register("profile@example.com", name="Мария Петрова")
        self.assertEqual((user["email"], user["role"]), ("profile@example.com", "user"))
        self.assertNotIn("password", json.dumps(user))
        tok = self.st.login("profile@example.com")
        profile = wait_until(lambda: (r := self.st.call("GET", "/api/users/me", tok)).status_code == 200 and r.json(), message="профиль не создан по событию")
        self.assertEqual((profile["full_name"], profile["user_id"]), ("Мария Петрова", user["id"]))
        me = self.st.call("GET", "/api/auth/me", tok).json()
        self.assertEqual(me["id"], user["id"])

    def test_registration_errors(self):
        self.st.register("dup@example.com")
        r = self.st.call("POST", "/api/auth/register", json={"email": "DUP@example.com", "password": "secret123", "full_name": "X"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "email_taken"))
        for body in ({"email": "bad", "password": "secret123", "full_name": "X"}, {"email": "a@b.co", "password": "short", "full_name": "X"},
                     {"email": "a@b.co", "password": "secret123"}, {}):
            r = self.st.call("POST", "/api/auth/register", json=body)
            self.assertEqual(r.status_code, 422, body)
            self.assertTrue(r.json()["error"]["details"])

    def test_login_errors_do_not_reveal_which_part_is_wrong(self):
        self.st.register("who@example.com")
        wrong_pw = self.st.call("POST", "/api/auth/login", json={"email": "who@example.com", "password": "nope-nope"})
        no_user = self.st.call("POST", "/api/auth/login", json={"email": "nobody@example.com", "password": "nope-nope"})
        self.assertEqual((wrong_pw.status_code, no_user.status_code), (401, 401))
        self.assertEqual(wrong_pw.json()["error"]["message"], no_user.json()["error"]["message"])

    def test_profile_update_and_access_rules(self):
        a, b = self.new_user("pa"), self.new_user("pb")
        wait_until(lambda: self.st.call("GET", "/api/users/me", a).status_code == 200)
        r = self.st.call("PATCH", "/api/users/me", a, json={"phone": "+37369123456"})
        self.assertEqual((r.status_code, r.json()["phone"]), (200, "+37369123456"))
        self.assertEqual(self.st.call("PATCH", "/api/users/me", a, json={}).status_code, 422)
        self.assertEqual(self.st.call("PATCH", "/api/users/me", a, json={"phone": "abc"}).status_code, 422)
        other_id = self.st.call("GET", "/api/auth/me", b).json()["id"]
        self.assertEqual(self.st.call("GET", f"/api/users/{other_id}", a).status_code, 403)
        self.assertEqual(self.st.call("GET", f"/api/users/{other_id}", self.admin).status_code, 200)
        self.assertEqual(self.st.call("GET", "/api/users", a).status_code, 403)
        listing = self.st.call("GET", "/api/users?limit=2", self.admin).json()
        self.assertEqual((len(listing["items"]), listing["limit"]), (2, 2))
        self.assertGreater(listing["total"], 2)


class CatalogTests(SharedStackCase):
    def test_only_admin_manages_events(self):
        user = self.new_user()
        self.assertEqual(self.st.call("POST", "/api/events", json=event_body()).status_code, 401)
        self.assertEqual(self.st.call("POST", "/api/events", user, json=event_body()).status_code, 403)
        ev = self.new_event()
        self.assertEqual((ev["available"], ev["capacity"], ev["status"]), (10, 10, "published"))
        self.assertEqual(self.st.call("GET", f"/api/events/{ev['id']}").status_code, 200)          # чтение публичное

    def test_event_validation(self):
        for bad in (event_body(starts_at=future(-1)), event_body(capacity=0), event_body(price_cents=-5), event_body(title=""), event_body(currency="usd")):
            r = self.st.call("POST", "/api/events", self.admin, json=bad)
            self.assertIn(r.status_code, (400, 422), bad)
        self.assertEqual(self.st.call("POST", "/api/events", self.admin, json=event_body(starts_at=future(-1))).json()["error"]["code"], "starts_in_past")
        self.assertEqual(self.st.call("GET", "/api/events/no-such-id").status_code, 404)

    def test_search_filter_and_pagination(self):
        self.new_event(title="Уникальный фестиваль джаза", venue="Арена-Север")
        r = self.st.call("GET", "/api/events", params={"q": "ДЖАЗА"}).json()
        self.assertEqual([e["title"] for e in r["items"]], ["Уникальный фестиваль джаза"])
        self.assertEqual(self.st.call("GET", "/api/events", params={"q": "арена-север"}).json()["total"], 1)
        page = self.st.call("GET", "/api/events", params={"limit": 2, "offset": 1}).json()
        self.assertEqual((len(page["items"]), page["offset"]), (2, 1))
        self.assertEqual(self.st.call("GET", "/api/events", params={"limit": 0}).status_code, 422)
        self.assertEqual(self.st.call("GET", "/api/events", params={"limit": 1000}).status_code, 422)

    def test_update_respects_reserved_seats_and_cancel_rules(self):
        user = self.new_user(); ev = self.new_event(capacity=5)
        self.assertEqual(self.book(user, ev, 3).status_code, 201)
        r = self.st.call("PUT", f"/api/events/{ev['id']}", self.admin, json=event_body(capacity=2))
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "capacity_below_reserved"))
        r = self.st.call("PUT", f"/api/events/{ev['id']}", self.admin, json=event_body(capacity=8, title="Новое имя"))
        self.assertEqual((r.status_code, r.json()["available"], r.json()["title"]), (200, 5, "Новое имя"))
        self.assertEqual(self.st.call("DELETE", f"/api/events/{ev['id']}", self.admin).json()["error"]["code"], "event_has_bookings")
        empty = self.new_event()
        self.assertEqual(self.st.call("DELETE", f"/api/events/{empty['id']}", self.admin).status_code, 204)
        self.assertEqual(self.st.call("GET", f"/api/events/{empty['id']}").json()["status"], "cancelled")
        self.assertNotIn(empty["id"], [e["id"] for e in self.st.call("GET", "/api/events", params={"limit": 100}).json()["items"]])
        late = self.book(user, empty)
        self.assertEqual((late.status_code, late.json()["error"]["code"]), (409, "event_not_available"))


class BookingSagaTests(SharedStackCase):
    def test_happy_path(self):
        user, ev = self.new_user(), self.new_event(capacity=10, price_cents=2500)
        r = self.book(user, ev, 2)
        self.assertEqual(r.status_code, 201)
        b = r.json()
        self.assertEqual((b["status"], b["amount_cents"], b["quantity"]), ("pending", 5000, 2))     # оплата ещё идёт асинхронно
        done = self.st.wait_status(user, b["id"], "confirmed")
        self.assertEqual(done["event_title"], ev["title"])
        self.assertEqual(self.seats(ev), 8)
        pay = self.st.call("GET", f"/api/payments/by-booking/{b['id']}", user).json()
        self.assertEqual((pay["status"], pay["amount_cents"]), ("succeeded", 5000))
        kinds = wait_until(lambda: (k := [n["kind"] for n in self.st.call("GET", "/api/notifications", user).json()["items"]]) and
                           {"welcome", "booking_created", "booking_confirmed"} <= set(k) and k, message="не пришли уведомления")
        self.assertEqual(len([k for k in kinds if k == "booking_confirmed"]), 1)
        types = [e.type for e in self.st.shared_bus.published if e.payload.get("booking_id") == b["id"]]
        self.assertEqual(types[:3], ["booking.created", "payment.succeeded", "booking.confirmed"])

    def test_declined_payment_cancels_booking_and_returns_seats(self):
        for token, reason in (("tok_declined", "card_declined"), ("tok_insufficient", "insufficient_funds"), ("garbage", "invalid_payment_token")):
            with self.subTest(token=token):
                user, ev = self.new_user(), self.new_event(capacity=4)
                b = self.book(user, ev, 3, token).json()
                done = self.st.wait_status(user, b["id"], "cancelled")
                self.assertEqual(done["cancel_reason"], "payment_failed")
                wait_until(lambda ev=ev: self.seats(ev) == 4, message="места не вернулись")
                pay = self.st.call("GET", f"/api/payments/by-booking/{b['id']}", user).json()
                self.assertEqual((pay["status"], pay["failure_reason"]), ("failed", reason))
                notes = wait_until(lambda user=user: (n := [x["kind"] for x in self.st.call("GET", "/api/notifications", user).json()["items"]]) and "payment_failed" in n and n)
                self.assertEqual(notes.count("payment_failed"), 1)
                self.assertNotIn("booking_cancelled", notes)             # причина уже сообщена, дублей нет

    def test_amount_over_provider_limit_is_declined(self):
        user, ev = self.new_user(), self.new_event(capacity=10, price_cents=300_000)
        b = self.book(user, ev, 2).json()
        self.st.wait_status(user, b["id"], "cancelled")
        self.assertEqual(self.st.call("GET", f"/api/payments/by-booking/{b['id']}", user).json()["failure_reason"], "amount_limit_exceeded")

    def test_cancel_confirmed_booking_refunds_and_is_idempotent(self):
        user, ev = self.new_user(), self.new_event(capacity=6)
        b = self.book(user, ev, 2).json()
        self.st.wait_status(user, b["id"], "confirmed")
        self.assertEqual(self.seats(ev), 4)
        c = self.st.call("POST", f"/api/bookings/{b['id']}/cancel", user)
        self.assertEqual((c.status_code, c.json()["status"], c.json()["cancel_reason"]), (200, "cancelled", "user_cancelled"))
        wait_until(lambda: self.seats(ev) == 6, message="места не вернулись после отмены")
        wait_until(lambda: self.st.call("GET", f"/api/payments/by-booking/{b['id']}", user).json()["status"] == "refunded", message="нет возврата")
        wait_until(lambda: "payment_refunded" in [n["kind"] for n in self.st.call("GET", "/api/notifications", user).json()["items"]])
        count = len([e for e in self.st.shared_bus.published if e.type == "booking.cancelled" and e.payload["booking_id"] == b["id"]])
        again = self.st.call("POST", f"/api/bookings/{b['id']}/cancel", user)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(len([e for e in self.st.shared_bus.published if e.type == "booking.cancelled" and e.payload["booking_id"] == b["id"]]), count)
        self.assertEqual(self.seats(ev), 6)                                  # повторная отмена не вернула места второй раз

    def test_duplicate_event_delivery_is_ignored(self):
        user, ev = self.new_user(), self.new_event(capacity=5)
        b = self.book(user, ev, 2).json()
        self.st.wait_status(user, b["id"], "confirmed")
        created = next(e for e in self.st.shared_bus.published if e.type == "booking.created" and e.payload["booking_id"] == b["id"])
        body = json.dumps({"id": created.id, "type": created.type, "occurred_at": created.occurred_at, "producer": created.producer,
                           "request_id": created.request_id, "payload": created.payload})
        for _ in range(3):
            self.st.shared_bus.publish_raw("booking.created", body)       # брокер «доставил» то же событие ещё трижды
        wait_until(self.st.shared_bus.idle)
        import time; time.sleep(0.3)
        pays = self.st.call("GET", "/api/payments", user, params={"booking_id": b["id"]}).json()
        self.assertEqual(pays["total"], 1)
        self.assertEqual(self.seats(ev), 3)

    def test_cancel_racing_ahead_of_booking_created_voids_payment(self):
        """booking.cancelled пришло в payment-service раньше booking.created — деньги не списываются."""
        user = self.new_user(); uid = self.st.call("GET", "/api/auth/me", user).json()["id"]
        payload = {"booking_id": "race-1", "user_id": uid, "event_id": "e", "event_title": "T", "quantity": 1, "amount_cents": 1000, "currency": "USD"}
        envelope = lambda i, t, p: json.dumps({"id": i, "type": t, "occurred_at": "2026-01-01T00:00:00Z", "producer": "test", "request_id": "r", "payload": p})
        bus = self.st.shared_bus
        bus.publish_raw("booking.cancelled", envelope("c1", "booking.cancelled", {**payload, "reason": "user_cancelled"}))
        wait_until(lambda: self.st.call("GET", "/api/payments/by-booking/race-1", self.admin).status_code == 200)
        bus.publish_raw("booking.created", envelope("c2", "booking.created", {**payload, "payment_token": "tok_visa"}))
        import time; time.sleep(0.4)
        self.assertEqual(self.st.call("GET", "/api/payments/by-booking/race-1", self.admin).json()["status"], "voided")
        self.assertNotIn("payment.succeeded", [e.type for e in bus.published if e.payload.get("booking_id") == "race-1"])

    def test_idempotency_key(self):
        user, other, ev = self.new_user(), self.new_user(), self.new_event(capacity=10)
        h = {"Idempotency-Key": "order-abc"}
        first = self.book(user, ev, 2, headers=h)
        second = self.book(user, ev, 2, headers=h)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(second.headers["Idempotent-Replay"], "true")
        self.assertEqual(self.seats(ev), 8)                                  # места взяты один раз
        third = self.book(other, ev, 1, headers=h)                           # тот же ключ у другого пользователя — другая бронь
        self.assertEqual(third.status_code, 201)
        self.assertNotEqual(third.json()["id"], first.json()["id"])

    def test_booking_input_errors(self):
        user, ev = self.new_user(), self.new_event(capacity=3)
        r = self.book(user, ev, 4)
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (409, "not_enough_seats"))
        self.assertEqual(self.seats(ev), 3)
        for qty in (0, 11):
            self.assertEqual(self.book(user, ev, qty).status_code, 422)
        r = self.st.call("POST", "/api/bookings", user, json={"event_id": "nope", "quantity": 1, "payment_token": "tok_visa"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (404, "event_not_found"))
        self.assertEqual(self.st.call("POST", "/api/bookings", user, json={"event_id": ev["id"], "quantity": 1}).status_code, 422)
        self.assertEqual(self.st.call("POST", "/api/bookings", json={"event_id": ev["id"], "quantity": 1, "payment_token": "tok_visa"}).status_code, 401)

    def test_concurrent_bookings_never_oversell(self):
        ev = self.new_event(capacity=5)
        tokens = [self.new_user("c") for _ in range(12)]
        results = []

        def go(tok):
            results.append(self.book(tok, ev, 1).status_code)
        threads = [threading.Thread(target=go, args=(t,)) for t in tokens]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual((results.count(201), results.count(409)), (5, 7))
        self.assertEqual(self.seats(ev), 0)

    def test_users_cannot_see_or_cancel_each_others_data(self):
        a, b, ev = self.new_user(), self.new_user(), self.new_event()
        bid = self.book(a, ev).json()["id"]
        self.st.wait_status(a, bid, "confirmed")
        self.assertEqual(self.st.call("GET", f"/api/bookings/{bid}", b).status_code, 404)
        self.assertEqual(self.st.call("POST", f"/api/bookings/{bid}/cancel", b).status_code, 404)
        self.assertEqual(self.st.call("GET", f"/api/bookings/{bid}/details", b).status_code, 404)
        self.assertEqual(self.st.call("GET", f"/api/payments/by-booking/{bid}", b).status_code, 404)
        self.assertEqual(self.st.call("GET", "/api/bookings", b).json()["total"], 0)
        self.assertEqual(self.st.call("GET", f"/api/bookings/{bid}", self.admin).status_code, 200)
        self.assertGreaterEqual(self.st.call("GET", "/api/bookings", self.admin).json()["total"], 1)
        self.assertEqual(self.st.call("GET", "/api/bookings", a, params={"status": "weird"}).status_code, 422)

    def test_notifications_read_flow(self):
        user = self.new_user()
        items = wait_until(lambda: (r := self.st.call("GET", "/api/notifications", user).json())["total"] >= 1 and r["items"])
        nid = items[0]["id"]
        self.assertFalse(items[0]["is_read"])
        self.assertTrue(self.st.call("POST", f"/api/notifications/{nid}/read", user).json()["is_read"])
        self.assertEqual(self.st.call("GET", "/api/notifications", user, params={"unread": "true"}).json()["total"], 0)
        self.assertEqual(self.st.call("POST", f"/api/notifications/{nid}/read", self.new_user()).status_code, 404)


class AggregationAndGatewayTests(SharedStackCase):
    def test_booking_details_and_overview(self):
        user, ev = self.new_user(), self.new_event()
        bid = self.book(user, ev, 2).json()["id"]
        self.st.wait_status(user, bid, "confirmed")
        d = self.st.call("GET", f"/api/bookings/{bid}/details", user).json()
        self.assertEqual((d["booking"]["id"], d["event"]["id"], d["payment"]["status"], d["degraded"]), (bid, ev["id"], "succeeded", []))
        wait_until(lambda: self.st.call("GET", "/api/users/me", user).status_code == 200)
        o = self.st.call("GET", "/api/me/overview", user).json()
        self.assertEqual((o["profile"]["email"].endswith("@example.com"), len(o["recent_bookings"]), o["degraded"]), (True, 1, []))
        self.assertGreaterEqual(o["unread_notifications"]["total"], 2)

    def test_authentication_is_enforced_at_the_edge(self):
        for method, path in (("GET", "/api/bookings"), ("GET", "/api/users/me"), ("GET", "/api/payments"), ("GET", "/api/notifications"),
                             ("POST", "/api/bookings"), ("GET", "/api/me/overview"), ("GET", "/api/auth/me")):
            r = self.st.call(method, path)
            self.assertEqual((r.status_code, r.json()["error"]["code"]), (401, "unauthorized"), path)
            self.assertEqual(r.headers["WWW-Authenticate"], "Bearer")
        r = self.st.call("GET", "/api/bookings", "garbage.token.here")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (401, "invalid_token"))
        public = (("GET", "/api/events"), ("POST", "/api/auth/login"), ("GET", "/api/status"))
        for method, path in public:
            self.assertNotEqual(self.st.call(method, path, json={} if method == "POST" else None).status_code, 401, path)

    def test_internal_api_is_not_reachable_from_outside(self):
        user, ev = self.new_user(), self.new_event()
        self.assertEqual(self.st.call("POST", f"/internal/events/{ev['id']}/reservations", user, json={"booking_id": "x", "quantity": 1}).status_code, 404)
        for p in ("/api/../internal/events", "/api/events/../../internal/x", "/api/%2e%2e/internal/x", "/api/events/%2e%2e/%2e%2e/internal"):
            r = self.st.call("GET", p, user)
            self.assertIn(r.status_code, (400, 404), p)
        # прямой вызов сервиса: обычный пользователь и аноним внутренний API не вызовут
        direct = self.st.urls["event-service"]
        body = {"booking_id": "x", "quantity": 1}
        self.assertEqual(self.st.call("POST", f"/internal/events/{ev['id']}/reservations", user, base=direct, json=body).status_code, 403)
        self.assertEqual(self.st.call("POST", f"/internal/events/{ev['id']}/reservations", base=direct, json=body).status_code, 401)
        self.assertEqual(self.st.call("POST", f"/internal/events/{ev['id']}/reservations", self.admin, base=direct, json=body).status_code, 403)

    def test_unknown_routes_and_methods_return_json(self):
        r = self.st.call("GET", "/api/unknown/thing", self.new_user())
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (404, "route_not_found"))
        r = self.st.call("GET", "/nothing")
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (404, "not_found"))
        self.assertEqual(self.st.call("PATCH", "/api/events", self.admin, json={}).status_code, 405)
        r = self.st.call("POST", "/api/auth/login", data="{broken", headers={"Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, "invalid_json"))

    def test_request_id_is_propagated_and_returned(self):
        r = self.st.call("GET", "/api/events", headers={"X-Request-ID": "my-trace-1"})
        self.assertEqual(r.headers["X-Request-ID"], "my-trace-1")
        r = self.st.call("GET", "/api/bookings", headers={"X-Request-ID": "my-trace-2"})
        self.assertEqual(r.json()["error"]["request_id"], "my-trace-2")
        self.assertRegex(self.st.call("GET", "/api/events").headers["X-Request-ID"], r"^[0-9a-f]{32}$")

    def test_health_ready_status_everywhere(self):
        for name, url in self.st.urls.items():
            self.assertEqual(self.st.call("GET", "/health", base=url).json()["service"], name)
            self.assertEqual(self.st.call("GET", "/ready", base=url).status_code, 200, name)
        self.assertEqual(self.st.call("GET", "/ready", base=self.st.urls["booking-service"]).json()["checks"], {"database": "ok", "broker": "ok"})
        s = self.st.call("GET", "/api/status").json()
        self.assertEqual((s["status"], len(s["services"])), ("ok", 6))

    def test_openapi_documentation_is_complete_and_consistent(self):
        self.assertIn("swagger-ui", self.st.call("GET", "/docs").text)
        spec = self.st.call("GET", "/openapi.json").json()
        expected = ["/api/auth/register", "/api/auth/login", "/api/users/me", "/api/events", "/api/events/{event_id}", "/api/bookings",
                    "/api/bookings/{booking_id}/cancel", "/api/bookings/{booking_id}/details", "/api/payments", "/api/notifications", "/api/status", "/api/me/overview"]
        for p in expected:
            self.assertIn(p, spec["paths"])
        self.assertFalse([p for p in spec["paths"] if p.startswith("/internal")])
        refs = set()

        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k == "$ref":
                        refs.add(v)
                    else:
                        walk(v)
            elif isinstance(o, list):
                [walk(x) for x in o]
        walk(spec)
        schemas = spec["components"]["schemas"]
        self.assertFalse([r for r in refs if r.split("/")[-1] not in schemas], "битые $ref в объединённой спецификации")
        for name in SERVICES_WITH_DOCS:
            own = self.st.call("GET", "/openapi.json", base=self.st.urls[name]).json()
            self.assertTrue(own["paths"], name)
        self.assertIn("/internal/events/{event_id}/reservations", self.st.call("GET", "/openapi.json", base=self.st.urls["event-service"]).json()["paths"])


SERVICES_WITH_DOCS = ["auth-service", "user-service", "event-service", "booking-service", "payment-service", "notification-service"]


class LoggingTests(unittest.TestCase):
    def test_structured_logs_share_request_id_across_services_and_events(self):
        records: list[dict] = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(json.loads(JsonFormatter("-").format(record)))
        import os
        os.environ["TEST_LOG_LEVEL"] = "INFO"
        try:
            with Stack("memory") as st:
                h = Capture(); logging.getLogger().addHandler(h)
                self.addCleanup(logging.getLogger().removeHandler, h)
                user = st.user_token("log@example.com")
                ev = st.first_event()
                r = st.call("POST", "/api/bookings", user, json={"event_id": ev["id"], "quantity": 1, "payment_token": "tok_visa"}, headers={"X-Request-ID": "trace-flow-1"})
                st.wait_status(user, r.json()["id"], "confirmed")
                wait_until(lambda: {x["service"] for x in records if x["request_id"] == "trace-flow-1"} >=
                           {"gateway", "booking-service", "event-service", "payment-service", "notification-service"}, message="request_id не дошёл до всех сервисов")
        finally:
            os.environ["TEST_LOG_LEVEL"] = "CRITICAL"
        for rec in records:
            for field in ("timestamp", "service", "level", "request_id", "message"):
                self.assertIn(field, rec)
        self.assertTrue(any(x["message"] == "request" and x["service"] == "gateway" and x["path"] == "/api/bookings" and x["status"] == 201 for x in records))
        self.assertNotIn("password", json.dumps(records).lower().replace("password_hash", ""))


if __name__ == "__main__":
    unittest.main()
