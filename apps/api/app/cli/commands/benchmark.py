"""Benchmark command for reproducible local evaluation benchmarks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from app.cli.client import console, output_results
from app.cli.config import CLIConfig


@click.group(name="benchmark")
def benchmark_group() -> None:
    """List and run local benchmark suites."""


@benchmark_group.command(name="list")
@click.pass_context
def benchmark_list(ctx: click.Context) -> None:
    """List registered benchmark datasets."""
    from benchmarks.datasets import DATASETS

    config: CLIConfig = ctx.obj["config"]
    rows = [
        {
            "name": name,
            "version": info.version,
            "license": info.license,
            "splits": ",".join(info.splits),
        }
        for name, info in sorted(DATASETS.items())
    ]
    output_results(config, rows, "Available Benchmarks")


@benchmark_group.command(name="run")
@click.argument("benchmark_name")
@click.option("--split", default="test")
@click.option("--backend", type=click.Choice(["lexical", "neural"]), default="lexical")
@click.option("--limit", type=int, default=100)
@click.option("--seed", type=int, default=42)
@click.option("--min-accuracy", type=float, help="Fail with exit 1 if accuracy is below threshold")
@click.option("--output-file", type=click.Path(), help="Output results JSON file")
@click.pass_context
def benchmark_run(
    ctx: click.Context,
    benchmark_name: str,
    split: str,
    backend: str,
    limit: int,
    seed: int,
    min_accuracy: float | None,
    output_file: str | None,
) -> None:
    """Run a registered benchmark via benchmarks.runner."""
    from benchmarks.runner import BenchmarkConfig, run_benchmark

    config: CLIConfig = ctx.obj["config"]
    res = run_benchmark(
        BenchmarkConfig(
            dataset=benchmark_name,
            split=split,
            nli_backend=backend,
            max_samples=limit,
            seed=seed,
        )
    )
    payload = {
        "dataset": benchmark_name,
        "split": split,
        "backend": backend,
        "sample_count": res.sample_count,
        "checksum": res.dataset_checksum,
        "gold_metrics": res.gold_metrics,
    }
    output_results(config, payload, f"Benchmark: {benchmark_name}")
    if output_file:
        Path(output_file).write_text(json.dumps(payload, indent=2))
    acc = (res.gold_metrics or {}).get("accuracy")
    if min_accuracy is not None and (acc is None or float(acc) < min_accuracy):
        console.print(f"[red]Accuracy {acc} below minimum threshold {min_accuracy}[/red]")
        sys.exit(1)
