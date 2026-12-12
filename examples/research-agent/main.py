"""Bounded multi-step research workflow over approved local corpus with explicit step planning."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from agent_reliability import Client, ProviderClient, ProviderConfig

_RAG_MOD_PATH = Path(__file__).resolve().parents[1] / "rag-agent" / "main.py"
_SPEC = importlib.util.spec_from_file_location("arp_rag_agent_mod", _RAG_MOD_PATH)
assert _SPEC and _SPEC.loader
_RAG_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _RAG_MOD
_SPEC.loader.exec_module(_RAG_MOD)


def run_research_workflow(
    topic: str,
    *,
    arp_client: Client,
    provider_config: ProviderConfig,
    llm_transport: httpx.BaseTransport | None = None,
    provenance: str = "live_provider",
    max_steps: int = 4,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Execute explicit plan -> retrieve -> tool verify -> synthesize with step & time budgets."""
    deadline = time.monotonic() + timeout_seconds
    steps_executed = 0

    def _check_budget() -> None:
        nonlocal steps_executed
        steps_executed += 1
        if steps_executed > max_steps:
            raise TimeoutError(f"Research agent exceeded max_steps={max_steps}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Research agent exceeded timeout_seconds={timeout_seconds}")

    with arp_client.trace(
        "bounded-research-agent",
        provenance=provenance,
        metadata={"app": "examples/research-agent"},
    ) as trace:
        with arp_client.span("research-orchestrator", span_type="agent"):
            _check_budget()
            with arp_client.span("explicit-research-plan", span_type="custom") as plan_span:
                sub_questions = [
                    f"{topic} outbox reliability",
                    f"{topic} worker fencing and streaming metrics",
                ]
                plan_span.set_attribute("planned_sub_questions", sub_questions)
                plan_span.set_attribute("max_steps", max_steps)

            chunks = _RAG_MOD.load_and_chunk_corpus()
            gathered_refs: list[dict[str, Any]] = []
            evidence_texts: list[str] = []

            for idx, sub_q in enumerate(sub_questions, start=1):
                _check_budget()
                with arp_client.span(f"corpus-retrieval-{idx}", span_type="retrieval") as ret_span:
                    hits = _RAG_MOD.hybrid_retrieve(sub_q, chunks, top_k=2)
                    ret_span.set_attribute("sub_question", sub_q)
                    refs = [{"source": c.doc_id, "chunk_id": c.chunk_id, "score": s} for c, s in hits]
                    ret_span.set_attribute("citations", refs)
                    for c, s in hits:
                        gathered_refs.append({"source": c.doc_id, "chunk_id": c.chunk_id, "score": s})
                        evidence_texts.append(f"[{c.chunk_id}] {c.text}")

            _check_budget()
            with arp_client.span("evidence-dedup-tool", span_type="tool") as tool_span:
                unique_chunks = {r["chunk_id"]: r for r in gathered_refs}
                tool_span.set_attribute("raw_hits", len(gathered_refs))
                tool_span.set_attribute("unique_citations", len(unique_chunks))

            with ProviderClient(
                provider_config, arp_client=arp_client, transport=llm_transport
            ) as llm:
                synth = llm.complete(
                    [
                        {
                            "role": "system",
                            "content": "Write a structured brief grounded only in retrieved notes.",
                        },
                        {
                            "role": "user",
                            "content": f"Topic: {topic}\n\nNotes:\n" + "\n".join(evidence_texts),
                        },
                    ],
                    span_name="research-brief-synthesis",
                )

        return {
            "trace_id": trace.trace_id,
            "provenance": provenance,
            "topic": topic,
            "steps_executed": steps_executed,
            "sources": list(unique_chunks.values()),
            "report": synth.content,
            "total_tokens": synth.total_tokens,
            "estimated_cost": synth.estimated_cost,
        }


def _build_local_research_double() -> httpx.MockTransport:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": f"res-{uuid.uuid4().hex[:8]}",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": (
                                "ARP combines transactional PostgreSQL outbox dispatch with worker "
                                "fencing tokens and TTFT/pricing telemetry [outbox-architecture#c0] "
                                "[worker-fencing#c0]."
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 160, "completion_tokens": 35, "total_tokens": 195},
            },
        )

    return httpx.MockTransport(handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run bounded multi-step research workflow.")
    parser.add_argument("--topic", default="ARP reliability architecture")
    parser.add_argument("--local-fixture", action="store_true")
    args = parser.parse_args()

    arp_key = os.environ.get("ARP_API_KEY", "").strip()
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000").strip()
    if not arp_key:
        print("ARP_API_KEY must be set.")
        return 2

    if args.local_fixture:
        cfg = ProviderConfig(
            provider="groq",
            model="llama-3.3-70b-versatile",
            base_url="https://api.fixture.local/openai/v1",
            api_key="fixture-non-secret",
        )
        transport = _build_local_research_double()
        provenance = "deterministic_fixture"
    else:
        cfg = ProviderConfig.from_env()
        transport = None
        provenance = "live_provider"

    with Client(api_key=arp_key, base_url=arp_url, capture_content=True) as client:
        res = run_research_workflow(
            args.topic,
            arp_client=client,
            provider_config=cfg,
            llm_transport=transport,
            provenance=provenance,
        )
        client.flush()
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
