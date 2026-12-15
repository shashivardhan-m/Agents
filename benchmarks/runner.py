"""Benchmark runner for AI evaluation.

Executes standardized evaluation runs on benchmark datasets,
producing reproducible reports with comprehensive metrics.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from benchmarks.datasets import (
    DATASETS,
    DatasetInfo,
    dataset_checksum,
    download_dataset,
    get_dataset_info,
    load_dataset,
    list_datasets,
    to_eval_input,
)
from app.evaluation import (
    aggregate_outcomes,
    registry,
    EvalInput,
    run_evaluators_on_inputs,
)
from app.evaluation.nli import get_nli_engine, NLIEngine


REPORTS_DIR = Path(__file__).parent / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class BenchmarkConfig:
    """Configuration for a benchmark run."""
    dataset: str
    split: str = "test"
    evaluators: list[str] = field(default_factory=list)
    nli_backend: str = "lexical"  # lexical, neural, llm_judge
    max_samples: int | None = None
    output_file: str | None = None
    seed: int = 42


@dataclass
class BenchmarkResult:
    """Results from a benchmark run."""
    config: BenchmarkConfig
    aggregate: dict[str, Any]
    per_sample: list[dict[str, Any]]
    duration_seconds: float
    sample_count: int
    timestamp: str
    gold_labels: list[Any] | None = None
    gold_metrics: dict[str, Any] | None = None
    sample_ids: list[str] = field(default_factory=list)
    predictions: list[Any] = field(default_factory=list)
    dataset_checksum: str = ""
    dataset_version: str = ""
    dataset_total: int = 0
    excluded_invalid: int = 0
    latency_ms: dict[str, Any] = field(default_factory=dict)
    coverage: float | None = None
    abstention_rate: float | None = None


VALID_NLI_LABELS = frozenset({"entailment", "neutral", "contradiction"})
_SNLI_LABEL_MAP = {0: "entailment", 1: "neutral", 2: "contradiction"}


def _sample_id(dataset: str, index: int, item: dict[str, Any]) -> str:
    """Stable identifier for one dataset row: ``dataset:index:sha256[:12]``."""
    canonical = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return f"{dataset}:{index}:{digest}"


def _valid_gold(item: dict[str, Any], dataset: str) -> tuple[bool, Any, str]:
    """Return (is_valid, normalized_gold_label, reason) for one raw item.

    NLI datasets require a premise, a hypothesis, and a gold label that maps
    to entailment/neutral/contradiction. Invalid rows are excluded explicitly
    (counted in the report), never silently aligned with a prediction.
    """
    if dataset not in ("snli", "multinli"):
        return True, None, ""
    premise = item.get("premise")
    hypothesis = item.get("hypothesis")
    if not isinstance(premise, str) or not premise.strip():
        return False, None, "missing_premise"
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        return False, None, "missing_hypothesis"
    raw = item.get("label", item.get("gold_label"))
    if raw is None:
        return False, None, "missing_label"
    if isinstance(raw, int):
        label = _SNLI_LABEL_MAP.get(raw)
        if label is None:
            return False, None, f"invalid_label:{raw!r}"
        return True, label, ""
    label = str(raw).strip().lower()
    if label not in VALID_NLI_LABELS:
        return False, None, f"invalid_label:{raw!r}"
    return True, label, ""


def select_sample_indices(
    n_valid: int, max_samples: int | None, seed: int
) -> list[int]:
    """Reproducible seeded sample of positions into the valid-item list.

    Same seed -> identical indices; different seed -> (with overwhelming
    probability) a different sample. ``random.Random(seed).sample`` draws
    without replacement, so duplicates are impossible. When ``max_samples``
    is None or >= n_valid, returns every position in order.
    """
    if n_valid <= 0:
        return []
    if max_samples is None or max_samples >= n_valid:
        return list(range(n_valid))
    if max_samples <= 0:
        raise ValueError(f"max_samples must be positive, got {max_samples}")
    return random.Random(seed).sample(range(n_valid), max_samples)


def _set_global_seed(seed: int) -> None:
    """Set random seed for all RNG sources for reproducibility."""
    random.seed(seed)
    np.random.seed(seed)
    try:
        import torch
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False
    except ImportError:
        pass  # PyTorch not available


def _compute_gold_metrics(
    gold_labels: list[Any],
    predictions: list[Any],
    label_map: dict[str, int] | None = None
) -> dict[str, Any]:
    """Compute gold-label comparison metrics: accuracy, F1, per-class, confusion matrix."""
    if not gold_labels or not predictions:
        return {}
    
    if len(gold_labels) != len(predictions):
        return {"error": "Gold labels and predictions length mismatch"}
    
    # Convert to numeric if a label_map is given; otherwise labels are used
    # as-is (string labels supported via the validity filter below).
    if label_map:
        gold_numeric = [label_map.get(str(l), -1) for l in gold_labels]
        pred_numeric = [label_map.get(str(p), -1) for p in predictions]
    else:
        gold_numeric = list(gold_labels)
        pred_numeric = list(predictions)

    # Filter out invalid/missing labels (None or unmapped sentinels).
    def _is_valid(x: Any) -> bool:
        if x is None:
            return False
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            return x >= 0
        return isinstance(x, str) and bool(x.strip())

    valid_pairs = [
        (g, p)
        for g, p in zip(gold_numeric, pred_numeric, strict=True)
        if _is_valid(g) and _is_valid(p)
    ]
    if not valid_pairs:
        return {"error": "No valid label pairs after mapping"}
    
    gold_valid, pred_valid = zip(*valid_pairs)
    gold_valid = list(gold_valid)
    pred_valid = list(pred_valid)
    
    # Overall accuracy
    correct = sum(1 for g, p in zip(gold_valid, pred_valid) if g == p)
    accuracy = correct / len(gold_valid)

    # 95% Wilson score CI for accuracy
    n_tot = len(gold_valid)
    z_95 = 1.96
    denom = 1.0 + (z_95 ** 2) / n_tot
    center = (accuracy + (z_95 ** 2) / (2.0 * n_tot)) / denom
    half_width = (
        z_95 * math.sqrt((accuracy * (1.0 - accuracy) + (z_95 ** 2) / (4.0 * n_tot)) / n_tot)
    ) / denom
    accuracy_ci_95 = {
        "lower": round(max(0.0, center - half_width), 4),
        "upper": round(min(1.0, center + half_width), 4),
    }

    # Per-class metrics
    classes = sorted(set(gold_valid) | set(pred_valid))
    per_class = {}
    confusion_matrix = {c: {c2: 0 for c2 in classes} for c in classes}

    for g, p in zip(gold_valid, pred_valid):
        confusion_matrix[g][p] = confusion_matrix[g].get(p, 0) + 1

    for c in classes:
        tp = confusion_matrix[c].get(c, 0)
        fp = sum(confusion_matrix[other].get(c, 0) for other in classes if other != c)
        fn = sum(confusion_matrix[c].get(other, 0) for other in classes if other != c)

        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

        per_class[str(c)] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": sum(confusion_matrix[c].values()),
        }

    # Macro, weighted F1, and balanced accuracy (mean recall over classes with support > 0)
    supported_recalls = [m["recall"] for m in per_class.values() if m["support"] > 0]
    balanced_accuracy = (
        sum(supported_recalls) / len(supported_recalls) if supported_recalls else 0.0
    )
    macro_f1 = sum(m["f1"] for m in per_class.values()) / len(per_class) if per_class else 0.0
    total_support = sum(m["support"] for m in per_class.values())
    weighted_f1 = (
        sum(m["f1"] * m["support"] for m in per_class.values()) / total_support
        if total_support > 0
        else 0.0
    )

    return {
        "accuracy": round(accuracy, 4),
        "accuracy_ci_95": accuracy_ci_95,
        "balanced_accuracy": round(balanced_accuracy, 4),
        "macro_f1": round(macro_f1, 4),
        "weighted_f1": round(weighted_f1, 4),
        "per_class": per_class,
        "confusion_matrix": {
            str(k): {str(k2): v2 for k2, v2 in v.items()} for k, v in confusion_matrix.items()
        },
        "num_samples": len(gold_valid),
    }


def run_benchmark(config: BenchmarkConfig) -> BenchmarkResult:
    """Run a benchmark evaluation.
    
    Args:
        config: Benchmark configuration
        
    Returns:
        BenchmarkResult with aggregate and per-sample metrics
    """
    # Set global seed for reproducibility
    _set_global_seed(config.seed)
    
    start_time = time.time()
    
    # Load dataset
    print(f"Loading dataset: {config.dataset}/{config.split}")
    raw_items = load_dataset(config.dataset, config.split)
    dataset_total = len(raw_items)
    checksum = dataset_checksum(config.dataset, config.split)
    info = get_dataset_info(config.dataset)

    # Validate gold labels explicitly; invalid rows are excluded and counted,
    # never silently paired with a prediction (prediction/gold alignment).
    valid_entries: list[tuple[int, dict[str, Any]]] = []
    gold_by_index: dict[int, Any] = {}
    excluded_invalid = 0
    for idx, item in enumerate(raw_items):
        ok, gold, _reason = _valid_gold(item, config.dataset)
        if not ok:
            excluded_invalid += 1
            continue
        valid_entries.append((idx, item))
        gold_by_index[idx] = gold

    # True seeded sampling (no first-N): identical seed -> identical sample
    # across backends, since selection depends only on (n_valid, seed, n).
    positions = select_sample_indices(len(valid_entries), config.max_samples, config.seed)
    selected = [valid_entries[p] for p in positions]
    selected_indices = [entry[0] for entry in selected]
    sample_ids = [_sample_id(config.dataset, idx, item) for idx, item in selected]
    raw_items = [item for _idx, item in selected]

    print(
        f"Loaded {dataset_total} samples; valid={len(valid_entries)} "
        f"excluded_invalid={excluded_invalid} selected={len(raw_items)} "
        f"(seed={config.seed}, checksum={checksum[:12]}...)"
    )

    # Convert to EvalInput
    eval_inputs = []
    gold_labels = []
    for pos, item in enumerate(raw_items):
        std = to_eval_input(item, config.dataset)
        # For NLI datasets, use premise as evidence/context
        context_text = std.get("context") or std.get("evidence")
        if config.dataset in ("snli", "multinli") and not context_text:
            context_text = std.get("input_text")  # premise
        inp = EvalInput(
            input_text=std.get("input_text"),
            output_text=std.get("output_text"),
            expected_output=std.get("expected_output"),
            context_text=context_text,
            contexts=std.get("contexts", []),
            metadata=std,
        )
        eval_inputs.append(inp)
        # Gold label aligned by construction: valid_entries already filtered
        # invalid rows, so position pos maps to gold_by_index[selected_indices[pos]].
        gold_labels.append(gold_by_index[selected_indices[pos]])
    
    # Determine evaluators
    if config.evaluators:
        evaluator_names = config.evaluators
    else:
        # Default evaluators based on dataset type
        if config.dataset in ("snli", "multinli"):
            evaluator_names = ["nli", "grounding"]
        elif config.dataset == "fever":
            evaluator_names = ["grounding", "nli"]
        elif config.dataset in ("halueval", "ragtruth"):
            evaluator_names = ["grounding", "faithfulness", "nli"]
        elif config.dataset.startswith("beir_"):
            evaluator_names = ["retrieval_metrics", "context_precision", "context_recall"]
        elif config.dataset == "toolbench":
            evaluator_names = ["tool_call", "task_completion", "tool_selection", "tool_arguments"]
        else:
            evaluator_names = ["grounding", "faithfulness", "answer_relevance"]
    
    print(f"Running evaluators: {evaluator_names}")
    
    # Get NLI engine
    nli_engine = get_nli_engine(config.nli_backend)
    
    # Prepare config with NLI engine for DI
    eval_config = {}
    for eval_name in evaluator_names:
        eval_config[eval_name] = {"nli_engine": nli_engine}
    
    # Run evaluation. One prediction slot per selected sample (None when the
    # NLI evaluator produced no claim) so predictions stay aligned with gold.
    per_sample_results = []
    all_outcomes = []
    predictions: list[Any] = []
    latencies_ms: list[float] = []

    for i, inp in enumerate(eval_inputs):
        if i % 50 == 0:
            print(f"  Processing sample {i+1}/{len(eval_inputs)}")

        sample_start = time.perf_counter()
        outcomes = registry.run_many(evaluator_names, inp, eval_config)
        latencies_ms.append((time.perf_counter() - sample_start) * 1000.0)

        all_outcomes.extend(outcomes)

        pred_label = None
        if config.dataset in ("snli", "multinli"):
            nli_outcome = next((o for o in outcomes if o.evaluator_type == "nli"), None)
            if nli_outcome and nli_outcome.claims:
                pred_label = nli_outcome.claims[0].nli_label
        predictions.append(pred_label)

        per_sample_results.append({
            "sample_index": i,
            "sample_id": sample_ids[i],
            "dataset_index": int(selected_indices[i]),
            "input": inp.input_text,
            "output": inp.output_text,
            "expected": inp.expected_output,
            "gold_label": gold_labels[i] if i < len(gold_labels) else None,
            "prediction": pred_label,
            "outcomes": [
                {
                    "evaluator": o.evaluator_type,
                    "score": o.score,
                    "passed": o.passed,
                    "verdict": o.verdict,
                    "rationale": o.rationale,
                }
                for o in outcomes
            ],
        })

    # Aggregate
    aggregate = aggregate_outcomes(all_outcomes)

    # Compute gold-label metrics if available (string labels, no numeric map)
    gold_metrics = None
    if gold_labels and predictions:
        gold_metrics = _compute_gold_metrics(list(gold_labels), list(predictions))
        print(f"Gold-label metrics: {json.dumps(gold_metrics, indent=2)}")

    duration = time.time() - start_time

    latency_ms: dict[str, Any] = {}
    if latencies_ms:
        ordered = sorted(latencies_ms)

        def _pct(p: float) -> float:
            k = max(0, min(len(ordered) - 1, int(math.ceil(p / 100.0 * len(ordered))) - 1))
            return round(ordered[k], 3)

        latency_ms = {
            "mean": round(statistics.fmean(latencies_ms), 3),
            "p50": _pct(50),
            "p95": _pct(95),
            "p99": _pct(99),
            "max": round(ordered[-1], 3),
            "throughput_per_sec": round(len(latencies_ms) / duration, 4) if duration > 0 else 0.0,
        }

    n = len(gold_labels)
    covered = sum(1 for p in predictions if p is not None)
    coverage = round(covered / n, 6) if n else None
    abstention_rate = round(1.0 - coverage, 6) if coverage is not None else None

    result = BenchmarkResult(
        config=config,
        aggregate=aggregate,
        per_sample=per_sample_results,
        duration_seconds=duration,
        sample_count=len(eval_inputs),
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        gold_labels=gold_labels if gold_labels else None,
        gold_metrics=gold_metrics,
        sample_ids=sample_ids,
        predictions=predictions,
        dataset_checksum=checksum,
        dataset_version=info.version,
        dataset_total=dataset_total,
        excluded_invalid=excluded_invalid,
        latency_ms=latency_ms,
        coverage=coverage,
        abstention_rate=abstention_rate,
    )
    
    print(f"Benchmark completed in {duration:.2f}s")
    print(f"Aggregate: {json.dumps(aggregate, indent=2)}")
    
    return result


def save_report(result: BenchmarkResult, output_file: str | None = None) -> Path:
    """Save benchmark report to file."""
    if output_file:
        path = Path(output_file)
    else:
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        path = REPORTS_DIR / f"benchmark_{result.config.dataset}_{result.config.split}_{timestamp}.json"
    
    path.parent.mkdir(parents=True, exist_ok=True)
    
    report = {
        "config": {
            "dataset": result.config.dataset,
            "split": result.config.split,
            "evaluators": result.config.evaluators,
            "nli_backend": result.config.nli_backend,
            "max_samples": result.config.max_samples,
            "seed": result.config.seed,
        },
        "dataset": {
            "name": result.config.dataset,
            "version": result.dataset_version,
            "checksum_sha256": result.dataset_checksum,
            "total_rows": result.dataset_total,
            "excluded_invalid": result.excluded_invalid,
        },
        "sample_ids": result.sample_ids,
        "predictions": result.predictions,
        "gold_labels": result.gold_labels,
        "coverage": result.coverage,
        "abstention_rate": result.abstention_rate,
        "latency_ms": result.latency_ms,
        "aggregate": result.aggregate,
        "per_sample": result.per_sample,
        "duration_seconds": result.duration_seconds,
        "sample_count": result.sample_count,
        "timestamp": result.timestamp,
        "gold_metrics": result.gold_metrics,
    }
    
    with open(path, "w") as f:
        json.dump(report, f, indent=2)
    
    print(f"Report saved to {path}")
    return path


def load_report(path: str) -> dict[str, Any]:
    """Load benchmark report from file."""
    with open(path) as f:
        return json.load(f)


def compare_reports(baseline_path: str, candidate_path: str) -> dict[str, Any]:
    """Compare two benchmark reports."""
    from app.evaluation.core import compare_aggregates
    
    baseline = load_report(baseline_path)
    candidate = load_report(candidate_path)
    
    return compare_aggregates(
        {"evaluators": baseline["aggregate"]["evaluators"]},
        {"evaluators": candidate["aggregate"]["evaluators"]},
        None,
    )


# CLI
def main():
    parser = argparse.ArgumentParser(description="Run AI evaluation benchmarks")
    parser.add_argument("dataset", choices=list_datasets(), help="Dataset to evaluate")
    parser.add_argument("--split", default="test", help="Dataset split")
    parser.add_argument("--evaluators", nargs="+", help="Evaluators to run")
    parser.add_argument("--nli-backend", choices=["lexical", "neural", "llm_judge"], default="lexical")
    parser.add_argument("--max-samples", type=int, help="Limit samples")
    parser.add_argument("--output", help="Output report file")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "CANDIDATE"), help="Compare two reports")
    
    args = parser.parse_args()
    
    if args.compare:
        result = compare_reports(args.compare[0], args.compare[1])
        print(json.dumps(result, indent=2))
        return
    
    config = BenchmarkConfig(
        dataset=args.dataset,
        split=args.split,
        evaluators=args.evaluators or [],
        nli_backend=args.nli_backend,
        max_samples=args.max_samples,
        output_file=args.output,
        seed=args.seed,
    )
    
    result = run_benchmark(config)
    save_report(result, args.output)


if __name__ == "__main__":
    main()