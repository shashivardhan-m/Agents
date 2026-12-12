"""Retry classification, bounded exponential backoff with jitter, and Retry-After parsing."""

from __future__ import annotations

import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})

RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.RemoteProtocolError,
    httpx.NetworkError,
)


def parse_retry_after(
    header_value: str | None,
    *,
    now: datetime | None = None,
) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into delay seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        target = parsedate_to_datetime(raw)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return max(0.0, (target - current).total_seconds())
    except (TypeError, ValueError):
        return None


def classify_failure(
    exc: BaseException,
    *,
    now: datetime | None = None,
) -> tuple[bool, str, float | None]:
    """Classify an exception as retryable or permanent.

    Returns:
        (is_retryable, reason, retry_after_seconds)
    """
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        if status_code in RETRYABLE_STATUS_CODES:
            retry_after = parse_retry_after(
                exc.response.headers.get("Retry-After"),
                now=now,
            )
            return True, f"http_{status_code}", retry_after
        return False, f"http_{status_code}", None

    if isinstance(exc, RETRYABLE_EXCEPTIONS):
        return True, type(exc).__name__, None

    return False, type(exc).__name__, None


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay: float = 0.5,
    max_delay: float = 30.0,
    jitter_ratio: float = 0.25,
    retry_after: float | None = None,
    rng: random.Random | None = None,
) -> float:
    """Compute bounded exponential backoff with jitter, respecting Retry-After."""
    exp_delay = min(max_delay, base_delay * (2**attempt))
    rand = rng if rng is not None else random
    jitter = rand.uniform(0.0, exp_delay * jitter_ratio) if jitter_ratio > 0 else 0.0
    computed = min(max_delay, exp_delay + jitter)

    if retry_after is not None:
        return min(max_delay, max(computed, max(0.0, retry_after)))
    return computed
