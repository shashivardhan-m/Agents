"""Real RAG Agent using hybrid lexical/vector retrieval, configured LLM provider, and ARP tracing."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import httpx

from agent_reliability import Client, ProviderClient, ProviderConfig

CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


@dataclass(frozen=True)
class DocumentChunk:
    doc_id: str
    chunk_id: str
    text: str
    vector: dict[str, float]


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def load_and_chunk_corpus(
    corpus_dir: Path = CORPUS_DIR,
    *,
    chunk_words: int = 45,
    overlap_words: int = 10,
) -> list[DocumentChunk]:
    """Ingest markdown corpus files and build normalized TF-IDF chunk vectors."""
    raw_chunks: list[tuple[str, str, list[str]]] = []
    doc_freq: Counter[str] = Counter()

    for path in sorted(corpus_dir.glob("*.md")):
        words = path.read_text(encoding="utf-8").split()
        step = max(1, chunk_words - overlap_words)
        idx = 0
        chunk_num = 0
        while idx < len(words):
            segment = " ".join(words[idx : idx + chunk_words])
            terms = tokenize(segment)
            raw_chunks.append((path.name, f"{path.stem}#c{chunk_num}", terms))
            for term in set(terms):
                doc_freq[term] += 1
            chunk_num += 1
            idx += step

    total_chunks = max(1, len(raw_chunks))
    result: list[DocumentChunk] = []
    for path in sorted(corpus_dir.glob("*.md")):
        words = path.read_text(encoding="utf-8").split()
        step = max(1, chunk_words - overlap_words)
        idx = 0
        chunk_num = 0
        while idx < len(words):
            segment = " ".join(words[idx : idx + chunk_words])
            terms = tokenize(segment)
            tf = Counter(terms)
            vec: dict[str, float] = {}
            norm_sq = 0.0
            for t, cnt in tf.items():
                idf = math.log((total_chunks + 1.0) / (doc_freq[t] + 1.0)) + 1.0
                weight = (cnt / max(1, len(terms))) * idf
                vec[t] = weight
                norm_sq += weight * weight
            norm = math.sqrt(norm_sq) or 1.0
            unit_vec = {k: v / norm for k, v in vec.items()}
            result.append(
                DocumentChunk(
                    doc_id=path.name,
                    chunk_id=f"{path.stem}#c{chunk_num}",
                    text=segment,
                    vector=unit_vec,
                )
            )
            chunk_num += 1
            idx += step
    return result


def hybrid_retrieve(
    query: str,
    chunks: list[DocumentChunk],
    *,
    top_k: int = 2,
) -> list[tuple[DocumentChunk, float]]:
    """Combine cosine TF-IDF similarity with lexical coverage for grounded evidence retrieval."""
    q_terms = tokenize(query)
    if not q_terms:
        return []
    q_counts = Counter(q_terms)
    q_norm = math.sqrt(sum(v * v for v in q_counts.values())) or 1.0
    q_vec = {k: v / q_norm for k, v in q_counts.items()}
    q_set = set(q_terms)

    scored: list[tuple[DocumentChunk, float]] = []
    for chunk in chunks:
        cosine = sum(q_vec.get(t, 0.0) * w for t, w in chunk.vector.items())
        overlap = len(q_set & set(chunk.vector.keys())) / len(q_set)
        hybrid_score = round(0.75 * cosine + 0.25 * overlap, 4)
        if hybrid_score > 0.0:
            scored.append((chunk, hybrid_score))

    scored.sort(key=lambda item: item[1], reverse=True)
    return scored[:top_k]


def run_rag_query(
    question: str,
    *,
    arp_client: Client,
    provider_config: ProviderConfig,
    llm_transport: httpx.BaseTransport | None = None,
    provenance: str = "live_provider",
    environment: str = "development",
) -> dict:
    """Execute document ingestion, hybrid retrieval, and real LLM answer generation under tracing."""
    with arp_client.trace(
        "rag-document-qa",
        environment=environment,
        provenance=provenance,
        metadata={"app": "examples/rag-agent"},
    ) as trace:
        with arp_client.span("rag-agent-workflow", span_type="agent"):
            with arp_client.span("corpus-ingest-and-chunk", span_type="custom") as ingest_span:
                chunks = load_and_chunk_corpus()
                ingest_span.set_attribute("corpus_dir", str(CORPUS_DIR.name))
                ingest_span.set_attribute("chunk_count", len(chunks))

            with arp_client.span("hybrid-evidence-retrieval", span_type="retrieval") as ret_span:
                evidence = hybrid_retrieve(question, chunks, top_k=2)
                if not evidence:
                    raise RuntimeError("No matching evidence found in corpus")
                citations = [
                    {"source": c.doc_id, "chunk_id": c.chunk_id, "score": score}
                    for c, score in evidence
                ]
                ret_span.set_attribute("query", question)
                ret_span.set_attribute("top_k", len(evidence))
                ret_span.set_attribute("citations", citations)

            evidence_block = "\n".join(
                f"[{c.chunk_id} from {c.doc_id}] {c.text}" for c, _ in evidence
            )
            messages = [
                {
                    "role": "system",
                    "content": (
                        "Answer concisely using only the provided evidence and cite chunk IDs "
                        "in brackets."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Question: {question}\n\nEvidence:\n{evidence_block}",
                },
            ]
            with ProviderClient(
                provider_config, arp_client=arp_client, transport=llm_transport
            ) as llm:
                response = llm.complete(messages, span_name="rag-answer-generation")

        return {
            "trace_id": trace.trace_id,
            "provenance": provenance,
            "question": question,
            "answer": response.content,
            "citations": citations,
            "provider": response.provider,
            "model": response.model,
            "usage_source": response.usage_source,
            "total_tokens": response.total_tokens,
            "estimated_cost": response.estimated_cost,
            "pricing_version": response.pricing_version,
        }


def _build_local_test_double_transport() -> httpx.MockTransport:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": f"sim-rag-{uuid.uuid4().hex[:8]}",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": (
                                "Transactional outbox persistence commits work inside the same "
                                "PostgreSQL transaction and drains with SKIP LOCKED "
                                "[outbox-architecture#c0]."
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 115, "completion_tokens": 28, "total_tokens": 143},
            },
        )

    return httpx.MockTransport(handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ARP real RAG agent example.")
    parser.add_argument(
        "--question",
        default="How does the transactional outbox survive Redis outages?",
    )
    parser.add_argument(
        "--local-fixture",
        action="store_true",
        help="Run with a deterministic HTTP test double labeled provenance=deterministic_fixture",
    )
    args = parser.parse_args()

    arp_key = os.environ.get("ARP_API_KEY", "").strip()
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000").strip()
    if not arp_key:
        print("ARP_API_KEY must be set to submit traces to Agent Reliability Platform.")
        return 2

    if args.local_fixture:
        cfg = ProviderConfig(
            provider="groq",
            model="llama-3.3-70b-versatile",
            base_url="https://api.fixture.local/openai/v1",
            api_key="fixture-non-secret",
        )
        transport = _build_local_test_double_transport()
        provenance = "deterministic_fixture"
    else:
        cfg = ProviderConfig.from_env()
        transport = None
        provenance = "live_provider"

    with Client(api_key=arp_key, base_url=arp_url, capture_content=True) as client:
        result = run_rag_query(
            args.question,
            arp_client=client,
            provider_config=cfg,
            llm_transport=transport,
            provenance=provenance,
        )
        client.flush()
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
