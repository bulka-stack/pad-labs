"""Минимальный клиент Redis (протокол RESP2) без внешних зависимостей.

Нужен только для Redis Streams (события между сервисами) и счётчиков rate limiting, поэтому реализованы
лишь используемые команды. Клиент проверен на настоящем redis-server (tests/test_redis_bus.py).
Потокобезопасен: каждое обращение берёт своё соединение из пула.
"""
from __future__ import annotations

import socket
import threading
from typing import Any
from urllib.parse import unquote, urlparse


class RedisError(Exception):
    """Redis вернул ошибку команды (например, BUSYGROUP)."""


class RedisUnavailable(Exception):
    """Нет соединения с Redis."""


class _Conn:
    def __init__(self, host: str, port: int, timeout: float):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.buf = b""

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, args: tuple[Any, ...]) -> None:
        parts = [b"*%d\r\n" % len(args)]
        for a in args:
            b = a if isinstance(a, bytes) else str(a).encode("utf-8")
            parts.append(b"$%d\r\n%s\r\n" % (len(b), b))
        self.sock.sendall(b"".join(parts))

    def _line(self) -> bytes:
        while b"\r\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("соединение закрыто Redis")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\r\n", 1)
        return line

    def _exact(self, n: int) -> bytes:
        while len(self.buf) < n + 2:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("соединение закрыто Redis")
            self.buf += chunk
        data, self.buf = self.buf[:n], self.buf[n + 2:]
        return data

    def read(self) -> Any:
        line = self._line()
        kind, rest = line[:1], line[1:]
        if kind == b"+":
            return rest.decode()
        if kind == b"-":
            return RedisError(rest.decode())
        if kind == b":":
            return int(rest)
        if kind == b"$":
            n = int(rest)
            return None if n < 0 else self._exact(n).decode("utf-8")
        if kind == b"*":
            n = int(rest)
            return None if n < 0 else [self.read() for _ in range(n)]
        raise RedisError(f"неизвестный тип ответа RESP: {line!r}")


class RedisClient:
    def __init__(self, url: str, *, timeout: float = 5.0, pool_size: int = 16):
        p = urlparse(url)
        if p.scheme != "redis":
            raise ValueError("REDIS_URL должен иметь вид redis://host:port/db")
        self.host, self.port = p.hostname or "localhost", p.port or 6379
        self.password = unquote(p.password) if p.password else None
        self.db = int(p.path.lstrip("/") or 0)
        self.timeout, self._pool, self._lock, self._max = timeout, [], threading.Lock(), pool_size

    def _acquire(self) -> _Conn:
        with self._lock:
            if self._pool:
                return self._pool.pop()
        try:
            c = _Conn(self.host, self.port, self.timeout)
            if self.password:
                c.send(("AUTH", self.password)); self._check(c.read())
            if self.db:
                c.send(("SELECT", self.db)); self._check(c.read())
            return c
        except OSError as e:
            raise RedisUnavailable(f"Redis {self.host}:{self.port} недоступен: {e}") from e

    @staticmethod
    def _check(reply: Any) -> Any:
        if isinstance(reply, RedisError):
            raise reply
        return reply

    def execute(self, *args: Any, timeout: float | None = None) -> Any:
        c = self._acquire()
        ok = False
        try:
            if timeout is not None:
                c.sock.settimeout(timeout)
            c.send(args)
            reply = c.read()
            ok = True
        except (OSError, ConnectionError) as e:
            raise RedisUnavailable(f"Ошибка связи с Redis: {e}") from e
        finally:
            if ok:
                if timeout is not None:
                    c.sock.settimeout(self.timeout)
                with self._lock:
                    if len(self._pool) < self._max:
                        self._pool.append(c)
                        c = None  # type: ignore[assignment]
            if c is not None:
                c.close()
        return self._check(reply)

    def close(self) -> None:
        with self._lock:
            for c in self._pool:
                c.close()
            self._pool.clear()

    # ------------------------------------------------------------- команды
    def ping(self) -> bool:
        return self.execute("PING") == "PONG"

    def incr(self, key: str) -> int:
        return self.execute("INCR", key)

    def expire(self, key: str, seconds: int) -> int:
        return self.execute("EXPIRE", key, seconds)

    def ttl(self, key: str) -> int:
        return self.execute("TTL", key)

    def xadd(self, stream: str, fields: dict[str, str], maxlen: int | None = None) -> str:
        args: list[Any] = ["XADD", stream]
        if maxlen:
            args += ["MAXLEN", "~", maxlen]
        args.append("*")
        for k, v in fields.items():
            args += [k, v]
        return self.execute(*args)

    def xgroup_create(self, stream: str, group: str, start_id: str = "0") -> None:
        try:
            self.execute("XGROUP", "CREATE", stream, group, start_id, "MKSTREAM")
        except RedisError as e:
            if not str(e).startswith("BUSYGROUP"):
                raise

    def xreadgroup(self, group: str, consumer: str, streams: list[str], *, count: int = 10, block_ms: int = 1000
                   ) -> list[tuple[str, str, dict[str, str]]]:
        """-> [(stream, message_id, {field: value})]"""
        reply = self.execute("XREADGROUP", "GROUP", group, consumer, "COUNT", count, "BLOCK", block_ms,
                             "STREAMS", *streams, *[">"] * len(streams), timeout=block_ms / 1000 + self.timeout)
        return self._flatten(reply)

    def xautoclaim(self, stream: str, group: str, consumer: str, min_idle_ms: int, count: int = 10
                   ) -> list[tuple[str, str, dict[str, str]]]:
        reply = self.execute("XAUTOCLAIM", stream, group, consumer, min_idle_ms, "0-0", "COUNT", count)
        msgs = reply[1] if reply else []
        return [(stream, mid, self._fields(f)) for mid, f in msgs if f is not None]

    def xack(self, stream: str, group: str, message_id: str) -> int:
        return self.execute("XACK", stream, group, message_id)

    def xlen(self, stream: str) -> int:
        return self.execute("XLEN", stream)

    def xpending_count(self, stream: str, group: str) -> int:
        reply = self.execute("XPENDING", stream, group)
        return int(reply[0]) if reply else 0

    @staticmethod
    def _fields(flat: list[str] | None) -> dict[str, str]:
        flat = flat or []
        return {flat[i]: flat[i + 1] for i in range(0, len(flat), 2)}

    def _flatten(self, reply: Any) -> list[tuple[str, str, dict[str, str]]]:
        out: list[tuple[str, str, dict[str, str]]] = []
        for stream, msgs in reply or []:
            for mid, flat in msgs:
                out.append((stream, mid, self._fields(flat)))
        return out
