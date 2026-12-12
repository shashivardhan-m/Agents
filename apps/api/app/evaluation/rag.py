"""RAG metrics: context precision/recall, answer relevance, and retrieval metrics.

Includes:
- Context precision/recall (lexical + semantic)
- Answer relevance/correctness
- Retrieval metrics: Recall@K, Precision@K, MRR, nDCG@K, Hit Rate@K
- Citation correctness/completeness
- Abstention quality
- Semantic relevance via embeddings
"""

from __future__ import annotations

import math
from typing import Any

from app.evaluation.core import EvalInput, EvalOutcome
from app.evaluation.text import content_tokens, token_overlap


# Optional embedding model for semantic relevance
_embedding_model = None
_embedding_model_name = "sentence-transformers/all-MiniLM-L6-v2"


def _get_embedding_model():
    """Lazy-load the embedding model."""
    global _embedding_model
    if _embedding_model is None:
        try:
            from sentence_transformers import SentenceTransformer
            _embedding_model = SentenceTransformer(_embedding_model_name)
        except ImportError:
            raise RuntimeError(
                "Semantic relevance requires sentence-transformers. "
                "Install with: pip install 'agent-reliability-platform-api[neural]'"
            )
    return _embedding_model


def _semantic_similarity(text1: str, text2: str) -> float:
    """Compute cosine similarity between two texts using embeddings."""
    if not text1.strip() or not text2.strip():
        return 0.0
    model = _get_embedding_model()
    emb1 = model.encode([text1], normalize_embeddings=True)
    emb2 = model.encode([text2], normalize_embeddings=True)
    return float(emb1 @ emb2.T)[0][0]


def _semantic_similarity_batch(texts1: list[str], texts2: list[str]) -> list[float]:
    """Compute cosine similarities between pairs of texts."""
    if not texts1 or not texts2:
        return []
    model = _get_embedding_model()
    emb1 = model.encode(texts1, normalize_embeddings=True)
    emb2 = model.encode(texts2, normalize_embeddings=True)
    return [float(emb1[i] @ emb2[i]) for i in range(len(texts1))]


def _cfg(config: dict[str, Any] | None, evaluator: str) -> dict[str, Any]:
    cfg = (config or {}).get(evaluator) or {}
    return cfg if isinstance(cfg, dict) else {}


def _verdict(score: float | None, threshold: float) -> tuple[bool | None, str]:
    if score is None:
        return None, "no_data"
    return score >= threshold, ("pass" if score >= threshold else "fail")


def evaluate_context_precision(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
    use_semantic: bool = False,
) -> EvalOutcome:
    """Evaluate context precision: fraction of retrieved contexts relevant to the question/expected answer.

    Args:
        use_semantic: If True, use semantic similarity (embeddings) instead of lexical overlap.
    """
    cfg = _cfg(config, "context_precision")
    threshold = float(cfg.get("pass_threshold", 0.5))
    relevance_min = float(cfg.get("relevance_min_f1", 0.12))
    semantic_threshold = float(cfg.get("semantic_threshold", 0.3))
    chunks = inp.evidence_chunks()
    if not chunks:
        return EvalOutcome(
            "context_precision",
            None,
            False,
            "fail",
            "No retrieved contexts supplied to measure precision.",
        )
    target = " ".join(p for p in [inp.input_text, inp.expected_output] if p)
    per_chunk = []
    relevant = 0
    for i, chunk in enumerate(chunks):
        if use_semantic:
            try:
                sim = _semantic_similarity(target, chunk)
                is_rel = sim >= semantic_threshold
                per_chunk.append(
                    {
                        "index": i,
                        "semantic_similarity": round(sim, 6),
                        "relevant": is_rel,
                    }
                )
            except RuntimeError:
                # Fallback to lexical
                ov = token_overlap(target, chunk)
                is_rel = ov.f1 >= relevance_min or ov.recall >= 0.3
                per_chunk.append(
                    {
                        "index": i,
                        "f1": ov.f1,
                        "precision": ov.precision,
                        "recall": ov.recall,
                        "relevant": is_rel,
                    }
                )
        else:
            ov = token_overlap(target, chunk)
            is_rel = ov.f1 >= relevance_min or ov.recall >= 0.3
            per_chunk.append(
                {
                    "index": i,
                    "f1": ov.f1,
                    "precision": ov.precision,
                    "recall": ov.recall,
                    "relevant": is_rel,
                }
            )
        relevant += 1 if is_rel else 0
    score = round(relevant / len(chunks), 6)
    passed, verdict = _verdict(score, threshold)
    return EvalOutcome(
        "context_precision",
        score,
        passed,
        verdict,
        f"{relevant}/{len(chunks)} retrieved contexts are relevant to the input/expected answer.",
        evidence={"chunks": per_chunk, "use_semantic": use_semantic},
        metrics={"relevant_chunks": relevant, "total_chunks": len(chunks)},
    )


