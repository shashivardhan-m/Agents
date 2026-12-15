"""Claim-level grounding, faithfulness and NLI evaluators."""

from __future__ import annotations

import re
from typing import Any

from app.evaluation.core import ClaimOutcome, EvalInput, EvalOutcome
from app.evaluation.nli import (
    NLIEngine,
    NLIResult,
    best_nli_for_claim,
    default_nli_engine,
    get_nli_engine,
    infer_claim_against_evidences,
)
from app.evaluation.qa_grounding import (
    build_evidence_windows,
    convert_qa_to_claim,
    factual_anchor_alignment,
    looks_like_question,
)
from app.evaluation.text import (
    ClaimFeatures,
    analyze_claim,
    extract_claims,
    extract_claims_with_features,
    split_sentences,
)

EVALUATOR_VERSION = "phase5-qa-grounding-v2"

_BRACKET_CITATION_RE = re.compile(r"\s*\[\d+(?:,\s*\d+)*\]")

# Support status constants
SUPPORT_STATUS_SUPPORTED = "supported"
SUPPORT_STATUS_CONTRADICTED = "contradicted"
SUPPORT_STATUS_UNSUPPORTED = "unsupported"
SUPPORT_STATUS_CONFLICTING = "conflicting_evidence"
SUPPORT_STATUS_UNVERIFIABLE = "unverifiable"

ALL_SUPPORT_STATUSES = (
    SUPPORT_STATUS_SUPPORTED,
    SUPPORT_STATUS_CONTRADICTED,
    SUPPORT_STATUS_UNSUPPORTED,
    SUPPORT_STATUS_CONFLICTING,
    SUPPORT_STATUS_UNVERIFIABLE,
)


def _classify_claim_support(
    claim: str,
    best_result,
    sentence_evidence: list[str],
    support_threshold: float,
    claim_features: ClaimFeatures | None = None,
    nli_engine: NLIEngine | None = None,
    evidence_results: dict[str, NLIResult] | None = None,
) -> tuple[str, float, str, list[str]]:
    """Classify a claim's support status with 5-class classification.

    Conflict detection runs first: if (distinct) supporting and contradicting
    evidence both exist, the claim is ``conflicting_evidence`` regardless of
    which single result ``best_result`` picked. Per-evidence NLI results are
    computed once (cached by evidence text) and reused.

    Returns:
        (status, score, rationale, evidence_texts)
    """
    if best_result is None:
        return (
            SUPPORT_STATUS_UNSUPPORTED,
            0.0,
            "No evidence/context was provided to ground this claim.",
            [],
        )

    entailment = best_result.entailment
    contradiction = best_result.contradiction
    neutral = best_result.scores.get("neutral", 0.0)
    overlap_f1 = best_result.overlap_f1

    # --- Conflicting-evidence check FIRST (before supported/contradicted) ---
    eng = nli_engine
    cache: dict[str, Any] = dict(evidence_results) if evidence_results else {}

    def _for_evidence(ev: str):
        if ev not in cache:
            cache[ev] = best_nli_for_claim(claim, [ev], engine=eng)
        return cache[ev]

    supporting: list[str] = []
    contradicting: list[str] = []
    for ev in sentence_evidence:
        if not ev.strip():
            continue
        res = _for_evidence(ev)
        if res is None:
            continue
        if res.label == "entailment" and res.entailment >= support_threshold:
            supporting.append(ev)
        if res.label == "contradiction" and res.contradiction >= 0.35:
            contradicting.append(ev)

    if supporting and contradicting:
        # Preserve both sides; dedupe while keeping order.
        evidence_texts = list(dict.fromkeys([*supporting, *contradicting]))
        return (
            SUPPORT_STATUS_CONFLICTING,
            round(entailment, 6),
            f"Conflicting evidence: {len(supporting)} chunk(s) entail and "
            f"{len(contradicting)} chunk(s) contradict the claim "
            f"(best entailment={entailment:.2f}, contradiction={contradiction:.2f}).",
            evidence_texts,
        )

    # Strong contradiction
    if best_result.label == "contradiction" and contradiction >= 0.35 and overlap_f1 >= 0.25:
        return (
            SUPPORT_STATUS_CONTRADICTED,
            round(1.0 - contradiction, 6),
            f"Evidence contradicts the claim (contradiction={contradiction:.2f}, "
            f"overlap_f1={overlap_f1:.2f}); features={best_result.features}.",
            [best_result.premise] if best_result.premise else [],
        )

    # Strong entailment
    if best_result.label == "entailment" and entailment >= support_threshold:
        return (
            SUPPORT_STATUS_SUPPORTED,
            entailment,
            f"Claim is entailed by evidence (entailment={entailment:.2f}).",
            [best_result.premise] if best_result.premise else [],
        )

    # Weak entailment but above threshold and no contradiction
    if entailment >= support_threshold and entailment > contradiction:
        return (
            SUPPORT_STATUS_SUPPORTED,
            entailment,
            f"Claim is entailed by evidence (entailment={entailment:.2f}).",
            [best_result.premise] if best_result.premise else [],
        )

    # Unverifiable: claim makes specific assertions but no relevant evidence exists
    # Heuristic: low overlap AND no entailment AND no contradiction
    # Also consider claim features: numerical/date/quantity claims with no evidence are unverifiable
    is_specific_claim = claim_features and (
        claim_features.has_numbers
        or claim_features.has_dates
        or claim_features.has_quantities
        or claim_features.has_entities
    )
    if (overlap_f1 < 0.15 and entailment < 0.2 and contradiction < 0.2) or (
        is_specific_claim and overlap_f1 < 0.3
    ):
        return (
            SUPPORT_STATUS_UNVERIFIABLE,
            entailment,
            "Claim cannot be verified from available evidence "
            f"(overlap_f1={overlap_f1:.2f}, entailment={entailment:.2f}, "
            f"contradiction={contradiction:.2f}).",
            [best_result.premise] if best_result.premise else [],
        )

    # Default: unsupported
    return (
        SUPPORT_STATUS_UNSUPPORTED,
        entailment,
        "No evidence entails this claim "
        f"(entailment={entailment:.2f}, neutral={neutral:.2f}, "
        f"contradiction={contradiction:.2f}); features={best_result.features}.",
        [best_result.premise] if best_result.premise else [],
    )


