"""Ingress auth + rate-limiting guards (app/core/security.py via app/main.py).

The Celery dispatch is stubbed so these exercise only the front-door guards, not
the worker. The limit tests need Redis (its counts live there). Each test sets the auth/limit posture explicitly via config so the
default (open) posture of one test never leaks into another.
"""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from app import main
from app.core import config, security


@pytest.fixture
def client(monkeypatch):
    # Never enqueue — the front door is all we're testing.
    monkeypatch.setattr(main.run_causal_analysis, "apply_async", lambda *a, **k: None)
    # No limit unless the test asks for one (see ``limit``).
    monkeypatch.setattr(config, "RATE_LIMIT_REQUESTS", 0)
    return TestClient(main.app)


@pytest.fixture
def limit(monkeypatch):
    """Set a request budget, starting from a clean count for the test's caller."""
    def clean():
        callers = ("testclient", "s3cret", "status:testclient")
        security._redis().delete(*map(security._key, callers))

    def set_limit(n: int) -> None:
        monkeypatch.setattr(config, "RATE_LIMIT_REQUESTS", n)
        monkeypatch.setattr(config, "RATE_LIMIT_WINDOW_S", 60)

    clean()
    yield set_limit
    clean()


def _analyze(client, **headers):
    return client.post("/analyze", json={"query": "did the discount lift spend?"}, headers=headers)


def test_open_mode_allows_no_key(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", set())
    assert _analyze(client).status_code == 200


def test_enforced_rejects_missing_key(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    resp = _analyze(client)
    assert resp.status_code == 401


def test_enforced_rejects_wrong_key(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    assert _analyze(client, **{"X-API-Key": "nope"}).status_code == 401


def test_enforced_accepts_valid_key(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    resp = _analyze(client, **{"X-API-Key": "s3cret"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "queued"


def test_storefront_needs_the_key_too(monkeypatch):
    """/sim/emit can trigger paid analyses, so a configured key must cover it."""
    monkeypatch.setattr(config, "RATE_LIMIT_REQUESTS", 0)
    with monkeypatch.context() as m:
        m.setattr(config, "ENABLE_SIM_ROUTES", True)
        client = TestClient(importlib.reload(main).app)
        m.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
        assert client.post("/sim/emit?count=1").status_code == 401
        assert client.get("/sim/").status_code == 401
        assert client.get("/sim/", headers={"X-API-Key": "s3cret"}).status_code == 200
        m.setattr(config, "INGRESS_API_KEYS", set())
        assert client.get("/sim/").status_code == 200  # local demo: still keyless
    importlib.reload(main)


def test_health_is_open_even_when_enforced(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    assert client.get("/health").status_code == 200


def test_rate_limit_trips_and_is_shared_between_processes(client, monkeypatch, limit):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    limit(3)
    key = {"X-API-Key": "s3cret"}
    assert [_analyze(client, **key).status_code for _ in range(3)] == [200, 200, 200]
    security._redis.cache_clear()  # what a second API process has: no memory of its own
    over = _analyze(client, **key)
    assert over.status_code == 429
    assert 1 <= int(over.headers["Retry-After"]) <= 60
    # The counter expires by itself, and the API key is not readable in Redis.
    r = security._redis()
    assert 1 <= r.ttl(security._key("s3cret")) <= 60
    assert not r.keys("*s3cret*")


def test_status_checks_do_not_use_up_questions(client, monkeypatch, limit):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", set())
    monkeypatch.setattr(config, "RATE_LIMIT_STATUS_REQUESTS", 5)
    limit(2)
    check = lambda: client.get("/status/no-such-task").status_code
    assert [check() for _ in range(4)] == [200] * 4
    assert [_analyze(client).status_code for _ in range(3)] == [200, 200, 429]
    # Out of questions, but still able to collect the answers, up to its own limit.
    assert [check(), check()] == [200, 429]


def test_redis_down_refuses_instead_of_running_unlimited(client, monkeypatch):
    monkeypatch.setattr(config, "INGRESS_API_KEYS", set())
    monkeypatch.setattr(config, "RATE_LIMIT_REQUESTS", 3)
    monkeypatch.setattr(config, "CELERY_BROKER_URL", "redis://127.0.0.1:1/0")
    security._redis.cache_clear()
    try:
        assert _analyze(client).status_code == 503
        assert client.get("/health").status_code == 200
    finally:
        security._redis.cache_clear()


def test_made_up_keys_share_the_ip_budget(client, monkeypatch, limit):
    # Rotating junk X-API-Key values must not mint a fresh budget per request.
    monkeypatch.setattr(config, "INGRESS_API_KEYS", set())
    limit(3)
    codes = [_analyze(client, **{"X-API-Key": f"junk{i}"}).status_code for i in range(4)]
    assert codes == [200, 200, 200, 429]


def test_auth_runs_before_rate_limit(client, monkeypatch, limit):
    # A caller with no key is rejected at auth even past the request budget — a
    # bad caller never consumes the limiter's allowance.
    monkeypatch.setattr(config, "INGRESS_API_KEYS", {"s3cret"})
    limit(1)
    assert [_analyze(client).status_code for _ in range(3)] == [401, 401, 401]
