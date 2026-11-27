#!/usr/bin/env python3
"""Запуск всей системы БЕЗ Docker одним процессом (для разработки и быстрой демонстрации).

Каждый сервис — отдельный HTTP-сервер на своём порту со своей SQLite-БД (папка ./data), общаются они по HTTP,
как и в Docker. Отличие от docker compose: один процесс и (по умолчанию) брокер в памяти.
Для настоящего Redis Streams:  python scripts/run_local.py --redis redis://127.0.0.1:6379/0

    pip install -r requirements-dev.txt
    python scripts/run_local.py          # UI: http://localhost:3000, gateway: http://localhost:8000/docs
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in [ROOT / "libs" / "microkit", ROOT / "gateway", *sorted((ROOT / "services").glob("*"))]:
    sys.path.insert(0, str(p))

from werkzeug.serving import make_server  # noqa: E402

from microkit.bus import InMemoryBus, make_bus  # noqa: E402

UI_PORT = 3000
PORTS = {"gateway": 8000, "auth-service": 8001, "user-service": 8002, "event-service": 8003,
         "booking-service": 8004, "payment-service": 8005, "notification-service": 8006}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--redis", default="", help="URL Redis (иначе брокер в памяти процесса)")
    ap.add_argument("--data-dir", default=str(ROOT / "data"), help="где хранить SQLite-файлы")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-ui", action="store_true", help="не запускать веб-интерфейс на :3000")
    a = ap.parse_args()

    import auth_service.app as auth_app, auth_service.config as auth_cfg
    import user_service.app as user_app, user_service.config as user_cfg
    import event_service.app as event_app, event_service.config as event_cfg
    import booking_service.app as booking_app, booking_service.config as booking_cfg
    import payment_service.app as payment_app, payment_service.config as payment_cfg
    import notification_service.app as notif_app, notification_service.config as notif_cfg
    import gateway_app.app as gw_app, gateway_app.config as gw_cfg

    secret = os.environ.get("JWT_SECRET", "local-dev-secret-local-dev-secret-0123456789")
    urls = {n: f"http://127.0.0.1:{p}" for n, p in PORTS.items()}
    shared = InMemoryBus() if not a.redis else None
    bus = lambda: shared if shared is not None else make_bus(a.redis)  # noqa: E731  (в Redis у каждого сервиса своё подключение)
    base = lambda n: dict(service_name=n, jwt_secret=secret, log_level=a.log_level, redis_url=a.redis,  # noqa: E731
                          database_url=f"sqlite:///{Path(a.data_dir) / (n + '.db')}", port=PORTS[n])
    admin_email = os.environ.get("ADMIN_EMAIL", "admin@eventhub.local")
    admin_password = os.environ.get("ADMIN_PASSWORD", "Admin123!")

    apps = {
        "auth-service": auth_app.create_app(auth_cfg.Settings(**base("auth-service"), admin_email=admin_email, admin_password=admin_password), bus=bus(), start_background=True),
        "user-service": user_app.create_app(user_cfg.Settings(**base("user-service")), bus=bus(), start_background=True),
        "event-service": event_app.create_app(event_cfg.Settings(**base("event-service"), seed_demo_data=True), bus=bus(), start_background=True),
        "booking-service": booking_app.create_app(booking_cfg.Settings(**base("booking-service"), internal_urls={"event-service": urls["event-service"]}), bus=bus(), start_background=True),
        "payment-service": payment_app.create_app(payment_cfg.Settings(**base("payment-service")), bus=bus(), start_background=True),
        "notification-service": notif_app.create_app(notif_cfg.Settings(**base("notification-service")), bus=bus(), start_background=True),
    }
    apps["gateway"] = gw_app.create_app(gw_cfg.Settings(**base("gateway"), internal_urls={n: urls[n] for n in PORTS if n != "gateway"},
                                                        cors_origins=f"http://localhost:{UI_PORT},http://127.0.0.1:{UI_PORT}"))

    servers = []
    for name, app in apps.items():
        srv = make_server(a.host, PORTS[name], app.flask, threaded=True)
        threading.Thread(target=srv.serve_forever, name=f"srv-{name}", daemon=True).start()
        servers.append(srv)
    if not a.no_ui:                                  # статический фронтенд (в Docker его отдаёт nginx)
        from functools import partial
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *args):      # не засоряем вывод логами статики
                pass
        ui = ThreadingHTTPServer((a.host, UI_PORT), partial(Quiet, directory=str(ROOT / "frontend" / "public")))
        threading.Thread(target=ui.serve_forever, name="srv-ui", daemon=True).start()
        servers.append(ui)
    print(f"\nEventHub запущен (брокер: {'Redis ' + a.redis if a.redis else 'в памяти'}).")
    if not a.no_ui:
        print(f"  Веб-интерфейс (UI)   : http://localhost:{UI_PORT}")
    print(f"  Gateway / Swagger UI : http://localhost:{PORTS['gateway']}/docs")
    print(f"  Администратор        : {admin_email} / {admin_password}")
    print("  Остановить           : Ctrl+C\n")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nОстанавливаю…")
        for app in apps.values():
            app.stop_background()
        for srv in servers:
            srv.shutdown()


if __name__ == "__main__":
    main()
