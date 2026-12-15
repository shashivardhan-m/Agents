"""Experiment command for active variant comparisons and regression gating."""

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


@click.group(name="experiment")
def experiment_group() -> None:
    """Create, execute, cancel, and compare experiments."""


@experiment_group.command(name="create")
@click.option("--name", required=True, help="Experiment name")
@click.option("--description", help="Experiment description")
@click.option("--type", "experiment_type", default="prompt", help="Experiment type")
@click.option("--prompt-version-id", help="Prompt version ID")
@click.option("--dataset-version-id", help="Dataset version ID")
@click.option("--baseline-run-id", help="Baseline experiment run ID")
@click.option("--config-file", type=click.Path(exists=True), help="Config file (YAML/JSON)")
@click.pass_context
def experiment_create(
    ctx: click.Context,
    name: str,
    description: str | None,
    experiment_type: str,
    prompt_version_id: str | None,
    dataset_version_id: str | None,
    baseline_run_id: str | None,
    config_file: str | None,
) -> None:
    """Create a new experiment."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    exp_config: dict[str, Any] | None = None
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                exp_config = yaml.safe_load(f) or {}
            else:
                exp_config = json.load(f)

    payload = {
        "name": name,
        "description": description,
        "experiment_type": experiment_type,
        "prompt_version_id": prompt_version_id,
        "dataset_version_id": dataset_version_id,
        "baseline_experiment_run_id": baseline_run_id,
        "config": exp_config,
    }

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/experiments",
                json=payload,
            )
            response.raise_for_status()
            output_results(config, response.json(), f"Experiment Created: {name}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="list")
@click.pass_context
def experiment_list(ctx: click.Context) -> None:
    """List experiments in the project."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/experiments")
            response.raise_for_status()
            output_results(config, response.json(), "Experiments")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="get")
@click.argument("experiment_id")
@click.pass_context
def experiment_get(ctx: click.Context, experiment_id: str) -> None:
    """Get experiment details."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/experiments/{experiment_id}")
            response.raise_for_status()
            output_results(config, response.json(), f"Experiment: {experiment_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="run")
@click.argument("experiment_id")
@click.option("--variant-name", required=True, help="Variant name")
@click.option("--model", help="Variant model name")
@click.option("--prompt-version-id", help="Variant prompt version ID")
@click.option("--dataset-version-id", help="Dataset version ID")
@click.option(
    "--evaluators",
    "-e",
    multiple=True,
    default=["grounding", "faithfulness"],
    help="Evaluator types",
)
@click.option("--baseline-experiment-run-id", help="Baseline experiment run ID for comparison")
@click.option(
    "--execution-mode",
    type=click.Choice(["queued", "inline"]),
    default="queued",
)
@click.option("--config-file", type=click.Path(exists=True), help="Variant config JSON/YAML")
@click.option("--wait/--no-wait", default=True, help="Wait for completion")
@click.option("--poll-interval", default=2, help="Poll interval in seconds")
@click.option("--fail-on-regression/--no-fail-on-regression", default=True)
@click.pass_context
def experiment_run(
    ctx: click.Context,
    experiment_id: str,
    variant_name: str,
    model: str | None,
    prompt_version_id: str | None,
    dataset_version_id: str | None,
    evaluators: tuple[str, ...],
    baseline_experiment_run_id: str | None,
    execution_mode: str,
    config_file: str | None,
    wait: bool,
    poll_interval: int,
    fail_on_regression: bool,
) -> None:
    """Execute a variant run for an experiment."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    run_cfg: dict[str, Any] | None = None
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                run_cfg = yaml.safe_load(f) or {}
            else:
                run_cfg = json.load(f)

    payload = {
        "variant_name": variant_name,
        "model": model,
        "prompt_version_id": prompt_version_id,
        "dataset_version_id": dataset_version_id,
        "evaluator_types": list(evaluators),
        "config": run_cfg,
        "baseline_experiment_run_id": baseline_experiment_run_id,
        "execution_mode": execution_mode,
    }

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/experiments/{experiment_id}/runs",
                json=payload,
            )
            response.raise_for_status()
            run = response.json()
            run_id = run["id"]

            if wait and run.get("status") not in {"succeeded", "failed", "cancelled"}:
                with console.status(f"[bold]Running experiment variant {variant_name}...[/bold]"):
                    while True:
                        resp = client.get(
                            f"/api/v1/projects/{project_id}/experiments/{experiment_id}/runs/{run_id}"
                        )
                        resp.raise_for_status()
                        run = resp.json()
                        if run.get("status") in {"succeeded", "failed", "cancelled"}:
                            break
                        time.sleep(poll_interval)

            output_results(config, run, f"Experiment Run: {variant_name}")
            if run.get("status") in {"failed", "cancelled"}:
                console.print(f"[red]Experiment run ended with status: {run.get('status')}[/red]")
                sys.exit(1)
            comp = run.get("comparison") or {}
            if fail_on_regression and comp.get("verdict") == "regression":
                console.print("[red]Regression detected against baseline.[/red]")
                sys.exit(1)
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="cancel")
@click.argument("experiment_id")
@click.argument("run_id")
@click.pass_context
def experiment_cancel(ctx: click.Context, experiment_id: str, run_id: str) -> None:
    """Cancel an in-flight or queued experiment run."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/experiments/{experiment_id}/runs/{run_id}/cancel"
            )
            response.raise_for_status()
            output_results(config, response.json(), f"Cancelled Experiment Run: {run_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="runs")
@click.argument("experiment_id")
@click.pass_context
def experiment_runs(ctx: click.Context, experiment_id: str) -> None:
    """List runs for an experiment."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/experiments/{experiment_id}/runs")
            response.raise_for_status()
            output_results(config, response.json(), f"Experiment Runs: {experiment_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="compare")
@click.option("--baseline-eval-run-id", required=True)
@click.option("--candidate-eval-run-id", required=True)
@click.option("--baseline-experiment-run-id")
@click.option("--candidate-experiment-run-id")
@click.option("--thresholds-file", type=click.Path(exists=True))
@click.option("--allow-regression", is_flag=True)
@click.pass_context
def experiment_compare(
    ctx: click.Context,
    baseline_eval_run_id: str,
    candidate_eval_run_id: str,
    baseline_experiment_run_id: str | None,
    candidate_experiment_run_id: str | None,
    thresholds_file: str | None,
    allow_regression: bool,
) -> None:
    """Compare baseline and candidate experiment/evaluation runs."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    thresholds = None
    if thresholds_file:
        path = Path(thresholds_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                thresholds = yaml.safe_load(f) or {}
            else:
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
            output_results(config, data, "Experiment Comparison")
            if data.get("verdict") == "regression" and not allow_regression:
                sys.exit(1)
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
