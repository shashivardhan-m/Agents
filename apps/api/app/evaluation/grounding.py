"""Claim-level grounding, faithfulness and NLI evaluators."""

from __future__ import annotations

import re
from typing import Any

from app.evaluation.core import ClaimOutcome, EvalInput, EvalOutcome
from app.evaluation.nli import (
    NLIEngine,
    NLIResult,
    best_nli_for_claim,
    get_nli_engine,
    infer_claim_against_evidences,
)
from app.evaluation.text import (
    ClaimFeatures,
    analyze_claim,
    extract_claims,
    extract_claims_with_features,
    split_sentences,
)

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
) -> list[ClaimOutcome]:
    claims = extract_claims(output_text)
    claim_features_list = extract_claims_with_features(output_text)

    # Flatten evidence to sentences for finer-grained matching, keep chunk provenance.
    sentence_evidence: list[str] = []
    for chunk in evidence_chunks:
        sentence_evidence.extend(split_sentences(chunk) or [chunk])
    if not sentence_evidence:
        sentence_evidence = list(evidence_chunks)

    outcomes: list[ClaimOutcome] = []
    for idx, claim in enumerate(claims):
        clean_claim = _BRACKET_CITATION_RE.sub("", claim).strip() or claim
        best, ev_results = infer_claim_against_evidences(
            clean_claim, sentence_evidence, engine=nli_engine
        )
        features = (
            claim_features_list[idx]
            if idx < len(claim_features_list)
            else analyze_claim(clean_claim)
        )
        status, score, rationale, evidence_texts = _classify_claim_support(
            clean_claim,
            best,
            sentence_evidence,
            support_threshold,
            features,
            nli_engine,
            evidence_results=ev_results,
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


def evaluate_grounding(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "grounding")
    support_threshold = float(cfg.get("support_threshold", 0.5))
    pass_threshold = float(cfg.get("pass_threshold", 0.7))
    nli_engine = _resolve_nli_engine(config, "grounding")
    output = inp.output_for_eval()
    claims = assess_claims(
        output, inp.evidence_chunks(), support_threshold=support_threshold, nli_engine=nli_engine
    )
    if not claims:
        return EvalOutcome(
            "grounding",
            None,
            False,
            "fail",
            "No checkable claims found in the output "
            "(empty or trivial answers cannot be grounded).",
            evidence={"claims": []},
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
    return EvalOutcome(
        "grounding",
        score,
        passed,
        verdict,
        f"{supported}/{len(claims)} claims supported, {contradicted} contradicted, "
        f"{unsupported} unsupported, {conflicting} conflicting, {unverifiable} unverifiable "
        f"(pass_threshold={pass_threshold}).",
        evidence={
            "unsupported_claims": [
                c.claim_text for c in claims if c.support_status != SUPPORT_STATUS_SUPPORTED
            ]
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