def assess_claims(
    output_text: str | None,
    evidence_chunks: list[str],
    *,
    support_threshold: float = 0.5,
    nli_engine: NLIEngine | None = None,
    question: str | None = None,
    question_aware: bool = False,
    include_multi_hop_windows: bool = False,
) -> list[ClaimOutcome]:
    qa_conv = convert_qa_to_claim(question, output_text) if question_aware else None
    if qa_conv and qa_conv.is_abstention:
        return []

    qa_rewrote = bool(
        qa_conv and qa_conv.conversion_type not in {"passthrough_sentence", "empty_answer"}
    )
    claim_source_text = qa_conv.generated_claim if qa_rewrote and qa_conv else output_text
    if qa_rewrote and claim_source_text and claim_source_text.strip():
        # Keep synthesized single QA proposition intact rather than splitting album titles/clauses
        claims = [claim_source_text.strip()]
        claim_features_list = [analyze_claim(claims[0])]
    else:
        claims = extract_claims(claim_source_text)
        claim_features_list = extract_claims_with_features(claim_source_text)

    if include_multi_hop_windows:
        sentence_evidence, multi_hop_windows = build_evidence_windows(evidence_chunks)
    else:
        sentence_evidence = []
        for chunk in evidence_chunks:
            sentence_evidence.extend(split_sentences(chunk) or [chunk])
        if not sentence_evidence:
            sentence_evidence = list(evidence_chunks)
        multi_hop_windows = []

    outcomes: list[ClaimOutcome] = []
    for idx, claim in enumerate(claims):
        clean_claim = _BRACKET_CITATION_RE.sub("", claim).strip() or claim
        best, ev_results = infer_claim_against_evidences(
            clean_claim, sentence_evidence, engine=nli_engine
        )
        # Multi-hop supplement: only query 2-sentence windows when single sentences did not entail
        if multi_hop_windows and (
            best is None
            or not (best.label == "entailment" and best.entailment >= support_threshold)
        ):
            win_best, win_results = infer_claim_against_evidences(
                clean_claim, multi_hop_windows, engine=nli_engine
            )
            if win_best is not None and (
                best is None
                or (win_best.label == "entailment" and win_best.entailment > best.entailment)
            ):
                best = win_best
                ev_results.update(win_results)

        features = (
            claim_features_list[idx]
            if idx < len(claim_features_list)
            else analyze_claim(clean_claim)
        )
        # Merge single sentences and multi-hop windows for support classification.
        status, score, rationale, evidence_texts = _classify_claim_support(
            clean_claim,
            best,
            sentence_evidence,
            support_threshold,
            features,
            nli_engine,
            evidence_results=ev_results,
        )
        if qa_conv and qa_conv.conversion_type not in {"passthrough_sentence", "empty_answer"}:
            rationale = (
                f"{rationale} [qa_conversion={qa_conv.conversion_type}, "
                f"answer_kind={qa_conv.answer_kind}]"
            )
        outcomes.append(
            ClaimOutcome(
                claim_text=claim,
                claim_index=idx,
                support_status=status,
                support_score=score,
                nli_label=best.label if best else "neutral",
                nli_scores=dict(best.scores)
                if best
                else {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0},
                evidence_texts=evidence_texts,
                rationale=rationale,
            )
        )
    return outcomes