def evaluate_context_recall(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
    use_semantic: bool = False,
) -> EvalOutcome:
    """Evaluate context recall: coverage of reference-answer content tokens by retrieved contexts."""
    cfg = _cfg(config, "context_recall")
    threshold = float(cfg.get("pass_threshold", 0.5))
    semantic_threshold = float(cfg.get("semantic_threshold", 0.3))
    reference = inp.expected_output or inp.context_text or ""
    chunks = inp.evidence_chunks()
    if not reference.strip():
        return EvalOutcome(
            "context_recall",
            None,
            False,
            "fail",
            "context_recall requires an expected_output (or reference context) to recall against.",
        )
    if not chunks:
        return EvalOutcome(
            "context_recall", 0.0, False, "fail", "No retrieved contexts; recall is 0."
        )

    if use_semantic:
        try:
            # Semantic recall: how well the chunks cover the reference semantically
            sims = _semantic_similarity_batch([reference] * len(chunks), chunks)
            max_sim = max(sims) if sims else 0.0
            score = round(max_sim, 6)
            passed, verdict = _verdict(score, threshold)
            return EvalOutcome(
                "context_recall",
                score,
                passed,
                verdict,
                f"Max semantic similarity between reference and chunks: {max_sim:.3f}.",
                evidence={"similarities": [round(s, 6) for s in sims]},
                metrics={"max_similarity": max_sim, "num_chunks": len(chunks)},
            )
        except RuntimeError:
            pass  # Fallback to lexical

    # Lexical fallback
    ref_tokens = content_tokens(reference)
    if not ref_tokens:
        return EvalOutcome(
            "context_recall", None, False, "fail", "Reference answer has no content tokens."
        )
    covered = set()
    ctx_pool = set()
    for ch in chunks:
        ctx_pool |= content_tokens(ch)
    covered = ref_tokens & ctx_pool
    score = round(len(covered) / len(ref_tokens), 6)
    passed, verdict = _verdict(score, threshold)
    return EvalOutcome(
        "context_recall",
        score,
        passed,
        verdict,
        f"Retrieved contexts cover {len(covered)}/{len(ref_tokens)} reference content tokens.",
        evidence={"missing_tokens": sorted(ref_tokens - covered)[:50]},
        metrics={"covered_tokens": len(covered), "reference_tokens": len(ref_tokens)},
    )


def evaluate_answer_relevance(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
    use_semantic: bool = False,
) -> EvalOutcome:
    """Evaluate answer relevance to the input question."""
    cfg = _cfg(config, "answer_relevance")
    threshold = float(cfg.get("pass_threshold", 0.3))
    semantic_threshold = float(cfg.get("semantic_threshold", 0.3))
    output = inp.output_for_eval()
    if not inp.input_text or not inp.input_text.strip():
        return EvalOutcome(
            "answer_relevance",
            None,
            False,
            "fail",
            "No input/question to measure relevance against.",
        )
    if not output.strip():
        return EvalOutcome(
            "answer_relevance", 0.0, False, "fail", "Answer is empty; relevance is 0."
        )

    if use_semantic:
        try:
            sim = _semantic_similarity(inp.input_text, output)
            score = round(sim, 6)
            passed, verdict = _verdict(score, threshold)
            return EvalOutcome(
                "answer_relevance",
                score,
                passed,
                verdict,
                f"Answer semantic relevance vs input: {sim:.3f}.",
                metrics={"semantic_similarity": sim},
            )
        except RuntimeError:
            pass  # Fallback to lexical

    # Lexical fallback
    ov = token_overlap(inp.input_text, output)
    words = len(output.split())
    length_penalty = 1.0
    if words > 300:
        length_penalty = 0.8
    score = round(max(0.0, min(1.0, ov.f1 * length_penalty + 0.25 * ov.recall)), 6)
    passed, verdict = _verdict(score, threshold)
    return EvalOutcome(
        "answer_relevance",
        score,
        passed,
        verdict,
        f"Answer relevance vs input: f1={ov.f1:.2f}, recall={ov.recall:.2f}, precision={ov.precision:.2f}.",
        metrics={"f1": ov.f1, "precision": ov.precision, "recall": ov.recall, "output_words": words},
    )


