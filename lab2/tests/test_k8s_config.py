"""Конфигурация в стиле Kubernetes: адрес БД/Redis — по частям из ConfigMap, пароль — из Secret."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.harness import SECRET  # noqa: F401  (harness настраивает sys.path)
from microkit.config import database_url_from_env, redis_url_from_env  # noqa: E402


class SplitConfigTests(unittest.TestCase):
    def env(self, **kw):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("DATABASE_", "REDIS_"))}
        return mock.patch.dict(os.environ, {**clean, **kw}, clear=True)

    def test_full_url_wins(self):
        with self.env(DATABASE_URL="postgresql://a:b@h:1/d", DATABASE_HOST="ignored"):
            self.assertEqual(database_url_from_env("booking-service"), "postgresql://a:b@h:1/d")

    def test_url_is_built_from_parts_and_password_is_escaped(self):
        with self.env(DATABASE_HOST="booking-db", DATABASE_PORT="5432", DATABASE_NAME="booking", DATABASE_USER="booking", DATABASE_PASSWORD="p@ss:w/rd#1"):
            self.assertEqual(database_url_from_env("booking-service"), "postgresql://booking:p%40ss%3Aw%2Frd%231@booking-db:5432/booking")

    def test_defaults(self):
        with self.env():
            self.assertEqual(database_url_from_env("booking-service"), "sqlite:///data/booking-service.db")
            self.assertEqual(redis_url_from_env(), "")
        with self.env(DATABASE_HOST="db"):
            self.assertEqual(database_url_from_env("event-service"), "postgresql://postgres@db:5432/event")

    def test_redis_from_parts(self):
        with self.env(REDIS_HOST="redis", REDIS_PASSWORD="s3cr:et"):
            self.assertEqual(redis_url_from_env(), "redis://:s3cr%3Aet@redis:6379/0")
        with self.env(REDIS_HOST="redis"):
            self.assertEqual(redis_url_from_env(), "redis://redis:6379/0")


if __name__ == "__main__":
    unittest.main()
