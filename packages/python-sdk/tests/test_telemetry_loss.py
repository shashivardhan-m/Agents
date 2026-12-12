"""Tests for explicit buffer overflow policies and observable telemetry loss counters."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import httpx
import orjson
import pytest

from agent_reliability import BufferFullError, Client, OverflowPolicy


def test_drop_oldest_overflow_policy_records_drops_and_events():
    """drop_oldest evicts oldest buffered trace and records diagnostic events."""
    events: list[dict] = []

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=3,
        max_retries=0,
        overflow_policy=OverflowPolicy.DROP_OLDEST,
        on_telemetry_event=events.append,
        transport=httpx.MockTransport(failing_handler),
    )

    # Enqueue 2 (below buffer_size=3)
    with client.trace("t1") as t1:
        pass
    with client.trace("t2") as t2:
        pass
    # Direct telemetry enqueue without auto-flush to verify overflow cleanly
    client._telemetry.enqueue({"trace_id": "t3", "name": "t3"})
    client._telemetry.enqueue({"trace_id": "t4", "name": "t4"})

    buffered_ids = [item["trace_id"] for item in client._buffer]
    assert buffered_ids == [t2.trace_id, "t3", "t4"]
    assert t1.trace_id not in buffered_ids

    stats = client.get_stats()
    assert stats.dropped_traces == 1
    assert any(e["event"] == "trace_dropped" and e["trace_id"] == t1.trace_id for e in events)
    client._http_client.close()


def test_drop_newest_overflow_policy_preserves_oldest():
    """drop_newest discards incoming trace when buffer is saturated."""
    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=2,
        max_retries=0,
        overflow_policy="drop_newest",
    )
    try:
        client._telemetry.enqueue({"trace_id": "a"})
        client._telemetry.enqueue({"trace_id": "b"})
        client._telemetry.enqueue({"trace_id": "c"})

        assert [item["trace_id"] for item in client._buffer] == ["a", "b"]
        assert client.stats.dropped_traces == 1
    finally:
        client._http_client.close()


def test_raise_overflow_policy_raises_buffer_full_error():
    """overflow_policy='raise' raises BufferFullError and increments dropped_traces."""
    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=2,
        max_retries=0,
        overflow_policy="raise",
    )
    try:
        client._telemetry.enqueue({"trace_id": "a"})
        client._telemetry.enqueue({"trace_id": "b"})
        with pytest.raises(BufferFullError):
            client._telemetry.enqueue({"trace_id": "c"})
        assert client.stats.dropped_traces == 1
    finally:
        client._http_client.close()


def test_failed_batch_requeue_preserves_order_and_accounts_all_traces():
    """Failed flushes re-queue traces at front and account for every trace."""
    fail = True
    delivered_names: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if fail:
            return httpx.Response(503)
        payload = orjson.loads(request.content)
        delivered_names.extend(t["name"] for t in payload["traces"])
        return httpx.Response(204)

    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=5,
        max_retries=0,
        overflow_policy="drop_oldest",
        transport=httpx.MockTransport(handler),
    )

    with client.trace("first"):
        pass
    with client.trace("second"):
        pass
    client.flush()  # Fails with 503, re-queues at front

    assert client.stats.failed_batches == 1
    assert client.stats.buffered_traces == 2

    # Add a third trace after failed flush, then succeed
    fail = False
    with client.trace("third"):
        pass
    client.flush()
    client.close()

    assert delivered_names == ["first", "second", "third"]
    assert client.stats.delivered_traces == 3
    assert client.stats.dropped_traces == 0


def test_concurrent_buffer_accounting_never_loses_track():
    """Under concurrent threads + flushes, delivered + dropped + rejected + buffered == enqueued."""
    delivered: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = orjson.loads(request.content)
        delivered.extend(t["trace_id"] for t in payload["traces"])
        return httpx.Response(204)

    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=5,
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )

    def submit_traces(worker_id: int) -> None:
        for i in range(10):
            with client.trace(f"w{worker_id}-{i}"):
                pass

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(submit_traces, range(6)))

    client.close()
    stats = client.get_stats()
    assert stats.enqueued_traces == 60
    assert (
        stats.delivered_traces
        + stats.dropped_traces
        + stats.rejected_traces
        + stats.buffered_traces
        == stats.enqueued_traces
    )
    assert stats.delivered_traces == len(delivered)
