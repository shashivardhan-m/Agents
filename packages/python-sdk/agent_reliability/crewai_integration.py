"""CrewAI event-bus tracing integration capturing crews, agents, tasks, tools, and delegation."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any

try:
    from crewai.events import BaseEventListener
    from crewai.events.types import (
        a2a_events,
        agent_events,
        crew_events,
        llm_events,
        task_events,
        tool_usage_events,
    )

    CREWAI_AVAILABLE = True
except ImportError:  # optional integration; crewai not installed
    BaseEventListener = object  # type: ignore[assignment,misc]
    CREWAI_AVAILABLE = False

from agent_reliability.client import Client
from agent_reliability.span import Span
from agent_reliability.trace import Trace


def _safe_str(value: Any, limit: int = 500) -> str | None:
    if value is None:
        return None
    return str(value)[:limit]


class CrewAITracingListener(BaseEventListener):
    """Captures live CrewAI lifecycle events onto ARP traces/spans."""

    def __init__(
        self,
        client: Client,
        *,
        name: str | None = None,
        environment: str = "development",
        provenance: str = "user_submitted",
        auto_flush: bool = True,
    ):
        self.client = client
        self.name = name
        self.environment = environment
        self.provenance = provenance
        self.auto_flush = auto_flush
        self._lock = threading.Lock()
        self._trace: Trace | None = None
        self._root_event_id: str | None = None
        self._spans_by_event: dict[str, Span] = {}
        self.captured_trace_ids: list[str] = []
        if CREWAI_AVAILABLE:
            super().__init__()

    def setup_listeners(self, crewai_event_bus: Any) -> None:  # pragma: no cover - requires crewai
        if not CREWAI_AVAILABLE:
            return

        @crewai_event_bus.on(crew_events.CrewKickoffStartedEvent)
        def _on_crew_start(source: Any, event: Any) -> None:
            process = getattr(getattr(event, "crew", source), "process", None)
            process_val = getattr(process, "value", str(process)) if process is not None else None
            crew_name = getattr(event, "crew_name", None) or self.name or "crewai-kickoff"
            self._start_trace_root(
                event=event,
                span_name=f"crew:{crew_name}",
                attrs={
                    "framework": "crewai",
                    "crewai.crew_name": crew_name,
                    "crewai.process": process_val,
                    "crewai.inputs": _safe_str(getattr(event, "inputs", None)),
                },
            )

        @crewai_event_bus.on(crew_events.CrewKickoffCompletedEvent)
        def _on_crew_end(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                attrs={
                    "crewai.output": _safe_str(getattr(event, "output", None)),
                    "crewai.total_tokens": getattr(event, "total_tokens", None),
                },
                is_root_end=True,
            )

        @crewai_event_bus.on(crew_events.CrewKickoffFailedEvent)
        def _on_crew_fail(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                error=getattr(event, "error", "Crew kickoff failed"),
                is_root_end=True,
            )

        @crewai_event_bus.on(task_events.TaskStartedEvent)
        def _on_task_start(source: Any, event: Any) -> None:
            task_label = (
                getattr(event, "task_name", None)
                or _safe_str(getattr(getattr(event, "task", None), "description", None), 80)
                or "task"
            )
            self._start_child_span(
                event=event,
                span_name=f"task:{task_label}",
                span_type="chain",
                attrs={
                    "framework": "crewai",
                    "crewai.task_id": _safe_str(getattr(event, "task_id", None), 100),
                    "crewai.agent_role": _safe_str(getattr(event, "agent_role", None), 100),
                },
            )

        @crewai_event_bus.on(task_events.TaskCompletedEvent)
        def _on_task_end(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                attrs={"crewai.task_output": _safe_str(getattr(event, "output", None))},
            )

        @crewai_event_bus.on(task_events.TaskFailedEvent)
        def _on_task_fail(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                error=getattr(event, "error", "Task failed"),
                attrs={"crewai.error_type": getattr(event, "error_type", None)},
            )

        @crewai_event_bus.on(agent_events.AgentExecutionStartedEvent)
        def _on_agent_start(source: Any, event: Any) -> None:
            role = getattr(event, "agent_role", None) or getattr(
                getattr(event, "agent", None), "role", "agent"
            )
            self._start_child_span(
                event=event,
                span_name=f"agent:{role}",
                span_type="agent",
                attrs={
                    "framework": "crewai",
                    "crewai.agent_role": _safe_str(role, 120),
                    "crewai.agent_id": _safe_str(getattr(event, "agent_id", None), 100),
                    "crewai.task_id": _safe_str(getattr(event, "task_id", None), 100),
                },
            )

        @crewai_event_bus.on(agent_events.AgentExecutionCompletedEvent)
        def _on_agent_end(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                attrs={"crewai.agent_output": _safe_str(getattr(event, "output", None))},
            )

        @crewai_event_bus.on(agent_events.AgentExecutionErrorEvent)
        def _on_agent_error(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                error=getattr(event, "error", "Agent execution error"),
            )

        @crewai_event_bus.on(tool_usage_events.ToolUsageStartedEvent)
        def _on_tool_start(source: Any, event: Any) -> None:
            tname = getattr(event, "tool_name", None) or "tool"
            delegations = getattr(event, "delegations", 0) or 0
            is_delegation = (
                "delegate" in str(tname).lower()
                or "ask question to coworker" in str(tname).lower()
                or delegations > 0
            )
            self._start_child_span(
                event=event,
                span_name=f"tool:{tname}",
                span_type="tool",
                attrs={
                    "framework": "crewai",
                    "tool.name": _safe_str(tname, 120),
                    "tool.args": _safe_str(getattr(event, "tool_args", None)),
                    "crewai.delegation": is_delegation,
                    "crewai.run_attempts": getattr(event, "run_attempts", None),
                },
            )

        @crewai_event_bus.on(tool_usage_events.ToolUsageFinishedEvent)
        def _on_tool_end(source: Any, event: Any) -> None:
            failure = getattr(event, "failure", None)
            self._finish_span_or_root(
                event,
                error=failure if failure else None,
                attrs={
                    "tool.output": _safe_str(getattr(event, "output", None)),
                    "tool.from_cache": getattr(event, "from_cache", None),
                },
            )

        @crewai_event_bus.on(tool_usage_events.ToolUsageErrorEvent)
        def _on_tool_err(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                error=getattr(event, "error", "Tool usage error"),
            )

        @crewai_event_bus.on(llm_events.LLMCallStartedEvent)
        def _on_llm_start(source: Any, event: Any) -> None:
            model = getattr(event, "model", None) or "llm"
            sp = self._start_child_span(
                event=event,
                span_name=f"llm:{model}",
                span_type="llm",
                attrs={
                    "framework": "crewai",
                    "crewai.call_id": _safe_str(getattr(event, "call_id", None), 100),
                },
            )
            sp.set_llm_metadata(
                provider="crewai",
                model=str(model),
                is_streaming=bool(getattr(event, "stream", False)),
            )

        @crewai_event_bus.on(llm_events.LLMCallCompletedEvent)
        def _on_llm_end(source: Any, event: Any) -> None:
            ev_id = self._started_or_event_id(event)
            span = self._spans_by_event.get(ev_id)
            if span is not None:
                usage = getattr(event, "usage", None) or {}
                if isinstance(usage, dict):
                    in_tok = usage.get("prompt_tokens") or usage.get("input_tokens")
                    out_tok = usage.get("completion_tokens") or usage.get("output_tokens")
                    tot_tok = usage.get("total_tokens")
                    if in_tok is not None or out_tok is not None or tot_tok is not None:
                        span.set_token_usage(
                            input_tokens=int(in_tok) if in_tok is not None else None,
                            output_tokens=int(out_tok) if out_tok is not None else None,
                            total_tokens=int(tot_tok) if tot_tok is not None else None,
                        )
                finish = getattr(event, "finish_reason", None)
                req_id = getattr(event, "response_id", None)
                if finish or req_id:
                    span.set_llm_metadata(
                        finish_reason=str(finish) if finish else None,
                        provider_request_id=str(req_id) if req_id else None,
                    )
            self._finish_span_or_root(event)

        @crewai_event_bus.on(llm_events.LLMCallFailedEvent)
        def _on_llm_fail(source: Any, event: Any) -> None:
            self._finish_span_or_root(event, error=getattr(event, "error", "LLM call failed"))

        @crewai_event_bus.on(a2a_events.A2ADelegationStartedEvent)
        def _on_deleg_start(source: Any, event: Any) -> None:
            target = getattr(event, "a2a_agent_name", None) or getattr(event, "endpoint", "peer")
            self._start_child_span(
                event=event,
                span_name=f"delegate:{target}",
                span_type="agent",
                attrs={
                    "framework": "crewai",
                    "crewai.delegation": True,
                    "crewai.delegate_target": _safe_str(target, 120),
                    "crewai.task_description": _safe_str(getattr(event, "task_description", None)),
                },
            )

        @crewai_event_bus.on(a2a_events.A2ADelegationCompletedEvent)
        def _on_deleg_end(source: Any, event: Any) -> None:
            self._finish_span_or_root(
                event,
                error=getattr(event, "error", None),
                attrs={"crewai.delegation_status": getattr(event, "status", None)},
            )

    def _event_uuid(self, event_id: str) -> str:
        try:
            return str(uuid.UUID(event_id))
        except ValueError:
            return str(uuid.uuid5(uuid.NAMESPACE_OID, event_id))

    def _started_or_event_id(self, event: Any) -> str:
        return str(getattr(event, "started_event_id", None) or getattr(event, "event_id", ""))

    def _start_trace_root(self, *, event: Any, span_name: str, attrs: dict[str, Any]) -> Span:
        ev_id = str(getattr(event, "event_id", uuid.uuid4()))
        now = datetime.now(timezone.utc)
        with self._lock:
            trace_name = self.name or attrs.get("crewai.crew_name") or span_name
            self._trace = Trace(
                client=None,
                trace_id=str(uuid.uuid4()),
                name=str(trace_name)[:255],
                start_time=now,
                environment=self.environment,
                metadata={
                    "instrumentation": "crewai",
                    "process": attrs.get("crewai.process"),
                },
                provenance=self.provenance,
            )
            self._trace._status = "started"
            self._root_event_id = ev_id
            span = Span(
                client=None,
                trace_id=self._trace.trace_id,
                span_id=self._event_uuid(ev_id),
                name=span_name[:255],
                span_type="agent",
                parent_span_id=None,
                start_time=now,
            )
            span._status = "started"
            for k, v in attrs.items():
                if v is not None:
                    span.set_attribute(k, v)
            self._trace._add_span(span)
            self._spans_by_event[ev_id] = span
            return span

    def _start_child_span(
        self,
        *,
        event: Any,
        span_name: str,
        span_type: str,
        attrs: dict[str, Any],
    ) -> Span:
        ev_id = str(getattr(event, "event_id", uuid.uuid4()))
        parent_ev = getattr(event, "parent_event_id", None)
        now = datetime.now(timezone.utc)
        with self._lock:
            if self._trace is None:
                self._trace = Trace(
                    client=None,
                    trace_id=str(uuid.uuid4()),
                    name=self.name or "crewai-execution",
                    start_time=now,
                    environment=self.environment,
                    metadata={"instrumentation": "crewai"},
                    provenance=self.provenance,
                )
                self._trace._status = "started"
                self._root_event_id = ev_id
            parent_span = (
                self._spans_by_event.get(str(parent_ev))
                if parent_ev
                else (
                    self._spans_by_event.get(self._root_event_id) if self._root_event_id else None
                )
            )
            span = Span(
                client=None,
                trace_id=self._trace.trace_id,
                span_id=self._event_uuid(ev_id),
                name=span_name[:255],
                span_type=span_type,
                parent_span_id=parent_span.span_id if parent_span is not None else None,
                start_time=now,
            )
            span._status = "started"
            for k, v in attrs.items():
                if v is not None:
                    span.set_attribute(k, v)
            self._trace._add_span(span)
            self._spans_by_event[ev_id] = span
            return span

    def _finish_span_or_root(
        self,
        event: Any,
        *,
        error: BaseException | str | None = None,
        attrs: dict[str, Any] | None = None,
        is_root_end: bool = False,
    ) -> None:
        key = self._started_or_event_id(event)
        trace_to_submit: Trace | None = None
        with self._lock:
            span = self._spans_by_event.pop(key, None)
            if span is None and is_root_end and self._root_event_id:
                span = self._spans_by_event.pop(self._root_event_id, None)
            if span is not None:
                if attrs:
                    for k, v in attrs.items():
                        if v is not None:
                            span.set_attribute(k, v)
                exc_val = (
                    error
                    if isinstance(error, BaseException)
                    else (RuntimeError(str(error)) if error is not None else None)
                )
                span._exit_context(type(exc_val) if exc_val is not None else None, exc_val)
                if self._trace is not None and exc_val is not None:
                    self._trace._status = "error"

            if (is_root_end or key == self._root_event_id) and self._trace is not None:
                # Close any open child spans defensively
                for orphan in list(self._spans_by_event.values()):
                    orphan._exit_context(None, None)
                self._spans_by_event.clear()
                self._trace.finalize(status="error" if error is not None else None)
                trace_to_submit = self._trace
                self.captured_trace_ids.append(trace_to_submit.trace_id)
                self._trace = None
                self._root_event_id = None

        if trace_to_submit is not None:
            self.client._submit_trace(trace_to_submit)
            if self.auto_flush:
                self.client.flush()
