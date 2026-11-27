"""Controller + composition root user-service."""
from __future__ import annotations

from microkit.bootstrap import bootstrap
from microkit.bus import Bus, Event
from microkit.db import Database, Tx
from microkit.di import Container
from microkit.openapi import page_model
from microkit.schemas import page
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .repository import MIGRATIONS, ProfileRepository
from .schemas import ProfileOut, ProfilePatch, UsersQuery
from .service import ProfileService


def build_container(settings: Settings, db: Database, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.singleton(ProfileRepository).singleton(ProfileService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — user-service", db=db, bus=bus,
                     description="Профили пользователей. Создаются по событию `user.registered` (eventual consistency).")
    svc = build_container(s, db, overrides).resolve(ProfileService)

    @app.on_event("user.registered")
    def on_registered(tx: Tx, ev: Event) -> None:
        svc.create_from_registration(tx, ev.payload)

    @app.route("GET", "/api/users/me", summary="Мой профиль", tags=["users"], response=ProfileOut, auth="user",
               responses={404: "Профиль ещё не создан (событие регистрации обрабатывается)"})
    def my_profile(ctx: Ctx):
        return svc.get_own(ctx.user.sub)

    @app.route("PATCH", "/api/users/me", summary="Изменить свой профиль", tags=["users"], body=ProfilePatch, response=ProfileOut, auth="user",
               responses={404: "Профиль не найден"})
    def patch_me(ctx: Ctx):
        return svc.update_own(ctx.user.sub, ctx.body)

    @app.route("GET", "/api/users/{user_id}", summary="Профиль пользователя (свой или любой — для admin)", tags=["users"],
               response=ProfileOut, auth="user", responses={404: "Не найден"})
    def get_user(ctx: Ctx, user_id: str):
        return svc.get_for(ctx.user, user_id)

    @app.route("GET", "/api/users", summary="Список пользователей (только admin)", tags=["users"], query=UsersQuery,
               response=page_model(ProfileOut), auth="admin")
    def list_users(ctx: Ctx):
        items, total = svc.list_users(ctx.query)
        return page(items, total, ctx.query)

    if start_background:
        app.start_background()
    return app
