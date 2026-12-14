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
    dataset_checksum,
    split_file_for,
)
from benchmarks.runner import (
    BenchmarkConfig,
    BenchmarkResult,
    run_benchmark,
    save_report,
    load_report,
    compare_reports,
    select_sample_indices,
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
    "select_sample_indices",
    "dataset_checksum",
    "split_file_for",
]