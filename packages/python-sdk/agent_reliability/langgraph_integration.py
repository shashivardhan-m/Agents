"""LangGraph integration capturing graph, node, routing, state, tool, LLM, and streaming spans."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

try:
    from langchain_core.callbacks import BaseCallbackHandler
except ImportError:  # optional integration; langchain-core not installed
    BaseCallbackHandler = object  # type: ignore[assignment,misc]

from agent_reliability.client import Client
from agent_reliability.span import Span
from agent_reliability.trace import Trace


def _safe_snapshot(value: Any, limit: int = 800) -> Any:
    """Convert LangGraph inputs/state/outputs into size-bounded JSON-safe metadata."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {str(k)[:100]: _safe_snapshot(v, limit=250) for k, v in list(value.items())[:25]}
    if isinstance(value, (list, tuple)):
        return [_safe_snapshot(item, limit=200) for item in list(value)[:15]]
    return str(value)[:limit]


class LangGraphTracingHandler(BaseCallbackHandler):
    """Thread- and async-safe LangGraph callback tracer keyed by `run_id` / `parent_run_id`.

    Captures:
    - Root graph execution trace
    - Node-level spans (`langgraph.node`, `langgraph.step`, `langgraph.triggers`, state deltas)
    - Conditional routing branch spans (`langgraph.route_decision`)
    - Nested subgraphs & concurrent supersteps via `run_id` mapping (no LIFO assumption)
    - Tool execution, retries, errors, and LLM streaming TTFT
    """

    def __init__(
        self,
        client: Client,
        *,
        name: str = "langgraph-execution",
        environment: str = "development",
        provenance: str = "user_submitted",
        auto_flush: bool = False,
        capture_state: bool = True,
    ):
        if BaseCallbackHandler is not object:
            super().__init__()
        self.client = client
        self.name = name
        self.environment = environment
        self.provenance = provenance
        self.auto_flush = auto_flush
        self.capture_state = capture_state
        self._lock = threading.Lock()
        self._root_run_id: str | None = None
        self._trace: Trace | None = None
        self._spans_by_run: dict[str, Span] = {}
        self._node_by_run: dict[str, str] = {}
        self._llm_start_perf: dict[str, float] = {}
        self._llm_ttft_recorded: set[str] = set()
        self.captured_trace_ids: list[str] = []

    def _run_key(self, run_id: Any) -> str:
        return str(run_id)

    def _span_uuid_for_run(self, run_key: str) -> str:
        try:
            return str(uuid.UUID(run_key))
        except ValueError:
            return str(uuid.uuid5(uuid.NAMESPACE_OID, run_key))

    def _start_span(
        self,
        *,
        run_id: Any,
        parent_run_id: Any | None,
        span_name: str,
        span_type: str,
        attrs: dict[str, Any] | None = None,
    ) -> Span:
        r_key = self._run_key(run_id)
        p_key = self._run_key(parent_run_id) if parent_run_id is not None else None
        now = datetime.now(timezone.utc)

        with self._lock:
            if self._trace is None:
                self._trace = Trace(
                    client=None,
                    trace_id=str(uuid.uuid4()),
                    name=self.name,
                    start_time=now,
                    environment=self.environment,
                    metadata={"instrumentation": "langgraph"},
                    provenance=self.provenance,
                )
                self._trace._status = "started"
                self._root_run_id = r_key

            parent_span = self._spans_by_run.get(p_key) if p_key else None
            parent_span_id = parent_span.span_id if parent_span is not None else None

            span = Span(
                client=None,
                trace_id=self._trace.trace_id,
                span_id=self._span_uuid_for_run(r_key),
                name=span_name[:255],
                span_type=span_type,
                parent_span_id=parent_span_id,
                start_time=now,
            )
            span._status = "started"
            if attrs:
                for k, v in attrs.items():
                    if v is not None:
                        span.set_attribute(k, v)
            self._trace._add_span(span)
            self._spans_by_run[r_key] = span
            return span

    def _finish_span(
        self,
        run_id: Any,
        *,
        error: BaseException | str | None = None,
        attrs: dict[str, Any] | None = None,
    ) -> None:
        r_key = self._run_key(run_id)
        trace_to_submit: Trace | None = None

        with self._lock:
            span = self._spans_by_run.pop(r_key, None)
            self._llm_start_perf.pop(r_key, None)
            self._llm_ttft_recorded.discard(r_key)
            self._node_by_run.pop(r_key, None)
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

            if r_key == self._root_run_id and self._trace is not None:
                self._trace.finalize(status="error" if error is not None else None)
                trace_to_submit = self._trace
                self.captured_trace_ids.append(trace_to_submit.trace_id)
                self._trace = None
                self._root_run_id = None
                self._spans_by_run.clear()

        if trace_to_submit is not None:
            self.client._submit_trace(trace_to_submit)
            if self.auto_flush:
                self.client.flush()

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: Any,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = metadata or {}
        raw_name = kwargs.get("name") or (serialized or {}).get("name")
        if not raw_name:
            sid = (serialized or {}).get("id")
            raw_name = sid[-1] if isinstance(sid, list) and sid else "chain"
        name_str = str(raw_name)

        lg_node = meta.get("langgraph_node")
        is_root = parent_run_id is None and lg_node is None
        is_router = lg_node is not None and name_str != str(lg_node)

        if is_root:
            span_type = "agent"
            span_name = self.name if self.name != "langgraph-execution" else name_str
        elif is_router:
            span_type = "chain"
            span_name = f"route:{name_str}"
        elif lg_node is not None:
            span_type = "chain"
            span_name = f"node:{lg_node}"
        else:
            span_type = "chain"
            span_name = name_str

        attrs: dict[str, Any] = {
            "framework": "langgraph",
            "langgraph.kind": (
                "graph"
                if is_root
                else ("router" if is_router else ("node" if lg_node is not None else "subgraph"))
            ),
            "langgraph.node": lg_node,
            "langgraph.step": meta.get("langgraph_step"),
            "langgraph.triggers": meta.get("langgraph_triggers"),
            "langgraph.path": meta.get("langgraph_path"),
            "langgraph.checkpoint_ns": meta.get("langgraph_checkpoint_ns"),
            "tags": list(tags) if tags else None,
        }
        if self.capture_state and inputs is not None:
            attrs["langgraph.state_in"] = _safe_snapshot(inputs)
            if isinstance(inputs, dict):
                attrs["langgraph.state_keys_in"] = sorted(str(k) for k in inputs.keys())
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            span_name=span_name,
            span_type=span_type,
            attrs=attrs,
        )

    def on_chain_end(
        self,
        outputs: Any,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        **kwargs: Any,
    ) -> None:
        r_key = self._run_key(run_id)
        span = self._spans_by_run.get(r_key)
        kind = span._attributes.get("langgraph.kind") if span else None
        attrs: dict[str, Any] = {}
        if kind == "router":
            attrs["langgraph.route_decision"] = _safe_snapshot(outputs)
        elif self.capture_state and outputs is not None:
            attrs["langgraph.state_out"] = _safe_snapshot(outputs)
            if isinstance(outputs, dict):
                attrs["langgraph.state_keys_out"] = sorted(str(k) for k in outputs.keys())
        self._finish_span(run_id, attrs=attrs)

    def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        **kwargs: Any,
    ) -> None:
        self._finish_span(run_id, error=error)

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        tool_name = kwargs.get("name") or (serialized or {}).get("name") or "tool"
        attrs: dict[str, Any] = {
            "framework": "langgraph",
            "tool.name": str(tool_name),
            "langgraph.node": (metadata or {}).get("langgraph_node"),
        }
        if self.capture_state:
            attrs["tool.input"] = _safe_snapshot(kwargs.get("inputs") or input_str)
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            span_name=f"tool:{tool_name}",
            span_type="tool",
            attrs=attrs,
        )

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        **kwargs: Any,
    ) -> None:
        attrs = {"tool.output": _safe_snapshot(output)} if self.capture_state else None
        self._finish_span(run_id, attrs=attrs)

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        **kwargs: Any,
    ) -> None:
        self._finish_span(run_id, error=error)

    def _start_llm_span(
        self,
        *,
        serialized: dict[str, Any] | None,
        run_id: Any,
        parent_run_id: Any | None,
        invocation_params: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
    ) -> None:
        r_key = self._run_key(run_id)
        meta = metadata or {}
        inv = invocation_params or {}
        model = meta.get("ls_model_name") or inv.get("model_name") or inv.get("model") or "llm"
        provider = meta.get("ls_provider") or (serialized or {}).get("name") or "langchain"
        streaming = bool(inv.get("stream") or meta.get("ls_stream"))
        span = self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            span_name=f"llm:{model}",
            span_type="llm",
            attrs={
                "framework": "langgraph",
                "langgraph.node": meta.get("langgraph_node"),
            },
        )
        span.set_llm_metadata(
            provider=str(provider),
            model=str(model),
            is_streaming=streaming,
        )
        self._llm_start_perf[r_key] = time.perf_counter()

    def on_llm_start(
        self,
        serialized: dict[str, Any] | None,
        prompts: list[str],
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        invocation_params: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._start_llm_span(
            serialized=serialized,
            run_id=run_id,
            parent_run_id=parent_run_id,
            invocation_params=invocation_params,
            metadata=metadata,
            kwargs=kwargs,
        )

    def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: list[list[Any]],
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        invocation_params: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._start_llm_span(
            serialized=serialized,
            run_id=run_id,
            parent_run_id=parent_run_id,
            invocation_params=invocation_params,
            metadata=metadata,
            kwargs=kwargs,
        )

    def on_llm_new_token(self, token: str, *, run_id: Any, **kwargs: Any) -> None:
        r_key = self._run_key(run_id)
        if r_key in self._llm_ttft_recorded:
            return
        start_perf = self._llm_start_perf.get(r_key)
        span = self._spans_by_run.get(r_key)
        if start_perf is not None and span is not None:
            ttft_ms = (time.perf_counter() - start_perf) * 1000.0
            span.set_llm_metadata(time_to_first_token_ms=ttft_ms, is_streaming=True)
            span.record_streaming_event("first_token", offset_ms=ttft_ms)
            self._llm_ttft_recorded.add(r_key)

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        r_key = self._run_key(run_id)
        span = self._spans_by_run.get(r_key)
        if span is not None:
            llm_output = getattr(response, "llm_output", None) or {}
            usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
            if not usage and getattr(response, "generations", None):
                try:
                    msg = getattr(response.generations[0][0], "message", None)
                    usage = getattr(msg, "usage_metadata", None) or {}
                except Exception:
                    usage = {}
            in_tok = usage.get("input_tokens") or usage.get("prompt_tokens")
            out_tok = usage.get("output_tokens") or usage.get("completion_tokens")
            tot_tok = usage.get("total_tokens")
            if in_tok is not None or out_tok is not None or tot_tok is not None:
                span.set_token_usage(
                    input_tokens=int(in_tok) if in_tok is not None else None,
                    output_tokens=int(out_tok) if out_tok is not None else None,
                    total_tokens=int(tot_tok) if tot_tok is not None else None,
                )
        self._finish_span(run_id)

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._finish_span(run_id, error=error)

    def on_retriever_start(
        self,
        serialized: dict[str, Any] | None,
        query: str,
        *,
        run_id: Any,
        parent_run_id: Any | None = None,
        **kwargs: Any,
    ) -> None:
        name = kwargs.get("name") or (serialized or {}).get("name") or "retriever"
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            span_name=f"retriever:{name}",
            span_type="retriever",
            attrs={"framework": "langgraph", "retrieval.query": _safe_snapshot(query)},
        )

    def on_retriever_end(self, documents: Any, *, run_id: Any, **kwargs: Any) -> None:
        doc_count = len(documents) if isinstance(documents, (list, tuple)) else None
        self._finish_span(run_id, attrs={"retrieval.document_count": doc_count})

    def on_retriever_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        self._finish_span(run_id, error=error)

    def on_retry(self, retry_state: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._spans_by_run.get(self._run_key(run_id))
        if span is not None:
            attempt = getattr(retry_state, "attempt_number", None)
            retries = list(span._attributes.get("langgraph.retries", []))
            retries.append(
                {"attempt": attempt, "timestamp": datetime.now(timezone.utc).isoformat()}
            )
            span.set_attribute("langgraph.retries", retries)
            span.set_attribute("langgraph.retry_count", len(retries))
