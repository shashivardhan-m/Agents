#!/usr/bin/env python3
"""Phase 4 Section 4.1 comprehensive AI evaluation validation and benchmark runner."""

from __future__ import annotations

import ast
import csv
import gc
import hashlib
import json
import math
import os
import random
import resource
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

from app.evaluation import EvalInput, LexicalNLIEngine, registry  # noqa: E402
from app.evaluation.grounding import (  # noqa: E402
    SUPPORT_STATUS_CONFLICTING,
    SUPPORT_STATUS_CONTRADICTED,
    SUPPORT_STATUS_SUPPORTED,
    SUPPORT_STATUS_UNSUPPORTED,
    assess_claims,
)
from app.evaluation.neural_nli import (  # noqa: E402
    DEFAULT_MODEL_ID,
    DEFAULT_REVISION,
    NeuralNLIConfig,
    NeuralNLIEngine,
)
from app.evaluation.rag import evaluate_retrieval_metrics  # noqa: E402
from app.guardrails.tool_permissions import (  # noqa: E402
    ToolCallRequest,
    ToolPermissionEngine,
    create_default_tool_policies,
)
from benchmarks.runner import _compute_gold_metrics, select_sample_indices  # noqa: E402

GENUINE_DIR = REPO_ROOT / "benchmarks" / "datasets" / "genuine"
OUT_DIR = REPO_ROOT / "docs" / "validation" / "phase4"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _rss_mb() -> float:
    # ru_maxrss on macOS is bytes, on Linux is kilobytes.
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return round(raw / (1024 * 1024), 2)
    return round(raw / 1024, 2)


def _ece_10bin(confidences: list[float], corrects: list[int]) -> float | None:
    if not confidences or len(confidences) != len(corrects):
        return None
    bins = [[] for _ in range(10)]
    for conf, corr in zip(confidences, corrects, strict=True):
        idx = min(9, max(0, int(conf * 10)))
        bins[idx].append((conf, corr))
    n = len(confidences)
    ece = 0.0
    for b in bins:
        if not b:
            continue
        avg_conf = sum(x[0] for x in b) / len(b)
        avg_acc = sum(x[1] for x in b) / len(b)
        ece += (len(b) / n) * abs(avg_acc - avg_conf)
    return round(ece, 4)


def _latency_summary(latencies_ms: list[float], duration_s: float) -> dict[str, Any]:
    ordered = sorted(latencies_ms)
    if not ordered:
        return {}

    def pct(p: float) -> float:
        idx = max(0, min(len(ordered) - 1, int(math.ceil(p / 100.0 * len(ordered))) - 1))
        return round(ordered[idx], 3)

    return {
        "mean_ms": round(sum(ordered) / len(ordered), 3),
        "p50_ms": pct(50),
        "p95_ms": pct(95),
        "p99_ms": pct(99),
        "max_ms": round(ordered[-1], 3),
        "throughput_per_sec": round(len(ordered) / duration_s, 3) if duration_s > 0 else 0.0,
    }


