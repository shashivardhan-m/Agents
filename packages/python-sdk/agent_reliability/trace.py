"""Trace class for end-to-end execution tracking."""

from __future__ import annotations

import threading
from contextvars import Token
from datetime import datetime, timezone
from typing import Any

VALID_PROVENANCES = frozenset(
    {"live_provider", "deterministic_fixture", "failure_demo", "user_submitted"}
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class Trace:
    """A trace representing an end-to-end execution of an AI agent."""

    def __init__(
        self,
        client,
        trace_id: str,
        name: str,
        start_time: datetime,
        environment: str = "development",
        metadata: dict[str, Any] | None = None,
        provenance: str = "user_submitted",
    ):
        """Initialize a trace."""
        from agent_reliability.client import Client
        from agent_reliability.client_async import AsyncClient

        if provenance not in VALID_PROVENANCES:
            raise ValueError(f"Invalid trace provenance '{provenance}'")

        self._client = client if isinstance(client, (Client, AsyncClient)) else None
        self._trace_id = trace_id
        self._name = name
        self._start_time = (
            start_time if start_time.tzinfo is not None else start_time.replace(tzinfo=timezone.utc)
        )
        self._end_time: datetime | None = None
        self._status = "created"
        self._environment = environment
        self._provenance = provenance
        self._metadata = dict(metadata) if metadata is not None else None
        self._spans: list = []
        self._spans_lock = threading.Lock()
        self._trace_token: Token | None = None
        self._stack_token: Token | None = None
        self._remote_parent_span_id: str | None = None

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @property
    def name(self) -> str:
        return self._name

    @property
    def status(self) -> str:
        return self._status

    @property
    def environment(self) -> str:
        return self._environment

    @property
    def provenance(self) -> str:
        return self._provenance

    def set_provenance(self, provenance: str) -> Trace:
        """Set the execution provenance classification for this trace."""
        if provenance not in VALID_PROVENANCES:
            raise ValueError(f"Invalid trace provenance '{provenance}'")
        self._provenance = provenance
        return self

    @property
    def spans(self) -> list:
        with self._spans_lock:
            return list(self._spans)

    def _add_span(self, span) -> None:
        """Attach a span to this trace in a thread-safe manner."""
        with self._spans_lock:
            self._spans.append(span)

    def finalize(self, *, status: str | None = None) -> None:
        """Mark trace as finalized."""
        self._end_time = datetime.now(timezone.utc)
        if status is not None:
            self._status = status
        elif self._status != "error":
            self._status = "ended"

    def set_attribute(self, key: str, value: Any) -> Trace:
        """Set a trace-level attribute."""
        if self._metadata is None:
            self._metadata = {}
        self._metadata[key] = value
        return self

    def to_dict(self, capture_content: bool = False) -> dict:
        """Convert trace to dictionary for serialization."""
        duration = None
        if self._end_time is not None:
            duration = max(
                0.0,
                (_ensure_utc(self._end_time) - _ensure_utc(self._start_time)).total_seconds()
                * 1000.0,
            )

        with self._spans_lock:
            serialized_spans = [s.to_dict(capture_content) for s in self._spans]

        return {
            "trace_id": self._trace_id,
            "name": self._name,
            "start_time": self._start_time.isoformat(),
            "end_time": self._end_time.isoformat() if self._end_time else None,
            "duration_ms": duration,
            "status": self._status if self._end_time else self._status,
            "environment": self._environment,
            "provenance": self._provenance,
            "metadata": self._metadata if capture_content else None,
            "spans": serialized_spans,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def _enter_context(self) -> None:
        if self._client is not None:
            self._trace_token = self._client._trace_ctx_var.set(self)
            self._stack_token = self._client._span_stack_var.set(())
        self._status = "started"

    def _restore_context(self) -> None:
        if self._client is not None:
            if self._stack_token is not None:
                self._client._span_stack_var.reset(self._stack_token)
                self._stack_token = None
            if self._trace_token is not None:
                self._client._trace_ctx_var.reset(self._trace_token)
                self._trace_token = None

    def __enter__(self) -> Trace:
        """Enter synchronous trace context."""
        from agent_reliability.client_async import AsyncClient

        if isinstance(self._client, AsyncClient):
            raise RuntimeError("Use 'async with client.trace(...)' with AsyncClient")
        self._enter_context()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit synchronous trace context, restoring prior ContextVar state."""
        try:
            self.finalize(status="error" if exc_type is not None else None)
        finally:
            self._restore_context()

        if self._client is not None:
            self._client._submit_trace(self)

    async def __aenter__(self) -> Trace:
        """Enter asynchronous trace context."""
        self._enter_context()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit asynchronous trace context, restoring prior ContextVar state."""
        from agent_reliability.client_async import AsyncClient

        try:
            self.finalize(status="error" if exc_type is not None else None)
        finally:
            self._restore_context()

        if isinstance(self._client, AsyncClient):
            await self._client._submit_trace(self)
        elif self._client is not None:
            self._client._submit_trace(self)
