"""Core evaluation data types and metric aggregation / regression maths."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any

# Claim support status constants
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


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    return statistics.stdev(values)


def _confidence_interval(
    mean: float | None, stdev: float | None, n: int, confidence: float = 0.95
) -> tuple[float | None, float | None]:
    """Compute confidence interval for mean."""
    if mean is None or stdev is None or n < 2:
        return (None, None)
    # t-distribution critical value approximation for 95% CI
    # For large n, use 1.96 (normal approximation)
    if n >= 30:
        z = 1.96
    else:
        # Simple t-distribution approximation
        # For 95% CI: 0.025 tail on each side
        t_vals = {
            2: 12.71,
            3: 4.30,
            4: 3.18,
            5: 2.78,
            6: 2.57,
            7: 2.45,
            8: 2.36,
            9: 2.31,
            10: 2.26,
            11: 2.23,
            12: 2.20,
            13: 2.18,
            14: 2.16,
            15: 2.14,
            16: 2.13,
            17: 2.12,
            18: 2.11,
            19: 2.10,
            20: 2.09,
            21: 2.08,
            22: 2.07,
            23: 2.07,
            24: 2.06,
            25: 2.06,
            26: 2.06,
            27: 2.05,
            28: 2.05,
            29: 2.05,
        }
        z = t_vals.get(n, 1.96)
    margin = z * (stdev / math.sqrt(n))
    return (mean - margin, mean + margin)


def _paired_ci(
    differences: list[float], confidence: float = 0.95
) -> tuple[float | None, float | None]:
    """Paired difference confidence interval."""
    if len(differences) < 2:
        return (None, None)
    mean_diff = _mean(differences)
    stdev_diff = _stdev(differences)
    return _confidence_interval(mean_diff, stdev_diff, len(differences), confidence)


@dataclass
class EvalInput:
    """One unit to evaluate: a dataset item or a trace-derived answer."""

    input_text: str | None = None
    output_text: str | None = None  # actual / candidate answer
    expected_output: str | None = None
    context_text: str | None = None
    contexts: list[str] = field(default_factory=list)
    dataset_item_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def evidence_chunks(self) -> list[str]:
        chunks: list[str] = []
        if self.context_text and self.context_text.strip():
            chunks.append(self.context_text)
        for c in self.contexts or []:
            if isinstance(c, dict):
                txt = c.get("text") or c.get("content") or c.get("chunk") or ""
            else:
                txt = str(c)
            if txt.strip():
                chunks.append(txt)
        # de-dup preserving order
        seen: set[str] = set()
        out: list[str] = []
        for ch in chunks:
            key = ch.strip()
            if key not in seen:
                seen.add(key)
                out.append(ch)
        return out

    def output_for_eval(self) -> str:
        return self.output_text or self.expected_output or ""


@dataclass
class ClaimOutcome:
    claim_text: str
    claim_index: int
    support_status: (
        str  # supported | unsupported | contradicted | conflicting_evidence | unverifiable
    )
    support_score: float
    nli_label: str | None
    nli_scores: dict[str, float]
    evidence_texts: list[str]
    rationale: str


@dataclass
class EvalOutcome:
    evaluator_type: str
    score: float | None
    passed: bool | None
    verdict: str  # pass | fail | warn | no_data
    rationale: str
    evidence: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    claims: list[ClaimOutcome] = field(default_factory=list)


@dataclass
class PairedComparison:
    """Per-example paired comparison between baseline and candidate."""

    dataset_item_id: str | None
    input_text: str | None
    baseline_output: str | None
    candidate_output: str | None
    baseline_score: float | None
    candidate_score: float | None
    score_delta: float | None
    baseline_passed: bool | None
    candidate_passed: bool | None
    passed_delta: bool | None  # True if candidate passed and baseline failed
    evaluator_type: str


@dataclass
class ExperimentVariantResult:
    """Results for a single experiment variant."""

    variant_name: str
    model: str | None
    prompt_version_id: str | None
    eval_run_id: str | None
    aggregate_metrics: dict[str, Any] | None
    per_item_results: list[dict[str, Any]]  # Per-dataset-item results


def aggregate_outcomes(outcomes: list[EvalOutcome]) -> dict[str, Any]:
    """Per-evaluator mean/pass-rate plus an overall summary."""
    by_type: dict[str, list[EvalOutcome]] = {}
    for o in outcomes:
        by_type.setdefault(o.evaluator_type, []).append(o)
    per: dict[str, Any] = {}
    for etype, items in by_type.items():
        scores = [o.score for o in items if o.score is not None]
        decided = [o for o in items if o.passed is not None]
        score_vals = [o.score for o in items if o.score is not None]
        stdev_val = _stdev(score_vals)
        per[etype] = {
            "count": len(items),
            "scored_count": len(scores),
            "mean_score": round(_mean(score_vals), 6) if score_vals else None,
            "min_score": round(min(score_vals), 6) if score_vals else None,
            "max_score": round(max(score_vals), 6) if score_vals else None,
            "stdev_score": round(stdev_val, 6) if stdev_val is not None else None,
            "score_ci": None,
            "pass_rate": round(sum(1 for o in decided if o.passed) / len(decided), 6)
            if decided
            else None,
            "passed": sum(1 for o in items if o.passed),
            "failed": sum(1 for o in items if o.passed is False),
        }
        # Add confidence interval for mean score
        if score_vals and stdev_val is not None:
            ci = _confidence_interval(per[etype]["mean_score"], stdev_val, len(score_vals))
            per[etype]["score_ci"] = {"lower": ci[0], "upper": ci[1]}
    all_scores = [o.score for o in outcomes if o.score is not None]
    all_stdev = _stdev(all_scores)
    claim_total = sum(len(o.claims) for o in outcomes)
    claim_supported = sum(
        1 for o in outcomes for c in o.claims if c.support_status == SUPPORT_STATUS_SUPPORTED
    )
    claim_contra = sum(
        1 for o in outcomes for c in o.claims if c.support_status == SUPPORT_STATUS_CONTRADICTED
    )
    claim_conflicting = sum(
        1 for o in outcomes for c in o.claims if c.support_status == SUPPORT_STATUS_CONFLICTING
    )
    claim_unverifiable = sum(
        1 for o in outcomes for c in o.claims if c.support_status == SUPPORT_STATUS_UNVERIFIABLE
    )
    claim_unsupported = sum(
        1 for o in outcomes for c in o.claims if c.support_status == SUPPORT_STATUS_UNSUPPORTED
    )
    return {
        "evaluators": per,
        "overall": {
            "result_count": len(outcomes),
            "mean_score": round(_mean(all_scores), 6) if all_scores else None,
            "stdev_score": round(all_stdev, 6) if all_stdev is not None else None,
            "pass_rate": (
                round(
                    sum(1 for o in outcomes if o.passed)
                    / sum(1 for o in outcomes if o.passed is not None),
                    6,
                )
                if any(o.passed is not None for o in outcomes)
                else None
            ),
            "claim_count": claim_total,
            "supported_claims": claim_supported,
            "contradicted_claims": claim_contra,
            "conflicting_evidence_claims": claim_conflicting,
            "unverifiable_claims": claim_unverifiable,
            "unsupported_claims": claim_unsupported,
            "grounding_rate": round(claim_supported / claim_total, 6) if claim_total else None,
        },
    }


def compare_aggregates(
    baseline: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Regression comparison between two aggregate_metrics payloads."""
    thresholds = thresholds or {}
    default_drop = float(thresholds.get("max_score_drop", 0.05))
    default_pass_drop = float(thresholds.get("max_pass_rate_drop", 0.10))
    per_thresholds: dict[str, Any] = thresholds.get("evaluators") or {}

    base_eval = (baseline or {}).get("evaluators") or {}
    cand_eval = (candidate or {}).get("evaluators") or {}
    deltas: dict[str, Any] = {}
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []

    for etype in sorted(set(base_eval) | set(cand_eval)):
        b, c = base_eval.get(etype) or {}, cand_eval.get(etype) or {}
        cfg = per_thresholds.get(etype) or {}
        score_drop_limit = float(cfg.get("max_score_drop", default_drop))
        pass_drop_limit = float(cfg.get("max_pass_rate_drop", default_pass_drop))
        b_mean, c_mean = b.get("mean_score"), c.get("mean_score")
        b_pass, c_pass = b.get("pass_rate"), c.get("pass_rate")
        delta: dict[str, Any] = {
            "baseline_mean_score": b_mean,
            "candidate_mean_score": c_mean,
            "mean_score_delta": round(c_mean - b_mean, 6)
            if (b_mean is not None and c_mean is not None)
            else None,
            "baseline_pass_rate": b_pass,
            "candidate_pass_rate": c_pass,
            "pass_rate_delta": round(c_pass - b_pass, 6)
            if (b_pass is not None and c_pass is not None)
            else None,
        }
        # Add confidence intervals if available
        b_ci = b.get("score_ci")
        c_ci = c.get("score_ci")
        if b_ci and c_ci:
            delta["baseline_score_ci"] = b_ci
            delta["candidate_score_ci"] = c_ci
            # CI for delta (approximate)
            if b_ci["lower"] is not None and c_ci["lower"] is not None:
                delta["delta_ci"] = {
                    "lower": c_ci["lower"] - b_ci["upper"],
                    "upper": c_ci["upper"] - b_ci["lower"],
                }
        deltas[etype] = delta
        is_regression = False
        reasons: list[str] = []
        if delta["mean_score_delta"] is not None and delta["mean_score_delta"] < -score_drop_limit:
            is_regression = True
            reasons.append(
                f"mean_score dropped by {-delta['mean_score_delta']:.4f} > {score_drop_limit}"
            )
        if delta["pass_rate_delta"] is not None and delta["pass_rate_delta"] < -pass_drop_limit:
            is_regression = True
            reasons.append(
                f"pass_rate dropped by {-delta['pass_rate_delta']:.4f} > {pass_drop_limit}"
            )
        if is_regression:
            regressions.append({"evaluator_type": etype, "reasons": reasons, **delta})
        elif delta["mean_score_delta"] is not None and delta["mean_score_delta"] > score_drop_limit:
            improvements.append({"evaluator_type": etype, **delta})

    verdict = "regression" if regressions else "pass"
    if not base_eval or not cand_eval:
        verdict = "inconclusive"
    return {
        "verdict": verdict,
        "delta_metrics": deltas,
        "regressions": regressions,
        "improvements": improvements,
        "thresholds": {
            "max_score_drop": default_drop,
            "max_pass_rate_drop": default_pass_drop,
            "evaluators": per_thresholds,
        },
    }


