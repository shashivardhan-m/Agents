#!/usr/bin/env python3
"""Phase 5 (Section 5.1) — Question-Aware Hallucination Detection & FEVER Normalization Benchmark."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "apps" / "api")):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.evaluation import EvalInput, registry  # noqa: E402
from app.evaluation.neural_nli import DEFAULT_REVISION, NeuralNLIConfig, NeuralNLIEngine  # noqa: E402
from app.evaluation.nli import LexicalNLIEngine  # noqa: E402
from app.evaluation.qa_grounding import convert_qa_to_claim, normalize_fever_evidence  # noqa: E402
from benchmarks.runner import select_sample_indices  # noqa: E402

GENUINE_DIR = ROOT / "benchmarks" / "datasets" / "genuine"
OUT_DIR = ROOT / "docs" / "validation" / "phase5"


def _binary_metrics(golds: list[str], preds: list[str], pos: str = "faithful", neg: str = "hallucinated") -> dict[str, Any]:
    tp = sum(1 for g, p in zip(golds, preds, strict=True) if g == pos and p == pos)
    fn = sum(1 for g, p in zip(golds, preds, strict=True) if g == pos and p == neg)
    tn = sum(1 for g, p in zip(golds, preds, strict=True) if g == neg and p == neg)
    fp = sum(1 for g, p in zip(golds, preds, strict=True) if g == neg and p == pos)
    n = len(golds)
    acc = (tp + tn) / max(1, n)
    p_pos = tp / max(1, tp + fp)
    r_pos = tp / max(1, tp + fn)
    f1_pos = (2 * p_pos * r_pos / (p_pos + r_pos)) if (p_pos + r_pos) else 0.0
    p_neg = tn / max(1, tn + fn)
    r_neg = tn / max(1, tn + fp)
    f1_neg = (2 * p_neg * r_neg / (p_neg + r_neg)) if (p_neg + r_neg) else 0.0
    fpr = fp / max(1, fp + tn)
    fnr = fn / max(1, fn + tp)
    return {
        "n": n,
        "accuracy": round(acc, 4),
        "macro_f1": round((f1_pos + f1_neg) / 2, 4),
        "faithful_precision": round(p_pos, 4),
        "faithful_recall": round(r_pos, 4),
        "hallucinated_precision": round(p_neg, 4),
        "hallucinated_recall": round(r_neg, 4),
        "false_positive_rate": round(fpr, 4),
        "false_negative_rate": round(fnr, 4),
        "confusion": {"tp": tp, "fn": fn, "tn": tn, "fp": fp},
    }


def _ece_10bin(confs: list[float], corrects: list[int]) -> float:
    if not confs:
        return 0.0
    bins = [[] for _ in range(10)]
    for c, ok in zip(confs, corrects, strict=True):
        idx = min(9, max(0, int(c * 10)))
        bins[idx].append((c, ok))
    n = len(confs)
    ece = 0.0
    for b in bins:
        if not b:
            continue
        avg_conf = sum(x[0] for x in b) / len(b)
        avg_acc = sum(x[1] for x in b) / len(b)
        ece += (len(b) / n) * abs(avg_acc - avg_conf)
    return round(ece, 4)


def _nli_acc(preds: list[str], golds: list[str]) -> dict[str, Any]:
    labels = ["entailment", "contradiction", "neutral"]
    acc = sum(p == g for p, g in zip(preds, golds, strict=True)) / max(1, len(golds))
    f1s = []
    for lbl in labels:
        tp = sum(1 for p, g in zip(preds, golds, strict=True) if p == lbl and g == lbl)
        fp = sum(1 for p, g in zip(preds, golds, strict=True) if p == lbl and g != lbl)
        fn = sum(1 for p, g in zip(preds, golds, strict=True) if p != lbl and g == lbl)
        pr = tp / max(1, tp + fp)
        rc = tp / max(1, tp + fn)
        f1s.append((2 * pr * rc / (pr + rc)) if (pr + rc) else 0.0)
    return {"n": len(golds), "accuracy": round(acc, 4), "macro_f1": round(sum(f1s) / 3, 4)}


def question_interval(decisions):
    """Resample whole questions, preserving the two dependent answers."""
    groups = {}
    for row in decisions:
        counts = groups.setdefault(row["row"], [0, 0])
        if row["prediction"] is not None:
            counts[0] += int(row["prediction"] == row["gold"])
            counts[1] += 1
    if not groups:
        return None
    totals = np.asarray(list(groups.values()))
    indices = np.random.default_rng(2026).integers(0, len(groups), size=(2000, len(groups)))
    hits, answered = totals[indices].sum(axis=1).T
    mask = answered > 0
    if not mask.any():
        return None
    return np.quantile(hits[mask] / answered[mask], [0.025, 0.975]).tolist()


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lex = LexicalNLIEngine()
    neural = NeuralNLIEngine(
        NeuralNLIConfig(revision=DEFAULT_REVISION, batch_size=16, device="cpu", inference_timeout_seconds=30.0)
    )
    neural.get_model_info()

    # 1. Held-out HaluEval QA split (n=1,000 pairs = 500 rows strictly disjoint from Phase4 seed=42 AND Dev/Cal [:300])
    halu_tbl = pq.read_table(GENUINE_DIR / "halueval_qa" / "part-000.parquet").to_pylist()
    p4_used = set(select_sample_indices(len(halu_tbl), 250, 42))
    avail = [i for i in range(len(halu_tbl)) if i not in p4_used]
    dev_cal_used = set(avail[:300])
    remaining = [i for i in avail[300:]]
    heldout_rel_idx = select_sample_indices(len(remaining), 500, 2026)
    heldout_idx = [remaining[k] for k in heldout_rel_idx]
    assert set(heldout_idx).isdisjoint(p4_used)
    assert set(heldout_idx).isdisjoint(dev_cal_used)

    heldout_pairs: list[tuple[str, str, str, str]] = []
    for pos in heldout_idx:
        row = halu_tbl[pos]
        heldout_pairs.append((row["question"], row["right_answer"], row["knowledge"], "faithful"))
        heldout_pairs.append((row["question"], row["hallucinated_answer"], row["knowledge"], "hallucinated"))

    halu_results: dict[str, Any] = {
        "heldout_row_count": len(heldout_idx),
        "source_row_indices": [int(i) for i in heldout_idx],
        "heldout_pair_count": len(heldout_pairs),
        "disjoint_from_phase4_seed42": True,
        "disjoint_from_dev_cal_300": True,
        "sampling_seed": 2026,
        "approaches": {},
    }

    configs = [
        ("lexical_baseline", "grounding", {"grounding": {"nli_engine": lex, "question_aware": False}}),
        ("neural_grounding_baseline", "grounding", {"grounding": {"nli_engine": neural, "question_aware": False}}),
        ("neural_grounding_qa_aware", "grounding", {"grounding": {"nli_engine": neural, "question_aware": True}}),
        ("hybrid_qa_grounding", "hybrid_grounding", {"hybrid_grounding": {"nli_engine": neural}}),
    ]
    for approach_name, ev_name, ev_cfg in configs:
        t0 = time.perf_counter()
        preds, confs, corrects, lats = [], [], [], []
        abstained = 0
        scored_golds = []
        decisions = []
        for pair_idx, (q, a, k, gold) in enumerate(heldout_pairs):
            decision = {"row": int(heldout_idx[pair_idx // 2]), "gold": gold, "prediction": None}
            decisions.append(decision)
            s0 = time.perf_counter()
            out = registry.run(ev_name, EvalInput(input_text=q, output_text=a, context_text=k), ev_cfg)
            lats.append((time.perf_counter() - s0) * 1000.0)
            if out.metrics.get("abstained") or out.passed is None:
                abstained += 1
                continue
            scored_golds.append(gold)
            pred = "faithful" if out.passed else "hallucinated"
            decision["prediction"] = pred
            preds.append(pred)
            sc = float(out.score or 0.0)
            confs.append(sc if pred == "faithful" else (1.0 - sc))
            corrects.append(int(pred == gold))
        dur = time.perf_counter() - t0
        lats_sorted = sorted(lats)
        p95 = lats_sorted[min(len(lats_sorted) - 1, int(0.95 * len(lats_sorted)))]
        (OUT_DIR / f"{approach_name}_decisions.json").write_text(json.dumps(decisions, indent=2) + "\n")
        halu_results["approaches"][approach_name] = {
            "accuracy_95ci_by_question": question_interval(decisions),
            **(_binary_metrics(scored_golds, preds) if preds else {"n": 0, "accuracy": None, "macro_f1": None}),
            "metric_scope": "answered_pairs_only",
            "abstained_count": abstained,
            "total_count": len(heldout_pairs),
            "ece_10bin": _ece_10bin(confs, corrects) if confs else None,
            "coverage": round(1.0 - (abstained / len(heldout_pairs)), 4),
            "abstention_rate": round(abstained / len(heldout_pairs), 4),
            "mean_latency_ms": round(sum(lats) / len(lats), 3),
            "p95_latency_ms": round(p95, 3),
            "duration_seconds": round(dur, 3),
        }

    # 2. FEVER raw vs title+PTB normalized (validation n=500, seed=42)
    f_rows = [json.loads(x) for x in (GENUINE_DIR / "fever" / "part-000.jsonl").read_text().splitlines() if x.strip()]
    flmap = {"SUPPORTS": "entailment", "REFUTES": "contradiction", "NOT ENOUGH INFO": "neutral"}
    raw_p, norm_p, f_h, f_g = [], [], [], []
    for r in f_rows:
        evs = r.get("evidence") or []
        rt = " ".join(it[2] for it in evs if isinstance(it, (list, tuple)) and len(it) >= 3 and isinstance(it[2], str)).strip()
        nt = normalize_fever_evidence(evs).strip()
        if rt and nt:
            raw_p.append(rt)
            norm_p.append(nt)
            f_h.append(r["claim"])
            f_g.append(flmap[r["label"]])
    f_idx = select_sample_indices(len(f_h), 500, 42)
    f_golds = [f_g[i] for i in f_idx]
    f_raw_preds = [r.label for r in neural.infer_batch([raw_p[i] for i in f_idx], [f_h[i] for i in f_idx])]
    f_norm_preds = [r.label for r in neural.infer_batch([norm_p[i] for i in f_idx], [f_h[i] for i in f_idx])]
    fever_results = {
        "raw_evidence_neural": _nli_acc(f_raw_preds, f_golds),
        "title_ptb_normalized_neural": _nli_acc(f_norm_preds, f_golds),
    }

    # 3. Non-regression check on SNLI test (n=1,000) & MultiNLI validation_matched (n=500)
    lmap = {0: "entailment", 1: "neutral", 2: "contradiction"}
    snli_tbl = [r for r in pq.read_table(GENUINE_DIR / "snli" / "part-000.parquet").to_pylist() if r.get("label") in lmap]
    s_idx = select_sample_indices(len(snli_tbl), 1000, 42)
    s_preds = [r.label for r in neural.infer_batch([snli_tbl[i]["premise"] for i in s_idx], [snli_tbl[i]["hypothesis"] for i in s_idx])]
    s_golds = [lmap[snli_tbl[i]["label"]] for i in s_idx]

    mnli_tbl = [r for r in pq.read_table(GENUINE_DIR / "multinli" / "part-000.parquet").to_pylist() if r.get("label") in lmap]
    m_idx = select_sample_indices(len(mnli_tbl), 500, 42)
    m_preds = [r.label for r in neural.infer_batch([mnli_tbl[i]["premise"] for i in m_idx], [mnli_tbl[i]["hypothesis"] for i in m_idx])]
    m_golds = [lmap[mnli_tbl[i]["label"]] for i in m_idx]

    # 4. Targeted QA & mode-separation diagnostics
    diag = {}
    cases = [
        ("numeric_year", "What year was Rust 1.0 released?", "2015", "Rust 1.0 was released in May 2015.", True),
        ("numeric_wrong", "What year was Rust 1.0 released?", "2019", "Rust 1.0 was released in May 2015.", False),
        ("quantity", "What is the API rate limit per minute?", "100 requests", "The API rate limit is 100 requests per minute.", True),
        ("boolean_yes", "Was Paris the host of the 2024 Summer Olympics?", "Yes", "Paris hosted the 2024 Summer Olympics.", True),
        ("abstention", "What is the secret token?", "I do not have enough information from the context to answer.", "Paris is in France.", False),
    ]
    for cname, q, a, k, exp_pass in cases:
        o = registry.run("hybrid_grounding", EvalInput(input_text=q, output_text=a, context_text=k), {"hybrid_grounding": {"nli_engine": neural}})
        diag[cname] = {"passed": o.passed, "expected": exp_pass, "ok": o.passed == exp_pass, "conversion": convert_qa_to_claim(q, a).conversion_type}

    gold_mode = registry.run("grounding", EvalInput(output_text="The capital is Paris.", expected_output="Paris is the capital of France."), {"grounding": {"nli_engine": neural, "grounding_mode": "gold_support"}})
    ext_mode = registry.run("grounding", EvalInput(output_text="The capital is Paris.", context_text="Paris is the capital of France."), {"grounding": {"nli_engine": neural, "grounding_mode": "external_verification"}})
    diag["mode_separation"] = {
        "gold_support_mode": gold_mode.evidence.get("grounding_mode"),
        "external_mode": ext_mode.evidence.get("grounding_mode"),
        "ok": gold_mode.evidence.get("grounding_mode") == "gold_support" and ext_mode.evidence.get("grounding_mode") == "external_verification",
    }

    report = {
        "halueval_heldout": halu_results,
        "fever_normalization": fever_results,
        "non_regression": {
            "snli_test_1000": _nli_acc(s_preds, s_golds),
            "multinli_matched_500": _nli_acc(m_preds, m_golds),
        },
        "diagnostics": diag,
        "llm_judge_status": "BLOCKED_DEFERRED (no authorized external LLM provider credentials in environment)",
    }
    (OUT_DIR / "5_1_ai_quality.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
