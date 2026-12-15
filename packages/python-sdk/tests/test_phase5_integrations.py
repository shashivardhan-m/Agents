"""Tests for Phase 5 Python SDK distributed tracing, LangGraph, CrewAI, and OTLP integrations."""

from __future__ import annotations

import json
import os
import uuid
from typing import TypedDict

import httpx
import pytest

from agent_reliability import (
    Client,
    extract_trace_context,
    format_traceparent,
    inject_trace_headers,
    parse_traceparent,
)
from agent_reliability.crewai_integration import CrewAITracingListener
from agent_reliability.langgraph_integration import LangGraphTracingHandler


class _LGSubState(TypedDict):
    val: int


class _LGGraphState(TypedDict):
    val: int
    path: str


def _mock_transport(bucket: list[dict]) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bucket.extend(body["traces"])
        return httpx.Response(200, json={"accepted": len(body["traces"])})

    return httpx.MockTransport(_handler)


def test_w3c_traceparent_roundtrip_and_client_propagation():
    tid = str(uuid.uuid4())
    sid = str(uuid.uuid4())
    tp = format_traceparent(tid, sid)
    parsed = parse_traceparent(tp)
    assert parsed is not None
    assert parsed["trace_id"] == tid
    assert len(parsed["otel_trace_id"]) == 32
    assert len(parsed["otel_parent_span_id"]) == 16

    svc_a_payloads: list[dict] = []
    svc_b_payloads: list[dict] = []

    client_a = Client(
        api_key="test-key",
        capture_content=True,
        transport=_mock_transport(svc_a_payloads),
    )
    client_b = Client(
        api_key="test-key",
        capture_content=True,
        transport=_mock_transport(svc_b_payloads),
    )

    with client_a.trace("svc-a", trace_id=tid) as tr_a:
        with client_a.span("outbound-rpc", span_type="tool") as sp_a:
            outgoing_headers = inject_trace_headers(client=client_a)
            assert outgoing_headers["x-arp-trace-id"] == tid
            assert outgoing_headers["x-arp-parent-span-id"] == sp_a.span_id
            ctx = extract_trace_context(outgoing_headers)
            assert ctx is not None
            with client_b.trace(
                "svc-b",
                trace_id=ctx["trace_id"],
                parent_span_id=ctx["parent_span_id"],
            ):
                with client_b.span("downstream-llm", span_type="llm"):
                    pass
    client_a.close()
    client_b.close()

    assert svc_a_payloads[0]["trace_id"] == tr_a.trace_id
    assert svc_b_payloads[0]["trace_id"] == tr_a.trace_id
    assert svc_b_payloads[0]["spans"][0]["parent_span_id"] == sp_a.span_id


def test_langgraph_sync_routing_nested_subgraph_and_stream():
    pytest.importorskip("langgraph")
    from langchain_core.tools import tool
    from langgraph.graph import END, START, StateGraph

    submitted: list[dict] = []

    @tool
    def add_bonus(val: int) -> int:
        """Add deterministic bonus."""
        return val + 5

    def sub_double(state: _LGSubState) -> dict:
        return {"val": state["val"] * 2}

    sub_builder = StateGraph(_LGSubState)
    sub_builder.add_node("sub_double", sub_double)
    sub_builder.add_edge(START, "sub_double")
    sub_builder.add_edge("sub_double", END)
    sub_graph = sub_builder.compile()

    def prepare(state: _LGGraphState) -> dict:
        out = add_bonus.invoke({"val": state["val"]})
        return {"val": out, "path": "branch_high" if out >= 10 else "branch_low"}

    def finish(state: _LGGraphState) -> dict:
        sub_res = sub_graph.invoke({"val": state["val"]})
        return {"val": sub_res["val"]}

    def route(state: _LGGraphState) -> str:
        return "finish" if state["path"] == "branch_high" else "end"

    builder = StateGraph(_LGGraphState)
    builder.add_node("prepare", prepare)
    builder.add_node("finish", finish)
    builder.add_edge(START, "prepare")
    builder.add_conditional_edges("prepare", route, {"finish": "finish", "end": END})
    builder.add_edge("finish", END)
    graph = builder.compile()

    client = Client(
        api_key="test-key",
        capture_content=True,
        transport=_mock_transport(submitted),
    )
    tracer = LangGraphTracingHandler(client, name="lg-phase5-test", auto_flush=True)
    result = graph.invoke({"val": 10, "path": ""}, config={"callbacks": [tracer]})
    assert result["val"] == 30
    assert len(submitted) == 1
    spans = submitted[0]["spans"]
    names = [s["span_name"] for s in spans]
    assert "node:prepare" in names
    assert "node:finish" in names
    assert "node:sub_double" in names
    assert any(n.startswith("route:") for n in names)
    assert "tool:add_bonus" in names
    router_span = next(s for s in spans if s["span_name"].startswith("route:"))
    assert router_span["attributes"]["langgraph.route_decision"] == "finish"

    # Streaming mode
    chunks = list(graph.stream({"val": 10, "path": ""}, config={"callbacks": [tracer]}))
    assert len(chunks) >= 2
    assert len(submitted) == 2


