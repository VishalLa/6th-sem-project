from __future__ import annotations

import logging
from typing import Callable, TypeVar
from urllib.parse import urlsplit, urlunsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from config import getRateLimitSettings, getSettings

logger = logging.getLogger(__name__)
F = TypeVar("F", bound=Callable)


def limiter_redis_url() -> str:
    """Use the rate-limit Redis URL, or the app Redis URL and configured DB."""
    settings = getRateLimitSettings()
    redis_url = settings.RATELIMIT_REDIS_URL or getSettings().REDIS_URL
    parts = urlsplit(redis_url)

    # An explicitly selected DB in RATELIMIT_REDIS_URL takes precedence.
    if settings.RATELIMIT_REDIS_URL and parts.path not in ("", "/"):
        return redis_url

    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            f"/{settings.RATELIMIT_REDIS_DB}",
            parts.query,
            parts.fragment,
        )
    )


def ip_key(request: Request) -> str:
    return get_remote_address(request)


def user_or_ip_key(request: Request) -> str:
    """Use the authenticated identity set by auth middleware, then client IP."""
    identity = getattr(request.state, "user_id", None)
    if identity is None:
        user = getattr(request.state, "user", None)
        if isinstance(user, dict):
            identity = user.get("id") or user.get("sub")
        elif user is not None:
            identity = getattr(user, "id", None) or getattr(user, "sub", None)

    return str(identity) if identity is not None else ip_key(request)


rate_limit_settings = getRateLimitSettings()

limiter = Limiter(
    key_func=ip_key,
    default_limits=[rate_limit_settings.RATELIMIT_DEFAULT],
    storage_uri=limiter_redis_url(),
    strategy="sliding-window-counter",
    headers_enabled=False,
    swallow_errors=True,
    key_prefix="flow-matrix:rl",
    enabled=rate_limit_settings.RATELIMIT_ENABLED,
)


def rate_limit(tier: str) -> Callable[[F], F]:
    """Apply one configured limit tier to a SlowAPI compatible FastAPI route."""
    tier_fields = {
        "auth": ("RATELIMIT_AUTH", ip_key),
        "heavy": ("RATELIMIT_HEAVY", user_or_ip_key),
        "normal": ("RATELIMIT_NORMAL", user_or_ip_key),
        "poll": ("RATELIMIT_POLL", user_or_ip_key),
    }
    if tier not in tier_fields:
        raise ValueError(f"Unknown rate limit tier: {tier}")

    setting_name, key_func = tier_fields[tier]
    limit_value = getattr(rate_limit_settings, setting_name)

    def decorate(function: F) -> F:
        return limiter.limit(limit_value, key_func=key_func)(function)

    return decorate


async def handle_rate_limit_exceeded(
    request: Request, error: RateLimitExceeded
) -> JSONResponse:
    logger.warning(
        "Rate limit exceeded: limit=%s ip=%s",
        error.detail,
        ip_key(request),
    )
    return JSONResponse(
        status_code=429,
        content={"error": "Too Many Requests", "message": error.detail},
    )
