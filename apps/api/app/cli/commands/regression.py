"""Regression command for comparing evaluation runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click
import httpx

from app.cli.client import console, get_client, output_results, require_project_id
from app.cli.config import CLIConfig


@click.group(name="regression")
def regression_group() -> None:
    """Regression testing and comparison."""


@regression_group.command(name="compare")
@click.option("--baseline-eval-run-id", required=True, help="Baseline evaluation run ID")
@click.option("--candidate-eval-run-id", required=True, help="Candidate evaluation run ID")
@click.option("--baseline-experiment-run-id", help="Baseline experiment run ID")
@click.option("--candidate-experiment-run-id", help="Candidate experiment run ID")
@click.option("--thresholds-file", type=click.Path(exists=True), help="Regression thresholds file")
@click.option(
    "--allow-regression",
    is_flag=True,
    help="Return exit code 0 even when regressions are detected",
)
@click.pass_context
def regression_compare(
    ctx: click.Context,
    baseline_eval_run_id: str,
    candidate_eval_run_id: str,
    baseline_experiment_run_id: str | None,
    candidate_experiment_run_id: str | None,
    thresholds_file: str | None,
    allow_regression: bool,
) -> None:
    """Compare two evaluation runs for regression and fail with exit code 1 on regression."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    thresholds: dict[str, Any] | None = None
    if thresholds_file:
        path = Path(thresholds_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                thresholds = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                thresholds = json.load(f)

    payload = {
        "baseline_eval_run_id": baseline_eval_run_id,
        "candidate_eval_run_id": candidate_eval_run_id,
        "baseline_experiment_run_id": baseline_experiment_run_id,
        "candidate_experiment_run_id": candidate_experiment_run_id,
        "thresholds": thresholds,
    }

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/experiments/regressions/compare",
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            output_results(config, data, "Regression Comparison")
            if data.get("verdict") == "regression" and not allow_regression:
                reg_count = len(data.get("regressions") or [])
                console.print(f"[red]Regression detected ({reg_count} metric regression(s)).[/red]")
                sys.exit(1)
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@regression_group.command(name="list")
@click.option("--limit", default=20)
@click.option("--offset", default=0)
@click.pass_context
def regression_list(ctx: click.Context, limit: int, offset: int) -> None:
    """List regression comparisons."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/projects/{project_id}/experiments/regressions",
                params={"limit": limit, "offset": offset},
            )
            response.raise_for_status()
            data = response.json()
            items = data if isinstance(data, list) else data.get("data", data.get("items", []))
            output_results(config, items, "Regression Comparisons")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@regression_group.command(name="get")
@click.argument("comparison_id")
@click.pass_context
def regression_get(ctx: click.Context, comparison_id: str) -> None:
    """Get regression comparison details from project regression history."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/experiments/regressions")
            response.raise_for_status()
            rows = response.json()
            match = next(
                (
                    r
                    for r in (rows if isinstance(rows, list) else [])
                    if str(r.get("id")) == comparison_id
                ),
                None,
            )
            if match is None:
                console.print(f"[red]Comparison {comparison_id} not found.[/red]")
                sys.exit(1)
            output_results(config, match, f"Regression Comparison: {comparison_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
