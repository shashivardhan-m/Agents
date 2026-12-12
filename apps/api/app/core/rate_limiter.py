"""Redis-backed atomic sliding-window distributed rate limiter."""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, Response, status

from app.core.config import settings
from app.core.dependencies import extract_client_ip
from app.core.metrics import RATE_LIMIT_DECISIONS_TOTAL
from app.core.redis_client import get_async_redis

logger = logging.getLogger(__name__)

# Atomic sliding-window ZSET Lua script:
# KEYS[1]: rate limit key
# ARGV[1]: now_ms
# ARGV[2]: window_ms
# ARGV[3]: limit
# ARGV[4]: unique member
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

redis.call("ZREMRANGEBYSCORE", key, 0, now_ms - window_ms)
local count = redis.call("ZCARD", key)

if count >= limit then
  local oldest = redis.call("ZRANGE", key, 0, 0, "WITHSCORES")
  local reset_ms = window_ms
  if oldest[2] then
    reset_ms = math.max(1000, window_ms - (now_ms - tonumber(oldest[2])))
  end
  redis.call("PEXPIRE", key, window_ms)
  return {0, 0, math.ceil(reset_ms / 1000), count}
end

redis.call("ZADD", key, now_ms, member)
redis.call("PEXPIRE", key, window_ms)
local remaining = limit - (count + 1)
return {1, remaining, math.ceil(window_ms / 1000), count + 1}
"""


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    limit_getter: Callable[[], int]
    window_seconds: int
    fail_closed: bool
    identity_scope: str  # "ip" | "user" | "project" | "api_key"


RATE_LIMIT_POLICIES: dict[str, RateLimitPolicy] = {
    "register": RateLimitPolicy(
        name="register",
        limit_getter=lambda: settings.RATE_LIMIT_REGISTER_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="ip",
    ),
    "login": RateLimitPolicy(
        name="login",
        limit_getter=lambda: settings.RATE_LIMIT_LOGIN_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="ip",
    ),
    "refresh": RateLimitPolicy(
        name="refresh",
        limit_getter=lambda: settings.RATE_LIMIT_REFRESH_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="ip",
    ),
    "api_key_create": RateLimitPolicy(
        name="api_key_create",
        limit_getter=lambda: settings.RATE_LIMIT_API_KEY_CREATE_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="project",
    ),
    "trace_ingest": RateLimitPolicy(
        name="trace_ingest",
        limit_getter=lambda: settings.RATE_LIMIT_INGEST_PER_MIN,
        window_seconds=60,
        fail_closed=False,  # Fail-open with DB backpressure to keep durable telemetry ingestion up
        identity_scope="api_key",
    ),
    "batch_ingest": RateLimitPolicy(
        name="batch_ingest",
        limit_getter=lambda: settings.RATE_LIMIT_BATCH_INGEST_PER_MIN,
        window_seconds=60,
        fail_closed=False,
        identity_scope="api_key",
    ),
    "management_read": RateLimitPolicy(
        name="management_read",
        limit_getter=lambda: settings.RATE_LIMIT_MANAGEMENT_READ_PER_MIN,
        window_seconds=60,
        fail_closed=False,
        identity_scope="user",
    ),
    "management_write": RateLimitPolicy(
        name="management_write",
        limit_getter=lambda: settings.RATE_LIMIT_MANAGEMENT_WRITE_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="user",
    ),
    "analytics": RateLimitPolicy(
        name="analytics",
        limit_getter=lambda: settings.RATE_LIMIT_ANALYTICS_PER_MIN,
        window_seconds=60,
        fail_closed=False,
        identity_scope="project",
    ),
    "job_replay": RateLimitPolicy(
        name="job_replay",
        limit_getter=lambda: settings.RATE_LIMIT_JOB_REPLAY_PER_MIN,
        window_seconds=60,
        fail_closed=True,
        identity_scope="project",
    ),
}


def derive_rate_limit_subject(request: Request, policy: RateLimitPolicy) -> str:
    """Derive a non-sensitive Redis rate-limit key without storing secrets or raw API keys."""
    if policy.identity_scope == "api_key":
        proj_id = getattr(request.state, "project_id", None)
        api_key = request.headers.get("X-API-Key")
        if api_key:
            key_digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
            if proj_id:
                return f"proj:{proj_id}:k:{key_digest}"
            return f"k:{key_digest}"
        if proj_id:
            return f"proj:{proj_id}"
        return f"ip:{extract_client_ip(request)}"

    if policy.identity_scope == "project":
        proj_id = (
            getattr(request.state, "project_id", None)
            or request.path_params.get("project_id")
            or request.query_params.get("project_id")
        )
        user_id = getattr(request.state, "user_id", None)
        if proj_id and user_id:
            return f"proj:{proj_id}:u:{user_id}"
        if proj_id:
            return f"proj:{proj_id}"
        if user_id:
            return f"u:{user_id}"
        return f"ip:{extract_client_ip(request)}"

    if policy.identity_scope == "user":
        user_id = getattr(request.state, "user_id", None)
        if user_id:
            return f"u:{user_id}"
        return f"ip:{extract_client_ip(request)}"

    return f"ip:{extract_client_ip(request)}"


async def check_rate_limit(
    request: Request,
    response: Response,
    policy_name: str,
    *,
    subject_override: str | None = None,
) -> None:
    """Evaluate distributed rate limit for policy_name and attach response headers."""
    if not settings.RATE_LIMIT_ENABLED:
        return

    policy = RATE_LIMIT_POLICIES[policy_name]
    limit = max(1, int(policy.limit_getter()))
    subject = subject_override or derive_rate_limit_subject(request, policy)
    redis_key = f"arp:rl:{policy.name}:{subject}"
    now_ms = int(time.time() * 1000)
    window_ms = policy.window_seconds * 1000

    try:
        redis = get_async_redis()
        result = await redis.eval(
            _SLIDING_WINDOW_LUA,
            1,
            redis_key,
            str(now_ms),
            str(window_ms),
            str(limit),
            f"{now_ms}:{uuid.uuid4().hex}",
        )
        allowed = bool(int(result[0]))
        remaining = max(0, int(result[1]))
        reset_sec = max(1, int(result[2]))
    except Exception as exc:
        logger.warning(
            "Redis rate limiter unavailable policy=%s fail_closed=%s err=%s",
            policy.name,
            policy.fail_closed,
            type(exc).__name__,
        )
        if policy.fail_closed:
            RATE_LIMIT_DECISIONS_TOTAL.labels(
                policy=policy.name, decision="fail_closed", backend_state="down"
            ).inc()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiter temporarily unavailable; please retry shortly",
                headers={"Retry-After": "5"},
            ) from exc
        RATE_LIMIT_DECISIONS_TOTAL.labels(
            policy=policy.name, decision="fail_open", backend_state="down"
        ).inc()
        response.headers["X-RateLimit-Degraded"] = "true"
        return

    rl_headers = {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_sec),
    }
    request.state.rate_limit_headers = rl_headers
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv

    if not allowed:
        RATE_LIMIT_DECISIONS_TOTAL.labels(
            policy=policy.name, decision="limited", backend_state="up"
        ).inc()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded for {policy.name}",
            headers={
                "Retry-After": str(reset_sec),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_sec),
            },
        )

    RATE_LIMIT_DECISIONS_TOTAL.labels(
        policy=policy.name, decision="allowed", backend_state="up"
    ).inc()


def rate_limit_dependency(policy_name: str):
    """Create a FastAPI dependency enforcing `policy_name`."""

    async def _enforce(request: Request, response: Response) -> None:
        await check_rate_limit(request, response, policy_name)

    return Depends(_enforce)
