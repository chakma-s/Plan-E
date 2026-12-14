"""Unit and isolated middleware tests for app/core/rate_limit.py."""

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.core.rate_limit import RateLimiter, RateLimitMiddleware


def _build_minimal_rate_limited_app(
    requests_per_minute: int,
    trust_proxy_headers: bool = False,
) -> FastAPI:
    mini = FastAPI()
    mini.add_middleware(
        RateLimitMiddleware,
        requests_per_minute=requests_per_minute,
        trust_proxy_headers=trust_proxy_headers,
    )

    @mini.get("/ping")
    async def ping():
        return {"ok": True}

    @mini.get("/health")
    async def health():
        return {"status": "healthy"}

    @mini.get("/static/app.js")
    async def static_js():
        return {"asset": True}

    @mini.get("/favicon.ico")
    async def favicon():
        return {"icon": True}

    return mini


def test_rate_limiter_allow_boundary_block_and_ip_isolation():
    limiter = RateLimiter(requests_per_minute=3)

    assert limiter.is_rate_limited("10.0.0.1") == (False, 2, 0)
    assert limiter.is_rate_limited("10.0.0.1") == (False, 1, 0)
    assert limiter.is_rate_limited("10.0.0.1") == (False, 0, 0)

    limited, remaining, retry_after = limiter.is_rate_limited("10.0.0.1")
    assert limited is True
    assert remaining == 0
    assert 1 <= retry_after <= 61

    # Distinct IP has an independent quota
    assert limiter.is_rate_limited("10.0.0.2") == (False, 2, 0)


def test_rate_limiter_zero_limit_blocks_immediately():
    limiter = RateLimiter(requests_per_minute=0)
    limited, remaining, retry_after = limiter.is_rate_limited("192.0.2.10")
    assert limited is True
    assert remaining == 0
    assert retry_after >= 1


def test_rate_limiter_window_reset_and_cleanup(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("app.core.rate_limit.time.time", lambda: now[0])

    limiter = RateLimiter(requests_per_minute=2)
    assert limiter.is_rate_limited("1.1.1.1") == (False, 1, 0)
    assert limiter.is_rate_limited("1.1.1.1") == (False, 0, 0)
    assert limiter.is_rate_limited("1.1.1.1")[0] is True

    # Strictly > 60s resets the window
    now[0] = 1061.0
    assert limiter.is_rate_limited("1.1.1.1") == (False, 1, 0)

    # Add a second IP later and advance past 300s from 1061.0
    now[0] = 1300.0
    assert limiter.is_rate_limited("2.2.2.2") == (False, 1, 0)

    now[0] = 1362.0  # 1362 - 1061 = 301 (>300), 1362 - 1300 = 62 (<=300)
    limiter.cleanup()
    assert "1.1.1.1" not in limiter._clients
    assert "2.2.2.2" in limiter._clients


@pytest.mark.asyncio
async def test_rate_limit_middleware_headers_429_ip_headers_and_exemptions():
    mini_app = _build_minimal_rate_limited_app(requests_per_minute=2, trust_proxy_headers=True)
    transport = ASGITransport(app=mini_app)

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        r1 = await ac.get("/ping")
        assert r1.status_code == 200
        assert r1.headers["X-RateLimit-Limit"] == "2"
        assert r1.headers["X-RateLimit-Remaining"] == "1"

        r2 = await ac.get("/ping")
        assert r2.status_code == 200
        assert r2.headers["X-RateLimit-Limit"] == "2"
        assert r2.headers["X-RateLimit-Remaining"] == "0"

        r3 = await ac.get("/ping")
        assert r3.status_code == 429
        body = r3.json()
        assert body["status"] == "error"
        assert body["code"] == "RATE_LIMIT_EXCEEDED"
        assert isinstance(body["retry_after_seconds"], int)
        assert body["retry_after_seconds"] >= 1
        assert int(r3.headers["Retry-After"]) == body["retry_after_seconds"]
        assert r3.headers["X-RateLimit-Limit"] == "2"
        assert r3.headers["X-RateLimit-Remaining"] == "0"

        # Exempt prefixes remain accessible even when default IP is throttled
        for exempt_path in ("/health", "/static/app.js", "/favicon.ico"):
            ex_res = await ac.get(exempt_path)
            assert ex_res.status_code == 200

        # CF-Connecting-IP and X-Forwarded-For isolate client buckets
        cf_res = await ac.get("/ping", headers={"CF-Connecting-IP": "198.51.100.42"})
        assert cf_res.status_code == 200
        assert cf_res.headers["X-RateLimit-Remaining"] == "1"

        xff_res1 = await ac.get(
            "/ping", headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"}
        )
        xff_res2 = await ac.get(
            "/ping", headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.2"}
        )
        xff_res3 = await ac.get("/ping", headers={"X-Forwarded-For": "203.0.113.10"})
        assert xff_res1.status_code == 200
        assert xff_res2.status_code == 200
        assert xff_res3.status_code == 200


@pytest.mark.asyncio
async def test_rate_limiter_redis_shared_store_and_fallback():
    class _FakeRedis:
        def __init__(self) -> None:
            self.counts = {}
            self.ttls = {}

        async def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def expire(self, key: str, seconds: int) -> bool:
            self.ttls[key] = seconds
            return True

        async def ttl(self, key: str) -> int:
            return self.ttls.get(key, 60)

    shared_redis = _FakeRedis()
    worker1 = RateLimiter(requests_per_minute=2, redis_client=shared_redis, key_prefix="plane:rl:test")
    worker2 = RateLimiter(requests_per_minute=2, redis_client=shared_redis, key_prefix="plane:rl:test")

    # Independent worker instances share Redis counter cleanly
    assert await worker1.acheck_rate_limited("198.51.100.7") == (False, 1, 0)
    assert await worker2.acheck_rate_limited("198.51.100.7") == (False, 0, 0)
    limited, rem, retry = await worker1.acheck_rate_limited("198.51.100.7")
    assert limited is True
    assert rem == 0
    assert retry == 60

    # If Redis raises transiently, gracefully fallback to local LRU without 500
    class _FailingRedis:
        async def incr(self, key: str) -> int:
            raise ConnectionError("redis down")

    fallback_limiter = RateLimiter(requests_per_minute=2, redis_client=_FailingRedis())
    assert await fallback_limiter.acheck_rate_limited("198.51.100.8") == (False, 1, 0)
