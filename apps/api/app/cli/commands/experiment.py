"""Experiment command for running A/B tests and experiments."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click
import httpx
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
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


@click.group(name="experiment")
def experiment_group() -> None:
    """Manage and run experiments."""
    pass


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

    exp_config = {}
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                exp_config = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                import json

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

    with _get_client(config) as client:
        try:
            response = client.post("/api/v1/experiments", json=payload)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, "Experiment Created")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="list")
@click.option("--limit", default=20)
@click.option("--offset", default=0)
@click.pass_context
def experiment_list(ctx: click.Context, limit: int, offset: int) -> None:
    """List experiments."""
    config: CLIConfig = ctx.obj["config"]

    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/experiments", params={"limit": limit, "offset": offset})
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Experiments")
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

    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/experiments/{experiment_id}")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Experiment: {experiment_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="run")
@click.argument("experiment_id")
@click.option(
    "--variant-config",
    "-v",
    multiple=True,
    type=click.Path(exists=True),
    help="Variant config file (YAML/JSON). Can be specified multiple times.",
)
@click.option("--variant-name", multiple=True, help="Variant names (alternative to config files)")
@click.option("--variant-model", multiple=True, help="Variant models")
@click.option("--variant-prompt-version", multiple=True, help="Variant prompt versions")
@click.option(
    "--evaluators", "-e", multiple=True, default=["grounding", "task_completion"], help="Evaluators"
)
@click.option("--dataset-version-id", help="Dataset version ID (overrides experiment default)")
@click.option("--baseline-variant", help="Baseline variant name")
@click.option("--thresholds-file", type=click.Path(exists=True), help="Regression thresholds file")
@click.option("--confidence", default=0.95, help="Confidence level for CI")
@click.option("--wait/--no-wait", default=True, help="Wait for completion")
@click.option("--poll-interval", default=5, help="Poll interval in seconds")
@click.pass_context
def experiment_run(
    ctx: click.Context,
    experiment_id: str,
    variant_config: tuple[str, ...],
    variant_name: tuple[str, ...],
    variant_model: tuple[str, ...],
    variant_prompt_version: tuple[str, ...],
    evaluators: tuple[str, ...],
    dataset_version_id: str | None,
    baseline_variant: str | None,
    thresholds_file: str | None,
    confidence: float,
    wait: bool,
    poll_interval: int,
) -> None:
    """Run an experiment with multiple variants."""
    config: CLIConfig = ctx.obj["config"]

    # Build variant configs
    variants = []

    if variant_config:
        # Load from config files
        for vc in variant_config:
            path = Path(vc)
            with open(path) as f:
                if path.suffix in (".yaml", ".yml"):
                    import yaml

                    variants.append(yaml.safe_load(f) or {})
                elif path.suffix == ".json":
                    import json

                    variants.append(json.load(f))
    elif variant_name:
        # Build from CLI args
        for i, name in enumerate(variant_name):
            variant = {"variant_name": name}
            if i < len(variant_model):
                variant["model"] = variant_model[i]
            if i < len(variant_prompt_version):
                variant["prompt_version_id"] = variant_prompt_version[i]
            variant["evaluator_types"] = list(evaluators)
            variants.append(variant)
    else:
        console.print("[red]Error: Must provide --variant-config or --variant-name[/red]")
        sys.exit(1)

    # Load thresholds if provided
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
        "variant_configs": variants,
        "execution_mode": "inline" if wait else "queued",
        "baseline_variant_name": baseline_variant,
        "thresholds": thresholds,
        "confidence_level": confidence,
    }

    if dataset_version_id:
        payload["dataset_version_id"] = dataset_version_id

    with _get_client(config) as client:
        try:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task("Starting experiment...", total=None)

                response = client.post(
                    f"/api/v1/experiments/{experiment_id}/run",
                    json=payload,
                )
                response.raise_for_status()
                result = response.json()

                progress.update(
                    task, description=f"Experiment started: {result.get('experiment_id')}"
                )

                if wait and result.get("variant_runs"):
                    # Poll for completion
                    variant_runs = result["variant_runs"]
                    pending = [r for r in variant_runs if r.get("status") in ("queued", "running")]

                    import time

                    while pending:
                        time.sleep(poll_interval)
                        # Check status of pending runs
                        for vr in pending:
                            resp = client.get(f"/api/v1/experiments/runs/{vr['experiment_run_id']}")
                            resp.raise_for_status()
                            vr.update(resp.json())

                        pending = [
                            r for r in variant_runs if r.get("status") in ("queued", "running")
                        ]
                        progress.update(
                            task,
                            description=(
                                f"Running... {len(variant_runs) - len(pending)}"
                                f"/{len(variant_runs)} completed"
                            ),
                        )

                    progress.update(task, description="All variants completed")

                    # Get comparison if available
                    if baseline_variant or (variants and len(variants) > 1):
                        base = baseline_variant or variants[0].get("variant_name", "baseline")
                        comp_resp = client.get(
                            f"/api/v1/experiments/{experiment_id}/compare",
                            params={"baseline_variant": base, "confidence_level": confidence},
                        )
                        if comp_resp.status_code == 200:
                            result["comparison"] = comp_resp.json()

                _output_results(config, result, "Experiment Result")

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
    """List experiment runs."""
    config: CLIConfig = ctx.obj["config"]

    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/experiments/{experiment_id}/runs")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Runs for experiment {experiment_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@experiment_group.command(name="compare")
@click.argument("experiment_id")
@click.option("--baseline-variant", help="Baseline variant name")
@click.option("--thresholds-file", type=click.Path(exists=True), help="Regression thresholds file")
@click.option("--confidence", default=0.95, help="Confidence level")
@click.pass_context
def experiment_compare(
    ctx: click.Context,
    experiment_id: str,
    baseline_variant: str | None,
    thresholds_file: str | None,
    confidence: float,
) -> None:
    """Compare experiment variants."""
    config: CLIConfig = ctx.obj["config"]

    params = {"confidence_level": confidence}
    if baseline_variant:
        params["baseline_variant"] = baseline_variant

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
        params["thresholds"] = json.dumps(thresholds)

    with _get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/experiments/{experiment_id}/compare",
                params=params,
            )
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Experiment Comparison: {experiment_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
