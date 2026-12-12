"""Span class for individual operations within a trace."""

from __future__ import annotations

from contextvars import Token
from datetime import datetime, timezone
from typing import Any


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class Span:
    """A span representing a single operation within a trace."""

    def __init__(
        self,
        client,
        trace_id: str,
        span_id: str,
        name: str,
        span_type: str = "custom",
        parent_span_id: str | None = None,
        start_time: datetime | None = None,
    ):
        """Initialize a span."""
        from agent_reliability.client import Client
        from agent_reliability.client_async import AsyncClient

        self._client = client if isinstance(client, (Client, AsyncClient)) else None
        self._trace_id = trace_id
        self._span_id = span_id
        self._span_name = name
        self._span_type = span_type
        self._parent_span_id = parent_span_id
        raw_start = start_time or datetime.now(timezone.utc)
        self._start_time = (
            raw_start if raw_start.tzinfo is not None else raw_start.replace(tzinfo=timezone.utc)
        )
        self._end_time: datetime | None = None
        self._duration_ms: float | None = None
        self._status = "created"
        self._error_type: str | None = None
        self._sanitized_error: str | None = None
        self._attributes: dict[str, Any] = {}
        self._provider: str | None = None
        self._model: str | None = None
        self._input_tokens: int | None = None
        self._output_tokens: int | None = None
        self._total_tokens: int | None = None
        self._estimated_cost: float | None = None
        self._currency = "USD"
        self._time_to_first_token_ms: float | None = None
        self._is_streaming: bool | None = None
        self._finish_reason: str | None = None
        self._provider_request_id: str | None = None
        self._usage_source: str | None = None
        self._pricing_version: str | None = None
        self._stack_token: Token | None = None

    @property
    def trace_id(self) -> str:
        return self._trace_id

    @property
    def span_id(self) -> str:
        return self._span_id

    @property
    def parent_span_id(self) -> str | None:
        return self._parent_span_id

    @property
    def name(self) -> str:
        return self._span_name

    @property
    def span_type(self) -> str:
        return self._span_type

    @property
    def status(self) -> str:
        return self._status

    def set_attribute(self, key: str, value: Any) -> Span:
        """Set a span attribute."""
        self._attributes[key] = value
        if key == "provider":
            self._provider = str(value) if value is not None else None
        elif key == "model":
            self._model = str(value) if value is not None else None
        return self

    def set_token_usage(
        self,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> Span:
        """Set token usage information."""
        if input_tokens is not None:
            self._input_tokens = input_tokens
        if output_tokens is not None:
            self._output_tokens = output_tokens
        if total_tokens is not None:
            self._total_tokens = total_tokens
        else:
            self._total_tokens = (self._input_tokens or 0) + (self._output_tokens or 0)
        return self

    def set_provider(self, provider: str, model: str) -> Span:
        """Set provider and model information."""
        self._provider = provider
        self._model = model
        self.set_attribute("provider", provider)
        self.set_attribute("model", model)
        return self

    def set_error(self, error: BaseException) -> Span:
        """Record an error that occurred during span execution."""
        self._status = "error"
        self._error_type = getattr(error, "error_type", None) or type(error).__name__
        self._sanitized_error = str(error)[:500]
        return self

    def set_cost(
        self,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost: float | None = None,
        currency: str = "USD",
        *,
        total_tokens: int | None = None,
        usage_source: str | None = None,
        pricing_version: str | None = None,
    ) -> Span:
        """Set token usage and estimated cost metadata for the span."""
        self.set_token_usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )
        if cost is not None:
            self._estimated_cost = float(cost)
        self._currency = currency
        if usage_source is not None:
            self._usage_source = usage_source
        if pricing_version is not None:
            self._pricing_version = pricing_version
        return self

    def set_llm_metadata(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        time_to_first_token_ms: float | None = None,
        is_streaming: bool | None = None,
        finish_reason: str | None = None,
        provider_request_id: str | None = None,
        usage_source: str | None = None,
        pricing_version: str | None = None,
    ) -> Span:
        """Attach provider execution, streaming, and pricing provenance metadata."""
        if provider is not None and model is not None:
            self.set_provider(provider, model)
        elif provider is not None:
            self._provider = provider
            self.set_attribute("provider", provider)
        elif model is not None:
            self._model = model
            self.set_attribute("model", model)
        if time_to_first_token_ms is not None:
            self._time_to_first_token_ms = max(0.0, float(time_to_first_token_ms))
        if is_streaming is not None:
            self._is_streaming = bool(is_streaming)
        if finish_reason is not None:
            self._finish_reason = finish_reason
        if provider_request_id is not None:
            self._provider_request_id = provider_request_id
        if usage_source is not None:
            self._usage_source = usage_source
        if pricing_version is not None:
            self._pricing_version = pricing_version
        return self

    def record_streaming_event(
        self, event_name: str, *, offset_ms: float | None = None, **details: Any
    ) -> Span:
        """Record a safe streaming lifecycle milestone without hidden chain-of-thought."""
        self._is_streaming = True
        events = self._attributes.get("streaming_events")
        if not isinstance(events, list):
            events = []
            self._attributes["streaming_events"] = events
        entry: dict[str, Any] = {"event": event_name}
        if offset_ms is not None:
            entry["offset_ms"] = round(float(offset_ms), 2)
        for k, v in details.items():
            if k.lower() not in {"thinking", "reasoning", "reasoning_content", "chain_of_thought"}:
                entry[k] = v
        if len(events) < 32:
            events.append(entry)
        return self

    def _enter_context(self) -> None:
        if self._client is not None:
            active_trace = self._client._trace_ctx_var.get()
            if active_trace is None or active_trace.trace_id != self._trace_id:
                raise RuntimeError(
                    "Span must be entered inside the active trace context that created it"
                )
            active_trace._add_span(self)
            prev_stack = self._client._span_stack_var.get()
            self._stack_token = self._client._span_stack_var.set(prev_stack + (self,))
        self._status = "started"

    def _exit_context(self, exc_type, exc_val) -> None:
        try:
            self._end_time = datetime.now(timezone.utc)
            self._duration_ms = max(
                0.0, (self._end_time - self._start_time).total_seconds() * 1000.0
            )
            if exc_type is not None:
                self.set_error(exc_val)
            elif self._status != "error":
                self._status = "ended"
        finally:
            if self._client is not None and self._stack_token is not None:
                self._client._span_stack_var.reset(self._stack_token)
                self._stack_token = None

    def __enter__(self) -> Span:
        """Enter span context."""
        self._enter_context()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit span context, restoring prior span stack via token."""
        self._exit_context(exc_type, exc_val)

    async def __aenter__(self) -> Span:
        """Enter async span context."""
        self._enter_context()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Exit async span context, restoring prior span stack via token."""
        self._exit_context(exc_type, exc_val)

    def to_dict(self, capture_content: bool = False) -> dict:
        """Convert span to dictionary for serialization."""
        result = {
            "span_id": self._span_id,
            "trace_id": self._trace_id,
            "parent_span_id": self._parent_span_id,
            "span_name": self._span_name,
            "span_type": self._span_type,
            "start_time": self._start_time.isoformat() if self._start_time else None,
            "end_time": self._end_time.isoformat() if self._end_time else None,
            "status": self._status if self._end_time else "created",
            "provider": (
                self._provider if self._provider is not None else self._attributes.get("provider")
            ),
            "model": self._model if self._model is not None else self._attributes.get("model"),
            "input_tokens": self._input_tokens,
            "output_tokens": self._output_tokens,
            "total_tokens": self._total_tokens,
            "estimated_cost": self._estimated_cost,
            "currency": self._currency,
            "time_to_first_token_ms": self._time_to_first_token_ms,
            "is_streaming": self._is_streaming,
            "finish_reason": self._finish_reason,
            "provider_request_id": self._provider_request_id,
            "usage_source": self._usage_source,
            "pricing_version": self._pricing_version,
            "error_type": self._error_type,
            "sanitized_error": self._sanitized_error,
            "attributes": (
                {
                    k: v
                    for k, v in self._attributes.items()
                    if str(k).lower()
                    not in {"thinking", "reasoning", "reasoning_content", "chain_of_thought"}
                }
                if capture_content
                else None
            ),
        }
        if self._end_time is not None:
            result["duration_ms"] = max(
                0.0,
                (_ensure_utc(self._end_time) - _ensure_utc(self._start_time)).total_seconds()
                * 1000.0,
            )
        return result
