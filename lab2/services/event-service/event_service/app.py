"""Controller + composition root event-service."""
from __future__ import annotations

from microkit.bootstrap import bootstrap
from microkit.bus import Bus, Event
from microkit.db import Database, Tx
from microkit.di import Container
from microkit.openapi import page_model
from microkit.schemas import page
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .repository import MIGRATIONS, EventRepository
from .schemas import EventIn, EventOut, EventsQuery, ReservationIn, ReservationOut
from .service import EventService


def build_container(settings: Settings, db: Database, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.singleton(EventRepository).singleton(EventService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — event-service", db=db, bus=bus,
                     description="Каталог мероприятий и резервирование мест. Публичные маршруты `/api/events*`, "
                                 "внутренние `/internal/*` доступны только другим сервисам (роль `service`) и не публикуются через gateway.")
    svc = build_container(s, db, overrides).resolve(EventService)

    @app.on_event("booking.cancelled")
    def on_booking_cancelled(tx: Tx, ev: Event) -> None:
        svc.on_booking_cancelled(tx, ev.payload)

    # ------------------------------------------------------------------ публичный каталог
    @app.route("GET", "/api/events", summary="Список мероприятий", tags=["events"], query=EventsQuery, response=page_model(EventOut), auth="public")
    def list_events(ctx: Ctx):
        items, total = svc.list_events(ctx.query)
        return page(items, total, ctx.query)

    @app.route("GET", "/api/events/{event_id}", summary="Мероприятие по id", tags=["events"], response=EventOut, auth="public", responses={404: "Не найдено"})
    def get_event(ctx: Ctx, event_id: str):
        return svc.get(event_id)

    # ------------------------------------------------------------------ управление (admin)
    @app.route("POST", "/api/events", summary="Создать мероприятие (admin)", tags=["events"], body=EventIn, response=EventOut, auth="admin", success=201)
    def create_event(ctx: Ctx):
        return svc.create(ctx.user, ctx.body), 201

    @app.route("PUT", "/api/events/{event_id}", summary="Изменить мероприятие (admin)", tags=["events"], body=EventIn, response=EventOut, auth="admin",
               responses={404: "Не найдено", 409: "Новая вместимость меньше числа уже занятых мест"})
    def update_event(ctx: Ctx, event_id: str):
        return svc.update(event_id, ctx.body)

    @app.route("DELETE", "/api/events/{event_id}", summary="Отменить мероприятие (admin)", tags=["events"], auth="admin", success=204,
               responses={404: "Не найдено", 409: "Есть активные брони"})
    def cancel_event(ctx: Ctx, event_id: str):
        svc.cancel(event_id)
        return None

    # ------------------------------------------------------------------ внутренний API (роль service)
    @app.route("POST", "/internal/events/{event_id}/reservations", summary="Зарезервировать места под бронь", tags=["internal"],
               body=ReservationIn, response=ReservationOut, auth="service", success=201, internal=True,
               responses={404: "Мероприятие не найдено", 409: "Не хватает мест / мероприятие недоступно"},
               description="Идемпотентно по `booking_id`: повторный вызов вернёт ту же резервацию (200). Уменьшение `available` — один атомарный UPDATE.")
    def reserve(ctx: Ctx, event_id: str):
        reservation, created = svc.reserve(event_id, ctx.body)
        return reservation, (201 if created else 200)

    @app.route("DELETE", "/internal/reservations/{booking_id}", summary="Освободить места брони (компенсация)", tags=["internal"],
               auth="service", success=204, internal=True)
    def release(ctx: Ctx, booking_id: str):
        svc.release_in_new_tx(booking_id)
        return None

    svc.seed_demo()
    if start_background:
        app.start_background()
    return app
