#!/usr/bin/env python3
"""Эксперимент: горизонтальное масштабирование потребителя событий (payment-service).

Что моделируется — ровно то, что делает `kubectl scale deployment payment-service --replicas=N`:
N независимых экземпляров payment-service подписаны на поток `evt:booking.created` в ОДНОЙ consumer group Redis Streams.
Redis раздаёт сообщения между экземплярами (competing consumers), каждое обрабатывается один раз.

Ограничение модели: экземпляры работают в одном процессе (потоки), поэтому ускоряется ожидание внешнего API (I/O), а не вычисления;
в Kubernetes каждая реплика — отдельный pod со своим CPU-лимитом. База у каждой реплики своя (см. комментарий в коде).

Платёжный провайдер имитирует задержку внешнего API (PAYMENT_LATENCY_MS, по умолчанию 100 мс). Создаём M броней через gateway
и меряем время, за которое все они станут confirmed, для N = 1..4. Нужен установленный redis-server (используется настоящий Redis).

    python experiments/scaling_experiment.py               # из папки lab3; lab2 должна лежать рядом (../lab2)
    python experiments/scaling_experiment.py --bookings 60 --latency-ms 150 --replicas 1 2 3 4
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

LAB2 = Path(__file__).resolve().parents[2] / "lab2"
if not LAB2.exists():
    sys.exit(f"Не найдена папка lab2 рядом с lab3: {LAB2}")
sys.path.insert(0, str(LAB2))

from tests.harness import SERVICE_NAMES, Stack, redis_available, wait_until  # noqa: E402


def run_once(replicas: int, bookings: int, latency_ms: int) -> dict:
    import payment_service.app as payment_app
    import payment_service.config as payment_cfg
    import payment_service.service as payment_svc

    handled: collections.Counter = collections.Counter()
    real_charge = payment_svc.charge

    def counting_charge(*a, **kw):                     # считаем, какой экземпляр (поток-потребитель) обработал платёж
        handled[threading.current_thread().name + str(threading.get_ident())] += 1
        return real_charge(*a, **kw)
    payment_svc.charge = counting_charge
    try:
        others = [n for n in SERVICE_NAMES if n != "payment-service"]
        with Stack("redis", services=others, rate_limit=100_000) as st:
            apps = []
            for i in range(replicas):                     # N реплик: одна consumer group Redis, разные потребители
                # SQLite блокирует на запись всю БД, а платёж выполняется внутри транзакции — общая SQLite-БД сериализовала бы
                # реплики и мерила бы не масштабирование, а блокировку файла. В Kubernetes реплики работают с одним PostgreSQL,
                # где блокировки построчные; здесь эту независимость моделируем отдельным файлом БД на реплику.
                s = payment_cfg.Settings(**st._common, service_name="payment-service", database_url=f"sqlite:///{st.tmp}/payment-service-{i}.db",
                                         max_amount_cents=10**9, latency_ms=latency_ms)
                from microkit.bus import RedisBus                  # шина с «боевыми» настройками, как в Kubernetes
                bus = RedisBus(st.redis_url, block_ms=200)
                st.buses.append(bus)
                apps.append(payment_app.create_app(s, bus=bus, start_background=True))
            admin = st.admin_token()
            starts = (datetime.now(timezone.utc) + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
            ev = st.call("POST", "/api/events", admin, json={"title": "Нагрузочный тест", "description": "", "venue": "V", "starts_at": starts,
                                                             "price_cents": 100, "currency": "USD", "capacity": bookings * 2}).json()
            user = st.user_token("load@example.com")
            t0 = time.perf_counter()
            for _ in range(bookings):
                r = st.call("POST", "/api/bookings", user, json={"event_id": ev["id"], "quantity": 1, "payment_token": "tok_visa"})
                assert r.status_code == 201, r.text
            created_s = time.perf_counter() - t0

            def confirmed() -> bool:
                page = st.call("GET", "/api/bookings", user, params={"status": "confirmed", "limit": 1}).json()
                return page["total"] == bookings
            wait_until(confirmed, timeout=120, interval=0.05, message="не все брони подтверждены")
            total_s = time.perf_counter() - t0
            for a in apps:
                a.stop_background()
        return {"replicas": replicas, "bookings": bookings, "latency_ms": latency_ms, "create_s": round(created_s, 2),
                "total_s": round(total_s, 2), "throughput_per_s": round(bookings / total_s, 1),
                "per_replica": sorted(handled.values(), reverse=True)}
    finally:
        payment_svc.charge = real_charge


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bookings", type=int, default=40)
    ap.add_argument("--latency-ms", type=int, default=100)
    ap.add_argument("--replicas", type=int, nargs="+", default=[1, 2, 3, 4])
    ap.add_argument("--out", default=str(Path(__file__).with_name("results.json")))
    a = ap.parse_args()
    if not redis_available():
        sys.exit("Нужен redis-server в PATH (эксперимент использует настоящий Redis Streams)")
    rows = []
    for n in a.replicas:
        r = run_once(n, a.bookings, a.latency_ms)
        rows.append(r)
        print(f"реплик={n}: {a.bookings} броней подтверждены за {r['total_s']:.2f} с "
              f"({r['throughput_per_s']} броней/с), распределение по репликам: {r['per_replica']}", flush=True)
    base = rows[0]["total_s"]
    for r in rows:
        r["speedup"] = round(base / r["total_s"], 2)
    Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nрезультаты: {a.out}")


if __name__ == "__main__":
    main()
