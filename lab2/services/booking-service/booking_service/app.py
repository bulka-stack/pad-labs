"""Controller + composition root booking-service."""
from __future__ import annotations

from flask import request

from microkit.bootstrap import base_urls, bootstrap
from microkit.bus import Bus, Event
from microkit.db import Database, Tx
from microkit.di import Container
from microkit.errors import ApiError
from microkit.openapi import page_model
from microkit.schemas import page
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .event_catalog import EventCatalog
from .repository import MIGRATIONS, BookingRepository
from .schemas import BookingIn, BookingOut, BookingsQuery
from .service import BookingService

IDEMPOTENCY_HEADER = {"name": "Idempotency-Key", "in": "header", "required": False, "schema": {"type": "string", "maxLength": 64},
                      "description": "Ключ идемпотентности: повтор запроса с тем же ключом вернёт уже созданную бронь, а не создаст новую"}


def build_container(settings: Settings, db: Database, app: ServiceApp, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.factory(EventCatalog, lambda: EventCatalog(app.client("event-service")))      # HTTP-клиент к соседу; в тестах подменяется
    c.singleton(BookingRepository).singleton(BookingService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    if s.internal_urls is None:
        s.internal_urls = base_urls(**{"event-service": "http://localhost:8003"})
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — booking-service", db=db, bus=bus,
                     description="Бронирования. Создание брони синхронно резервирует места в event-service (REST), "
                                 "а оплата идёт асинхронно через события (`booking.created` → payment-service → `payment.*`).")
    svc = build_container(s, db, app, overrides).resolve(BookingService)

    # ------------------------------------------------------------------ контроллеры событий (сага)
    @app.on_event("payment.succeeded")
    def on_payment_succeeded(tx: Tx, ev: Event) -> None:
        svc.on_payment_succeeded(tx, ev)

    @app.on_event("payment.failed")
    def on_payment_failed(tx: Tx, ev: Event) -> None:
        svc.on_payment_failed(tx, ev)

    @app.on_event("payment.refunded")
    def on_payment_refunded(tx: Tx, ev: Event) -> None:
        svc.on_payment_refunded(tx, ev)

    # ------------------------------------------------------------------ контроллеры REST
    @app.route("POST", "/api/bookings", summary="Создать бронь", tags=["bookings"], body=BookingIn, response=BookingOut, auth="user", success=201,
               headers=[IDEMPOTENCY_HEADER], responses={404: "Мероприятие не найдено", 409: "Нет мест / мероприятие недоступно",
                                                         503: "event-service недоступен"},
               description="1) проверяет мероприятие и резервирует места в event-service; 2) сохраняет бронь `pending` и событие "
                           "`booking.created` в одной транзакции; 3) оплата проходит асинхронно — статус меняется на `confirmed` или `cancelled`.")
    def create_booking(ctx: Ctx):
        key = (request.headers.get("Idempotency-Key") or "").strip() or None
        if key and len(key) > 64:
            raise ApiError("Idempotency-Key длиннее 64 символов", status=400, code="bad_request")
        booking, created = svc.create(ctx.user, ctx.body, key)
        return (booking, 201) if created else (booking, 200, {"Idempotent-Replay": "true"})

    @app.route("GET", "/api/bookings", summary="Мои брони (admin — любые)", tags=["bookings"], query=BookingsQuery, response=page_model(BookingOut), auth="user")
    def list_bookings(ctx: Ctx):
        items, total = svc.list_for(ctx.user, ctx.query)
        return page(items, total, ctx.query)

    @app.route("GET", "/api/bookings/{booking_id}", summary="Бронь по id", tags=["bookings"], response=BookingOut, auth="user", responses={404: "Не найдена"})
    def get_booking(ctx: Ctx, booking_id: str):
        return svc.get_visible(ctx.user, booking_id)

    @app.route("POST", "/api/bookings/{booking_id}/cancel", summary="Отменить бронь", tags=["bookings"], response=BookingOut, auth="user",
               responses={404: "Не найдена"},
               description="Идемпотентно. Публикует `booking.cancelled`: event-service вернёт места, payment-service вернёт деньги, если оплата прошла.")
    def cancel(ctx: Ctx, booking_id: str):
        return svc.cancel_by_user(ctx.user, booking_id)

    # ------------------------------------------------------------------ фоновая уборка «зависших» броней
    app.expire_pending = svc.expire_pending     # type: ignore[attr-defined]  # для тестов
    app.periodic("expire-pending-bookings", max(1.0, min(30.0, s.pending_ttl_s / 3)), svc.expire_pending)
    if start_background:
        app.start_background()
    return app