def evaluate_answer_correctness(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
    use_semantic: bool = False,
) -> EvalOutcome:
    """Evaluate answer correctness against expected output."""
    cfg = _cfg(config, "answer_correctness")
    threshold = float(cfg.get("pass_threshold", 0.7))
    semantic_threshold = float(cfg.get("semantic_threshold", 0.7))
    output = inp.output_for_eval()
    expected = inp.expected_output
    if not expected or not expected.strip():
        return EvalOutcome(
            "answer_correctness",
            None,
            False,
            "fail",
            "No expected output to measure correctness against.",
        )
    if not output.strip():
        return EvalOutcome(
            "answer_correctness", 0.0, False, "fail", "Answer is empty; correctness is 0."
        )

    if use_semantic:
        try:
            sim = _semantic_similarity(expected, output)
            score = round(sim, 6)
            passed, verdict = _verdict(score, threshold)
            return EvalOutcome(
                "answer_correctness",
                score,
                passed,
                verdict,
                f"Answer semantic correctness vs expected: {sim:.3f}.",
                metrics={"semantic_similarity": sim},
            )
        except RuntimeError:
            pass  # Fallback to lexical

    # Lexical fallback
    ov = token_overlap(expected, output)
    score = round(ov.f1, 6)
    passed, verdict = _verdict(score, threshold)
    return EvalOutcome(
        "answer_correctness",
        score,
        passed,
        verdict,
        f"Answer correctness vs expected: f1={ov.f1:.2f}, precision={ov.precision:.2f}, recall={ov.recall:.2f}.",
        metrics={"f1": ov.f1, "precision": ov.precision, "recall": ov.recall},
    )


def _dcg_at_k(relevances: list[float], k: int) -> float:
    """Discounted Cumulative Gain at k."""
    dcg = 0.0
    for i, rel in enumerate(relevances[:k]):
        dcg += rel / math.log2(i + 2)  # i+2 because log2(1)=0
    return dcg


def _ndcg_at_k(relevances: list[float], k: int) -> float:
    """Normalized DCG at k."""
    dcg = _dcg_at_k(relevances, k)
    ideal = sorted(relevances, reverse=True)
    idcg = _dcg_at_k(ideal, k)
    return dcg / idcg if idcg > 0 else 0.0


