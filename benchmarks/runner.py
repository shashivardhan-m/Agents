"""Benchmark runner for AI evaluation.

Executes standardized evaluation runs on benchmark datasets,
producing reproducible reports with comprehensive metrics.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from benchmarks.datasets import (
    DATASETS,
    DatasetInfo,
    download_dataset,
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
    
    # Convert to numeric if needed
    if label_map:
        gold_numeric = [label_map.get(str(l), -1) for l in gold_labels]
        pred_numeric = [label_map.get(str(p), -1) for p in predictions]
    else:
        gold_numeric = gold_labels
        pred_numeric = predictions
    
    # Filter out invalid labels
    valid_pairs = [(g, p) for g, p in zip(gold_numeric, pred_numeric) if g >= 0 and p >= 0]
    if not valid_pairs:
        return {"error": "No valid label pairs after mapping"}
    
    gold_valid, pred_valid = zip(*valid_pairs)
    gold_valid = list(gold_valid)
    pred_valid = list(pred_valid)
    
    # Overall accuracy
    correct = sum(1 for g, p in zip(gold_valid, pred_valid) if g == p)
    accuracy = correct / len(gold_valid)
    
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
    
    # Macro and weighted F1
    macro_f1 = sum(m["f1"] for m in per_class.values()) / len(per_class) if per_class else 0.0
    total_support = sum(m["support"] for m in per_class.values())
    weighted_f1 = sum(m["f1"] * m["support"] for m in per_class.values()) / total_support if total_support > 0 else 0.0
    
    return {
        "accuracy": round(accuracy, 4),
        "macro_f1": round(macro_f1, 4),
        "weighted_f1": round(weighted_f1, 4),
        "per_class": per_class,
        "confusion_matrix": {str(k): {str(k2): v2 for k2, v2 in v.items()} for k, v in confusion_matrix.items()},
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
    
    if config.max_samples:
        raw_items = raw_items[:config.max_samples]
    
    print(f"Loaded {len(raw_items)} samples")
    
    # Convert to EvalInput
    eval_inputs = []
    gold_labels = []
    for item in raw_items:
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
        # Extract gold label if present
        if "label" in std:
            gold_labels.append(std["label"])
        elif "gold_label" in std:
            gold_labels.append(std["gold_label"])
    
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
    
    # Run evaluation
    per_sample_results = []
    all_outcomes = []
    predictions = []
    
    for i, inp in enumerate(eval_inputs):
        if i % 50 == 0:
            print(f"  Processing sample {i+1}/{len(eval_inputs)}")
        
        # Run evaluators with NLI engine passed via config
        outcomes = registry.run_many(evaluator_names, inp, eval_config)
        
        all_outcomes.extend(outcomes)
        
        # Extract predictions for gold-label comparison
        # For NLI datasets, use the NLI evaluator's label predictions
        if config.dataset in ("snli", "multinli"):
            nli_outcome = next((o for o in outcomes if o.evaluator_type == "nli"), None)
            if nli_outcome and nli_outcome.claims:
                # Use the first claim's NLI label as prediction
                pred_label = nli_outcome.claims[0].nli_label
                predictions.append(pred_label)
        
        # Record per-sample
        per_sample_results.append({
            "sample_index": i,
            "input": inp.input_text,
            "output": inp.output_text,
            "expected": inp.expected_output,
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
    
    # Compute gold-label metrics if available
    gold_metrics = None
    if gold_labels and predictions:
        # Label mapping for SNLI/MultiNLI
        label_map = {"entailment": 0, "neutral": 1, "contradiction": 2}
        gold_metrics = _compute_gold_metrics(gold_labels, predictions, label_map)
        print(f"Gold-label metrics: {json.dumps(gold_metrics, indent=2)}")
    
    duration = time.time() - start_time
    
    result = BenchmarkResult(
        config=config,
        aggregate=aggregate,
        per_sample=per_sample_results,
        duration_seconds=duration,
        sample_count=len(eval_inputs),
        timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        gold_labels=gold_labels if gold_labels else None,
        gold_metrics=gold_metrics,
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