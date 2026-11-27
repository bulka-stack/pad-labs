"""Тесты общей библиотеки: конфигурация, безопасность, БД + outbox/inbox, формат ошибок, OpenAPI, HTTP-клиент, брокеры."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from tests.harness import SECRET, RedisProcess, free_port, redis_available, wait_until  # noqa: F401  (harness настраивает sys.path)

from pydantic import BaseModel, Field

from microkit.bus import Event, InMemoryBus, OutboxRelay, RedisBus, idempotent
from microkit.config import BaseSettings, DEV_SECRET, env_bool, env_int
from microkit.db import Database, DatabaseUnavailable, IntegrityViolation
from microkit.errors import ApiError, BadGateway, GatewayTimeout, ServiceUnavailable
from microkit.http import CircuitBreaker, ServiceClient
from microkit.jsonlog import JsonFormatter, request_id_var
from microkit.openapi import page_model
from microkit.redis_client import RedisClient, RedisUnavailable
from microkit.security import Claims, decode_token, hash_password, issue_token, verify_password
from microkit.web import Ctx, ServiceApp


def tmp_db(name="t") -> Database:
    return Database(f"sqlite:///{tempfile.mkdtemp()}/{name}.db", service=name)


class ConfigTests(unittest.TestCase):
    def test_env_helpers(self):
        with mock.patch.dict(os.environ, {"A": "12", "B": "true", "C": "x"}):
            self.assertEqual(env_int("A", 1), 12)
            self.assertTrue(env_bool("B", False))
            self.assertEqual(env_int("MISSING", 7), 7)
            with self.assertRaises(RuntimeError):
                env_int("C", 1)

    def test_production_refuses_default_secret(self):
        with self.assertRaises(RuntimeError):
            BaseSettings(env="production", jwt_secret=DEV_SECRET).validate()
        self.assertTrue(BaseSettings(env="development", jwt_secret=DEV_SECRET).validate())      # только предупреждение
        self.assertEqual(BaseSettings(env="production", jwt_secret="x" * 40).validate(), [])

    def test_public_dict_hides_secrets(self):
        d = BaseSettings(jwt_secret="topsecret" * 5, database_url="postgresql://u:pw@h/db").public_dict()
        self.assertEqual(d["jwt_secret"], "***")
        self.assertNotIn("pw", d["database_url"])


class SecurityTests(unittest.TestCase):
    def test_password_roundtrip_and_salt(self):
        h1, h2 = hash_password("secret123", 1000), hash_password("secret123", 1000)
        self.assertNotEqual(h1, h2)
        self.assertTrue(verify_password("secret123", h1))
        self.assertFalse(verify_password("wrong", h1))
        self.assertFalse(verify_password("x", "garbage"))

    def test_jwt_valid_expired_tampered_and_issuer(self):
        tok = issue_token(SECRET, sub="u1", role="admin", email="a@b.c")
        self.assertEqual(decode_token(SECRET, tok), Claims("u1", "admin", "a@b.c"))
        with self.assertRaises(ApiError) as e:
            decode_token(SECRET, issue_token(SECRET, sub="u", role="user", ttl_s=-5))
        self.assertEqual(e.exception.code, "token_expired")
        for bad in (tok[:-3] + "abc", "not.a.jwt", issue_token("other-secret-other-secret-other-secret", sub="u", role="user")):
            with self.assertRaises(ApiError) as e:
                decode_token(SECRET, bad)
            self.assertEqual(e.exception.code, "invalid_token")
        with self.assertRaises(ApiError):
            decode_token(SECRET, issue_token(SECRET, sub="u", role="user", issuer="evil"))
        with self.assertRaises(ApiError):
            decode_token(SECRET, issue_token(SECRET, sub="u", role="superuser"))


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.db = tmp_db()
        self.db.migrate([(1, ["CREATE TABLE t (id TEXT PRIMARY KEY, n INTEGER NOT NULL)"])])

    def test_migrations_are_idempotent(self):
        self.db.migrate([(1, ["CREATE TABLE t (id TEXT PRIMARY KEY, n INTEGER NOT NULL)"])])
        self.assertEqual(len(self.db.all("SELECT * FROM schema_migrations")), 2)       # версия 0 (outbox/inbox) и 1

    def test_rollback_discards_data_and_outbox_together(self):
        with self.assertRaises(RuntimeError):
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO t VALUES ('a', 1)")
                tx.emit("x.happened", {"id": "a"})
                raise RuntimeError("boom")
        self.assertEqual(self.db.all("SELECT * FROM t"), [])
        self.assertEqual(self.db.all("SELECT * FROM outbox"), [])

    def test_commit_stores_event_with_envelope(self):
        request_id_var.set("req-123")
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO t VALUES ('a', 1)")
            tx.emit("x.happened", {"id": "a"})
        body = json.loads(self.db.one("SELECT body FROM outbox")["body"])
        self.assertEqual((body["type"], body["producer"], body["request_id"], body["payload"]), ("x.happened", "t", "req-123", {"id": "a"}))

    def test_unique_violation_is_translated(self):
        self.db.execute("INSERT INTO t VALUES ('a', 1)")
        with self.assertRaises(IntegrityViolation):
            self.db.execute("INSERT INTO t VALUES ('a', 2)")

    def test_not_null_violation_is_translated(self):
        with self.assertRaises(IntegrityViolation):
            self.db.execute("INSERT INTO t VALUES ('b', NULL)")

    def test_unavailable_database_raises_domain_error(self):
        blocker = tempfile.NamedTemporaryFile(delete=False); blocker.close()      # «папка» на самом деле файл
        with self.assertRaises((DatabaseUnavailable, OSError)):
            Database(f"sqlite:///{blocker.name}/sub/x.db", service="x").ping()
        os.unlink(blocker.name)

    def test_conditional_update_is_atomic_under_concurrency(self):
        self.db.execute("INSERT INTO t VALUES ('stock', 5)")
        won = []

        def take():
            won.append(self.db.execute("UPDATE t SET n = n - 1 WHERE id = 'stock' AND n >= 1"))
        threads = [threading.Thread(target=take) for _ in range(20)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(sum(won), 5)
        self.assertEqual(self.db.one("SELECT n FROM t")["n"], 0)

    def test_postgres_placeholder_translation(self):
        from microkit.db import Tx
        tx = Tx(None, "postgresql", "x")
        self.assertEqual(tx._sql("SELECT * FROM t WHERE a = ? AND b LIKE ?"), "SELECT * FROM t WHERE a = %s AND b LIKE %s")
        self.assertEqual(tx._sql("SELECT '100%' WHERE a = ?"), "SELECT '100%%' WHERE a = %s")
        with self.assertRaises(ValueError):
            Database("mysql://x")


class ServiceAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class In(BaseModel):
            name: str = Field(min_length=2)
            qty: int = Field(ge=1, le=5)

        class Out(BaseModel):
            echo: str

        class Q(BaseModel):
            n: int = Field(1, ge=1, le=10)

        cls.settings = BaseSettings(service_name="demo", jwt_secret=SECRET, database_url=f"sqlite:///{tempfile.mkdtemp()}/d.db", log_level="CRITICAL")
        cls.db = Database(cls.settings.database_url, service="demo"); cls.db.migrate([])
        cls.app = ServiceApp(cls.settings, title="Demo", db=cls.db)

        @cls.app.route("POST", "/api/items/{item_id}", summary="create", body=In, response=Out, auth="public", success=201)
        def create(ctx: Ctx, item_id: str):
            return Out(echo=f"{item_id}:{ctx.body.name}:{ctx.body.qty}")

        @cls.app.route("GET", "/api/secure", summary="secure", auth="user", query=Q)
        def secure(ctx: Ctx):
            return {"sub": ctx.user.sub, "n": ctx.query.n, "rid": ctx.request_id}

        @cls.app.route("GET", "/api/admin", summary="admin", auth="admin")
        def admin(ctx: Ctx):
            return {"ok": True}

        @cls.app.route("GET", "/api/boom", summary="boom", auth="public")
        def boom(ctx: Ctx):
            raise RuntimeError("secret internal detail /etc/passwd")

        @cls.app.route("GET", "/api/db-down", summary="db", auth="public")
        def dbdown(ctx: Ctx):
            raise DatabaseUnavailable("connection refused to 10.0.0.5:5432")

        @cls.app.route("GET", "/api/page", summary="page", auth="public", response=page_model(Out))
        def pg(ctx: Ctx):
            return {"items": [], "total": 0, "limit": 20, "offset": 0}

        cls.c = cls.app.flask.test_client()
        cls.user = {"Authorization": "Bearer " + issue_token(SECRET, sub="u1", role="user")}
        cls.admin = {"Authorization": "Bearer " + issue_token(SECRET, sub="a1", role="admin")}

    def test_valid_request(self):
        r = self.c.post("/api/items/7", json={"name": "ab", "qty": 2})
        self.assertEqual((r.status_code, r.get_json()), (201, {"echo": "7:ab:2"}))

    def test_validation_errors_list_fields(self):
        r = self.c.post("/api/items/7", json={"name": "a", "qty": 99})
        j = r.get_json()
        self.assertEqual(r.status_code, 422)
        self.assertEqual(j["error"]["code"], "validation_error")
        self.assertEqual({d["field"] for d in j["error"]["details"]}, {"name", "qty"})

    def test_invalid_and_missing_json(self):
        self.assertEqual(self.c.post("/api/items/7", data="{oops", content_type="application/json").get_json()["error"]["code"], "invalid_json")
        self.assertEqual(self.c.post("/api/items/7").status_code, 400)

    def test_auth_levels(self):
        self.assertEqual(self.c.get("/api/secure").status_code, 401)
        self.assertEqual(self.c.get("/api/secure", headers={"Authorization": "Bearer junk"}).status_code, 401)
        self.assertEqual(self.c.get("/api/secure", headers=self.user).status_code, 200)
        self.assertEqual(self.c.get("/api/admin", headers=self.user).status_code, 403)
        self.assertEqual(self.c.get("/api/admin", headers=self.admin).status_code, 200)
        self.assertEqual(self.c.get("/api/secure").headers.get("WWW-Authenticate"), "Bearer")

    def test_query_validation(self):
        self.assertEqual(self.c.get("/api/secure?n=3", headers=self.user).get_json()["n"], 3)
        self.assertEqual(self.c.get("/api/secure?n=abc", headers=self.user).status_code, 422)
        self.assertEqual(self.c.get("/api/secure?n=99", headers=self.user).status_code, 422)

    def test_internal_errors_never_leak_details(self):
        r = self.c.get("/api/boom")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("passwd", r.get_data(as_text=True))
        self.assertNotIn("Traceback", r.get_data(as_text=True))
        r = self.c.get("/api/db-down")
        self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (503, "database_unavailable"))
        self.assertNotIn("10.0.0.5", r.get_data(as_text=True))
        self.assertTrue(r.headers.get("Retry-After"))

    def test_unknown_route_and_method_use_json_errors(self):
        r = self.c.get("/nope")
        self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (404, "not_found"))
        r = self.c.delete("/api/items/1")
        self.assertEqual((r.status_code, r.get_json()["error"]["code"]), (405, "method_not_allowed"))
        r = self.c.post("/api/items/1", data=b"x" * (2 * 1024 * 1024), content_type="application/json")
        self.assertEqual(r.status_code, 413)

    def test_request_id_generated_echoed_and_sanitized(self):
        r = self.c.get("/api/secure", headers={**self.user, "X-Request-ID": "trace-42"})
        self.assertEqual((r.headers["X-Request-ID"], r.get_json()["rid"]), ("trace-42", "trace-42"))
        for bad_id in ("bad id with spaces", "x" * 100, "<script>"):
            bad = self.c.get("/health", headers={"X-Request-ID": bad_id})
            self.assertRegex(bad.headers["X-Request-ID"], r"^[0-9a-f]{32}$")       # недопустимый id заменён своим
        err = self.c.get("/nope")
        self.assertEqual(err.get_json()["error"]["request_id"], err.headers["X-Request-ID"])

    def test_health_and_ready(self):
        self.assertEqual(self.c.get("/health").get_json()["status"], "ok")
        self.assertEqual(self.c.get("/ready").get_json(), {"status": "ready", "checks": {"database": "ok"}})
        self.app.add_check("broker", lambda: (_ for _ in ()).throw(RedisUnavailable("down: 10.1.1.1")))
        try:
            r = self.c.get("/ready")
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.get_json(), {"status": "not_ready", "checks": {"database": "ok", "broker": "fail"}})
        finally:
            self.app._checks.pop()

    def test_openapi_describes_routes_schemas_and_security(self):
        spec = self.c.get("/openapi.json").get_json()
        self.assertTrue(spec["openapi"].startswith("3.1"))
        post = spec["paths"]["/api/items/{item_id}"]["post"]
        self.assertEqual(post["requestBody"]["content"]["application/json"]["schema"], {"$ref": "#/components/schemas/In"})
        self.assertIn("201", post["responses"]); self.assertIn("422", post["responses"])
        self.assertEqual(post["parameters"][0]["name"], "item_id")
        self.assertEqual(spec["paths"]["/api/secure"]["get"]["security"], [{"bearerAuth": []}])
        self.assertNotIn("security", post)
        self.assertEqual([p["name"] for p in spec["paths"]["/api/secure"]["get"]["parameters"]], ["n"])
        self.assertIn("OutPage", spec["components"]["schemas"])
        self.assertIn("swagger-ui", self.c.get("/docs").get_data(as_text=True))

    def test_json_log_format(self):
        rec = logging.LogRecord("x", logging.INFO, "f", 1, "привет", (), None)
        rec.order_id = "o1"
        request_id_var.set("rid-1")
        from microkit.jsonlog import service_var
        service_var.set("-")
        doc = json.loads(JsonFormatter("svc").format(rec))
        for k in ("timestamp", "service", "level", "request_id", "message"):
            self.assertIn(k, doc)
        self.assertEqual((doc["service"], doc["level"], doc["request_id"], doc["message"], doc["order_id"]), ("svc", "INFO", "rid-1", "привет", "o1"))


class _Upstream:
    """Крошечный HTTP-сервер для проверки клиента: сценарий ответов задаётся списком."""

    def __init__(self, script):
        self.script, self.hits, self.headers = list(script), 0, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1; outer.headers.append(dict(self.headers))
                action = outer.script.pop(0) if outer.script else 200
                if action == "slow":
                    time.sleep(1.0)
                    action = 200
                self.send_response(action); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b"{}")

            do_POST = do_GET

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


class ServiceClientTests(unittest.TestCase):
    def test_retries_get_on_5xx_then_succeeds(self):
        up = _Upstream([503, 502, 200]); self.addCleanup(up.close)
        r = ServiceClient("x", up.url, retries=2).get("/p")
        self.assertEqual((r.status_code, up.hits), (200, 3))

    def test_post_is_not_retried(self):
        up = _Upstream([503, 200]); self.addCleanup(up.close)
        with self.assertRaises(ServiceUnavailable):
            ServiceClient("x", up.url, retries=3).post("/p", json={})
        self.assertEqual(up.hits, 1)

    def test_upstream_status_semantics_are_preserved(self):
        for status, exc in ((503, ServiceUnavailable), (504, GatewayTimeout), (500, BadGateway), (502, BadGateway)):
            up = _Upstream([status]); self.addCleanup(up.close)
            with self.assertRaises(exc, msg=str(status)):
                ServiceClient("x", up.url, retries=0).get("/p")

    def test_4xx_is_returned_not_raised(self):
        up = _Upstream([404]); self.addCleanup(up.close)
        self.assertEqual(ServiceClient("x", up.url).get("/p").status_code, 404)

    def test_timeout_and_connection_errors_map_to_api_errors(self):
        up = _Upstream(["slow"]); self.addCleanup(up.close)
        with self.assertRaises(GatewayTimeout):
            ServiceClient("x", up.url, timeout=0.2, retries=0).get("/p")
        with self.assertRaises(ServiceUnavailable):
            ServiceClient("x", f"http://127.0.0.1:{free_port()}", retries=0).get("/p")

    def test_circuit_breaker_opens_and_recovers(self):
        up = _Upstream([500] * 3 + [200] * 5); self.addCleanup(up.close)
        c = ServiceClient("x", up.url, retries=0, breaker=CircuitBreaker(failure_threshold=3, reset_s=0.3))
        for _ in range(3):
            with self.assertRaises(BadGateway):
                c.get("/p")
        hits = up.hits
        with self.assertRaises(ServiceUnavailable) as e:
            c.get("/p")
        self.assertEqual((e.exception.code, up.hits), ("circuit_open", hits))        # запрос даже не отправлен
        time.sleep(0.35)
        self.assertEqual(c.get("/p").status_code, 200)                               # пробный запрос прошёл
        self.assertEqual(c.breaker.state, "closed")

    def test_headers_request_id_and_service_token(self):
        up = _Upstream([200, 200, 200]); self.addCleanup(up.close)
        c = ServiceClient("x", up.url, token_provider=lambda: "SVC")
        request_id_var.set("rid-9")
        c.get("/p"); c.get("/p", bearer="USER"); c.get("/p", service_token=False)
        self.assertEqual([h.get("Authorization") for h in up.headers], ["Bearer SVC", "Bearer USER", None])
        self.assertTrue(all(h["X-Request-ID"] == "rid-9" for h in up.headers))


class BusTests(unittest.TestCase):
    def _event(self, i="e1", t="a.b") -> str:
        return json.dumps({"id": i, "type": t, "occurred_at": "2026-01-01T00:00:00Z", "producer": "p", "request_id": "r1", "payload": {"k": 1}})

    def test_in_memory_retries_then_dead_letters(self):
        bus = InMemoryBus(max_attempts=3, retry_delay_s=0.01)
        calls = []
        bus.subscribe("g", ["a.b"], lambda ev: (calls.append(ev.id), (_ for _ in ()).throw(RuntimeError("x")))[1], service="s").start()
        bus.publish_raw("a.b", self._event())
        wait_until(lambda: bus.dead_letters, 3)
        self.assertEqual(len(calls), 3)
        bus.close()

    def test_each_group_gets_its_own_copy_and_only_subscribed_types(self):
        bus = InMemoryBus(); a, b, c = [], [], []
        bus.subscribe("g1", ["a.b"], lambda e: a.append(e.id), service="s").start()
        bus.subscribe("g2", ["a.b"], lambda e: b.append(e.id), service="s").start()
        bus.subscribe("g3", ["other"], lambda e: c.append(e.id), service="s").start()
        bus.publish_raw("a.b", self._event())
        wait_until(lambda: a and b, 2)
        self.assertEqual((a, b, c), (["e1"], ["e1"], []))
        bus.close()

    def test_inbox_makes_handler_idempotent_and_atomic(self):
        db = tmp_db(); db.migrate([(1, ["CREATE TABLE counter (n INTEGER)", "INSERT INTO counter VALUES (0)"])])

        def apply(tx, ev):
            tx.execute("UPDATE counter SET n = n + 1")
        h = idempotent(db, "svc", apply)
        ev = Event.from_json(self._event())
        h(ev); h(ev); h(ev)
        self.assertEqual(db.one("SELECT n FROM counter")["n"], 1)

        def failing(tx, ev):
            tx.execute("UPDATE counter SET n = n + 100"); raise RuntimeError("после изменения")
        with self.assertRaises(RuntimeError):
            idempotent(db, "svc", failing)(Event.from_json(self._event("e2")))
        self.assertEqual(db.one("SELECT n FROM counter")["n"], 1)                     # изменение откатилось
        idempotent(db, "svc", apply)(Event.from_json(self._event("e2")))               # и событие можно обработать повторно
        self.assertEqual(db.one("SELECT n FROM counter")["n"], 2)

    def test_outbox_survives_broker_outage(self):
        db = tmp_db(); db.migrate([]); bus = InMemoryBus()
        with db.transaction() as tx:
            tx.emit("a.b", {"x": 1})
        relay = OutboxRelay(db, bus, service="s")
        bus.available = False
        with self.assertRaises(RedisUnavailable):
            relay.flush_once()
        self.assertEqual(db.one("SELECT COUNT(*) AS n FROM outbox WHERE published_at IS NULL")["n"], 1)      # событие не потеряно
        bus.available = True
        self.assertEqual(relay.flush_once(), 1)
        self.assertEqual(relay.flush_once(), 0)
        self.assertEqual(len(bus.published), 1)


@unittest.skipUnless(redis_available(), "redis-server не найден")
class RedisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proc = RedisProcess()

    @classmethod
    def tearDownClass(cls):
        cls.proc.stop()

    def test_client_commands(self):
        r = RedisClient(self.proc.url)
        self.assertTrue(r.ping())
        self.assertEqual(r.incr("cnt"), 1); self.assertEqual(r.incr("cnt"), 2)
        r.expire("cnt", 30); self.assertGreater(r.ttl("cnt"), 0)
        r.xadd("s", {"a": "привет", "b": "x" * 100000})                                  # юникод и большое значение
        r.xgroup_create("s", "g"); r.xgroup_create("s", "g")                             # повторное создание группы безопасно
        (stream, mid, fields), = r.xreadgroup("g", "c1", ["s"], block_ms=100)
        self.assertEqual((stream, fields["a"], len(fields["b"])), ("s", "привет", 100000))
        self.assertEqual(r.xpending_count("s", "g"), 1)
        self.assertEqual(r.xack("s", "g", mid), 1)
        self.assertEqual(r.xpending_count("s", "g"), 0)

    def test_unavailable_redis_raises(self):
        with self.assertRaises(RedisUnavailable):
            RedisClient(f"redis://127.0.0.1:{free_port()}/0", timeout=0.3).ping()

    def test_stream_delivery_redelivery_and_dead_letter(self):
        bus = RedisBus(self.proc.url, retry_idle_ms=200, claim_interval_s=0.1, block_ms=100, max_attempts=3, stream_prefix="t1:")
        self.addCleanup(bus.close)
        ok, attempts = [], []
        flaky = {"n": 0}

        def sometimes(ev):
            flaky["n"] += 1
            if flaky["n"] < 3:
                raise RuntimeError("временный сбой")
            ok.append(ev.id)
        bus.subscribe("flaky", ["a.b"], sometimes, service="s").start()
        bus.subscribe("always-bad", ["a.b"], lambda ev: attempts.append(ev.id) or (_ for _ in ()).throw(RuntimeError("x")), service="s").start()
        bus.publish_raw("a.b", BusTests._event(None, "e7"))
        wait_until(lambda: ok, 6, message="событие не обработано после повторных доставок")
        wait_until(lambda: bus.redis.xlen("evt-dlq") >= 1, 6, message="событие не попало в dead-letter")
        self.assertEqual(ok, ["e7"]); self.assertEqual(len(attempts), 3)
        self.assertEqual(bus.redis.xpending_count("t1:a.b", "flaky"), 0)

    def test_consumer_sets_request_id_from_event(self):
        bus = RedisBus(self.proc.url, block_ms=100, stream_prefix="t2:"); self.addCleanup(bus.close)
        seen = []
        bus.subscribe("g", ["a.b"], lambda ev: seen.append(request_id_var.get()), service="s").start()
        bus.publish_raw("a.b", BusTests._event(None, "e8"))
        wait_until(lambda: seen, 3)
        self.assertEqual(seen, ["r1"])


if __name__ == "__main__":
    unittest.main()
