"""Rate limiting: фиксированное окно 60 с. Счётчики лежат в Redis (общие для всех экземпляров gateway);
если Redis недоступен — работаем на локальных счётчиках (fail-open: лучше пропустить запрос, чем положить API)."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from microkit.redis_client import RedisClient, RedisError, RedisUnavailable

log = logging.getLogger("gateway.ratelimit")


@dataclass
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_s: int


class RateLimiter:
    def __init__(self, redis: RedisClient | None, window_s: int = 60):
        self.redis, self.window_s = redis, window_s
        self._local: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> Decision:
        now = int(time.time())
        window = now // self.window_s
        reset = self.window_s - (now % self.window_s)
        k = f"rl:{key}:{window}"
        count = None
        if self.redis is not None:
            try:
                count = self.redis.incr(k)
                if count == 1:
                    self.redis.expire(k, self.window_s + 5)
            except (RedisUnavailable, RedisError) as e:
                log.warning("Redis недоступен для rate limit, используем локальные счётчики", extra={"error": str(e)[:150]})
        if count is None:
            with self._lock:
                if len(self._local) > 10_000:
                    self._local = {kk: v for kk, v in self._local.items() if v[0] == window}
                w, c = self._local.get(k, (window, 0))
                count = c + 1
                self._local[k] = (window, count)
        return Decision(count <= limit, limit, max(0, limit - count), reset)
