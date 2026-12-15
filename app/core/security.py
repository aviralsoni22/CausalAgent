"""Ingress authentication and rate limiting.

The FastAPI front door (app/main.py) is the one untrusted-network surface of the
platform. Everything behind it is already hardened — the read-only ``causal_ro``
DB role, the locked-down R sandbox, redaction, the injection-resistant prompts —
but none of that matters if anyone who can reach the port can spend the LLM + R
budget at will. Two cheap guards close that gap:

- An API-key check (``X-API-Key``). Accepted keys come from env
  (``INGRESS_API_KEYS``); when none are configured the ingress runs OPEN and logs
  a loud warning, so local dev and the test suite keep working unchanged while any
  exposed deployment is one env var away from locked down.
- A fixed-window rate limiter keyed by caller (API key, else client IP). Each
  ``/analyze`` spends real money downstream, so this bounds how fast one caller
  can enqueue analyses. The counts live in Redis, so every API process and replica
  shares one budget per caller. If Redis is down the request is refused (503):
  Redis is also the task queue, so nothing could have run anyway.
"""
from __future__ import annotations

import hashlib
import logging
from functools import lru_cache

import redis
from fastapi import Depends, Header, HTTPException, Request, status
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core import config

logger = logging.getLogger(__name__)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Reject requests without a valid ``X-API-Key`` when keys are configured.

    A no-op when ``INGRESS_API_KEYS`` is empty (see module docstring), so the
    open local-dev posture is explicit rather than accidental.
    """
    if not config.INGRESS_API_KEYS:
        return
    if x_api_key is None or x_api_key not in config.INGRESS_API_KEYS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key.",
            headers={"WWW-Authenticate": "API-Key"},
        )


@lru_cache(maxsize=1)
def _redis() -> redis.Redis:
    # No retries and short timeouts, so a Redis outage is answered quickly. The pool
    # already replaces connections that went stale (e.g. after a Redis restart).
    return redis.Redis.from_url(
        config.CELERY_BROKER_URL,
        socket_connect_timeout=1,
        socket_timeout=1,
        retry=Retry(NoBackoff(), 0),
    )


def _key(caller: str) -> str:
    # Hashed: the caller can be an API key, which must not be readable in Redis.
    return "ratelimit:" + hashlib.sha256(caller.encode()).hexdigest()


def _check(caller: str, max_requests: int, window_s: int) -> None:
    """Count one request; 429 past the budget, 503 if it cannot be counted."""
    if max_requests <= 0:
        return
    key = _key(caller)
    try:
        # One transaction. The expiry is set only when there is none, so the window
        # starts at the caller's first request and a counter can never live forever.
        with _redis().pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, window_s, nx=True)
            pipe.ttl(key)
            count, _, ttl = pipe.execute()
    except redis.RedisError as exc:
        logger.error("Rate limiter cannot reach Redis: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service temporarily unavailable; try again shortly.",
        ) from None
    if count > max_requests:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded; slow down.",
            headers={"Retry-After": str(max(ttl, 1))},
        )


def _caller(request: Request, x_api_key: str | None = Header(default=None)) -> str:
    """Who to count against: a configured API key, else the client IP.

    An unrecognised key falls back to the IP. Keying on whatever header the caller
    sends would give every made-up key a fresh budget (open mode, keyless /sim).
    """
    if x_api_key in config.INGRESS_API_KEYS:
        return x_api_key
    return request.client.host if request.client else "unknown"


def rate_limit(caller: str = Depends(_caller)) -> None:
    """The budget for requests that cost something."""
    _check(caller, config.RATE_LIMIT_REQUESTS, config.RATE_LIMIT_WINDOW_S)


def status_rate_limit(caller: str = Depends(_caller)) -> None:
    """A separate, higher budget, so waiting for an answer never uses up questions."""
    _check("status:" + caller, config.RATE_LIMIT_STATUS_REQUESTS, config.RATE_LIMIT_WINDOW_S)
