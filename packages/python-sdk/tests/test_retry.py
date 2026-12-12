"""Deterministic retry classification, backoff, and Retry-After tests."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from agent_reliability import AsyncClient, Client
from agent_reliability._retry import compute_backoff_delay, parse_retry_after


def test_no_duplicated_transport_retries():
    """Both sync and async default transports must disable httpx built-in retries."""
    sync_client = Client(api_key="arp_test_key_1234567890", max_retries=3)
    async_client = AsyncClient(api_key="arp_test_key_1234567890", max_retries=3)
    try:
        assert sync_client._http_client._transport._pool._retries == 0
        assert async_client._http_client._transport._pool._retries == 0
    finally:
        sync_client._http_client.close()


@pytest.mark.parametrize("status_code", [429, 500, 502, 503, 504])
def test_sync_retries_transient_http_statuses(status_code: int):
    """Client retries 429 and selected 5xx statuses with bounded exponential backoff."""
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(status_code)
        return httpx.Response(204)

    client = Client(
        api_key="arp_test_key_1234567890",
        max_retries=3,
        base_retry_delay=0.5,
        max_retry_delay=5.0,
        jitter_ratio=0.2,
        transport=httpx.MockTransport(handler),
        _sleep=sleeps.append,
        _rng=random.Random(42),
    )

    with client.trace("retryable-trace"):
        pass
    client.flush()
    client.close()

    assert attempts == 3
    assert len(sleeps) == 2
    assert 0.5 <= sleeps[0] <= 0.6
    assert 1.0 <= sleeps[1] <= 1.2
    stats = client.get_stats()
    assert stats.delivered_traces == 1
    assert stats.retried_attempts == 2
    assert stats.rejected_traces == 0


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 409, 422, 501])
def test_sync_does_not_retry_permanent_failures(status_code: int):
    """Client never retries permanent 4xx/501 failures and drops/rejects instead of looping."""
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status_code, json={"detail": "rejected"})

    client = Client(
        api_key="arp_test_key_1234567890",
        max_retries=4,
        transport=httpx.MockTransport(handler),
        _sleep=sleeps.append,
    )

    with client.trace("permanent-fail-trace"):
        pass
    client.flush()
    client.close()

    assert attempts == 1
    assert sleeps == []
    stats = client.get_stats()
    assert stats.delivered_traces == 0
    assert stats.rejected_traces == 1
    assert stats.retried_attempts == 0
    assert stats.buffered_traces == 0


def test_sync_retries_timeout_and_connect_errors():
    """Client retries ConnectError and ReadTimeout up to max_retries."""
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("refused")
        if attempts == 2:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(204)

    client = Client(
        api_key="arp_test_key_1234567890",
        max_retries=3,
        base_retry_delay=0.25,
        jitter_ratio=0.0,
        transport=httpx.MockTransport(handler),
        _sleep=sleeps.append,
    )

    with client.trace("transient-net-trace"):
        pass
    client.flush()
    client.close()

    assert attempts == 3
    assert sleeps == [0.25, 0.5]
    assert client.stats.delivered_traces == 1
    assert client.stats.retried_attempts == 2


def test_retry_after_seconds_and_http_date_respected_and_bounded():
    """Retry-After numeric and HTTP-date headers are honored and capped at max_retry_delay."""
    sleeps: list[float] = []
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "4"})
        if attempts == 2:
            return httpx.Response(503, headers={"Retry-After": "999"})
        return httpx.Response(204)

    client = Client(
        api_key="arp_test_key_1234567890",
        max_retries=3,
        base_retry_delay=0.5,
        max_retry_delay=10.0,
        jitter_ratio=0.0,
        transport=httpx.MockTransport(handler),
        _sleep=sleeps.append,
    )

    with client.trace("retry-after-trace"):
        pass
    client.flush()
    client.close()

    assert sleeps == [4.0, 10.0]

    # HTTP-date parsing
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    future = format_datetime(now + timedelta(seconds=7), usegmt=True)
    assert parse_retry_after(future, now=now) == pytest.approx(7.0)
    assert compute_backoff_delay(0, base_delay=0.5, max_delay=10.0, jitter_ratio=0.0, retry_after=7.0) == 7.0


@pytest.mark.asyncio
async def test_async_retry_classification_and_backoff():
    """AsyncClient retries 429/timeout and skips retries on 401."""
    sleeps: list[float] = []
    attempts = 0

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        if attempts == 2:
            return httpx.Response(502)
        return httpx.Response(204)

    client = AsyncClient(
        api_key="arp_test_key_1234567890",
        max_retries=3,
        base_retry_delay=0.5,
        max_retry_delay=10.0,
        jitter_ratio=0.0,
        transport=httpx.MockTransport(handler),
        _sleep=fake_sleep,
    )

    async with client.trace("async-retry"):
        pass
    await client.flush()
    await client.close()

    assert attempts == 3
    assert sleeps == [2.0, 1.0]
    assert client.stats.delivered_traces == 1
    assert client.stats.retried_attempts == 2

    # Permanent 401 on AsyncClient
    perm_attempts = 0
    perm_sleeps: list[float] = []

    async def perm_sleep(seconds: float) -> None:
        perm_sleeps.append(seconds)

    def perm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal perm_attempts
        perm_attempts += 1
        return httpx.Response(401)

    perm_client = AsyncClient(
        api_key="arp_test_key_1234567890",
        max_retries=3,
        transport=httpx.MockTransport(perm_handler),
        _sleep=perm_sleep,
    )
    async with perm_client.trace("async-401"):
        pass
    await perm_client.flush()
    await perm_client.close()

    assert perm_attempts == 1
    assert perm_sleeps == []
    assert perm_client.stats.rejected_traces == 1
    assert perm_client.stats.delivered_traces == 0