def compare_paired(
    baseline_outcomes: list[EvalOutcome],
    candidate_outcomes: list[EvalOutcome],
    evaluator_type: str,
    confidence: float = 0.95,
) -> dict[str, Any]:
    """
    Paired per-example comparison between baseline and candidate.

    Returns paired differences, confidence intervals, and statistical significance.
    """
    # Group by dataset_item_id
    base_by_item: dict[str, EvalOutcome] = {}
    cand_by_item: dict[str, EvalOutcome] = {}

    for o in baseline_outcomes:
        if o.evaluator_type == evaluator_type:
            # Use a combination of dataset_item_id or trace_id as key
            key = (
                o.evidence.get("dataset_item_id")
                or o.evidence.get("trace_id")
                or f"idx_{len(base_by_item)}"
            )
            base_by_item[key] = o

    for o in candidate_outcomes:
        if o.evaluator_type == evaluator_type:
            key = (
                o.evidence.get("dataset_item_id")
                or o.evidence.get("trace_id")
                or f"idx_{len(cand_by_item)}"
            )
            cand_by_item[key] = o

    # Find common items
    common_keys = set(base_by_item.keys()) & set(cand_by_item.keys())

    if not common_keys:
        return {
            "evaluator_type": evaluator_type,
            "paired_count": 0,
            "mean_delta": None,
            "delta_ci": None,
            "significant": False,
            "p_value": None,
            "improvements": 0,
            "regressions": 0,
            "no_change": 0,
            "details": [],
        }

    paired_results = []
    score_deltas = []
    passed_deltas = []

    for key in common_keys:
        base = base_by_item[key]
        cand = cand_by_item[key]

        b_score = base.score
        c_score = cand.score

        score_delta = None
        if b_score is not None and c_score is not None:
            score_delta = c_score - b_score
            score_deltas.append(score_delta)

        passed_delta = None
        if base.passed is not None and cand.passed is not None:
            passed_delta = (
                cand.passed and not base.passed
            )  # True if candidate passed and baseline failed
            passed_deltas.append(passed_delta)

        paired_results.append(
            PairedComparison(
                dataset_item_id=key,
                input_text=base.evidence.get("input_text"),
                baseline_output=base.evidence.get("output_text"),
                candidate_output=cand.evidence.get("output_text"),
                baseline_score=b_score,
                candidate_score=c_score,
                score_delta=score_delta,
                baseline_passed=base.passed,
                candidate_passed=cand.passed,
                passed_delta=passed_delta,
                evaluator_type=evaluator_type,
            )
        )

    # Compute statistics
    mean_delta = _mean(score_deltas) if score_deltas else None
    delta_ci = _paired_ci(score_deltas, confidence) if len(score_deltas) >= 2 else (None, None)

    # Simple t-test for significance
    significant = False
    p_value = None
    if len(score_deltas) >= 2:
        # One-sample t-test against 0
        try:
            t_stat = mean_delta / (_stdev(score_deltas) / math.sqrt(len(score_deltas)))
            # Two-tailed p-value approximation
            # For simplicity, use normal approximation for n >= 30
            if len(score_deltas) >= 30:
                import scipy.stats as stats

                p_value = 2 * (1 - stats.norm.cdf(abs(t_stat)))
            else:
                # Use t-distribution
                try:
                    import scipy.stats as stats

                    p_value = 2 * (1 - stats.t.cdf(abs(t_stat), df=len(score_deltas) - 1))
                except ImportError:
                    # Without scipy, use simple threshold
                    p_value = 0.05 if abs(t_stat) > 2.0 else 0.1
            significant = p_value < (1 - confidence)
        except Exception:
            significant = False
            p_value = None

    improvements = sum(1 for d in score_deltas if d > 0)
    regressions = sum(1 for d in score_deltas if d < 0)
    no_change = sum(1 for d in score_deltas if d == 0)

    return {
        "evaluator_type": evaluator_type,
        "paired_count": len(paired_results),
        "mean_delta": round(mean_delta, 6) if mean_delta is not None else None,
        "delta_ci": {"lower": delta_ci[0], "upper": delta_ci[1]}
        if delta_ci[0] is not None
        else None,
        "significant": significant,
        "p_value": round(p_value, 6) if p_value is not None else None,
        "improvements": improvements,
        "regressions": regressions,
        "no_change": no_change,
        "details": [
            {
                "dataset_item_id": p.dataset_item_id,
                "input_text": p.input_text,
                "baseline_output": p.baseline_output,
                "candidate_output": p.candidate_output,
                "baseline_score": p.baseline_score,
                "candidate_score": p.candidate_score,
                "score_delta": p.score_delta,
                "baseline_passed": p.baseline_passed,
                "candidate_passed": p.candidate_passed,
                "passed_delta": p.passed_delta,
            }
            for p in paired_results
        ],
    }


