"""Fixed-window rate limiting.

Uses Redis when configured (shared across instances) and an in-process dictionary
otherwise (adequate for a single instance / local development).
"""

import logging
import threading
import time

from fastapi import HTTPException, Request, status

from app.common.config import get_settings
from app.common.deps import client_ip

_lock = threading.Lock()
_counters: dict[str, tuple[int, int]] = {}  # key -> (window_start, count)
_redis_client = None


def _redis():  # type: ignore[no-untyped-def]
    global _redis_client
    url = get_settings().redis_url
    if not url:
        return None
    if _redis_client is None:
        import redis

        _redis_client = redis.Redis.from_url(url, socket_timeout=2)
    return _redis_client


def hit(key: str, limit: int, window_seconds: int = 60) -> bool:
    """Count one hit; return False when the limit for the current window is exceeded."""
    window = int(time.time() // window_seconds)
    client = _redis()
    if client is not None:
        try:
            redis_key = f"ratelimit:{key}:{window}"
            count = client.incr(redis_key)
            if count == 1:
                client.expire(redis_key, window_seconds)
            return int(count) <= limit
        except Exception:  # noqa: BLE001 - fall back to local counting if Redis is down
            logging.getLogger("codeforge.ratelimit").warning("Redis unavailable; using in-process rate limiting")
    with _lock:
        start, count = _counters.get(key, (window, 0))
        if start != window:
            start, count = window, 0
        count += 1
        _counters[key] = (start, count)
        if len(_counters) > 10_000:  # bound memory
            for stale in [k for k, (w, _) in _counters.items() if w != window]:
                _counters.pop(stale, None)
        return count <= limit


def reset() -> None:
    with _lock:
        _counters.clear()


def auth_rate_limit(request: Request) -> None:
    limit = get_settings().auth_rate_limit_per_minute
    if not hit(f"auth:{client_ip(request)}", limit):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many attempts, try again in a minute")
