"""Controller + composition root payment-service.

* Контроллеры (функции маршрутов) только разбирают запрос, вызывают `PaymentService` и возвращают DTO.
* `build_container()` — единственное место, где решается, какие реализации использовать (DI).
"""
from __future__ import annotations

from microkit.bootstrap import bootstrap
from microkit.bus import Bus, Event
from microkit.db import Database, Tx
from microkit.di import Container
from microkit.openapi import page_model
from microkit.schemas import page
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .repository import MIGRATIONS, PaymentRepository
from .schemas import PaymentOut, PaymentsQuery
from .service import PaymentService


def build_container(settings: Settings, db: Database, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.singleton(PaymentRepository).singleton(PaymentService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — payment-service", db=db, bus=bus,
                     description="Платежи. Работает только через события: списывает деньги по `booking.created`, "
                                 "возвращает по `booking.cancelled`. REST — только чтение.")
    svc = build_container(s, db, overrides).resolve(PaymentService)

    # ---- контроллеры событий
    @app.on_event("booking.created")
    def on_booking_created(tx: Tx, ev: Event) -> None:
        svc.charge_for_booking(tx, ev.payload)

    @app.on_event("booking.cancelled")
    def on_booking_cancelled(tx: Tx, ev: Event) -> None:
        svc.refund_for_cancelled_booking(tx, ev.payload)

    # ---- контроллеры REST
    @app.route("GET", "/api/payments", summary="Мои платежи (admin — любые)", tags=["payments"], query=PaymentsQuery, response=page_model(PaymentOut), auth="user")
    def list_payments(ctx: Ctx):
        items, total = svc.list_payments(ctx.user, ctx.query)
        return page(items, total, ctx.query)

    @app.route("GET", "/api/payments/by-booking/{booking_id}", summary="Платёж по id брони", tags=["payments"], response=PaymentOut, auth="user",
               responses={404: "Платежа нет (ещё не создан или чужая бронь)"})
    def by_booking(ctx: Ctx, booking_id: str):
        return svc.get_for_booking(ctx.user, booking_id)

    @app.route("GET", "/api/payments/{payment_id}", summary="Платёж по id", tags=["payments"], response=PaymentOut, auth="user", responses={404: "Не найден"})
    def get_payment(ctx: Ctx, payment_id: str):
        return svc.get(ctx.user, payment_id)

    if start_background:
        app.start_background()
    return app
