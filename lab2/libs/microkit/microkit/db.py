"""Доступ к БД: SQLite (разработка, тесты) или PostgreSQL (docker-compose) за одним интерфейсом.

SQL пишется один раз в переносимом виде: плейсхолдеры `?`, типы TEXT/INTEGER, идентификаторы — UUID-строки
из приложения, время — ISO-строки UTC, деньги — целые «центы». Конкурентные изменения делаются условным
UPDATE ... WHERE (атомарно в обеих СУБД), а не «прочитал-проверил-записал».

Здесь же — таблицы transactional outbox / inbox (см. bus.py) и версионные миграции схемы.
"""
from __future__ import annotations

import json
import logging
import queue
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Protocol, Sequence
from urllib.parse import urlparse

from .jsonlog import request_id_var
from .util import new_id, utcnow_iso

log = logging.getLogger("microkit.db")


class IntegrityViolation(Exception):
    """Нарушено ограничение уникальности/целостности."""


class DatabaseUnavailable(Exception):
    """БД недоступна или запрос не удалось выполнить из-за инфраструктуры (не из-за данных)."""


KIT_MIGRATIONS: list[tuple[int, list[str]]] = [
    (0, [
        "CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, event_type TEXT NOT NULL, body TEXT NOT NULL,"
        " created_at TEXT NOT NULL, published_at TEXT)",
        "CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (published_at, created_at)",
        "CREATE TABLE IF NOT EXISTS inbox (event_id TEXT NOT NULL, consumer TEXT NOT NULL, processed_at TEXT NOT NULL,"
        " PRIMARY KEY (event_id, consumer))",
    ]),
]


class Executor(Protocol):
    """Что умеют и `Database` (одиночный запрос), и `Tx` (запрос внутри транзакции): репозитории принимают любой из них."""

    def one(self, sql: str, params: Sequence[Any] = ...) -> dict[str, Any] | None: ...
    def all(self, sql: str, params: Sequence[Any] = ...) -> list[dict[str, Any]]: ...
    def execute(self, sql: str, params: Sequence[Any] = ...) -> int: ...


class Tx:
    """Одна транзакция. Все изменения и записи в outbox фиксируются вместе или не фиксируются вовсе."""

    def __init__(self, conn: Any, dialect: str, producer: str):
        self._c, self.dialect, self.producer = conn, dialect, producer

    def _sql(self, sql: str) -> str:
        return sql.replace("%", "%%").replace("?", "%s") if self.dialect == "postgresql" else sql

    def _run(self, sql: str, params: Sequence[Any]):
        try:
            cur = self._c.cursor() if self.dialect == "postgresql" else self._c
            return cur.execute(self._sql(sql), tuple(params))
        except Exception as e:  # noqa: BLE001 — переводим ошибки драйверов в наши
            raise _translate(e) from e

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        return self._run(sql, params).rowcount

    def one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        row = self._run(sql, params).fetchone()
        return dict(row) if row is not None else None

    def all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self._run(sql, params).fetchall()]

    def emit(self, event_type: str, payload: dict[str, Any]) -> str:
        """Кладёт событие в outbox в этой же транзакции; в брокер его отправит relay."""
        event_id = new_id()
        body = json.dumps({
            "id": event_id, "type": event_type, "occurred_at": utcnow_iso(), "producer": self.producer,
            "request_id": request_id_var.get(), "payload": payload,
        }, ensure_ascii=False)
        self.execute("INSERT INTO outbox (id, event_type, body, created_at) VALUES (?, ?, ?, ?)",
                     (event_id, event_type, body, utcnow_iso()))
        return event_id


def _translate(e: Exception) -> Exception:
    name = type(e).__name__
    mod = type(e).__module__
    if isinstance(e, sqlite3.IntegrityError) or (mod.startswith("psycopg") and name in ("UniqueViolation", "IntegrityError", "ForeignKeyViolation", "CheckViolation", "NotNullViolation")):
        return IntegrityViolation(str(e))
    if isinstance(e, (sqlite3.OperationalError, sqlite3.DatabaseError)) or mod.startswith("psycopg"):
        return DatabaseUnavailable(f"{name}: {e}")
    return e