def _cfg(config: dict[str, Any] | None, evaluator: str) -> dict[str, Any]:
    cfg = (config or {}).get(evaluator) or {}
    return cfg if isinstance(cfg, dict) else {}


def _resolve_nli_engine(config: dict[str, Any] | None, evaluator: str) -> NLIEngine | None:
    """Resolve an explicit NLI engine from DI or config (never silently downgrades neural)."""
    cfg = _cfg(config, evaluator)
    if cfg.get("nli_engine") is not None:
        return cfg["nli_engine"]
    backend = cfg.get("nli_backend") or (
        config.get("nli_backend") if isinstance(config, dict) else None
    )
    if backend:
        return get_nli_engine(str(backend))
    return None


def _grounding_mode(inp: EvalInput, cfg: dict[str, Any]) -> str:
    mode = cfg.get("grounding_mode") or inp.metadata.get("grounding_mode")
    if mode in {
        "context_faithfulness",
        "gold_support",
        "external_verification",
        "unverifiable_check",
    }:
        return str(mode)
    if inp.evidence_chunks():
        return "context_faithfulness"
    if inp.expected_output:
        return "gold_support"
    return "unverifiable_check"


def _model_provenance(nli_engine: NLIEngine | None) -> tuple[str, str | None]:
    eng = nli_engine or default_nli_engine
    cfg_obj = getattr(eng, "config", None)
    if cfg_obj is not None:
        return str(getattr(cfg_obj, "model_id", "neural")), str(getattr(cfg_obj, "revision", None))
    return str(getattr(eng, "name", "lexical-nli-v1")), None