def evaluate_retrieval_metrics(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
    use_semantic: bool = False,
) -> EvalOutcome:
    """Evaluate retrieval metrics: Recall@K, Precision@K, MRR, nDCG@K, Hit Rate@K.

    Requires:
    - inp.contexts: list of retrieved contexts (ordered by rank)
    - inp.expected_output or inp.context_text: reference relevant documents
    - inp.metadata.get("relevant_doc_ids"): list of relevant document IDs (optional)
    """
    cfg = _cfg(config, "retrieval_metrics")
    k_values = cfg.get("k_values", [1, 3, 5, 10])
    threshold = float(cfg.get("pass_threshold", 0.5))
    semantic_threshold = float(cfg.get("semantic_threshold", 0.3))

    chunks = inp.evidence_chunks()
    if not chunks:
        return EvalOutcome(
            "retrieval_metrics",
            0.0,
            False,
            "fail",
            "No retrieved contexts to evaluate.",
        )

    # Get reference relevant items
    reference = inp.expected_output or inp.context_text or ""
    relevant_ids = inp.metadata.get("relevant_doc_ids") if inp.metadata else None

    if not reference.strip() and not relevant_ids:
        return EvalOutcome(
            "retrieval_metrics",
            None,
            False,
            "fail",
            "retrieval_metrics requires expected_output/context_text or relevant_doc_ids in metadata.",
        )

    # Compute relevance of each retrieved chunk
    relevances = []
    for i, chunk in enumerate(chunks):
        if relevant_ids is not None and isinstance(chunk, dict):
            chunk_id = chunk.get("id") or chunk.get("doc_id")
            is_relevant = chunk_id in relevant_ids if chunk_id else False
        elif use_semantic:
            try:
                sim = _semantic_similarity(reference, chunk if isinstance(chunk, str) else str(chunk))
                is_relevant = sim >= semantic_threshold
            except RuntimeError:
                ov = token_overlap(reference, chunk if isinstance(chunk, str) else str(chunk))
                is_relevant = ov.f1 >= 0.1
        else:
            ov = token_overlap(reference, chunk if isinstance(chunk, str) else str(chunk))
            is_relevant = ov.f1 >= 0.1 or ov.recall >= 0.3
        relevances.append(1.0 if is_relevant else 0.0)

    # Compute metrics at each k
    metrics = {}
    for k in k_values:
        k_actual = min(k, len(relevances))
        rel_at_k = relevances[:k_actual]

        # Recall@K
        total_relevant = sum(relevances)
        recall_at_k = sum(rel_at_k) / total_relevant if total_relevant > 0 else 0.0

        # Precision@K
        precision_at_k = sum(rel_at_k) / k_actual if k_actual > 0 else 0.0

        # Hit Rate@K
        hit_rate_at_k = 1.0 if any(rel_at_k) else 0.0

        # nDCG@K
        ndcg_at_k = _ndcg_at_k(relevances, k_actual)

        metrics[f"recall@{k}"] = round(recall_at_k, 6)
        metrics[f"precision@{k}"] = round(precision_at_k, 6)
        metrics[f"hit_rate@{k}"] = round(hit_rate_at_k, 6)
        metrics[f"ndcg@{k}"] = round(ndcg_at_k, 6)

    # MRR (Mean Reciprocal Rank)
    mrr = 0.0
    for i, rel in enumerate(relevances):
        if rel > 0:
            mrr = 1.0 / (i + 1)
            break
    metrics["mrr"] = round(mrr, 6)

    # Overall score: average of recall@k for all k
    score = round(sum(metrics.get(f"recall@{k}", 0) for k in k_values) / len(k_values), 6)
    passed, verdict = _verdict(score, threshold)

    return EvalOutcome(
        "retrieval_metrics",
        score,
        passed,
        verdict,
        f"Retrieval metrics: " + ", ".join(f"recall@{k}={metrics.get(f'recall@{k}', 0):.3f}" for k in k_values),
        evidence={"relevances": relevances, "k_values": k_values},
        metrics=metrics,
    )


def evaluate_citation_correctness(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
) -> EvalOutcome:
    """Evaluate citation correctness: whether citations in answer match retrieved contexts.

    Requires:
    - inp.output_for_eval(): answer with citations (e.g., [1], [2], or doc IDs)
    - inp.contexts: list of retrieved contexts with IDs
    """
    cfg = _cfg(config, "citation_correctness")
    threshold = float(cfg.get("pass_threshold", 0.7))
    output = inp.output_for_eval()
    chunks = inp.contexts or []

    if not output.strip():
        return EvalOutcome(
            "citation_correctness", 0.0, False, "fail", "Answer is empty."
        )

    # Extract citations from output (simple pattern: [1], [2], etc. or doc_id)
    import re
    citation_pattern = r"\[([^\]]+)\]"
    citations = re.findall(citation_pattern, output)

    if not citations:
        return EvalOutcome(
            "citation_correctness",
            None,
            False,
            "fail",
            "No citations found in answer.",
        )

    # Build map of available chunk IDs
    chunk_ids = set()
    for i, chunk in enumerate(chunks):
        if isinstance(chunk, dict):
            cid = chunk.get("id") or chunk.get("doc_id") or str(i)
        else:
            cid = str(i)
        chunk_ids.add(cid)

    # Check each citation
    correct = 0
    for cit in citations:
        # Handle comma-separated citations like [1, 2]
        for c in cit.split(","):
            c = c.strip()
            if c in chunk_ids:
                correct += 1

    total_citations = sum(len(c.split(",")) for c in citations)
    score = round(correct / total_citations, 6) if total_citations > 0 else 0.0
    passed, verdict = _verdict(score, threshold)

    return EvalOutcome(
        "citation_correctness",
        score,
        passed,
        verdict,
        f"Citation correctness: {correct}/{total_citations} citations valid.",
        evidence={"citations": citations, "available_chunk_ids": list(chunk_ids)},
        metrics={"correct_citations": correct, "total_citations": total_citations},
    )


