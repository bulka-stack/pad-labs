"""Controller + composition root notification-service."""
from __future__ import annotations

from microkit.bootstrap import bootstrap
from microkit.bus import Bus
from microkit.db import Database
from microkit.di import Container
from microkit.openapi import page_model
from microkit.schemas import page
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .repository import MIGRATIONS, NotificationRepository
from .schemas import NotificationOut, NotificationsQuery
from .sender import LogEmailSender, Sender
from .service import NotificationService


def build_container(settings: Settings, db: Database, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.singleton(Sender, LogEmailSender)            # канал доставки подменяется здесь (или в тестах через overrides)
    c.singleton(NotificationRepository).singleton(NotificationService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — notification-service", db=db, bus=bus,
                     description="Уведомления. Подписан на события всех остальных сервисов; адрес получателя берёт из собственной "
                                 "копии данных о пользователях (заполняется событиями `user.*`), поэтому не вызывает user-service.")
    svc = build_container(s, db, overrides).resolve(NotificationService)

    # ---- контроллеры событий (по одному на тип события)
    handlers = {
        "user.registered": svc.on_user_registered, "user.profile_updated": svc.on_profile_updated,
        "booking.created": svc.on_booking_created, "booking.confirmed": svc.on_booking_confirmed,
        "payment.failed": svc.on_payment_failed, "booking.cancelled": svc.on_booking_cancelled, "payment.refunded": svc.on_payment_refunded,
    }
    for event_type, handler in handlers.items():
        app.on_event(event_type)(lambda tx, ev, h=handler: h(tx, ev))

    # ---- контроллеры REST
    @app.route("GET", "/api/notifications", summary="Мои уведомления (admin — любые)", tags=["notifications"], query=NotificationsQuery,
               response=page_model(NotificationOut), auth="user")
    def list_notifications(ctx: Ctx):
        items, total = svc.list_for(ctx.user, ctx.query)
        return page(items, total, ctx.query)

    @app.route("POST", "/api/notifications/{notification_id}/read", summary="Отметить прочитанным", tags=["notifications"],
               response=NotificationOut, auth="user", responses={404: "Не найдено"})
    def mark_read(ctx: Ctx, notification_id: str):
        return svc.mark_read(ctx.user, notification_id)

    if start_background:
        app.start_background()
    return app
