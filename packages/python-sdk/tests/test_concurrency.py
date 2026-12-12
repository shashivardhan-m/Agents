"""Concurrency and ContextVar isolation tests for sync Client and AsyncClient."""

from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import orjson
import pytest

from agent_reliability import AsyncClient, Client


def _capture_sync_transport(captured: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = orjson.loads(request.content)
        captured.extend(body["traces"])
        return httpx.Response(204)

    return httpx.MockTransport(handler)


def _capture_async_transport(captured: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = orjson.loads(request.content)
        captured.extend(body["traces"])
        return httpx.Response(204)

    return httpx.MockTransport(handler)


def test_sync_concurrent_threads_strict_trace_and_span_isolation():
    """Concurrent threads sharing one Client never cross-attach spans."""
    captured: list[dict] = []
    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=50,
        transport=_capture_sync_transport(captured),
    )

    def worker(worker_idx: int) -> str:
        with client.trace(f"worker-trace-{worker_idx}") as trace:
            with client.span(f"root-{worker_idx}", span_type="agent") as root:
                time.sleep(0.01 * ((worker_idx % 3) + 1))
                with client.span(f"child-{worker_idx}", span_type="llm") as child:
                    child.set_provider("openai", "gpt-4")
                    child.set_token_usage(input_tokens=10 + worker_idx, output_tokens=5)
                    time.sleep(0.005)
                    assert child.parent_span_id == root.span_id
                    assert child.trace_id == trace.trace_id
                # After child exits, root must still be current parent
                with client.span(f"sibling-{worker_idx}", span_type="tool") as sibling:
                    assert sibling.parent_span_id == root.span_id
                    assert sibling.trace_id == trace.trace_id
            return trace.trace_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        trace_ids = list(pool.map(worker, range(16)))

    client.flush()
    client.close()

    assert len(captured) == 16
    by_id = {t["trace_id"]: t for t in captured}
    assert set(by_id.keys()) == set(trace_ids)

    for idx, tid in enumerate(trace_ids):
        trace_payload = by_id[tid]
        assert trace_payload["name"] == f"worker-trace-{idx}"
        assert trace_payload["status"] == "ended"
        spans = trace_payload["spans"]
        assert len(spans) == 3
        names = [s["span_name"] for s in spans]
        assert names == [f"root-{idx}", f"child-{idx}", f"sibling-{idx}"]
        root_id = spans[0]["span_id"]
        assert spans[0]["parent_span_id"] is None
        assert spans[1]["parent_span_id"] == root_id
        assert spans[2]["parent_span_id"] == root_id
        assert all(s["trace_id"] == tid for s in spans)


@pytest.mark.asyncio
async def test_async_concurrent_tasks_strict_trace_and_span_isolation():
    """Concurrent asyncio tasks sharing one AsyncClient never cross-attach spans."""
    captured: list[dict] = []
    client = AsyncClient(
        api_key="arp_test_key_1234567890",
        buffer_size=50,
        transport=_capture_async_transport(captured),
    )

    async def task_fn(task_idx: int) -> str:
        async with client.trace(f"async-trace-{task_idx}") as trace:
            async with client.span(f"root-{task_idx}", span_type="agent") as root:
                await asyncio.sleep(0.005 * ((task_idx % 4) + 1))
                async with client.span(f"llm-{task_idx}", span_type="llm") as llm:
                    llm.set_provider("anthropic", "claude-3-5-sonnet")
                    llm.set_token_usage(input_tokens=100 + task_idx, output_tokens=25)
                    await asyncio.sleep(0.005)
                    assert llm.parent_span_id == root.span_id
                    assert llm.trace_id == trace.trace_id
                async with client.span(f"tool-{task_idx}", span_type="tool") as tool:
                    assert tool.parent_span_id == root.span_id
            return trace.trace_id

    trace_ids = await asyncio.gather(*(task_fn(i) for i in range(16)))
    await client.flush()
    await client.close()

    assert len(captured) == 16
    by_id = {t["trace_id"]: t for t in captured}
    assert set(by_id.keys()) == set(trace_ids)

    for idx, tid in enumerate(trace_ids):
        trace_payload = by_id[tid]
        assert trace_payload["name"] == f"async-trace-{idx}"
        spans = trace_payload["spans"]
        assert [s["span_name"] for s in spans] == [
            f"root-{idx}",
            f"llm-{idx}",
            f"tool-{idx}",
        ]
        root_id = spans[0]["span_id"]
        assert spans[1]["parent_span_id"] == root_id
        assert spans[2]["parent_span_id"] == root_id
        assert all(s["trace_id"] == tid for s in spans)


def test_nested_spans_and_exception_context_restoration():
    """Exceptions inside nested spans/traces record error status and restore ContextVars cleanly."""
    captured: list[dict] = []
    client = Client(
        api_key="arp_test_key_1234567890",
        buffer_size=10,
        transport=_capture_sync_transport(captured),
    )

    with pytest.raises(ValueError, match="boom"):
        with client.trace("failing-trace"):
            with client.span("outer", span_type="agent") as outer:
                with client.span("inner", span_type="tool") as inner:
                    assert inner.parent_span_id == outer.span_id
                    raise ValueError("boom")

    # Context must be completely restored after exception
    with pytest.raises(RuntimeError, match="within a trace context"):
        client.span("orphan-span")

    # Subsequent trace works with clean empty stack
    with client.trace("healthy-trace") as healthy:
        with client.span("fresh-root", span_type="llm") as fresh:
            assert fresh.parent_span_id is None
            assert fresh.trace_id == healthy.trace_id

    client.close()

    assert len(captured) == 2
    failed = captured[0]
    assert failed["status"] == "error"
    assert len(failed["spans"]) == 2
    assert all(s["status"] == "error" for s in failed["spans"])
    assert failed["spans"][1]["error_type"] == "ValueError"
    assert failed["spans"][1]["sanitized_error"] == "boom"

    ok = captured[1]
    assert ok["status"] == "ended"
    assert len(ok["spans"]) == 1
    assert ok["spans"][0]["parent_span_id"] is None


@pytest.mark.asyncio
async def test_async_trace_ctx_and_exception_restoration():
    """AsyncClient.trace_ctx works and restores ContextVars on exceptions."""
    captured: list[dict] = []
    client = AsyncClient(
        api_key="arp_test_key_1234567890",
        buffer_size=10,
        transport=_capture_async_transport(captured),
    )

    with pytest.raises(RuntimeError, match="async boom"):
        async with client.trace_ctx("async-fail"):
            async with client.span("step-1", span_type="chain"):
                raise RuntimeError("async boom")

    with pytest.raises(RuntimeError, match="within a trace context"):
        client.span("orphan")

    async with client.trace_ctx("async-ok") as ok_trace:
        async with client.span("step-ok", span_type="llm") as sp:
            assert sp.parent_span_id is None
            assert sp.trace_id == ok_trace.trace_id

    await client.close()

    assert len(captured) == 2
    assert captured[0]["status"] == "error"
    assert captured[0]["spans"][0]["status"] == "error"
    assert captured[1]["status"] == "ended"
    assert captured[1]["spans"][0]["status"] == "ended"
