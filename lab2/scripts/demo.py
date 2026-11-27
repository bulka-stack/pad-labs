#!/usr/bin/env python3
"""Сквозной сценарий через API gateway (только стандартная библиотека Python — ничего ставить не нужно).

    python scripts/demo.py                      # gateway на http://localhost:8000
    python scripts/demo.py --url http://host:8000 --admin-email admin@eventhub.local --admin-password 'Admin123!'

Показывает: регистрацию, вход, каталог, бронирование с асинхронной оплатой (сага через брокер),
отказ оплаты, отмену с возвратом, агрегацию данных, уведомления и проверку ошибок/авторизации.
Код возврата 0 — все проверки прошли; это же «дымовой тест» после `docker compose up`.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

BASE = "http://localhost:8000"
ok_count = 0


def call(method: str, path: str, token: str | None = None, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None), r.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), e.headers
        except ValueError:
            return e.code, {"raw": raw.decode(errors="replace")}, e.headers


def step(title: str) -> None:
    print(f"\n── {title}")


def check(cond: bool, what: str, extra: str = "") -> None:
    global ok_count
    print(f"   {'✓' if cond else '✗'} {what}{(' — ' + extra) if extra else ''}")
    if not cond:
        print("\nПРОВЕРКА НЕ ПРОЙДЕНА"); sys.exit(1)
    ok_count += 1


def wait_for(fn, what: str, timeout: float = 20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.3)
    check(False, what, "не дождались")


def wait_status(token: str, bid: str, status: str) -> dict:
    return wait_for(lambda: (b := call("GET", f"/api/bookings/{bid}", token)[1])["status"] == status and b, f"бронь стала «{status}»")


def main() -> None:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=BASE)
    ap.add_argument("--admin-email", default="admin@eventhub.local")
    ap.add_argument("--admin-password", default="Admin123!")
    a = ap.parse_args()
    BASE = a.url.rstrip("/")

    step("0. Состояние системы")
    st, body, _ = call("GET", "/api/status")
    check(st == 200 and body["status"] == "ok", "все 6 сервисов готовы (/ready)", ", ".join(f"{k}={v['status']}" for k, v in body["services"].items()))

    step("1. Регистрация и вход")
    email = f"demo-{uuid.uuid4().hex[:8]}@example.com"
    st, user, _ = call("POST", "/api/auth/register", body={"email": email, "password": "secret123", "full_name": "Анна Демонстрационная"})
    check(st == 201 and user["role"] == "user", "пользователь зарегистрирован", user.get("id", ""))
    st, bad, _ = call("POST", "/api/auth/register", body={"email": "bad", "password": "1"})
    check(st == 422 and bad["error"]["details"], "некорректные данные → 422 с описанием полей")
    st, tok, _ = call("POST", "/api/auth/login", body={"email": email, "password": "secret123"})
    check(st == 200 and tok["token_type"] == "bearer", "получен JWT")
    token = tok["access_token"]
    check(call("GET", "/api/bookings")[0] == 401, "без токена доступ закрыт → 401")
    profile = wait_for(lambda: (r := call("GET", "/api/users/me", token))[0] == 200 and r[1], "профиль создан асинхронно (событие user.registered)")
    check(profile["email"] == email, "user-service создал профиль по событию из брокера")

    step("2. Каталог мероприятий")
    st, page, _ = call("GET", "/api/events?limit=10")
    check(st == 200 and page["total"] >= 1, "каталог доступен без авторизации", f"всего {page['total']}")
    event = next(e for e in page["items"] if e["available"] >= 4)
    print(f"   выбрано: «{event['title']}», мест {event['available']}, цена {event['price_cents'] / 100:.2f} {event['currency']}")

    step("3. Бронирование + асинхронная оплата (сага)")
    seats_before = event["available"]
    st, b, _ = call("POST", "/api/bookings", token, {"event_id": event["id"], "quantity": 2, "payment_token": "tok_visa"}, {"Idempotency-Key": "demo-" + uuid.uuid4().hex})
    check(st == 201 and b["status"] == "pending", "бронь создана в статусе pending (места зарезервированы синхронно)")
    done = wait_status(token, b["id"], "confirmed")
    check(done["amount_cents"] == event["price_cents"] * 2, "оплата прошла асинхронно, бронь confirmed")
    check(call("GET", f"/api/events/{event['id']}")[1]["available"] == seats_before - 2, "в event-service осталось на 2 места меньше")
    st, pay, _ = call("GET", f"/api/payments/by-booking/{b['id']}", token)
    check(st == 200 and pay["status"] == "succeeded", "payment-service хранит платёж", pay["id"])

    step("4. Идемпотентность создания брони")
    key = "same-" + uuid.uuid4().hex
    s1, r1, _ = call("POST", "/api/bookings", token, {"event_id": event["id"], "quantity": 1, "payment_token": "tok_visa"}, {"Idempotency-Key": key})
    s2, r2, h2 = call("POST", "/api/bookings", token, {"event_id": event["id"], "quantity": 1, "payment_token": "tok_visa"}, {"Idempotency-Key": key})
    check((s1, s2) == (201, 200) and r1["id"] == r2["id"] and h2.get("Idempotent-Replay") == "true", "повтор с тем же Idempotency-Key вернул ту же бронь")
    wait_status(token, r1["id"], "confirmed")

    step("5. Отказ в оплате → компенсация (места возвращаются)")
    seats = call("GET", f"/api/events/{event['id']}")[1]["available"]
    st, bad_b, _ = call("POST", "/api/bookings", token, {"event_id": event["id"], "quantity": 1, "payment_token": "tok_declined"})
    check(st == 201, "бронь создана")
    c = wait_status(token, bad_b["id"], "cancelled")
    check(c["cancel_reason"] == "payment_failed", "бронь отменена по событию payment.failed")
    check(wait_for(lambda: call("GET", f"/api/events/{event['id']}")[1]["available"] == seats, "места вернулись"), "места освобождены (событие booking.cancelled)")

    step("6. Отмена подтверждённой брони → возврат платежа")
    st, c1, _ = call("POST", f"/api/bookings/{b['id']}/cancel", token)
    check(st == 200 and c1["status"] == "cancelled", "пользователь отменил бронь")
    wait_for(lambda: call("GET", f"/api/payments/by-booking/{b['id']}", token)[1]["status"] == "refunded", "платёж возвращён")
    check(True, "payment-service оформил возврат (refunded)")

    step("7. Агрегация и уведомления")
    st, det, _ = call("GET", f"/api/bookings/{b['id']}/details", token)
    check(st == 200 and det["event"] and det["payment"] and not det["degraded"], "gateway собрал бронь+мероприятие+платёж из 3 сервисов")
    notes = wait_for(lambda: (n := call("GET", "/api/notifications?limit=50", token)[1]) and {"welcome", "booking_confirmed", "payment_failed", "payment_refunded"} <= {i["kind"] for i in n["items"]} and n, "уведомления")
    check(True, "notification-service отправил уведомления", ", ".join(sorted({i["kind"] for i in notes["items"]})))
    st, ov, _ = call("GET", "/api/me/overview", token)
    check(st == 200 and ov["profile"] and ov["recent_bookings"], "обзор пользователя (профиль+брони+непрочитанные)")

    step("8. Права доступа")
    st, _, _ = call("POST", "/api/events", token, {"title": "x", "description": "", "venue": "v", "starts_at": "2099-01-01T10:00:00Z", "price_cents": 1, "currency": "USD", "capacity": 1})
    check(st == 403, "обычный пользователь не может создавать мероприятия → 403")
    st, adm, _ = call("POST", "/api/auth/login", body={"email": a.admin_email, "password": a.admin_password})
    check(st == 200, "вход администратора")
    start = (datetime.now(timezone.utc) + timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    st, ev2, _ = call("POST", "/api/events", adm["access_token"], {"title": "Демо-концерт", "description": "создан demo.py", "venue": "Клуб", "starts_at": start, "price_cents": 1200, "currency": "USD", "capacity": 3})
    check(st == 201, "администратор создал мероприятие")
    st, e, _ = call("POST", "/api/bookings", token, {"event_id": ev2["id"], "quantity": 5, "payment_token": "tok_visa"})
    check(st == 409 and e["error"]["code"] == "not_enough_seats", "мест не хватает → 409 not_enough_seats")
    check(call("GET", "/internal/events/x/reservations")[0] == 404, "внутренний API недоступен через gateway")
    st, e, _ = call("GET", "/api/events/unknown-id")
    check(st == 404 and "request_id" in e["error"], "несуществующий ресурс → 404 в едином формате ошибки")

    step("9. Документация")
    st, spec, _ = call("GET", "/openapi.json")
    check(st == 200 and len(spec["paths"]) >= 20, "объединённая OpenAPI-спецификация", f"{len(spec['paths'])} путей; Swagger UI: {BASE}/docs")

    print(f"\nГОТОВО: все проверки пройдены ({ok_count}).")


if __name__ == "__main__":
    main()
