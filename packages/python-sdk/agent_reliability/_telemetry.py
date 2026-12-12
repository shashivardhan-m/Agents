"""Thread-safe telemetry buffer with explicit overflow policy and delivery counters."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

import orjson

logger = logging.getLogger(__name__)


class OverflowPolicy(str, Enum):
    """Explicit buffer overflow handling policy."""

    DROP_OLDEST = "drop_oldest"
    DROP_NEWEST = "drop_newest"
    RAISE = "raise"


class BufferFullError(RuntimeError):
    """Raised when telemetry buffer is full and overflow_policy='raise'."""


@dataclass(frozen=True)
class TelemetryStats:
    """Snapshot of telemetry delivery, retry, rejection, and drop counters."""

    enqueued_traces: int
    delivered_traces: int
    dropped_traces: int
    rejected_traces: int
    retried_attempts: int
    retried_traces: int
    failed_batches: int
    buffered_traces: int
    duplicate_traces: int = 0


class TelemetryBuffer:
    """Thread-safe bounded telemetry buffer with explicit overflow tracking.

    Delivery guarantee:
        At-least-once best-effort delivery while traces remain in memory and within
        configured `buffer_size` and `max_retries`. Process termination before flush,
        permanent HTTP rejections (4xx except 429), or buffer overflow under load
        will cause un-delivered traces to be rejected or dropped and counted explicitly.
        Exactly-once transport is NOT guaranteed; the backend deduplicates retried
        traces idempotently by `trace_id`.
    """

    def __init__(
        self,
        max_size: int,
        overflow_policy: OverflowPolicy | str = OverflowPolicy.DROP_OLDEST,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ):
        if max_size < 1:
            raise ValueError("buffer_size must be at least 1")
        self._max_size = max_size
        self._policy = OverflowPolicy(overflow_policy)
        self._on_event = on_event
        self._lock = threading.RLock()
        self.deque: deque[dict[str, Any]] = deque()

        self._enqueued_traces = 0
        self._delivered_traces = 0
        self._duplicate_traces = 0
        self._dropped_traces = 0
        self._rejected_traces = 0
        self._retried_attempts = 0
        self._retried_traces = 0
        self._failed_batches = 0

    @property
    def policy(self) -> OverflowPolicy:
        return self._policy

    def _emit(self, event_type: str, **details: Any) -> None:
        if self._on_event is not None:
            try:
                self._on_event({"event": event_type, **details})
            except Exception:
                logger.exception("Telemetry diagnostic callback failed")

    def enqueue(self, trace_data: dict[str, Any]) -> int:
        """Enqueue one trace payload under lock, enforcing overflow policy.

        Returns:
            Current buffer length after enqueue.
        """
        with self._lock:
            if len(self.deque) >= self._max_size:
                if self._policy == OverflowPolicy.DROP_OLDEST:
                    evicted = self.deque.popleft()
                    self._dropped_traces += 1
                    logger.warning(
                        "Telemetry buffer full (%d); dropped oldest trace %s",
                        self._max_size,
                        evicted.get("trace_id"),
                    )
                    self._emit(
                        "trace_dropped",
                        reason="buffer_overflow_drop_oldest",
                        trace_id=evicted.get("trace_id"),
                    )
                elif self._policy == OverflowPolicy.DROP_NEWEST:
                    self._dropped_traces += 1
                    logger.warning(
                        "Telemetry buffer full (%d); dropped newest trace %s",
                        self._max_size,
                        trace_data.get("trace_id"),
                    )
                    self._emit(
                        "trace_dropped",
                        reason="buffer_overflow_drop_newest",
                        trace_id=trace_data.get("trace_id"),
                    )
                    return len(self.deque)
                elif self._policy == OverflowPolicy.RAISE:
                    self._dropped_traces += 1
                    self._emit(
                        "trace_dropped",
                        reason="buffer_overflow_raise",
                        trace_id=trace_data.get("trace_id"),
                    )
                    raise BufferFullError(f"Telemetry buffer full (max_size={self._max_size})")

            self.deque.append(trace_data)
            self._enqueued_traces += 1
            return len(self.deque)

    def drain(self) -> list[dict[str, Any]]:
        """Atomically drain all buffered traces."""
        with self._lock:
            items = list(self.deque)
            self.deque.clear()
            return items

    def requeue_front(self, traces: list[dict[str, Any]]) -> None:
        """Re-insert failed batch traces at the front, respecting capacity and policy."""
        if not traces:
            return
        with self._lock:
            for trace_data in reversed(traces):
                if len(self.deque) >= self._max_size:
                    if self._policy == OverflowPolicy.DROP_OLDEST:
                        # Older traces are at the front; evict the incoming oldest item
                        self._dropped_traces += 1
                        logger.warning(
                            "Telemetry buffer full during requeue (%d); dropped trace %s",
                            self._max_size,
                            trace_data.get("trace_id"),
                        )
                        self._emit(
                            "trace_dropped",
                            reason="requeue_overflow_drop_oldest",
                            trace_id=trace_data.get("trace_id"),
                        )
                        continue
                    elif self._policy == OverflowPolicy.DROP_NEWEST:
                        evicted = self.deque.pop()
                        self._dropped_traces += 1
                        logger.warning(
                            "Telemetry buffer full during requeue (%d); dropped newest trace %s",
                            self._max_size,
                            evicted.get("trace_id"),
                        )
                        self._emit(
                            "trace_dropped",
                            reason="requeue_overflow_drop_newest",
                            trace_id=evicted.get("trace_id"),
                        )
                    elif self._policy == OverflowPolicy.RAISE:
                        self._dropped_traces += 1
                        self._emit(
                            "trace_dropped",
                            reason="requeue_overflow_raise",
                            trace_id=trace_data.get("trace_id"),
                        )
                        raise BufferFullError(
                            f"Telemetry buffer full during requeue (max_size={self._max_size})"
                        )
                self.deque.appendleft(trace_data)

    def record_delivered(self, count: int, *, duplicates: int = 0) -> None:
        with self._lock:
            self._delivered_traces += count
            self._duplicate_traces += duplicates
            self._emit("batch_delivered", count=count, duplicates=duplicates)

    def record_retry(self, trace_count: int, attempt: int, reason: str, delay: float) -> None:
        with self._lock:
            self._retried_attempts += 1
            self._retried_traces += trace_count
            self._emit(
                "batch_retry",
                attempt=attempt,
                count=trace_count,
                reason=reason,
                delay_seconds=delay,
            )

    def record_rejected(self, traces: list[dict[str, Any]], reason: str) -> None:
        with self._lock:
            self._rejected_traces += len(traces)
            self._failed_batches += 1
            logger.error(
                "Batch of %d trace(s) permanently rejected (%s); not retrying",
                len(traces),
                reason,
            )
            self._emit("batch_rejected", count=len(traces), reason=reason)

    def record_failed_batch(self, count: int, reason: str) -> None:
        with self._lock:
            self._failed_batches += 1
            self._emit("batch_failed", count=count, reason=reason)

    def snapshot(self) -> TelemetryStats:
        with self._lock:
            return TelemetryStats(
                enqueued_traces=self._enqueued_traces,
                delivered_traces=self._delivered_traces,
                dropped_traces=self._dropped_traces,
                rejected_traces=self._rejected_traces,
                retried_attempts=self._retried_attempts,
                retried_traces=self._retried_traces,
                failed_batches=self._failed_batches,
                buffered_traces=len(self.deque),
                duplicate_traces=self._duplicate_traces,
            )

    def __len__(self) -> int:
        with self._lock:
            return len(self.deque)


def parse_batch_outcomes(
    response: Any,
    traces: list[dict[str, Any]],
) -> tuple[bool, int, int, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse per-trace outcomes from a batch ingestion HTTP response.

    Returns:
        Tuple of (has_structured_outcomes, delivered_count, duplicate_count,
        rejected_traces, retryable_traces).
    """
    status_code = getattr(response, "status_code", None)
    content = getattr(response, "content", None)
    if status_code not in (200, 207) or not isinstance(content, (bytes, bytearray)) or not content:
        return False, len(traces), 0, [], []

    try:
        payload = orjson.loads(content)
    except Exception:
        return False, len(traces), 0, [], []

    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        return False, len(traces), 0, [], []

    delivered_count = 0
    duplicate_count = 0
    rejected_items: list[dict[str, Any]] = []
    retryable_items: list[dict[str, Any]] = []
    seen_indices: set[int] = set()

    for item in payload["results"]:
        if not isinstance(item, dict):
            continue
        idx = item.get("index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(traces) or idx in seen_indices:
            continue
        seen_indices.add(idx)
        outcome = item.get("status")
        if outcome == "accepted":
            delivered_count += 1
        elif outcome == "duplicate":
            delivered_count += 1
            duplicate_count += 1
        elif outcome == "rejected":
            rejected_items.append(traces[idx])
        elif outcome == "retryable":
            retryable_items.append(traces[idx])

    return True, delivered_count, duplicate_count, rejected_items, retryable_items
