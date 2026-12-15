"""Synchronous client for Agent Reliability Platform."""

from __future__ import annotations

import json
import logging
import random
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

import httpx

from agent_reliability._retry import classify_failure, compute_backoff_delay
from agent_reliability._telemetry import (
    OverflowPolicy,
    TelemetryBuffer,
    TelemetryStats,
    parse_batch_outcomes,
)
from agent_reliability.span import Span
from agent_reliability.trace import Trace
from agent_reliability.trace_context import extract_trace_context, inject_trace_headers

logger = logging.getLogger(__name__)


class Client:
    """Synchronous client for submitting traces to ARP.

    Context isolation:
        Uses `contextvars.ContextVar` with immutable span stacks and token-based
        restoration so concurrent threads sharing one `Client` instance cannot
        cross-attach spans or corrupt active trace state.

    Delivery guarantees:
        Provides best-effort at-least-once delivery for buffered traces within
        `buffer_size` and `max_retries`. Transient transport errors, timeouts,
        HTTP 429, and retryable 5xx responses (500, 502, 503, 504) are retried
        with bounded exponential backoff + jitter (respecting `Retry-After`).
        Permanent 4xx rejections (400, 401, 403, 404, 422, etc.) and 501 are NOT
        retried and are counted in `rejected_traces`. Buffer saturation obeys the
        configured `overflow_policy` and increments `dropped_traces`. Exactly-once
        delivery is NOT claimed; the backend deduplicates retried `trace_id`s.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "http://localhost:8000",
        timeout: float = 30.0,
        max_retries: int = 3,
        buffer_size: int = 100,
        capture_content: bool = False,
        overflow_policy: OverflowPolicy | str = OverflowPolicy.DROP_OLDEST,
        base_retry_delay: float = 0.5,
        max_retry_delay: float = 30.0,
        jitter_ratio: float = 0.25,
        on_telemetry_event: Callable[[dict[str, Any]], None] | None = None,
        transport: httpx.BaseTransport | None = None,
        _sleep: Callable[[float], None] | None = None,
        _rng: random.Random | None = None,
    ):
        if not api_key:
            raise ValueError("api_key is required")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")

        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._buffer_size = buffer_size
        self._capture_content = capture_content
        self._base_retry_delay = base_retry_delay
        self._max_retry_delay = max_retry_delay
        self._jitter_ratio = jitter_ratio
        self._sleep = _sleep or time.sleep
        self._rng = _rng

        # Single retry layer only: disable transport-level retries.
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout),
            "headers": {
                "Content-Type": "application/json",
                "X-API-Key": api_key,
            },
            "transport": transport if transport is not None else httpx.HTTPTransport(retries=0),
        }
        self._http_client = httpx.Client(**client_kwargs)

        self._telemetry = TelemetryBuffer(
            max_size=buffer_size,
            overflow_policy=overflow_policy,
            on_event=on_telemetry_event,
        )
        self._buffer = self._telemetry.deque
        self._flush_lock = threading.Lock()

        # ContextVar state per Client instance with immutable defaults (no shared mutable state).
        self._trace_ctx_var: ContextVar[Trace | None] = ContextVar(
            f"arp_sync_trace_{id(self)}", default=None
        )
        self._span_stack_var: ContextVar[tuple[Span, ...]] = ContextVar(
            f"arp_sync_span_stack_{id(self)}", default=()
        )

    @property
    def api_key_prefix(self) -> str:
        """Get the API key prefix (first 8 chars)."""
        return self._api_key[:8]

    @property
    def stats(self) -> TelemetryStats:
        """Return a thread-safe snapshot of telemetry delivery metrics."""
        return self._telemetry.snapshot()

    def get_stats(self) -> TelemetryStats:
        """Return a thread-safe snapshot of telemetry delivery metrics."""
        return self._telemetry.snapshot()

    def trace(
        self,
        name: str,
        *,
        environment: str = "development",
        metadata: dict[str, Any] | None = None,
        provenance: str = "user_submitted",
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        traceparent: str | None = None,
    ) -> Trace:
        """Create a new trace context manager (optionally continuing distributed context)."""
        resolved_trace_id = trace_id
        resolved_parent = parent_span_id
        resolved_meta = dict(metadata) if metadata is not None else None
        if traceparent:
            parsed = extract_trace_context({"traceparent": traceparent})
            if parsed:
                resolved_trace_id = resolved_trace_id or parsed["trace_id"]
                resolved_parent = resolved_parent or parsed.get("parent_span_id") or None
        if trace_id or parent_span_id or traceparent:
            resolved_meta = dict(resolved_meta or {})
            resolved_meta.setdefault("distributed_trace", True)
        tr = Trace(
            client=self,
            trace_id=resolved_trace_id or str(uuid.uuid4()),
            name=name,
            environment=environment,
            start_time=datetime.now(timezone.utc),
            metadata=resolved_meta,
            provenance=provenance,
        )
        tr._remote_parent_span_id = resolved_parent
        return tr

    def inject_headers(self, headers: dict[str, str] | None = None) -> dict[str, str]:
        """Inject W3C traceparent and ARP context headers from active trace/span."""
        return inject_trace_headers(headers, client=self)

    @contextmanager
    def trace_ctx(
        self,
        name: str,
        *,
        environment: str = "development",
        metadata: dict[str, Any] | None = None,
        provenance: str = "user_submitted",
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        traceparent: str | None = None,
    ) -> Iterator[Trace]:
        """Create a trace context manager (explicit context style)."""
        with self.trace(
            name,
            environment=environment,
            metadata=metadata,
            provenance=provenance,
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            traceparent=traceparent,
        ) as trace:
            yield trace

    def span(
        self,
        name: str,
        span_type: str = "custom",
        parent_span_id: str | None = None,
    ) -> Span:
        """Create a new span context manager within the active ContextVar trace."""
        active_trace = self._trace_ctx_var.get()
        if active_trace is None:
            raise RuntimeError("span() must be called within a trace context")

        resolved_parent = (
            parent_span_id
            or self._get_current_parent_span_id()
            or getattr(active_trace, "_remote_parent_span_id", None)
        )
        return Span(
            client=self,
            trace_id=active_trace.trace_id,
            span_id=str(uuid.uuid4()),
            name=name,
            span_type=span_type,
            parent_span_id=resolved_parent,
            start_time=datetime.now(timezone.utc),
        )

    def _get_current_parent_span_id(self) -> str | None:
        """Get the current span ID from the ContextVar stack."""
        stack = self._span_stack_var.get()
        if stack:
            return stack[-1].span_id
        return None

    def _submit_trace(self, trace: Trace) -> None:
        """Enqueue a completed trace and auto-flush when buffer reaches capacity."""
        trace_data = trace.to_dict(self._capture_content)
        current_len = self._telemetry.enqueue(trace_data)

        if current_len >= self._buffer_size:
            self.flush()

    def flush(self) -> None:
        """Flush buffered traces to the server with classified retry handling."""
        with self._flush_lock:
            traces = self._telemetry.drain()
            if not traces:
                return

            payload = json.dumps({"traces": traces}, default=str).encode()

            for attempt in range(self._max_retries + 1):
                try:
                    response = self._http_client.post(
                        f"{self._base_url}/api/v1/traces/batch",
                        content=payload,
                    )
                    response.raise_for_status()
                    (
                        has_outcomes,
                        delivered_count,
                        duplicate_count,
                        rejected_items,
                        retryable_items,
                    ) = parse_batch_outcomes(response, traces)
                    if not has_outcomes:
                        self._telemetry.record_delivered(len(traces))
                        logger.debug("Flushed %d traces", len(traces))
                        return

                    if delivered_count > 0:
                        self._telemetry.record_delivered(
                            delivered_count, duplicates=duplicate_count
                        )
                    if rejected_items:
                        self._telemetry.record_rejected(rejected_items, "batch_item_rejected")

                    if not retryable_items:
                        return

                    if attempt >= self._max_retries:
                        self._telemetry.record_failed_batch(
                            len(retryable_items), "batch_item_retryable_exhausted"
                        )
                        self._telemetry.requeue_front(retryable_items)
                        return

                    traces = retryable_items
                    payload = json.dumps({"traces": traces}, default=str).encode()
                    delay = compute_backoff_delay(
                        attempt,
                        base_delay=self._base_retry_delay,
                        max_delay=self._max_retry_delay,
                        jitter_ratio=self._jitter_ratio,
                        rng=self._rng,
                    )
                    self._telemetry.record_retry(
                        len(traces), attempt + 1, "batch_item_retryable", delay
                    )
                    self._sleep(delay)
                    continue
                except Exception as exc:
                    retryable, reason, retry_after = classify_failure(exc)
                    if not retryable:
                        self._telemetry.record_rejected(traces, reason)
                        return

                    if attempt >= self._max_retries:
                        self._telemetry.record_failed_batch(len(traces), reason)
                        logger.warning(
                            "Failed to flush %d trace(s) after %d attempt(s) (%s); re-queueing",
                            len(traces),
                            self._max_retries + 1,
                            reason,
                        )
                        self._telemetry.requeue_front(traces)
                        return

                    delay = compute_backoff_delay(
                        attempt,
                        base_delay=self._base_retry_delay,
                        max_delay=self._max_retry_delay,
                        jitter_ratio=self._jitter_ratio,
                        retry_after=retry_after,
                        rng=self._rng,
                    )
                    self._telemetry.record_retry(len(traces), attempt + 1, reason, delay)
                    self._sleep(delay)

    def close(self) -> None:
        """Close the client and flush remaining buffered traces."""
        try:
            self.flush()
        finally:
            self._http_client.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
