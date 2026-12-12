"""SDK unit tests for Option B per-trace batch ingestion outcomes."""

from __future__ import annotations

import httpx
import orjson
import pytest

from agent_reliability import AsyncClient, Client


def test_sync_batch_partial_outcomes_preserve_valid_and_retry_only_retryable():
    """Mixed batch: accepted+duplicate counted delivered, rejected dropped permanently, only retryable retried."""
    seen_batches: list[list[str]] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = orjson.loads(request.content)
        trace_ids = [t["trace_id"] for t in body["traces"]]
        seen_batches.append(trace_ids)

        if len(seen_batches) == 1:
            return httpx.Response(
                200,
                json={
                    "accepted": 1,
                    "duplicates": 1,
                    "rejected": 1,
                    "retryable": 1,
                    "results": [
                        {"index": 0, "trace_id": trace_ids[0], "status": "accepted", "http_status": 201},
                        {"index": 1, "trace_id": trace_ids[1], "status": "duplicate", "http_status": 200},
                        {"index": 2, "trace_id": trace_ids[2], "status": "rejected", "http_status": 422, "detail": "bad"},
                        {"index": 3, "trace_id": trace_ids[3], "status": "retryable", "http_status": 503, "detail": "retry"},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "accepted": 1,
                "duplicates": 0,
                "rejected": 0,
                "retryable": 0,
                "results": [
                    {"index": 0, "trace_id": trace_ids[0], "status": "accepted", "http_status": 201},
                ],
            },
        )

    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=10,
        max_retries=2,
        jitter_ratio=0.0,
        transport=httpx.MockTransport(handler),
        _sleep=sleeps.append,
    )

    ids = []
    for i in range(4):
        with client.trace(f"t-{i}") as tr:
            ids.append(tr.trace_id)
    client.flush()
    client.close()

    assert len(seen_batches) == 2
    assert seen_batches[0] == ids
    # Only index 3 (retryable) was retried!
    assert seen_batches[1] == [ids[3]]
    assert sleeps == [0.5]

    stats = client.get_stats()
    assert stats.enqueued_traces == 4
    assert stats.delivered_traces == 3  # 1 accepted + 1 duplicate + 1 retried accepted
    assert stats.duplicate_traces == 1
    assert stats.rejected_traces == 1
    assert stats.retried_attempts == 1
    assert stats.buffered_traces == 0


@pytest.mark.asyncio
async def test_async_batch_partial_outcomes_preserve_valid_and_retry_only_retryable():
    """AsyncClient handles accepted, duplicate, rejected, and retryable per-trace outcomes accurately."""
    seen_batches: list[list[str]] = []
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        body = orjson.loads(request.content)
        trace_ids = [t["trace_id"] for t in body["traces"]]
        seen_batches.append(trace_ids)

        if len(seen_batches) == 1:
            return httpx.Response(
                200,
                json={
                    "accepted": 1,
                    "duplicates": 0,
                    "rejected": 1,
                    "retryable": 1,
                    "results": [
                        {"index": 0, "trace_id": trace_ids[0], "status": "accepted", "http_status": 201},
                        {"index": 1, "trace_id": trace_ids[1], "status": "rejected", "http_status": 409, "detail": "conflict"},
                        {"index": 2, "trace_id": trace_ids[2], "status": "retryable", "http_status": 503, "detail": "retry"},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "accepted": 1,
                "duplicates": 0,
                "rejected": 0,
                "retryable": 0,
                "results": [
                    {"index": 0, "trace_id": trace_ids[0], "status": "accepted", "http_status": 201},
                ],
            },
        )

    client = AsyncClient(
        api_key="arp_test_key_1234567890",
        buffer_size=10,
        max_retries=2,
        jitter_ratio=0.0,
        transport=httpx.MockTransport(handler),
        _sleep=fake_sleep,
    )

    ids = []
    for i in range(3):
        async with client.trace(f"at-{i}") as tr:
            ids.append(tr.trace_id)
    await client.flush()
    await client.close()

    assert seen_batches == [ids, [ids[2]]]
    assert sleeps == [0.5]
    stats = client.get_stats()
    assert stats.delivered_traces == 2
    assert stats.rejected_traces == 1
    assert stats.retried_attempts == 1
    assert stats.buffered_traces == 0