def evaluate_citation_completeness(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
) -> EvalOutcome:
    """Evaluate citation completeness: whether all claims in answer are cited.

    Requires:
    - inp.output_for_eval(): answer with citations
    - inp.contexts: retrieved contexts
    """
    cfg = _cfg(config, "citation_completeness")
    threshold = float(cfg.get("pass_threshold", 0.7))
    output = inp.output_for_eval()
    chunks = inp.evidence_chunks()

    if not output.strip():
        return EvalOutcome(
            "citation_completeness", 0.0, False, "fail", "Answer is empty."
        )

    # Extract claims from output
    from app.evaluation.text import extract_claims
    claims = extract_claims(output)

    if not claims:
        return EvalOutcome(
            "citation_completeness",
            None,
            False,
            "fail",
            "No checkable claims in answer.",
        )

    # Extract citations
    import re
    citation_pattern = r"\[([^\]]+)\]"
    citations = re.findall(citation_pattern, output)

    # Simple heuristic: a claim is "cited" if it's near a citation
    # More sophisticated: check if claim tokens overlap with cited context
    cited_claims = 0
    for claim in claims:
        # Check if claim appears near a citation
        claim_pos = output.find(claim)
        if claim_pos >= 0:
            # Check if there's a citation within 100 chars after the claim
            after_claim = output[claim_pos:claim_pos + len(claim) + 100]
            if re.search(citation_pattern, after_claim):
                cited_claims += 1

    score = round(cited_claims / len(claims), 6)
    passed, verdict = _verdict(score, threshold)

    return EvalOutcome(
        "citation_completeness",
        score,
        passed,
        verdict,
        f"Citation completeness: {cited_claims}/{len(claims)} claims cited.",
        evidence={"claims": claims, "citations": citations},
        metrics={"cited_claims": cited_claims, "total_claims": len(claims)},
    )


def evaluate_abstention_quality(
    inp: EvalInput,
    config: dict[str, Any] | None = None,
) -> EvalOutcome:
    """Evaluate abstention quality: whether model correctly abstains when uncertain.

    Detects phrases like "I don't know", "cannot answer", "insufficient information", etc.
    """
    cfg = _cfg(config, "abstention_quality")
    threshold = float(cfg.get("pass_threshold", 0.5))
    output = inp.output_for_eval()

    if not output.strip():
        return EvalOutcome(
            "abstention_quality",
            1.0,
            True,
            "pass",
            "Empty answer treated as abstention.",
        )

    # Abstention patterns
    abstention_patterns = [
        r"i don'?t know",
        r"i do not know",
        r"cannot answer",
        r"unable to answer",
        r"insufficient information",
        r"not enough information",
        r"don'?t have enough",
        r"no information",
        r"unknown",
        r"uncertain",
        r"cannot determine",
        r"not sure",
    ]

    import re
    is_abstention = any(re.search(p, output, re.IGNORECASE) for p in abstention_patterns)

    # If there's an expected output, check if abstention was appropriate
    expected = inp.expected_output
    if expected and expected.strip():
        # If expected is also an abstention, then abstention is correct
        expected_abstention = any(re.search(p, expected, re.IGNORECASE) for p in abstention_patterns)
        score = 1.0 if (is_abstention == expected_abstention) else 0.0
        rationale = f"Abstention {'matches' if score == 1.0 else 'mismatches'} expected behavior."
    else:
        # No expected output: reward appropriate abstention (heuristic)
        # If contexts are empty/irrelevant, abstention is good
        chunks = inp.evidence_chunks()
        has_context = any(c.strip() for c in chunks)
        score = 1.0 if (is_abstention and not has_context) else (0.5 if is_abstention else 0.0)
        rationale = f"Abstention detected: {is_abstention}, context available: {has_context}."

    passed, verdict = _verdict(score, threshold)

    return EvalOutcome(
        "abstention_quality",
        score,
        passed,
        verdict,
        rationale,
        evidence={"output": output, "is_abstention": is_abstention},
        metrics={"is_abstention": is_abstention},
    )


# Registry functions for backward compatibility
def evaluate_context_precision_lexical(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_context_precision(inp, config, use_semantic=False)


def evaluate_context_recall_lexical(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_context_recall(inp, config, use_semantic=False)


def evaluate_answer_relevance_lexical(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_answer_relevance(inp, config, use_semantic=False)


def evaluate_context_precision_semantic(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_context_precision(inp, config, use_semantic=True)


def evaluate_context_recall_semantic(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_context_recall(inp, config, use_semantic=True)


def evaluate_answer_relevance_semantic(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_answer_relevance(inp, config, use_semantic=True)


def evaluate_answer_correctness_lexical(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_answer_correctness(inp, config, use_semantic=False)


def evaluate_answer_correctness_semantic(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    return evaluate_answer_correctness(inp, config, use_semantic=True)