def compare_experiment_variants(
    variants: list[ExperimentVariantResult],
    baseline_variant: str,
    thresholds: dict[str, Any] | None = None,
    confidence: float = 0.95,
) -> dict[str, Any]:
    """
    Compare multiple experiment variants against a baseline.

    Returns aggregate comparison, paired comparisons, and confidence intervals.
    """
    # Find baseline
    baseline = next((v for v in variants if v.variant_name == baseline_variant), None)
    if baseline is None or baseline.aggregate_metrics is None:
        return {"error": "Baseline variant not found or has no metrics"}

    results = {}

    for variant in variants:
        if variant.variant_name == baseline_variant:
            continue
        if variant.aggregate_metrics is None:
            results[variant.variant_name] = {"error": "Variant has no metrics"}
            continue

        # Aggregate comparison
        agg_result = compare_aggregates(
            baseline.aggregate_metrics, variant.aggregate_metrics, thresholds
        )

        # Paired comparison (requires per-item results)
        paired_results = {}
        if baseline.per_item_results and variant.per_item_results:
            # Collect evaluator types
            eval_types = set()
            for item in baseline.per_item_results:
                for ev in item.get("evaluator_results", []):
                    eval_types.add(ev.get("evaluator_type"))

            for etype in eval_types:
                # Extract outcomes for this evaluator
                base_outcomes = []
                cand_outcomes = []
                for b_item, c_item in zip(
                    baseline.per_item_results, variant.per_item_results, strict=True
                ):
                    for b_ev in b_item.get("evaluator_results", []):
                        if b_ev.get("evaluator_type") == etype:
                            base_outcomes.append(
                                EvalOutcome(
                                    evaluator_type=b_ev["evaluator_type"],
                                    score=b_ev.get("score"),
                                    passed=b_ev.get("passed"),
                                    verdict=b_ev.get("verdict"),
                                    rationale=b_ev.get("rationale", ""),
                                    evidence=b_ev.get("evidence", {}),
                                    metrics=b_ev.get("metrics", {}),
                                )
                            )
                    for c_ev in c_item.get("evaluator_results", []):
                        if c_ev.get("evaluator_type") == etype:
                            cand_outcomes.append(
                                EvalOutcome(
                                    evaluator_type=c_ev["evaluator_type"],
                                    score=c_ev.get("score"),
                                    passed=c_ev.get("passed"),
                                    verdict=c_ev.get("verdict"),
                                    rationale=c_ev.get("rationale", ""),
                                    evidence=c_ev.get("evidence", {}),
                                    metrics=c_ev.get("metrics", {}),
                                )
                            )
                if base_outcomes and cand_outcomes:
                    paired_results[etype] = compare_paired(
                        base_outcomes, cand_outcomes, etype, confidence
                    )

        results[variant.variant_name] = {
            "aggregate_comparison": agg_result,
            "paired_comparisons": paired_results,
            "variant_config": {
                "model": variant.model,
                "prompt_version_id": variant.prompt_version_id,
            },
        }

    return {
        "baseline_variant": baseline_variant,
        "comparisons": results,
        "confidence_level": confidence,
    }
