"""Benchmarks package for AI evaluation."""

from benchmarks.datasets import (
    DATASETS,
    DatasetInfo,
    download_dataset,
    load_dataset,
    get_dataset_info,
    list_datasets,
    to_eval_input,
    DATASETS_DIR,
)
from benchmarks.runner import (
    BenchmarkConfig,
    BenchmarkResult,
    run_benchmark,
    save_report,
    load_report,
    compare_reports,
)

__all__ = [
    "DATASETS",
    "DatasetInfo",
    "download_dataset",
    "load_dataset",
    "get_dataset_info",
    "list_datasets",
    "to_eval_input",
    "DATASETS_DIR",
    "BenchmarkConfig",
    "BenchmarkResult",
    "run_benchmark",
    "save_report",
    "load_report",
    "compare_reports",
]