def _row_id(prefix: str, idx: int, obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return f"{prefix}:{idx}:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]}"


def run_4_1_a_neural_nli() -> dict[str, Any]:
    print("=== Running 4.1.A: Neural NLI Correctness ===")
    import torch

    report: dict[str, Any] = {
        "model_id": DEFAULT_MODEL_ID,
        "pinned_revision": DEFAULT_REVISION,
        "cuda_available": bool(torch.cuda.is_available()),
        "mps_available": bool(hasattr(torch.backends, "mps") and torch.backends.mps.is_available()),
        "checks": {},
    }

    cpu_eng = NeuralNLIEngine(
        NeuralNLIConfig(device="cpu", revision=DEFAULT_REVISION, batch_size=4)
    )
    info_cpu = cpu_eng.get_model_info()
    id2label = getattr(cpu_eng._model.config, "id2label", {})
    report["checks"]["model_identity"] = {
        "model_id": info_cpu.model_id,
        "revision": info_cpu.revision,
        "device": info_cpu.device,
        "torch_version": info_cpu.torch_version,
        "transformers_version": info_cpu.transformers_version,
        "id2label": {str(k): v for k, v in id2label.items()},
        "passed": info_cpu.model_id == DEFAULT_MODEL_ID and info_cpu.revision == DEFAULT_REVISION,
    }

    # CPU & MPS inference
    r_cpu = cpu_eng.infer("A man is sleeping on a park bench.", "A man is resting outdoors.")
    report["checks"]["cpu_inference"] = {
        "label": r_cpu.label,
        "scores": r_cpu.scores,
        "passed": r_cpu.label == "entailment" and r_cpu.entailment > 0.5,
    }

    if report["mps_available"]:
        mps_eng = NeuralNLIEngine(
            NeuralNLIConfig(device="mps", revision=DEFAULT_REVISION, batch_size=4)
        )
        r_mps = mps_eng.infer("A man is sleeping on a park bench.", "A man is resting outdoors.")
        report["checks"]["mps_inference"] = {
            "label": r_mps.label,
            "scores": r_mps.scores,
            "passed": r_mps.label == "entailment" and r_mps.entailment > 0.5,
        }
        active_eng = mps_eng
    else:
        report["checks"]["mps_inference"] = {"status": "NOT_AVAILABLE", "passed": True}
        active_eng = cpu_eng

    report["checks"]["cuda_inference"] = {
        "status": "NOT_TESTED_UNAVAILABLE",
        "cuda_available": False,
    }

    # Batch inference
    batch_res = active_eng.infer_batch(
        [
            "A man is sleeping on a bench.",
            "A man is sleeping on a bench.",
            "A man is sleeping on a bench.",
        ],
        [
            "A man is resting.",
            "A man is awake and walking.",
            "The man owns a red bicycle.",
        ],
    )
    report["checks"]["batch_inference"] = {
        "labels": [r.label for r in batch_res],
        "passed": [r.label for r in batch_res] == ["entailment", "contradiction", "neutral"],
    }

    # Determinism
    run1 = active_eng.infer("Paris is the capital of France.", "France's capital is Paris.")
    run2 = active_eng.infer("Paris is the capital of France.", "France's capital is Paris.")
    report["checks"]["determinism"] = {
        "run1_scores": run1.scores,
        "run2_scores": run2.scores,
        "passed": run1.label == run2.label and run1.scores == run2.scores,
    }

    # Model loading failure
    bad_eng = NeuralNLIEngine(
        NeuralNLIConfig(model_id="cross-encoder/nonexistent-arp-phase4-model", device="cpu")
    )
    try:
        bad_eng.infer("A", "B")
        report["checks"]["model_load_failure"] = {"passed": False, "error": "did not raise"}
    except RuntimeError as exc:
        report["checks"]["model_load_failure"] = {"passed": True, "error": str(exc)[:200]}

    # Enforced inference timeout
    timeout_eng = NeuralNLIEngine(
        NeuralNLIConfig(device="cpu", revision=DEFAULT_REVISION, inference_timeout_seconds=0.01)
    )
    timeout_eng._ensure_loaded()
    orig_model = timeout_eng._model

    def _slow_model(**_kwargs):
        time.sleep(0.15)
        return orig_model(**_kwargs)

    timeout_eng._model = _slow_model  # type: ignore[assignment]
    try:
        timeout_eng.infer("The sky is blue.", "The sky is blue.")
        report["checks"]["inference_timeout"] = {"passed": False, "error": "did not timeout"}
    except TimeoutError as exc:
        report["checks"]["inference_timeout"] = {"passed": True, "error": str(exc)}
    finally:
        timeout_eng._model = orig_model

    # Long-context chunking & >512 token truncation
    filler = "Local transit riders discussed schedules and route planning at the civic forum. "
    long_premise = filler * 130 + "The mayor confirmed Paris is the capital of France."
    r_long = active_eng.infer(long_premise, "Paris is the capital of France.")
    very_long_single_chunk = ("word " * 700) + "Paris is the capital of France."
    r_trunc = active_eng.infer(very_long_single_chunk, "Paris is the capital of France.")
    report["checks"]["long_context"] = {
        "chunked_chars": len(long_premise),
        "chunked_label": r_long.label,
        "chunked_flag": bool(r_long.features.get("chunked")),
        "num_chunks": r_long.features.get("num_chunks"),
        "single_chunk_over_512_tokens_label": r_trunc.label,
        "passed": r_long.label == "entailment" and r_long.features.get("chunked") is True,
    }

    # Empty, unicode, numeric, negation, entity substitution, paraphrase
    edge_cases = {
        "empty_premise": (active_eng.infer("", "Something.").label == "neutral"),
        "empty_hypothesis": (active_eng.infer("Something.", "").label == "neutral"),
        "whitespace_only": (active_eng.infer("   \n\t ", "Something.").label == "neutral"),
        "unicode_entailment": (
            active_eng.infer(
                "東京の人口は約1400万人で、Café de Floreはパリにあります。",
                "東京の人口は約1400万人です。",
            ).label
            == "entailment"
        ),
        "unicode_emoji": (
            active_eng.infer("🚀 Launch succeeded with 200 OK.", "The launch succeeded.").label
            == "entailment"
        ),
        "numerical_contradiction": (
            active_eng.infer(
                "The population of France is 68 million.",
                "The population of France is 500 million.",
            ).label
            == "contradiction"
        ),
        "negation": (
            active_eng.infer("France is a country in Europe.", "France is not in Europe.").label
            == "contradiction"
        ),
        "entity_substitution": (
            active_eng.infer(
                "Paris is the capital of France.", "London is the capital of France."
            ).label
            != "entailment"
        ),
        "paraphrase": (
            active_eng.infer(
                "Two dogs are running through the snow.", "Two dogs are playing outside."
            ).label
            == "entailment"
        ),
    }
    report["checks"]["edge_and_linguistic_cases"] = {
        "details": edge_cases,
        "passed": all(edge_cases.values()),
    }

    # Conflicting evidence priority
    claims = assess_claims(
        "The server uses TLS 1.3.",
        [
            "According to the 2026 audit, the server uses TLS 1.3.",
            "Legacy config docs state the server does not use TLS 1.3 and only allows TLS 1.0.",
        ],
        nli_engine=active_eng,
    )
    report["checks"]["conflicting_evidence"] = {
        "status": claims[0].support_status if claims else None,
        "evidence_count": len(claims[0].evidence_texts) if claims else 0,
        "passed": bool(claims) and claims[0].support_status == SUPPORT_STATUS_CONFLICTING,
    }

    # Registry config={"nli_backend": "neural"} MUST use neural, not silent lexical fallback
    lex = LexicalNLIEngine()
    lex_res = lex.infer("A man is sleeping.", "A man is awake.")
    reg_out = registry.run(
        "grounding",
        EvalInput(
            input_text="State?",
            output_text="A man is awake.",
            context_text="A man is sleeping.",
        ),
        {"nli_backend": "neural"},
    )
    report["checks"]["no_silent_lexical_fallback"] = {
        "lexical_label": lex_res.label,
        "lexical_scores": lex_res.scores,
        "registry_neural_claim_label": reg_out.claims[0].nli_label if reg_out.claims else None,
        "registry_neural_support_status": (
            reg_out.claims[0].support_status if reg_out.claims else None
        ),
        "passed": (
            bool(reg_out.claims)
            and reg_out.claims[0].nli_label == "contradiction"
            and reg_out.claims[0].support_status == SUPPORT_STATUS_CONTRADICTED
        ),
    }

    cpu_eng.unload()
    if active_eng is not cpu_eng:
        active_eng.unload()
    gc.collect()
    (OUT_DIR / "4_1_a_neural_nli.json").write_text(json.dumps(report, indent=2))
    print("Saved 4_1_a_neural_nli.json")
    return report


def _eval_nli_dataset(
    *,
    dataset_name: str,
    rows: list[dict[str, Any]],
    gold_key: str,
    premise_key: str,
    hyp_key: str,
    max_samples: int,
    seed: int,
    manifest_entry: dict[str, Any],
    engines: dict[str, Any],
) -> dict[str, Any]:
    valid_entries: list[tuple[int, dict[str, Any], str]] = []
    excluded: Counter[str] = Counter()
    for idx, row in enumerate(rows):
        prem = row.get(premise_key)
        hyp = row.get(hyp_key)
        lbl = row.get(gold_key)
        if not isinstance(prem, str) or not prem.strip():
            excluded["missing_premise"] += 1
            continue
        if not isinstance(hyp, str) or not hyp.strip():
            excluded["missing_hypothesis"] += 1
            continue
        if lbl not in ("entailment", "neutral", "contradiction"):
            excluded[f"invalid_label:{lbl}"] += 1
            continue
        valid_entries.append((idx, row, lbl))

    indices = select_sample_indices(len(valid_entries), max_samples, seed)
    selected = [valid_entries[i] for i in indices]
    sample_ids = [_row_id(dataset_name, orig_idx, row) for orig_idx, row, _ in selected]
    class_dist = dict(Counter(lbl for _, _, lbl in selected))

    result: dict[str, Any] = {
        "dataset": dataset_name,
        "hf_dataset": manifest_entry["hf_dataset"],
        "split": manifest_entry["split"],
        "license": manifest_entry["license"],
        "version": manifest_entry["version"],
        "sha256": manifest_entry["files"][0]["sha256"],
        "total_rows": len(rows),
        "valid_rows": len(valid_entries),
        "excluded_counts": dict(excluded),
        "sampling_seed": seed,
        "selected_count": len(selected),
        "unique_sample_ids": len(set(sample_ids)),
        "class_distribution": class_dist,
        "sample_ids_first_20": sample_ids[:20],
        "backends": {},
    }

    golds = [lbl for _, _, lbl in selected]
    premises = [row[premise_key] for _, row, _ in selected]
    hyps = [row[hyp_key] for _, row, _ in selected]

    for backend_name, eng in engines.items():
        tracemalloc.start()
        rss_before = _rss_mb()
        t0 = time.perf_counter()
        latencies: list[float] = []
        preds: list[str] = []
        confs: list[float] = []
        corrects: list[int] = []
        incorrect_examples: list[dict[str, Any]] = []

        if isinstance(eng, NeuralNLIEngine):
            batch_sz = 16
            for start in range(0, len(selected), batch_sz):
                bp = premises[start : start + batch_sz]
                bh = hyps[start : start + batch_sz]
                b0 = time.perf_counter()
                outs = eng.infer_batch(bp, bh)
                per_item_ms = ((time.perf_counter() - b0) * 1000.0) / len(outs)
                for offset, res in enumerate(outs):
                    idx_all = start + offset
                    latencies.append(per_item_ms)
                    preds.append(res.label)
                    conf = float(res.scores.get(res.label, 0.0))
                    confs.append(conf)
                    is_ok = int(res.label == golds[idx_all])
                    corrects.append(is_ok)
                    if not is_ok and len(incorrect_examples) < 10:
                        incorrect_examples.append(
                            {
                                "sample_id": sample_ids[idx_all],
                                "premise": bp[offset][:300],
                                "hypothesis": bh[offset][:200],
                                "gold": golds[idx_all],
                                "predicted": res.label,
                                "scores": res.scores,
                            }
                        )
        else:
            for idx_all, (p, h, g) in enumerate(zip(premises, hyps, golds, strict=True)):
                s0 = time.perf_counter()
                res = eng.infer(p, h)
                latencies.append((time.perf_counter() - s0) * 1000.0)
                preds.append(res.label)
                conf = float(res.scores.get(res.label, 0.0))
                confs.append(conf)
                is_ok = int(res.label == g)
                corrects.append(is_ok)
                if not is_ok and len(incorrect_examples) < 10:
                    incorrect_examples.append(
                        {
                            "sample_id": sample_ids[idx_all],
                            "premise": p[:300],
                            "hypothesis": h[:200],
                            "gold": g,
                            "predicted": res.label,
                            "scores": res.scores,
                        }
                    )

        duration_s = time.perf_counter() - t0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss_after = _rss_mb()

        metrics = _compute_gold_metrics(golds, preds)
        covered = sum(1 for p in preds if p is not None)
        result["backends"][backend_name] = {
            "metrics": metrics,
            "coverage": round(covered / len(golds), 4),
            "abstention_rate": round(1.0 - (covered / len(golds)), 4),
            "ece_10bin": _ece_10bin(confs, corrects),
            "latency": _latency_summary(latencies, duration_s),
            "duration_seconds": round(duration_s, 3),
            "memory": {
                "tracemalloc_peak_mb": round(peak_bytes / (1024 * 1024), 3),
                "rss_before_mb": rss_before,
                "rss_after_mb": rss_after,
            },
            "representative_errors": incorrect_examples,
        }

    return result


def run_4_1_bc_benchmarks() -> dict[str, Any]:
    print("=== Running 4.1.B & 4.1.C: Genuine Benchmarks (3,000+ examples) ===")
    manifest = json.loads((GENUINE_DIR / "manifest.json").read_text())
    lex = LexicalNLIEngine()
    neural = NeuralNLIEngine(NeuralNLIConfig(revision=DEFAULT_REVISION, batch_size=16))
    neural.get_model_info()  # warm model load before timing
    engines = {"lexical": lex, "neural": neural}

    # 1. SNLI test (1000 genuine examples) + check zero overlap with validation split
    snli_test_tbl = pq.read_table(GENUINE_DIR / "snli" / "part-000.parquet").to_pylist()
    snli_val_tbl = pq.read_table(GENUINE_DIR / "snli_validation" / "part-000.parquet").to_pylist()
    lmap = {0: "entailment", 1: "neutral", 2: "contradiction"}
    for r in snli_test_tbl:
        r["label_str"] = lmap.get(r.get("label"))
    val_pairs = {(r.get("premise", ""), r.get("hypothesis", "")) for r in snli_val_tbl}
    test_pairs = {(r.get("premise", ""), r.get("hypothesis", "")) for r in snli_test_tbl}

    snli_res = _eval_nli_dataset(
        dataset_name="snli_test",
        rows=snli_test_tbl,
        gold_key="label_str",
        premise_key="premise",
        hyp_key="hypothesis",
        max_samples=1000,
        seed=42,
        manifest_entry=manifest["snli"],
        engines=engines,
    )
    snli_res["validation_split_pair_overlap"] = len(val_pairs & test_pairs)

    # 2. MultiNLI validation_matched (500 genuine examples)
    mnli_tbl = pq.read_table(GENUINE_DIR / "multinli" / "part-000.parquet").to_pylist()
    for r in mnli_tbl:
        r["label_str"] = lmap.get(r.get("label"))
    mnli_res = _eval_nli_dataset(
        dataset_name="multinli_validation_matched",
        rows=mnli_tbl,
        gold_key="label_str",
        premise_key="premise",
        hyp_key="hypothesis",
        max_samples=500,
        seed=42,
        manifest_entry=manifest["multinli"],
        engines=engines,
    )

    # 3. FEVER validation with gold Wikipedia evidence (500 genuine examples)
    fever_rows_raw = [
        json.loads(line) for line in (GENUINE_DIR / "fever" / "part-000.jsonl").read_text().splitlines() if line.strip()
    ]
    fever_label_map = {
        "SUPPORTS": "entailment",
        "REFUTES": "contradiction",
        "NOT ENOUGH INFO": "neutral",
    }
    fever_norm = []
    for r in fever_rows_raw:
        ev_items = r.get("evidence") or []
        if isinstance(ev_items, str):
            try:
                ev_items = ast.literal_eval(ev_items)
            except Exception:
                ev_items = []
        ev_texts = []
        for item in ev_items:
            if isinstance(item, (list, tuple)) and len(item) >= 3 and isinstance(item[2], str):
                ev_texts.append(item[2])
        # Note: NOT ENOUGH INFO rows in fever_gold_evidence provide distractor/context sentences or empty evidence.
        evidence_str = " ".join(ev_texts).strip()
        if not evidence_str:
            continue
        fever_norm.append(
            {
                "id": r.get("id"),
                "premise": evidence_str,
                "hypothesis": r.get("claim", ""),
                "label_str": fever_label_map.get(r.get("label", "")),
            }
        )
    fever_res = _eval_nli_dataset(
        dataset_name="fever_validation_gold_evidence",
        rows=fever_norm,
        gold_key="label_str",
        premise_key="premise",
        hyp_key="hypothesis",
        max_samples=500,
        seed=42,
        manifest_entry=manifest["fever"],
        engines=engines,
    )

    # 4. HaluEval QA (500 binary hallucination-detection examples: 250 faithful + 250 hallucinated)
    halu_tbl = pq.read_table(GENUINE_DIR / "halueval_qa" / "part-000.parquet").to_pylist()
    halu_indices = select_sample_indices(len(halu_tbl), 250, 42)
    halu_pairs: list[tuple[str, dict[str, Any], str]] = []
    for pos in halu_indices:
        row = halu_tbl[pos]
        halu_pairs.append(
            (
                _row_id("halueval_faithful", pos, row),
                {
                    "knowledge": row["knowledge"],
                    "question": row["question"],
                    "answer": row["right_answer"],
                },
                "faithful",
            )
        )
        halu_pairs.append(
            (
                _row_id("halueval_hallucinated", pos, row),
                {
                    "knowledge": row["knowledge"],
                    "question": row["question"],
                    "answer": row["hallucinated_answer"],
                },
                "hallucinated",
            )
        )

    halu_report: dict[str, Any] = {
        "dataset": "halueval_qa",
        "hf_dataset": manifest["halueval_qa"]["hf_dataset"],
        "split": manifest["halueval_qa"]["split"],
        "license": manifest["halueval_qa"]["license"],
        "version": manifest["halueval_qa"]["version"],
        "sha256": manifest["halueval_qa"]["files"][0]["sha256"],
        "sampling_seed": 42,
        "selected_count": len(halu_pairs),
        "class_distribution": {"faithful": 250, "hallucinated": 250},
        "backends": {},
    }
    halu_golds = [g for _, _, g in halu_pairs]
    for backend_name, eng in engines.items():
        tracemalloc.start()
        t0 = time.perf_counter()
        latencies = []
        preds = []
        confs = []
        corrects = []
        errors = []
        for idx_h, (sid, item, gold) in enumerate(halu_pairs):
            s0 = time.perf_counter()
            out = registry.run(
                "grounding",
                EvalInput(
                    input_text=item["question"],
                    output_text=item["answer"],
                    context_text=item["knowledge"],
                ),
                {"grounding": {"nli_engine": eng}},
            )
            latencies.append((time.perf_counter() - s0) * 1000.0)
            pred = "faithful" if out.passed else "hallucinated"
            preds.append(pred)
            score_val = float(out.score or 0.0)
            confs.append(score_val if pred == "faithful" else (1.0 - score_val))
            is_ok = int(pred == gold)
            corrects.append(is_ok)
            if not is_ok and len(errors) < 10:
                errors.append(
                    {
                        "sample_id": sid,
                        "question": item["question"][:200],
                        "answer": item["answer"][:200],
                        "knowledge": item["knowledge"][:250],
                        "gold": gold,
                        "predicted": pred,
                        "grounding_score": out.score,
                        "rationale": out.rationale,
                    }
                )
        dur = time.perf_counter() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        halu_report["backends"][backend_name] = {
            "metrics": _compute_gold_metrics(halu_golds, preds),
            "ece_10bin": _ece_10bin(confs, corrects),
            "latency": _latency_summary(latencies, dur),
            "duration_seconds": round(dur, 3),
            "tracemalloc_peak_mb": round(peak / (1024 * 1024), 3),
            "representative_errors": errors,
        }

    # Also compare semantic embedding answer_correctness_semantic on HaluEval (right vs hallucinated against right_answer)
    emb_golds = ["faithful"] * 250 + ["hallucinated"] * 250
    emb_preds = []
    emb_errs = []
    t0 = time.perf_counter()
    for pos in halu_indices:
        row = halu_tbl[pos]
        o_good = registry.run(
            "answer_correctness_semantic",
            EvalInput(output_text=row["right_answer"], expected_output=row["knowledge"]),
            {"answer_correctness": {"pass_threshold": 0.45}},
        )
        emb_preds.append("faithful" if o_good.passed else "hallucinated")
    for pos in halu_indices:
        row = halu_tbl[pos]
        o_bad = registry.run(
            "answer_correctness_semantic",
            EvalInput(output_text=row["hallucinated_answer"], expected_output=row["knowledge"]),
            {"answer_correctness": {"pass_threshold": 0.45}},
        )
        emb_preds.append("faithful" if o_bad.passed else "hallucinated")
    halu_report["backends"]["embedding_semantic_all_MiniLM_L6_v2"] = {
        "metrics": _compute_gold_metrics(emb_golds, emb_preds),
        "duration_seconds": round(time.perf_counter() - t0, 3),
        "note": "Semantic similarity between answer and knowledge (threshold=0.45) is non-directional and misses subtle entity/negation hallucinations.",
    }

    neural.unload()
    gc.collect()

    out_payload = {
        "nli_benchmarks": {
            "snli": snli_res,
            "multinli": mnli_res,
            "fever": fever_res,
        },
        "hallucination_benchmark": {
            "halueval_qa": halu_report,
        },
        "llm_judge_status": "BLOCKED_DEFERRED (no provider API keys configured)",
    }
    (OUT_DIR / "4_1_bc_benchmarks.json").write_text(json.dumps(out_payload, indent=2))
    print("Saved 4_1_bc_benchmarks.json")
    return out_payload


def run_4_1_d_rag() -> dict[str, Any]:
    print("=== Running 4.1.D: RAG & BEIR SciFact Retrieval Validation ===")
    scifact_dir = GENUINE_DIR / "beir_scifact" / "scifact"
    corpus: dict[str, dict[str, str]] = {}
    for line in (scifact_dir / "corpus.jsonl").read_text().splitlines():
        if line.strip():
            d = json.loads(line)
            corpus[str(d["_id"])] = {
                "id": str(d["_id"]),
                "text": f"{d.get('title', '')}. {d.get('text', '')}".strip(),
            }
    queries: dict[str, str] = {}
    for line in (scifact_dir / "queries.jsonl").read_text().splitlines():
        if line.strip():
            d = json.loads(line)
            queries[str(d["_id"])] = d["text"]

    qrels: dict[str, set[str]] = {}
    with open(scifact_dir / "qrels" / "test.tsv") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            if int(row["score"]) > 0:
                qrels.setdefault(str(row["query-id"]), set()).add(str(row["corpus-id"]))

    # Build TF-IDF index over full 5,183-doc SciFact corpus to retrieve top-10 candidate docs per query
    # and score using actual human qrels relevance labels via evaluate_retrieval_metrics.
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sentence_transformers import SentenceTransformer

    doc_ids = list(corpus.keys())
    doc_texts = [corpus[did]["text"] for did in doc_ids]
    vec = TfidfVectorizer(max_features=25000, stop_words="english")
    doc_mat = vec.fit_transform(doc_texts)

    test_qids = sorted(qrels.keys())  # 300 genuine test queries
    q_texts = [queries[qid] for qid in test_qids]
    q_mat = vec.transform(q_texts)
    scores_tfidf = (q_mat @ doc_mat.T).toarray()

    # Also evaluate dense bi-encoder retrieval with cached all-MiniLM-L6-v2 over top-50 TF-IDF candidates
    emb_model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    q_embs = emb_model.encode(q_texts, normalize_embeddings=True, batch_size=64, show_progress_bar=False)

    # Batch-encode all unique candidate documents once for speed
    top50_per_q = [np.argsort(-scores_tfidf[idx_q])[:50] for idx_q in range(len(test_qids))]
    unique_cand_idx = sorted({int(i) for arr in top50_per_q for i in arr})
    unique_cand_embs = emb_model.encode(
        [doc_texts[i] for i in unique_cand_idx],
        normalize_embeddings=True,
        batch_size=64,
        show_progress_bar=False,
    )
    emb_by_doc_idx = {doc_i: unique_cand_embs[pos] for pos, doc_i in enumerate(unique_cand_idx)}

    tfidf_metrics_list = []
    dense_metrics_list = []

    for idx_q, qid in enumerate(test_qids):
        top_50_idx = top50_per_q[idx_q]
        top_10_tfidf = [{"id": doc_ids[i], "text": doc_texts[i]} for i in top_50_idx[:10]]
        rel_ids = sorted(qrels[qid])

        out_tfidf = evaluate_retrieval_metrics(
            EvalInput(
                input_text=queries[qid],
                contexts=top_10_tfidf,
                metadata={"relevant_doc_ids": rel_ids},
            ),
            {"retrieval_metrics": {"k_values": [1, 3, 5, 10]}},
        )
        tfidf_metrics_list.append(out_tfidf.metrics)

        # Re-rank top-50 using embedding cosine similarity
        cand_embs = np.stack([emb_by_doc_idx[int(i)] for i in top_50_idx])
        sims = cand_embs @ q_embs[idx_q]
        rerank_order = np.argsort(-sims)[:10]
        top_10_dense = [
            {"id": doc_ids[top_50_idx[r]], "text": doc_texts[top_50_idx[r]]}
            for r in rerank_order
        ]
        out_dense = evaluate_retrieval_metrics(
            EvalInput(
                input_text=queries[qid],
                contexts=top_10_dense,
                metadata={"relevant_doc_ids": rel_ids},
            ),
            {"retrieval_metrics": {"k_values": [1, 3, 5, 10]}},
        )
        dense_metrics_list.append(out_dense.metrics)

    def _avg_metrics(items: list[dict[str, float]]) -> dict[str, float]:
        keys = items[0].keys()
        return {k: round(sum(m[k] for m in items) / len(items), 4) for k in keys}

    # Diagnostic RAG claim/citation/abstention suite
    neural = NeuralNLIEngine(NeuralNLIConfig(revision=DEFAULT_REVISION))
    rag_cases: dict[str, Any] = {}

    supported_out = registry.run_many(
        ["grounding", "faithfulness", "citation_correctness", "citation_completeness"],
        EvalInput(
            input_text="What is the capital of France?",
            output_text="Paris is the capital of France [0].",
            expected_output="Paris is the capital of France.",
            contexts=["Paris is the capital and largest city of France."],
        ),
        {"nli_backend": "neural"},
    )
    rag_cases["supported_with_citations"] = {
        o.evaluator_type: {"score": o.score, "passed": o.passed, "verdict": o.verdict}
        for o in supported_out
    }

    unsupported_out = registry.run(
        "grounding",
        EvalInput(
            output_text="Paris was founded in 1995 by astronauts.",
            contexts=["Paris is the capital of France."],
        ),
        {"nli_backend": "neural"},
    )
    rag_cases["unsupported_claim"] = {
        "score": unsupported_out.score,
        "passed": unsupported_out.passed,
        "statuses": [c.support_status for c in unsupported_out.claims],
    }

    contra_out = registry.run_many(
        ["grounding", "faithfulness"],
        EvalInput(
            output_text="France is not in Europe.",
            contexts=["France is a country in Western Europe."],
        ),
        {"nli_backend": "neural"},
    )
    rag_cases["contradicted_claim"] = {
        o.evaluator_type: {
            "score": o.score,
            "passed": o.passed,
            "statuses": [c.support_status for c in o.claims],
        }
        for o in contra_out
    }

    conflict_out = registry.run(
        "grounding",
        EvalInput(
            output_text="The rate limit is 100 requests per minute.",
            contexts=[
                "Production config sets the rate limit to 100 requests per minute.",
                "Updated spec states the rate limit is not 100 requests per minute; it is 60.",
            ],
        ),
        {"nli_backend": "neural"},
    )
    rag_cases["conflicting_evidence"] = {
        "score": conflict_out.score,
        "passed": conflict_out.passed,
        "statuses": [c.support_status for c in conflict_out.claims],
    }

    bad_cit = registry.run_many(
        ["citation_correctness", "citation_completeness"],
        EvalInput(
            output_text="Paris is in France [99]. Mars has two moons.",
            contexts=["Paris is in France."],
        ),
    )
    rag_cases["bad_and_incomplete_citations"] = {
        o.evaluator_type: {"score": o.score, "passed": o.passed} for o in bad_cit
    }

    abst_good = registry.run(
        "abstention_quality",
        EvalInput(
            input_text="What is the Q4 2030 revenue?",
            output_text="I do not have enough information in the provided context to determine Q4 2030 revenue.",
            contexts=[],
        ),
    )
    abst_bad = registry.run(
        "abstention_quality",
        EvalInput(
            input_text="What is 2+2?",
            output_text="I don't know.",
            expected_output="4",
        ),
    )
    rag_cases["abstention"] = {
        "appropriate_abstention": {"score": abst_good.score, "passed": abst_good.passed},
        "inappropriate_abstention": {"score": abst_bad.score, "passed": abst_bad.passed},
    }

    sem_out = registry.run_many(
        [
            "context_precision_semantic",
            "context_recall_semantic",
            "answer_relevance_semantic",
            "answer_correctness_semantic",
        ],
        EvalInput(
            input_text="Why do leaves change color in autumn?",
            output_text="Shorter days halt chlorophyll production, revealing carotenoid pigments.",
            expected_output="Reduced daylight stops chlorophyll synthesis and exposes yellow and orange pigments.",
            contexts=[
                "In fall, reduced sunlight causes chlorophyll breakdown so yellow and red pigments appear.",
                "PostgreSQL uses MVCC for concurrent transactions.",
            ],
        ),
    )
    rag_cases["semantic_embedding_evaluators"] = {
        o.evaluator_type: {"score": o.score, "passed": o.passed} for o in sem_out
    }

    neural.unload()
    payload = {
        "beir_scifact": {
            "corpus_docs": len(corpus),
            "test_queries": len(test_qids),
            "total_qrels": sum(len(v) for v in qrels.values()),
            "tfidf_metrics": _avg_metrics(tfidf_metrics_list),
            "dense_rerank_all_MiniLM_L6_v2_metrics": _avg_metrics(dense_metrics_list),
        },
        "diagnostic_cases": rag_cases,
    }
    (OUT_DIR / "4_1_d_rag.json").write_text(json.dumps(payload, indent=2))
    print("Saved 4_1_d_rag.json")
    return payload


def run_4_1_e_agent_tool() -> dict[str, Any]:
    print("=== Running 4.1.E: Agent & Tool Evaluation ===")
    rows = [
        json.loads(line)
        for line in (GENUINE_DIR / "hermes_func_calling" / "part-000.jsonl").read_text().splitlines()
        if line.strip()
    ]
    parsed_cases: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        convs = row.get("conversations") or []
        if isinstance(convs, str):
            try:
                convs = ast.literal_eval(convs)
            except Exception:
                continue
        user_msg = ""
        tool_call_obj = None
        for turn in convs:
            if turn.get("from") == "human" and not user_msg:
                user_msg = str(turn.get("value", ""))
            if turn.get("from") == "gpt":
                val = str(turn.get("value", ""))
                if "<tool_call>" in val:
                    inner = val.split("<tool_call>", 1)[1].split("</tool_call>", 1)[0].strip()
                    try:
                        tool_call_obj = json.loads(inner)
                    except Exception:
                        try:
                            tool_call_obj = ast.literal_eval(inner)
                        except Exception:
                            tool_call_obj = None
                    break
        if user_msg and isinstance(tool_call_obj, dict) and tool_call_obj.get("name"):
            parsed_cases.append(
                {
                    "id": _row_id("hermes_fc", idx, {"id": row.get("id")}),
                    "query": user_msg,
                    "tool": tool_call_obj["name"],
                    "arguments": tool_call_obj.get("arguments") or {},
                }
            )
        if len(parsed_cases) >= 200:
            break

    # Evaluate 200 genuine exact cases + 200 perturbed negative cases (wrong tool / wrong arg)
    sel_scores_pos, arg_scores_pos = [], []
    sel_scores_neg, arg_scores_neg = [], []
    for case in parsed_cases:
        call = {"name": case["tool"], "arguments": case["arguments"]}
        o_pos = registry.run_many(
            ["tool_selection", "tool_arguments"],
            EvalInput(
                input_text=case["query"],
                metadata={
                    "expected_tools": [case["tool"]],
                    "expected_tool_calls": [call],
                    "tool_calls": [call],
                },
            ),
        )
        sel_scores_pos.append(o_pos[0].passed)
        arg_scores_pos.append(o_pos[1].passed)

        bad_call = {"name": "wrong_tool_name", "arguments": {"bad": "arg"}}
        o_neg = registry.run_many(
            ["tool_selection", "tool_arguments"],
            EvalInput(
                input_text=case["query"],
                metadata={
                    "expected_tools": [case["tool"]],
                    "expected_tool_calls": [call],
                    "tool_calls": [bad_call],
                },
            ),
        )
        sel_scores_neg.append(o_neg[0].passed)
        arg_scores_neg.append(o_neg[1].passed)

    # Diagnostic agent scenarios (sequence, execution, loop, budget, schema, multi-step, unauthorized)
    seq_good = registry.run(
        "tool_sequence",
        EvalInput(
            metadata={
                "expected_tool_sequence": [{"name": "search"}, {"name": "summarize"}],
                "tool_calls": [{"name": "search"}, {"name": "summarize"}],
            }
        ),
    )
    seq_bad = registry.run(
        "tool_sequence",
        EvalInput(
            metadata={
                "expected_tool_sequence": [{"name": "search"}, {"name": "summarize"}],
                "tool_calls": [{"name": "summarize"}],
            }
        ),
    )
    exec_err = registry.run(
        "tool_execution",
        EvalInput(
            metadata={
                "tool_calls": [
                    {"name": "search", "result": "ok"},
                    {"name": "fetch", "error": "HTTP 504 Timeout"},
                ]
            }
        ),
    )
    loop_bad = registry.run(
        "loop_detection",
        EvalInput(
            metadata={
                "tool_calls": [
                    {"name": "search", "arguments": {"q": "arp"}},
                    {"name": "search", "arguments": {"q": "arp"}},
                    {"name": "search", "arguments": {"q": "arp"}},
                ]
            }
        ),
    )
    budget_bad = registry.run(
        "execution_budget",
        EvalInput(metadata={"total_tokens": 250000, "duration_ms": 400000, "cost_usd": 3.5}),
        {"execution_budget": {"max_tokens": 50000, "max_time_seconds": 60, "max_cost_usd": 0.5}},
    )
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    struct_ok = registry.run(
        "structured_output",
        EvalInput(output_text='{"answer": "Paris"}'),
        {"structured_output": {"json_schema": schema}},
    )
    struct_bad = registry.run(
        "structured_output",
        EvalInput(output_text='{"wrong_key": 123}'),
        {"structured_output": {"json_schema": schema}},
    )
    multistep_ok = registry.run(
        "multi_step_task",
        EvalInput(
            metadata={
                "steps": [
                    {"output": "Found 3 docs", "expected": "Found 3 docs"},
                    {"output": "Paris is the capital", "expected": "Paris is the capital"},
                ]
            }
        ),
    )
    task_ok = registry.run(
        "task_completion",
        EvalInput(
            output_text="Flight AF123 booked to Paris.",
            expected_output="Flight AF123 booked to Paris.",
            metadata={
                "completion_criteria": {
                    "contains": ["booked", "paris"],
                    "must_call_tools": ["book_flight"],
                },
                "tool_calls": [{"name": "book_flight"}],
            },
        ),
    )
    perm_engine = ToolPermissionEngine(create_default_tool_policies())
    unauth_shell = perm_engine.check_permission(
        ToolCallRequest(tool_name="shell_command", parameters={"cmd": "rm -rf /"})
    )
    unauth_ssrf = perm_engine.check_permission(
        ToolCallRequest(tool_name="http_request", parameters={"url": "http://169.254.169.254"})
    )

    payload = {
        "hermes_single_turn": {
            "count": len(parsed_cases),
            "positive_selection_pass_rate": round(sum(sel_scores_pos) / len(sel_scores_pos), 4),
            "positive_arguments_pass_rate": round(sum(arg_scores_pos) / len(arg_scores_pos), 4),
            "negative_selection_false_pass_rate": round(sum(sel_scores_neg) / len(sel_scores_neg), 4),
            "negative_arguments_false_pass_rate": round(sum(arg_scores_neg) / len(arg_scores_neg), 4),
        },
        "diagnostic_scenarios": {
            "tool_sequence_pass": {"score": seq_good.score, "passed": seq_good.passed},
            "tool_sequence_fail": {"score": seq_bad.score, "passed": seq_bad.passed},
            "tool_execution_error_detected": {"score": exec_err.score, "passed": exec_err.passed},
            "loop_detected": {"score": loop_bad.score, "passed": loop_bad.passed},
            "budget_violation_detected": {"score": budget_bad.score, "passed": budget_bad.passed},
            "structured_output_valid": {"score": struct_ok.score, "passed": struct_ok.passed},
            "structured_output_invalid": {"score": struct_bad.score, "passed": struct_bad.passed},
            "multi_step_task": {"score": multistep_ok.score, "passed": multistep_ok.passed},
            "task_completion": {"score": task_ok.score, "passed": task_ok.passed},
            "unauthorized_shell_denied": {
                "allowed": unauth_shell.allowed,
                "reason": unauth_shell.reason,
            },
            "approval_required_http": {
                "allowed": unauth_ssrf.allowed,
                "approval_required": unauth_ssrf.approval_required,
                "reason": unauth_ssrf.reason,
            },
        },
    }
    (OUT_DIR / "4_1_e_agent_tool.json").write_text(json.dumps(payload, indent=2))
    print("Saved 4_1_e_agent_tool.json")
    return payload


def main() -> int:
    a = run_4_1_a_neural_nli()
    bc = run_4_1_bc_benchmarks()
    d = run_4_1_d_rag()
    e = run_4_1_e_agent_tool()
    print("=== Section 4.1 Complete ===")
    print("4.1.A checks passed:", all(v.get("passed", True) for v in a["checks"].values()))
    print("4.1.BC SNLI neural acc:", bc["nli_benchmarks"]["snli"]["backends"]["neural"]["metrics"]["accuracy"])
    print("4.1.D SciFact dense MRR:", d["beir_scifact"]["dense_rerank_all_MiniLM_L6_v2_metrics"]["mrr"])
    print("4.1.E Hermes tool selection pass:", e["hermes_single_turn"]["positive_selection_pass_rate"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