@pytest.mark.asyncio
async def test_langgraph_async_and_error_attribution():
    pytest.importorskip("langgraph")
    from langgraph.graph import END, START, StateGraph

    submitted: list[dict] = []

    class S(TypedDict):
        fail: bool
        val: int

    async def step(state: S) -> dict:
        if state["fail"]:
            raise ValueError("node exploded")
        return {"val": state["val"] + 1}

    builder = StateGraph(S)
    builder.add_node("step", step)
    builder.add_edge(START, "step")
    builder.add_edge("step", END)
    app_g = builder.compile()

    client = Client(
        api_key="test-key",
        capture_content=True,
        transport=_mock_transport(submitted),
    )
    tracer = LangGraphTracingHandler(client, name="lg-async", auto_flush=True)
    ok = await app_g.ainvoke({"fail": False, "val": 7}, config={"callbacks": [tracer]})
    assert ok["val"] == 8
    assert submitted[-1]["status"] == "ended"

    with pytest.raises(ValueError, match="node exploded"):
        await app_g.ainvoke({"fail": True, "val": 0}, config={"callbacks": [tracer]})
    assert submitted[-1]["status"] == "error"
    err_spans = [s for s in submitted[-1]["spans"] if s["status"] == "error"]
    assert len(err_spans) >= 1
    assert "node exploded" in (err_spans[0].get("sanitized_error") or "")


def test_crewai_sequential_hierarchical_and_failure():
    crewai = pytest.importorskip("crewai")
    os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
    os.environ["CREWAI_TRACING_ENABLED"] = "false"

    from crewai import Agent, BaseLLM, Crew, Process, Task
    from crewai.tools import tool

    class LocalDeterministicLLM(BaseLLM):
        def __init__(self, responses: list[str]):
            super().__init__(model="local-deterministic-v1")
            self._responses = list(responses)

        def call(self, messages, tools=None, callbacks=None, available_functions=None, **kwargs):
            if self._responses:
                nxt = self._responses.pop(0)
                if isinstance(nxt, BaseException):
                    raise nxt
                return nxt
            return "Final Answer: Completed."

    @tool("lookup_fact")
    def lookup_fact(query: str) -> str:
        """Return deterministic fact."""
        return f"Verified: {query} -> 1889."

    submitted: list[dict] = []
    client = Client(
        api_key="test-key",
        capture_content=True,
        transport=_mock_transport(submitted),
    )
    listener = CrewAITracingListener(client, name="crew-phase5", auto_flush=True)
    _ = listener
    _ = crewai

    # 1. Sequential workflow with tool execution
    seq_llm = LocalDeterministicLLM(
        [
            'Thought: use tool.\nAction: lookup_fact\nAction Input: {"query": "Eiffel"}',
            "Thought: ready.\nFinal Answer: Opened in 1889.",
        ]
    )
    researcher = Agent(
        role="Researcher",
        goal="Find fact",
        backstory="Fact finder",
        llm=seq_llm,
        tools=[lookup_fact],
        verbose=False,
    )
    t_seq = Task(description="Look up Eiffel year", expected_output="Year", agent=researcher)
    seq_crew = Crew(
        agents=[researcher],
        tasks=[t_seq],
        process=Process.sequential,
        tracing=False,
        verbose=False,
    )
    seq_res = seq_crew.kickoff()
    assert "1889" in str(seq_res)
    assert len(submitted) >= 1
    seq_names = [s["span_name"] for s in submitted[-1]["spans"]]
    assert any(n.startswith("crew:") for n in seq_names)
    assert any(n.startswith("task:") for n in seq_names)
    assert "agent:Researcher" in seq_names
    assert "tool:lookup_fact" in seq_names

    # 2. Hierarchical workflow with coworker delegation tool invocation
    mgr_llm = LocalDeterministicLLM(
        [
            'Thought: delegate research.\nAction: Delegate work to coworker\n'
            'Action Input: {"task": "Verify steel weight", "context": "Eiffel Tower", '
            '"coworker": "Analyst"}',
            "Thought: finish.\nFinal Answer: Verified 7300 tonnes.",
        ]
    )
    worker_llm = LocalDeterministicLLM(["Final Answer: 7300 tonnes verified."])
    manager = Agent(
        role="Manager",
        goal="Coordinate verification",
        backstory="Lead coordinator",
        llm=mgr_llm,
        allow_delegation=True,
        verbose=False,
    )
    analyst = Agent(
        role="Analyst",
        goal="Verify figures",
        backstory="Data specialist",
        llm=worker_llm,
        verbose=False,
    )
    t_hier = Task(
        description="Coordinate fact check",
        expected_output="Summary",
        agent=analyst,
    )
    hier_crew = Crew(
        agents=[analyst],
        tasks=[t_hier],
        process=Process.hierarchical,
        manager_agent=manager,
        tracing=False,
        verbose=False,
    )
    hier_res = hier_crew.kickoff()
    assert "7300" in str(hier_res)
    hier_spans = submitted[-1]["spans"]
    assert any(
        s["span_type"] == "tool" and (s.get("attributes") or {}).get("crewai.delegation")
        for s in hier_spans
    )

    # 3. Unrecoverable failure attribution (always raises across retries)
    fail_llm = LocalDeterministicLLM([RuntimeError("crewai-local-failure")] * 5)
    fail_agent = Agent(
        role="FailingAgent",
        goal="Trigger failure",
        backstory="Test",
        llm=fail_llm,
        verbose=False,
    )
    t_fail = Task(description="Fail deterministically", expected_output="Fail", agent=fail_agent)
    fail_crew = Crew(
        agents=[fail_agent],
        tasks=[t_fail],
        process=Process.sequential,
        tracing=False,
        verbose=False,
    )
    with pytest.raises(RuntimeError, match="crewai-local-failure"):
        fail_crew.kickoff()
    assert submitted[-1]["status"] == "error"
