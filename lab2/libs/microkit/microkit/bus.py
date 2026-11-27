"""События между сервисами.

Надёжность («at-least-once» + идемпотентность) строится из четырёх частей:

1. **Transactional outbox** — сервис не публикует в брокер напрямую: `tx.emit()` кладёт событие в таблицу
   `outbox` в *той же* транзакции, что и изменение данных. Так нельзя получить «заказ сохранён, а событие
   потеряно» или наоборот.
2. **OutboxRelay** — фоновый поток читает неотправленные строки outbox и публикует их в брокер.
3. **Брокер** — Redis Streams (consumer groups: каждая группа = один сервис получает свою копию события;
   неподтверждённые сообщения возвращаются через XAUTOCLAIM; после N неудач — в dead-letter stream)
   либо InMemoryBus (тесты и режим «всё в одном процессе»).
4. **Idempotent inbox** — потребитель в одной транзакции записывает `event_id` в `inbox` и применяет
   изменения; повторная доставка того же события ничего не меняет.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .db import Database, DatabaseUnavailable, Tx
from .jsonlog import request_id_var, service_var
from .redis_client import RedisClient, RedisError, RedisUnavailable
from .util import utcnow_iso

log = logging.getLogger("microkit.bus")
DLQ_STREAM = "evt-dlq"


@dataclass
class Event:
    id: str
    type: str
    occurred_at: str
    producer: str
    request_id: str
    payload: dict[str, Any]

    @classmethod
    def from_json(cls, raw: str) -> "Event":
        d = json.loads(raw)
        return cls(d["id"], d["type"], d.get("occurred_at", ""), d.get("producer", "?"), d.get("request_id", "-"), d.get("payload", {}))


Handler = Callable[[Event], None]


class Bus:
    """Интерфейс брокера."""

    def publish_raw(self, event_type: str, body: str) -> None: ...
    def subscribe(self, group: str, types: list[str], handler: Handler, *, service: str) -> "Consumer": ...
    def ping(self) -> None: ...
    def close(self) -> None: ...


class Consumer:
    def start(self) -> None: ...
    def stop(self) -> None: ...


# ======================================================================= in-memory
class _MemConsumer(Consumer):
    def __init__(self, bus: "InMemoryBus", group: str, types: list[str], handler: Handler, service: str):
        self.bus, self.group, self.types, self.handler, self.service = bus, group, set(types), handler, service
        self.q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._t: threading.Thread | None = None

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name=f"mem-consumer-{self.group}", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        service_var.set(self.service)
        while not self._stop.is_set():
            try:
                body, attempt = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            ev = Event.from_json(body)
            request_id_var.set(ev.request_id or "-")
            try:
                self.handler(ev)
            except Exception:  # noqa: BLE001
                if attempt + 1 >= self.bus.max_attempts:
                    log.exception("событие отправлено в dead-letter", extra={"event_id": ev.id, "event_type": ev.type, "group": self.group})
                    self.bus.dead_letters.append((self.group, body))
                else:
                    log.warning("ошибка обработки события, повтор", extra={"event_id": ev.id, "attempt": attempt + 1})
                    time.sleep(self.bus.retry_delay_s)
                    self.q.put((body, attempt + 1))


class InMemoryBus(Bus):
    def __init__(self, max_attempts: int = 5, retry_delay_s: float = 0.05):
        self.max_attempts, self.retry_delay_s = max_attempts, retry_delay_s
        self._consumers: list[_MemConsumer] = []
        self.dead_letters: list[tuple[str, str]] = []
        self.published: list[Event] = []
        self._history: list[tuple[str, str]] = []            # (тип, тело): как «поток с начала» в Redis Streams
        self._groups: set[str] = set()
        self._lock = threading.Lock()
        self.available = True

    def publish_raw(self, event_type: str, body: str) -> None:
        if not self.available:
            raise RedisUnavailable("InMemoryBus отключён (имитация сбоя брокера)")
        with self._lock:
            self.published.append(Event.from_json(body))
            self._history.append((event_type, body))
            for c in self._consumers:
                if event_type in c.types:
                    c.q.put((body, 0))

    def subscribe(self, group: str, types: list[str], handler: Handler, *, service: str) -> Consumer:
        c = _MemConsumer(self, group, types, handler, service)
        with self._lock:
            if group not in self._groups:                     # новая группа читает поток с начала (как XGROUP CREATE ... 0 в Redis):
                self._groups.add(group)                       # сервис, запущенный позже других, не теряет события, опубликованные до него
                for event_type, body in self._history:
                    if event_type in types:
                        c.q.put((body, 0))
            self._consumers.append(c)
        return c

    def ping(self) -> None:
        if not self.available:
            raise RedisUnavailable("InMemoryBus отключён")

    def idle(self) -> bool:
        return all(c.q.empty() for c in self._consumers)

    def close(self) -> None:
        for c in self._consumers:
            c.stop()


# ======================================================================= Redis Streams
class _RedisConsumer(Consumer):
    def __init__(self, bus: "RedisBus", group: str, types: list[str], handler: Handler, service: str):
        self.bus, self.group, self.types, self.handler, self.service = bus, group, types, handler, service
        self.streams = [bus.stream(t) for t in types]
        self.name = f"{service}-{socket.gethostname()}-{os.getpid()}-{id(self) % 10000}"
        self._stop = threading.Event()
        self._t: threading.Thread | None = None
        self._failures: dict[str, int] = {}

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name=f"redis-consumer-{self.group}", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._stop.set()

    def _handle(self, stream: str, mid: str, fields: dict[str, str]) -> None:
        r = self.bus.redis
        try:
            ev = Event.from_json(fields["data"])
        except (KeyError, ValueError):
            log.error("нечитаемое сообщение, в dead-letter", extra={"stream": stream, "message_id": mid})
            r.xadd(DLQ_STREAM, {"group": self.group, "stream": stream, "data": fields.get("data", ""), "error": "unparseable"})
            r.xack(stream, self.group, mid)
            return
        token = request_id_var.set(ev.request_id or "-")
        try:
            self.handler(ev)
            r.xack(stream, self.group, mid)
            self._failures.pop(mid, None)
        except Exception as e:  # noqa: BLE001
            n = self._failures.get(mid, 0) + 1
            self._failures[mid] = n
            if n >= self.bus.max_attempts:
                log.exception("событие отправлено в dead-letter", extra={"event_id": ev.id, "event_type": ev.type, "group": self.group})
                r.xadd(DLQ_STREAM, {"group": self.group, "stream": stream, "data": fields["data"], "error": f"{type(e).__name__}: {e}"[:500]})
                r.xack(stream, self.group, mid)
                self._failures.pop(mid, None)
            else:
                log.warning("ошибка обработки события, будет повтор", extra={"event_id": ev.id, "attempt": n, "error": f"{type(e).__name__}: {e}"[:200]})
        finally:
            request_id_var.reset(token)

    def _run(self) -> None:
        service_var.set(self.service)
        r = self.bus.redis
        ready = False
        last_claim = 0.0
        while not self._stop.is_set():
            try:
                if not ready:
                    for s in self.streams:
                        r.xgroup_create(s, self.group, "0")
                    ready = True
                for s, mid, f in r.xreadgroup(self.group, self.name, self.streams, count=self.bus.read_count, block_ms=self.bus.block_ms):
                    self._handle(s, mid, f)
                if time.monotonic() - last_claim >= self.bus.claim_interval_s:
                    last_claim = time.monotonic()
                    for s in self.streams:
                        for s2, mid, f in r.xautoclaim(s, self.group, self.name, self.bus.retry_idle_ms, count=10):
                            self._handle(s2, mid, f)
            except (RedisUnavailable, RedisError, OSError) as e:
                ready = False
                log.warning("Redis недоступен для потребителя, повтор через 1 с", extra={"error": str(e)[:200], "group": self.group})
                self._stop.wait(1.0)


class RedisBus(Bus):
    def __init__(self, url: str, *, stream_prefix: str = "evt:", maxlen: int = 10000, max_attempts: int = 5,
                 retry_idle_ms: int = 15000, claim_interval_s: float = 1.0, block_ms: int = 500, read_count: int = 5):
        # read_count × (время обработки события) должно быть меньше retry_idle_ms: иначе пока реплика обрабатывает
        # свою пачку, другая реплика сочтёт сообщения «зависшими», заберёт их (XAUTOCLAIM) и обработает повторно.
        # Повтор безопасен (inbox), но это лишняя работа — поэтому пачки небольшие, а порог простоя с запасом.
        self.read_count = read_count
        self.redis = RedisClient(url)
        self.prefix, self.maxlen, self.max_attempts = stream_prefix, maxlen, max_attempts
        self.retry_idle_ms, self.claim_interval_s, self.block_ms = retry_idle_ms, claim_interval_s, block_ms
        self._consumers: list[_RedisConsumer] = []

    def stream(self, event_type: str) -> str:
        return f"{self.prefix}{event_type}"

    def publish_raw(self, event_type: str, body: str) -> None:
        self.redis.xadd(self.stream(event_type), {"data": body}, maxlen=self.maxlen)

    def subscribe(self, group: str, types: list[str], handler: Handler, *, service: str) -> Consumer:
        c = _RedisConsumer(self, group, types, handler, service)
        self._consumers.append(c)
        return c

    def ping(self) -> None:
        self.redis.ping()

    def close(self) -> None:
        for c in self._consumers:
            c.stop()
        self.redis.close()


def make_bus(redis_url: str) -> Bus | None:
    return RedisBus(redis_url) if redis_url else None


# ======================================================================= outbox relay
class OutboxRelay:
    """Фоновая отправка накопленных в outbox событий в брокер (порядок — по времени создания)."""

    def __init__(self, db: Database, bus: Bus, *, service: str, interval_s: float = 0.2, batch: int = 50):
        self.db, self.bus, self.service, self.interval_s, self.batch = db, bus, service, interval_s, batch
        self._stop = threading.Event()
        self._t: threading.Thread | None = None
        self._ticks = 0

    def flush_once(self) -> int:
        """Отправляет пачку неотправленных событий.

        Строки «забираются» в транзакции: в PostgreSQL — `FOR UPDATE SKIP LOCKED`, поэтому несколько реплик сервиса
        (Kubernetes) отправляют разные строки и не дублируют друг друга; в SQLite запись в БД и так сериализована.
        Если брокер упал посреди пачки — транзакция откатывается и строки уйдут повторно (at-least-once, дубли отсекает inbox).
        """
        if not self.db.one("SELECT 1 AS x FROM outbox WHERE published_at IS NULL LIMIT 1"):
            return 0                                          # дешёвая проверка без блокировки: обычно outbox пуст
        lock = " FOR UPDATE SKIP LOCKED" if self.db.dialect == "postgresql" else ""
        sent = 0
        with self.db.transaction() as tx:
            rows = tx.all(f"SELECT id, event_type, body FROM outbox WHERE published_at IS NULL ORDER BY created_at, id LIMIT ?{lock}", (self.batch,))
            now = utcnow_iso()
            for row in rows:
                self.bus.publish_raw(row["event_type"], row["body"])      # при сбое брокера — исключение и откат
                tx.execute("UPDATE outbox SET published_at = ? WHERE id = ?", (now, row["id"]))
                sent += 1
        return sent

    def start(self) -> None:
        self._t = threading.Thread(target=self._run, name=f"outbox-relay-{self.service}", daemon=True)
        self._t.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        service_var.set(self.service)
        while not self._stop.is_set():
            try:
                n = self.flush_once()
                self._ticks += 1
                if self._ticks % 5000 == 0:
                    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 86400))
                    self.db.execute("DELETE FROM outbox WHERE published_at IS NOT NULL AND published_at < ?", (cutoff,))
                if n == self.batch:
                    continue
            except (RedisUnavailable, RedisError, DatabaseUnavailable, OSError) as e:
                log.warning("не удалось отправить события из outbox, повтор", extra={"error": str(e)[:200]})
                self._stop.wait(1.0)
                continue
            except Exception:  # noqa: BLE001
                log.exception("непредвиденная ошибка outbox relay")
                self._stop.wait(1.0)
                continue
            self._stop.wait(self.interval_s)


# ======================================================================= inbox (идемпотентный потребитель)
def idempotent(db: Database, group: str, fn: Callable[[Tx, Event], None]) -> Handler:
    """Оборачивает обработчик: запись в inbox и бизнес-изменения — в одной транзакции."""

    def handler(ev: Event) -> None:
        with db.transaction() as tx:
            inserted = tx.execute("INSERT INTO inbox (event_id, consumer, processed_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                                  (ev.id, group, utcnow_iso()))
            if not inserted:
                log.info("повторная доставка события пропущена", extra={"event_id": ev.id, "event_type": ev.type})
                return
            fn(tx, ev)
            log.info("событие обработано", extra={"event_id": ev.id, "event_type": ev.type, "producer": ev.producer})

    return handler