def evaluate_grounding(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "grounding")
    support_threshold = float(cfg.get("support_threshold", 0.5))
    pass_threshold = float(cfg.get("pass_threshold", 0.7))
    nli_engine = _resolve_nli_engine(config, "grounding")
    question_aware = bool(cfg.get("question_aware", looks_like_question(inp.input_text)))
    multi_hop = bool(cfg.get("multi_hop_windows", question_aware))
    mode = _grounding_mode(inp, cfg)
    model_id, model_rev = _model_provenance(nli_engine)

    output = inp.output_for_eval()
    evidence_chunks = (
        [inp.expected_output]
        if (mode == "gold_support" and inp.expected_output and not inp.evidence_chunks())
        else inp.evidence_chunks()
    )
    qa_conv = convert_qa_to_claim(inp.input_text, output) if question_aware else None

    if qa_conv and qa_conv.is_abstention:
        # Distinguish genuine abstention rather than misclassifying it as a hallucinated claim
        return EvalOutcome(
            "grounding",
            None,
            False,
            "fail",
            f"Model abstained ({qa_conv.abstention_reason}): {qa_conv.original_answer}",
            evidence={
                "claims": [],
                "original_question": inp.input_text,
                "original_answer": output,
                "generated_claims": [],
                "grounding_mode": mode,
                "abstention": True,
                "abstention_reason": qa_conv.abstention_reason,
                "evaluator_version": EVALUATOR_VERSION,
                "model_id": model_id,
                "model_revision": model_rev,
            },
            metrics={"claim_count": 0, "abstained": 1},
        )

    claims = assess_claims(
        output,
        evidence_chunks,
        support_threshold=support_threshold,
        nli_engine=nli_engine,
        question=inp.input_text,
        question_aware=question_aware,
        include_multi_hop_windows=multi_hop,
    )
    if not claims:
        return EvalOutcome(
            "grounding",
            None,
            False,
            "fail",
            "No checkable claims found in the output "
            "(empty or trivial answers cannot be grounded).",
            evidence={
                "claims": [],
                "original_question": inp.input_text,
                "original_answer": output,
                "grounding_mode": mode,
                "evaluator_version": EVALUATOR_VERSION,
                "model_id": model_id,
                "model_revision": model_rev,
            },
            metrics={"claim_count": 0},
        )
    supported = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_SUPPORTED)
    contradicted = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_CONTRADICTED)
    unsupported = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_UNSUPPORTED)
    conflicting = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_CONFLICTING)
    unverifiable = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_UNVERIFIABLE)
    score = round(supported / len(claims), 6)
    passed = score >= pass_threshold and contradicted == 0 and conflicting == 0
    verdict = "pass" if passed else "fail"
    supporting_ev = list(
        dict.fromkeys(
            ev
            for c in claims
            if c.support_status == SUPPORT_STATUS_SUPPORTED
            for ev in c.evidence_texts
        )
    )
    contradicting_ev = list(
        dict.fromkeys(
            ev
            for c in claims
            if c.support_status in {SUPPORT_STATUS_CONTRADICTED, SUPPORT_STATUS_CONFLICTING}
            for ev in c.evidence_texts
        )
    )
    return EvalOutcome(
        "grounding",
        score,
        passed,
        verdict,
        f"{supported}/{len(claims)} claims supported, {contradicted} contradicted, "
        f"{unsupported} unsupported, {conflicting} conflicting, {unverifiable} unverifiable "
        f"(pass_threshold={pass_threshold}).",
        evidence={
            "original_question": inp.input_text,
            "original_answer": output,
            "generated_claims": [c.claim_text for c in claims],
            "qa_conversion": qa_conv.conversion_type if qa_conv else None,
            "grounding_mode": mode,
            "supporting_evidence": supporting_ev,
            "contradicting_evidence": contradicting_ev,
            "unverifiable_claims": [
                c.claim_text for c in claims if c.support_status == SUPPORT_STATUS_UNVERIFIABLE
            ],
            "unsupported_claims": [
                c.claim_text for c in claims if c.support_status != SUPPORT_STATUS_SUPPORTED
            ],
            "evaluator_version": EVALUATOR_VERSION,
            "model_id": model_id,
            "model_revision": model_rev,
        },
        metrics={
            "claim_count": len(claims),
            "supported": supported,
            "contradicted": contradicted,
            "unsupported": unsupported,
            "conflicting_evidence": conflicting,
            "unverifiable": unverifiable,
            "mean_support_score": round(sum(c.support_score for c in claims) / len(claims), 6),
        },
        claims=claims,
    )


