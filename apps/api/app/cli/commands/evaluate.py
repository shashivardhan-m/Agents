"""Evaluate command for running AI evaluations."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import click
import httpx

from app.cli.client import console, get_client, output_results, require_project_id
from app.cli.config import CLIConfig


@click.group(name="evaluate")
def evaluate_group() -> None:
    """Run and inspect AI evaluations."""


@evaluate_group.command(name="run")
@click.option("--dataset-version-id", help="Dataset version ID to evaluate")
@click.option("--trace-id", help="Trace ID to evaluate")
@click.option(
    "--evaluators",
    "-e",
    multiple=True,
    default=["grounding", "faithfulness", "answer_relevance"],
    help="Evaluator types to run",
)
@click.option("--name", help="Evaluation run name")
@click.option(
    "--execution-mode",
    type=click.Choice(["queued", "inline"]),
    default="queued",
    help="Run via worker queue or inline",
)
@click.option("--config-file", type=click.Path(exists=True), help="Evaluation config JSON/YAML")
@click.option("--wait/--no-wait", default=True, help="Wait for completion")
@click.option("--poll-interval", default=2, help="Poll interval in seconds")
@click.pass_context
def evaluate_run(
    ctx: click.Context,
    dataset_version_id: str | None,
    trace_id: str | None,
    evaluators: tuple[str, ...],
    name: str | None,
    execution_mode: str,
    config_file: str | None,
    wait: bool,
    poll_interval: int,
) -> None:
    """Trigger an evaluation run against a dataset version or trace."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)
    if not dataset_version_id and not trace_id:
        console.print("[red]Error: Provide --dataset-version-id or --trace-id.[/red]")
        sys.exit(1)

    eval_cfg: dict[str, Any] | None = None
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                eval_cfg = yaml.safe_load(f) or {}
            else:
                eval_cfg = json.load(f)

    payload: dict[str, Any] = {
        "name": name or f"cli-eval-{int(time.time())}",
        "dataset_version_id": dataset_version_id,
        "trace_id": trace_id,
        "evaluator_types": list(evaluators),
        "config": eval_cfg,
        "execution_mode": execution_mode,
    }

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/evaluations/runs",
                json=payload,
            )
            response.raise_for_status()
            run = response.json()
            run_id = run["id"]

            if wait and run.get("status") not in {"succeeded", "failed", "cancelled"}:
                with console.status(f"[bold]Running evaluation {run_id}...[/bold]"):
                    while True:
                        resp = client.get(
                            f"/api/v1/projects/{project_id}/evaluations/runs/{run_id}"
                        )
                        resp.raise_for_status()
                        run = resp.json()
                        if run.get("status") in {"succeeded", "failed", "cancelled"}:
                            break
                        time.sleep(poll_interval)

            output_results(config, run, f"Evaluation Run: {run_id}")
            if run.get("status") in {"failed", "cancelled"}:
                console.print(f"[red]Evaluation run ended with status: {run.get('status')}[/red]")
                sys.exit(1)
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@evaluate_group.command(name="list")
@click.option("--limit", default=20, help="Maximum number of runs to list")
@click.option("--offset", default=0, help="Offset for pagination")
@click.option("--status", help="Filter by status")
@click.pass_context
def evaluate_list(ctx: click.Context, limit: int, offset: int, status: str | None) -> None:
    """List evaluation runs in the project."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if status:
        params["status"] = status

    with get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/projects/{project_id}/evaluations/runs",
                params=params,
            )
            response.raise_for_status()
            data = response.json()
            items = data.get("data", data) if isinstance(data, dict) else data
            output_results(config, items, "Evaluation Runs")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@evaluate_group.command(name="get")
@click.argument("run_id")
@click.option("--include-results", is_flag=True, help="Include individual results")
@click.pass_context
def evaluate_get(ctx: click.Context, run_id: str, include_results: bool) -> None:
    """Get evaluation run details."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/evaluations/runs/{run_id}")
            response.raise_for_status()
            data = response.json()
            if not include_results and isinstance(data, dict):
                data.pop("results", None)
                data.pop("claims", None)
            output_results(config, data, f"Evaluation Run: {run_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@evaluate_group.command(name="results")
@click.argument("run_id")
@click.option("--evaluator-type", help="Filter by evaluator type")
@click.pass_context
def evaluate_results(ctx: click.Context, run_id: str, evaluator_type: str | None) -> None:
    """List individual results for an evaluation run."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)
    params = {"evaluator_type": evaluator_type} if evaluator_type else {}

    with get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/projects/{project_id}/evaluations/runs/{run_id}/results",
                params=params,
            )
            response.raise_for_status()
            output_results(config, response.json(), f"Evaluation Results: {run_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@evaluate_group.command(name="grounding")
@click.option("--dataset-version-id", required=True, help="Dataset version ID")
@click.option("--evaluators", "-e", multiple=True, default=["grounding", "nli", "faithfulness"])
@click.option("--name", help="Run name")
@click.option("--wait/--no-wait", default=True)
@click.pass_context
def evaluate_grounding(
    ctx: click.Context,
    dataset_version_id: str,
    evaluators: tuple[str, ...],
    name: str | None,
    wait: bool,
) -> None:
    """Run grounding and faithfulness evaluations on a dataset version."""
    ctx.invoke(
        evaluate_run,
        dataset_version_id=dataset_version_id,
        trace_id=None,
        evaluators=evaluators,
        name=name or "cli-grounding-eval",
        execution_mode="queued",
        config_file=None,
        wait=wait,
        poll_interval=2,
    )
