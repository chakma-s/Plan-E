"""
Plan-E: Global Rate Limiting & Anti-Scraping Middleware.

Protects sensitive search, quote, and booking endpoints from automated bots,
credential stuffers, and high-frequency scraper traffic without heavy external dependencies.
"""

from collections import OrderedDict
import ipaddress
import logging
import time
from typing import Any, Iterable, Optional, Tuple
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

try:
    import redis.asyncio as aioredis
except ImportError:  # pragma: no cover - optional runtime dependency in dev
    aioredis = None

_MAX_TRACKED_CLIENTS = 10_000
logger = logging.getLogger("plane.rate_limit")


class RateLimiter:
    """Bounded LRU sliding-window rate limiter with optional Redis multi-worker backend."""

    def __init__(
        self,
        requests_per_minute: int = 120,
        max_clients: int = _MAX_TRACKED_CLIENTS,
        redis_client: Optional[Any] = None,
        redis_url: Optional[str] = None,
        key_prefix: str = "plane:rl",
    ):
        self.requests_per_minute = requests_per_minute
        self.window_seconds = 60
        self.max_clients = max(100, int(max_clients))
        self.key_prefix = key_prefix
        self._redis_url = (redis_url or "").strip() or None
        self._redis_client = redis_client
        self._redis_init_attempted = False
        self._redis_warned = False
        # Maps client_ip -> (timestamp_of_window_start, count)
        self._clients: "OrderedDict[str, Tuple[float, int]]" = OrderedDict()
        self._checks_since_cleanup = 0

    def _get_redis_client(self) -> Optional[Any]:
        if self._redis_client is not None:
            return self._redis_client
        if self._redis_url and not self._redis_init_attempted:
            self._redis_init_attempted = True
            if aioredis is not None:
                try:
                    self._redis_client = aioredis.from_url(
                        self._redis_url, decode_responses=True
                    )
                except Exception as exc:
                    if not self._redis_warned:
                        logger.warning("Redis rate limiter init failed (%s); using local LRU.", exc)
                        self._redis_warned = True
        return self._redis_client

    async def acheck_rate_limited(self, client_ip: str) -> Tuple[bool, int, int]:
        """Check rate limit using Redis when configured, else fallback to bounded in-memory LRU."""
        if self.requests_per_minute <= 0:
            return True, 0, self.window_seconds

        redis_client = self._get_redis_client()
        if redis_client is not None:
            key = f"{self.key_prefix}:{client_ip}"
            try:
                count = int(await redis_client.incr(key))
                if count == 1:
                    await redis_client.expire(key, self.window_seconds)
                    ttl = self.window_seconds
                else:
                    ttl = int(await redis_client.ttl(key))
                    if ttl < 0:
                        await redis_client.expire(key, self.window_seconds)
                        ttl = self.window_seconds
                if count > self.requests_per_minute:
                    return True, 0, max(1, ttl)
                remaining = max(0, self.requests_per_minute - count)
                return False, remaining, 0
            except Exception as exc:
                if not self._redis_warned:
                    logger.warning("Redis rate limit check error (%s); falling back to local LRU.", exc)
                    self._redis_warned = True

        return self.is_rate_limited(client_ip)

    def is_rate_limited(self, client_ip: str) -> Tuple[bool, int, int]:
        """
        Check if client has exceeded quota.
        Returns: (is_limited: bool, remaining_requests: int, retry_after: int)
        """
        now = time.time()
        self._checks_since_cleanup += 1
        if self._checks_since_cleanup >= 200 or len(self._clients) >= 1000:
            self.cleanup()
            self._checks_since_cleanup = 0

        if len(self._clients) >= self.max_clients and client_ip not in self._clients:
            # Evict oldest entry to guarantee bounded memory under spoofed IP floods
            self._clients.popitem(last=False)

        window_start, count = self._clients.get(client_ip, (now, 0))

        if now - window_start > self.window_seconds:
            # New window
            self._clients[client_ip] = (now, 1)
            self._clients.move_to_end(client_ip)
            return False, max(0, self.requests_per_minute - 1), 0

        if count >= self.requests_per_minute:
            retry_after = int(self.window_seconds - (now - window_start)) + 1
            if client_ip in self._clients:
                self._clients.move_to_end(client_ip)
            return True, 0, max(1, retry_after)

        self._clients[client_ip] = (window_start, count + 1)
        self._clients.move_to_end(client_ip)
        remaining = max(0, self.requests_per_minute - (count + 1))
        return False, remaining, 0

    def cleanup(self):
        """Purge stale client records older than 5 minutes."""
        now = time.time()
        stale_threshold = 300
        stale_keys = [ip for ip, (start, _) in self._clients.items() if now - start > stale_threshold]
        for ip in stale_keys:
            self._clients.pop(ip, None)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        requests_per_minute: int = 120,
        auth_requests_per_minute: Optional[int] = None,
        trust_proxy_headers: bool = False,
        trusted_proxy_ips: Optional[Iterable[str]] = None,
        redis_url: Optional[str] = None,
        redis_client: Optional[Any] = None,
    ):
        super().__init__(app)
        self.limiter = RateLimiter(
            requests_per_minute=requests_per_minute,
            redis_url=redis_url,
            redis_client=redis_client,
            key_prefix="plane:rl:api",
        )
        self.auth_limiter = (
            RateLimiter(
                requests_per_minute=auth_requests_per_minute,
                redis_url=redis_url,
                redis_client=redis_client,
                key_prefix="plane:rl:auth",
            )
            if auth_requests_per_minute is not None
            else None
        )
        self.trust_proxy_headers = trust_proxy_headers
        self._trusted_networks = []
        for cidr in (trusted_proxy_ips or ("127.0.0.1/32", "::1/128")):
            try:
                self._trusted_networks.append(ipaddress.ip_network(str(cidr).strip(), strict=False))
            except ValueError:
                pass
        self.exempt_prefixes = ("/static", "/assets", "/favicon.ico", "/health")
        self.auth_prefixes = ("/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/otp/")

    def _is_trusted_proxy(self, peer_ip: Optional[str]) -> bool:
        if not peer_ip or not self._trusted_networks:
            return False
        try:
            addr = ipaddress.ip_address(peer_ip)
        except ValueError:
            return False
        return any(addr in net for net in self._trusted_networks)

    def _extract_client_ip(self, request: Request) -> str:
        peer_ip = request.client.host if request.client else "127.0.0.1"
        if self.trust_proxy_headers and self._is_trusted_proxy(peer_ip):
            cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
            if cf_ip:
                return cf_ip
            xff = request.headers.get("x-forwarded-for") or ""
            if xff:
                # Take the rightmost non-trusted hop appended by our proxy edge
                hops = [h.strip() for h in xff.split(",") if h.strip()]
                for hop in reversed(hops):
                    if not self._is_trusted_proxy(hop):
                        return hop
                if hops:
                    return hops[0]
        return peer_ip

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path

        # Bypass static files, API documentation, and health checks
        if any(path.startswith(prefix) for prefix in self.exempt_prefixes):
            return await call_next(request)

        client_ip = self._extract_client_ip(request)

        active_limiter = self.limiter
        if self.auth_limiter and any(path.startswith(prefix) for prefix in self.auth_prefixes):
            active_limiter = self.auth_limiter

        is_limited, remaining, retry_after = await active_limiter.acheck_rate_limited(client_ip)

        if is_limited:
            return JSONResponse(
                status_code=429,
                content={
                    "status": "error",
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Too many requests. Please slow down and try again shortly.",
                    "retry_after_seconds": retry_after,
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(active_limiter.requests_per_minute),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(active_limiter.requests_per_minute)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
