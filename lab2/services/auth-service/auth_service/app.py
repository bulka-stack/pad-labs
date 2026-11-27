"""Controller + composition root auth-service (маршруты тонкие: запрос → AuthService → DTO)."""
from __future__ import annotations

from microkit.bootstrap import bootstrap
from microkit.bus import Bus
from microkit.db import Database
from microkit.di import Container
from microkit.web import Ctx, ServiceApp

from .config import Settings
from .repository import MIGRATIONS, UserRepository
from .schemas import LoginIn, RegisterIn, TokenOut, UserOut
from .service import AuthService


def build_container(settings: Settings, db: Database, overrides: dict | None = None) -> Container:
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.singleton(UserRepository).singleton(AuthService)
    return c


def create_app(settings: Settings | None = None, *, db: Database | None = None, bus: Bus | None = None,
               wait_for_db: float = 0, start_background: bool = False, overrides: dict | None = None) -> ServiceApp:
    s = settings or Settings.from_env()
    db, bus = bootstrap(s, MIGRATIONS, db=db, bus=bus, wait_for_db=wait_for_db)
    app = ServiceApp(s, title="EventHub — auth-service", db=db, bus=bus,
                     description="Регистрация и вход пользователей, выпуск JWT (HS256).")
    svc = build_container(s, db, overrides).resolve(AuthService)

    @app.route("POST", "/api/auth/register", summary="Регистрация пользователя", tags=["auth"], body=RegisterIn, response=UserOut,
               responses={409: "Email уже зарегистрирован"}, auth="public", success=201,
               description="Создаёт пользователя с ролью `user` и публикует событие `user.registered` "
                           "(user-service создаст профиль, notification-service отправит приветствие).")
    def register(ctx: Ctx):
        b: RegisterIn = ctx.body
        return svc.register(b.email, b.password, b.full_name), 201

    @app.route("POST", "/api/auth/login", summary="Вход: получить JWT", tags=["auth"], body=LoginIn, response=TokenOut,
               responses={401: "Неверный email или пароль"}, auth="public")
    def login(ctx: Ctx):
        b: LoginIn = ctx.body
        return svc.login(b.email, b.password)

    @app.route("GET", "/api/auth/me", summary="Кто я: данные учётной записи по токену", tags=["auth"], response=UserOut, auth="user")
    def me(ctx: Ctx):
        return svc.me(ctx.user.sub)

    svc.seed_admin()
    if start_background:
        app.start_background()
    return app
