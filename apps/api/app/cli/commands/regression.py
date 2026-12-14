"""Regression command for comparing evaluation runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click
import httpx
from rich.console import Console
from rich.table import Table

from app.cli.config import CLIConfig

console = Console()


def _get_client(config: CLIConfig) -> httpx.Client:
    headers = {}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    if config.org_id:
        headers["X-Organization-ID"] = config.org_id
    if config.project_id:
        headers["X-Project-ID"] = config.project_id

    return httpx.Client(
        base_url=config.api_url,
        headers=headers,
        timeout=config.timeout,
    )


def _output_results(config: CLIConfig, data: Any, title: str | None = None) -> None:
    """Output results in configured format."""
    if config.output_format == "json":
        console.print_json(json.dumps(data, indent=2, default=str))
    elif config.output_format == "yaml":
        import yaml

        console.print(yaml.safe_dump(data, default_flow_style=False))
    else:
        if title:
            console.print(f"[bold]{title}[/bold]")
        if isinstance(data, list):
            if not data:
                console.print("No results")
                return
            table = Table()
            for key in data[0].keys():
                table.add_column(key)
            for item in data:
                table.add_row(*[str(item.get(k, "")) for k in data[0].keys()])
            console.print(table)
        elif isinstance(data, dict):
            table = Table("Key", "Value")
            for k, v in data.items():
                table.add_row(str(k), str(v))
            console.print(table)
        else:
            console.print(data)


@click.group(name="regression")
def regression_group() -> None:
    """Regression testing and comparison."""
    pass


@regression_group.command(name="compare")
@click.option("--baseline-eval-run-id", required=True, help="Baseline evaluation run ID")
@click.option("--candidate-eval-run-id", required=True, help="Candidate evaluation run ID")
@click.option("--baseline-experiment-run-id", help="Baseline experiment run ID")
@click.option("--candidate-experiment-run-id", help="Candidate experiment run ID")
@click.option("--thresholds-file", type=click.Path(exists=True), help="Regression thresholds file")
@click.pass_context
def regression_compare(
    ctx: click.Context,
    baseline_eval_run_id: str,
    candidate_eval_run_id: str,
    baseline_experiment_run_id: str | None,
    candidate_experiment_run_id: str | None,
    thresholds_file: str | None,
) -> None:
    """Compare two evaluation runs for regression."""
    config: CLIConfig = ctx.obj["config"]

    thresholds = None
    if thresholds_file:
        path = Path(thresholds_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                thresholds = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                import json

                thresholds = json.load(f)

    payload = {
        "baseline_eval_run_id": baseline_eval_run_id,
        "candidate_eval_run_id": candidate_eval_run_id,
        "baseline_experiment_run_id": baseline_experiment_run_id,
        "candidate_experiment_run_id": candidate_experiment_run_id,
        "thresholds": thresholds,
    }

    with _get_client(config) as client:
        try:
            response = client.post("/api/v1/regression/compare", json=payload)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, "Regression Comparison")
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

    with _get_client(config) as client:
        try:
            response = client.get(
                "/api/v1/regression/comparisons", params={"limit": limit, "offset": offset}
            )
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Regression Comparisons")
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
    """Get regression comparison details."""
    config: CLIConfig = ctx.obj["config"]

    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/regression/comparisons/{comparison_id}")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Regression Comparison: {comparison_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