class Database:
    def __init__(self, url: str, *, service: str = "service", pool_size: int = 5):
        self.url, self.service, self.pool_size = url, service, pool_size
        p = urlparse(url)
        if p.scheme == "sqlite":
            self.dialect = "sqlite"
            raw = url[len("sqlite:///"):] if url.startswith("sqlite:///") else p.path
            self._path = raw
            if raw != ":memory:":
                Path(raw).parent.mkdir(parents=True, exist_ok=True)
        elif p.scheme in ("postgresql", "postgres"):
            self.dialect = "postgresql"
            self._pool: queue.LifoQueue = queue.LifoQueue(maxsize=pool_size)
        else:
            raise ValueError(f"Неподдерживаемый DATABASE_URL: {p.scheme!r}")

    # ----------------------------------------------------------- соединения
    def _connect(self):
        try:
            if self.dialect == "sqlite":
                conn = sqlite3.connect(self._path, timeout=10, isolation_level=None, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA busy_timeout=10000")
                return conn
            import psycopg  # импорт здесь: для SQLite-разработки драйвер PostgreSQL не нужен
            from psycopg.rows import dict_row
            return psycopg.connect(self.url, autocommit=True, row_factory=dict_row, connect_timeout=5)
        except Exception as e:  # noqa: BLE001
            raise DatabaseUnavailable(f"Не удалось подключиться к БД: {type(e).__name__}: {e}") from e

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        if self.dialect == "sqlite":
            conn = self._connect()
            try:
                yield conn
            finally:
                conn.close()
            return
        try:
            conn = self._pool.get_nowait()
        except queue.Empty:
            conn = self._connect()
        broken = False
        try:
            yield conn
        except DatabaseUnavailable:
            broken = True
            raise
        finally:
            if broken or getattr(conn, "closed", False):
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            else:
                try:
                    self._pool.put_nowait(conn)
                except queue.Full:
                    conn.close()

    @contextmanager
    def transaction(self) -> Iterator[Tx]:
        with self._conn() as conn:
            tx = Tx(conn, self.dialect, self.service)
            try:
                if self.dialect == "sqlite":
                    conn.execute("BEGIN IMMEDIATE")
                else:
                    conn.execute("BEGIN")
            except Exception as e:  # noqa: BLE001
                raise _translate(e) from e
            try:
                yield tx
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                raise
            else:
                try:
                    conn.execute("COMMIT")
                except Exception as e:  # noqa: BLE001
                    raise _translate(e) from e

    # ----------------------------------------------------------- удобные однострочники
    def one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self.transaction() as tx:
            return tx.one(sql, params)

    def all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self.transaction() as tx:
            return tx.all(sql, params)

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.transaction() as tx:
            return tx.execute(sql, params)

    def ping(self) -> None:
        with self.transaction() as tx:
            tx.one("SELECT 1 AS ok")

    # ----------------------------------------------------------- миграции
    def migrate(self, migrations: Sequence[tuple[int, Sequence[str]]]) -> None:
        """Применяет недостающие миграции по возрастанию версии (версия 0 — таблицы outbox/inbox)."""
        # Несколько реплик сервиса (Kubernetes) стартуют одновременно: в PostgreSQL миграции выполняются под
        # транзакционной advisory-блокировкой — вторая реплика ждёт первую и видит уже применённые версии.
        # В SQLite то же обеспечивает BEGIN IMMEDIATE (запись в БД сериализуется).
        lock = "SELECT pg_advisory_xact_lock(727274)" if self.dialect == "postgresql" else None
        with self.transaction() as tx:
            if lock:
                tx.one(lock)
            tx.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        for version, stmts in sorted([*KIT_MIGRATIONS, *migrations], key=lambda m: m[0]):
            with self.transaction() as tx:
                if lock:
                    tx.one(lock)
                if tx.one("SELECT version FROM schema_migrations WHERE version = ?", (version,)):
                    continue
                for s in stmts:
                    tx.execute(s)
                tx.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, utcnow_iso()))
                log.info("применена миграция схемы", extra={"version": version})

    def wait_until_ready(self, timeout_s: float = 60.0, interval_s: float = 1.0) -> None:
        """При старте контейнеров БД может подняться позже сервиса — ждём, а не падаем."""
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                self.ping()
                return
            except DatabaseUnavailable as e:
                if time.monotonic() >= deadline:
                    raise
                log.warning("БД ещё недоступна, повтор через %.0f с", interval_s, extra={"error": str(e)[:200]})
                time.sleep(interval_s)

    def close(self) -> None:
        if self.dialect == "postgresql":
            while True:
                try:
                    self._pool.get_nowait().close()
                except queue.Empty:
                    break
                except Exception:  # noqa: BLE001
                    pass