def evaluate_hybrid_grounding(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Hybrid question-aware Neural NLI + factual anchor grounding evaluator."""
    cfg = _cfg(config, "hybrid_grounding")
    base_cfg = dict(config or {})
    g_cfg = dict(_cfg(base_cfg, "grounding"))
    g_cfg.setdefault("question_aware", True)
    g_cfg.setdefault("multi_hop_windows", True)
    g_cfg.setdefault("support_threshold", float(cfg.get("support_threshold", 0.5)))
    base_cfg["grounding"] = g_cfg
    if "nli_engine" in cfg:
        g_cfg["nli_engine"] = cfg["nli_engine"]
    if "nli_backend" in cfg:
        g_cfg["nli_backend"] = cfg["nli_backend"]

    base = evaluate_grounding(inp, base_cfg)
    if base.metrics.get("claim_count", 0) == 0:
        return EvalOutcome(
            "hybrid_grounding",
            base.score,
            base.passed,
            base.verdict,
            base.rationale,
            evidence=base.evidence,
            metrics=base.metrics,
            claims=base.claims,
        )

    output = inp.output_for_eval() or ""
    evidence_str = "\n".join(inp.evidence_chunks())
    anchor = factual_anchor_alignment(output, evidence_str, question=inp.input_text)
    from app.evaluation.text import content_tokens

    novel_tokens = content_tokens(output) - (
        content_tokens(inp.input_text or "") | content_tokens(evidence_str)
    )
    nli_engine = _resolve_nli_engine(base_cfg, "grounding") or default_nli_engine
    full_ctx_res = nli_engine.infer(
        evidence_str[:1500],
        (base.evidence.get("generated_claims") or [output])[0],
    )

    adjusted_claims = list(base.claims)
    contradicted_cnt = base.metrics.get("contradicted", 0) + base.metrics.get(
        "conflicting_evidence", 0
    )
    ans_kind = anchor["answer_kind"]
    nums_ok = anchor["number_subset_match"] is not False
    if len(adjusted_claims) == 1:
        c0 = adjusted_claims[0]
        if ans_kind in {"year", "number", "date", "quantity", "entity_or_phrase"}:
            # Verify short entity/numeric answers using anchor recall + NLI check.
            is_supported_short = (
                full_ctx_res.contradiction < 0.65
                and nums_ok
                and (anchor["token_recall_in_evidence"] >= 0.99 or full_ctx_res.entailment >= 0.55)
                and (full_ctx_res.label != "contradiction" or anchor["exact_phrase_in_evidence"])
            )
            if is_supported_short and c0.support_status != SUPPORT_STATUS_SUPPORTED:
                hybrid_score = round(
                    max(float(c0.support_score), 0.55 + 0.45 * full_ctx_res.entailment), 6
                )
                adjusted_claims[0] = ClaimOutcome(
                    claim_text=c0.claim_text,
                    claim_index=c0.claim_index,
                    support_status=SUPPORT_STATUS_SUPPORTED,
                    support_score=hybrid_score,
                    nli_label=c0.nli_label,
                    nli_scores=c0.nli_scores,
                    evidence_texts=c0.evidence_texts or [evidence_str[:300]],
                    rationale=(
                        f"{c0.rationale} [hybrid_anchor=short_verified, "
                        f"tok_recall={anchor['token_recall_in_evidence']}, "
                        f"full_contra={full_ctx_res.contradiction:.2f}]"
                    ),
                )
            elif not is_supported_short and c0.support_status == SUPPORT_STATUS_SUPPORTED:
                adjusted_claims[0] = ClaimOutcome(
                    claim_text=c0.claim_text,
                    claim_index=c0.claim_index,
                    support_status=SUPPORT_STATUS_CONTRADICTED
                    if full_ctx_res.label == "contradiction"
                    else SUPPORT_STATUS_UNSUPPORTED,
                    support_score=round(float(full_ctx_res.entailment), 6),
                    nli_label=full_ctx_res.label,
                    nli_scores=full_ctx_res.scores,
                    evidence_texts=c0.evidence_texts,
                    rationale=f"{c0.rationale} [hybrid_guard=short_anchor_failed]",
                )
        elif ans_kind == "full_sentence":
            # Guard full-sentence paraphrases against extrinsic novel content / fabricated modifiers
            entail_ok = (
                full_ctx_res.label == "entailment"
                and full_ctx_res.entailment >= 0.55
                and full_ctx_res.contradiction < 0.35
                and nums_ok
                and contradicted_cnt == 0
                and (
                    len(novel_tokens) == 0
                    or (full_ctx_res.entailment >= 0.92 and len(novel_tokens) <= 1)
                )
            )
            if not entail_ok and c0.support_status == SUPPORT_STATUS_SUPPORTED:
                adjusted_claims[0] = ClaimOutcome(
                    claim_text=c0.claim_text,
                    claim_index=c0.claim_index,
                    support_status=SUPPORT_STATUS_UNSUPPORTED,
                    support_score=round(min(0.45, float(c0.support_score)), 6),
                    nli_label=c0.nli_label,
                    nli_scores=c0.nli_scores,
                    evidence_texts=c0.evidence_texts,
                    rationale=(
                        f"{c0.rationale} [hybrid_guard=extrinsic_tokens({len(novel_tokens)}) "
                        f"or weak_full_entail({full_ctx_res.entailment:.2f})]"
                    ),
                )

    supported = sum(1 for c in adjusted_claims if c.support_status == SUPPORT_STATUS_SUPPORTED)
    contradicted = sum(
        1 for c in adjusted_claims if c.support_status == SUPPORT_STATUS_CONTRADICTED
    )
    conflicting = sum(1 for c in adjusted_claims if c.support_status == SUPPORT_STATUS_CONFLICTING)
    score = round(supported / len(adjusted_claims), 6)
    pass_threshold = float(cfg.get("pass_threshold", 0.7))
    passed = score >= pass_threshold and contradicted == 0 and conflicting == 0
    return EvalOutcome(
        "hybrid_grounding",
        score,
        passed,
        "pass" if passed else "fail",
        f"Hybrid grounding: {supported}/{len(adjusted_claims)} supported, "
        f"{contradicted} contradicted, exact_anchor={anchor['exact_phrase_in_evidence']}, "
        f"novel_tokens={len(novel_tokens)}.",
        evidence={
            **base.evidence,
            "anchor_signals": anchor,
            "novel_ungrounded_tokens": sorted(novel_tokens)[:15],
            "full_context_nli": {
                "label": full_ctx_res.label,
                "entailment": full_ctx_res.entailment,
                "contradiction": full_ctx_res.contradiction,
            },
            "evaluator_version": f"{EVALUATOR_VERSION}-hybrid",
        },
        metrics={
            "claim_count": len(adjusted_claims),
            "supported": supported,
            "contradicted": contradicted,
            "conflicting_evidence": conflicting,
            "novel_token_count": len(novel_tokens),
            "mean_support_score": round(
                sum(c.support_score for c in adjusted_claims) / len(adjusted_claims), 6
            ),
        },
        claims=adjusted_claims,
    )


def evaluate_nli(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "nli")
    support_threshold = float(cfg.get("support_threshold", 0.5))
    pass_threshold = float(cfg.get("pass_threshold", 0.7))
    nli_engine = _resolve_nli_engine(config, "nli")
    claims = assess_claims(
        inp.output_for_eval(),
        inp.evidence_chunks(),
        support_threshold=support_threshold,
        nli_engine=nli_engine,
    )
    if not claims:
        return EvalOutcome(
            "nli",
            None,
            False,
            "fail",
            "No claims to run NLI classification on.",
            metrics={"claim_count": 0},
        )
    entailed = sum(1 for c in claims if c.nli_label == "entailment")
    contra = sum(1 for c in claims if c.nli_label == "contradiction")
    neutral = len(claims) - entailed - contra
    mean_entail = round(sum(c.nli_scores.get("entailment", 0.0) for c in claims) / len(claims), 6)
    score = round(entailed / len(claims), 6)
    passed = score >= pass_threshold and contra == 0
    return EvalOutcome(
        "nli",
        score,
        passed,
        "pass" if passed else "fail",
        f"NLI over {len(claims)} claims: {entailed} entailment, {neutral} neutral, "
        f"{contra} contradiction.",
        metrics={
            "claim_count": len(claims),
            "entailment": entailed,
            "neutral": neutral,
            "contradiction": contra,
            "mean_entailment_score": mean_entail,
        },
        claims=claims,
    )


def evaluate_faithfulness(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "faithfulness")
    pass_threshold = float(cfg.get("pass_threshold", 0.7))
    nli_engine = _resolve_nli_engine(config, "faithfulness")
    claims = assess_claims(
        inp.output_for_eval(),
        inp.evidence_chunks(),
        support_threshold=float(cfg.get("support_threshold", 0.5)),
        nli_engine=nli_engine,
    )
    if not claims:
        return EvalOutcome(
            "faithfulness",
            None,
            False,
            "fail",
            "No claims to assess faithfulness against the provided context.",
            metrics={"claim_count": 0},
        )
    supported = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_SUPPORTED)
    contradicted = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_CONTRADICTED)
    conflicting = sum(1 for c in claims if c.support_status == SUPPORT_STATUS_CONFLICTING)
    # Faithfulness penalizes contradictions and conflicting evidence more than omissions.
    raw = (supported - 0.5 * contradicted - 0.5 * conflicting) / len(claims)
    score = round(max(0.0, min(1.0, raw)), 6)
    passed = score >= pass_threshold and contradicted == 0 and conflicting == 0
    return EvalOutcome(
        "faithfulness",
        score,
        passed,
        "pass" if passed else "fail",
        f"Faithfulness {score:.2f}: {supported} supported, {contradicted} contradicted, "
        f"{conflicting} conflicting of {len(claims)} claims.",
        metrics={
            "claim_count": len(claims),
            "supported": supported,
            "contradicted": contradicted,
            "conflicting": conflicting,
        },
        claims=claims,
    )
