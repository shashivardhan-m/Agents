"""Evaluate command for running evaluations."""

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
            # Add columns from first item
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


@click.group(name="evaluate")
def evaluate_group() -> None:
    """Run evaluations on datasets, traces, or inline inputs."""
    pass


@evaluate_group.command(name="run")
@click.option("--dataset-version-id", help="Dataset version ID to evaluate")
@click.option("--trace-id", help="Trace ID to evaluate")
@click.option("--evaluators", "-e", multiple=True, default=["grounding", "task_completion"], help="Evaluators to run")
@click.option("--name", help="Evaluation run name")
@click.option("--config-file", type=click.Path(exists=True), help="YAML/JSON config file for evaluators")
@click.option("--inline-file", type=click.Path(exists=True), help="JSON/JSONL file with inline inputs")
@click.option("--wait/--no-wait", default=True, help="Wait for completion")
@click.option("--poll-interval", default=2, help="Poll interval in seconds")
@click.pass_context
def evaluate_run(
    ctx: click.Context,
    dataset_version_id: str | None,
    trace_id: str | None,
    evaluators: tuple[str, ...],
    name: str | None,
    config_file: str | None,
    inline_file: str | None,
    wait: bool,
    poll_interval: int,
) -> None:
    """Run an evaluation."""
    config: CLIConfig = ctx.obj["config"]
    
    if not dataset_version_id and not trace_id and not inline_file:
        console.print("[red]Error: Must provide --dataset-version-id, --trace-id, or --inline-file[/red]")
        sys.exit(1)
    
    # Load config file if provided
    eval_config = {}
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml
                eval_config = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                import json
                eval_config = json.load(f)
    
    # Load inline inputs if provided
    inline_inputs = []
    if inline_file:
        path = Path(inline_file)
        with open(path) as f:
            if path.suffix == ".jsonl":
                import json
                for line in f:
                    line = line.strip()
                    if line:
                        inline_inputs.append(json.loads(line))
            elif path.suffix == ".json":
                import json
                data = json.load(f)
                if isinstance(data, list):
                    inline_inputs = data
                else:
                    inline_inputs = [data]
    
    # Build request
    payload = {
        "dataset_version_id": dataset_version_id,
        "trace_id": trace_id,
        "evaluator_types": list(evaluators),
        "name": name,
        "config": eval_config,
        "inline_inputs": inline_inputs if inline_inputs else None,
        "execution_mode": "inline" if wait else "queued",
    }
    
    with _get_client(config) as client:
        try:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task("Creating evaluation run...", total=None)
                
                response = client.post("/api/v1/eval/runs", json=payload)
                response.raise_for_status()
                run = response.json()
                
                run_id = run["id"]
                progress.update(task, description=f"Run created: {run_id}")
                
                if wait and run.get("status") == "queued":
                    progress.update(task, description="Waiting for completion...")
                    import time
                    while True:
                        time.sleep(poll_interval)
                        resp = client.get(f"/api/v1/eval/runs/{run_id}")
                        resp.raise_for_status()
                        run = resp.json()
                        if run["status"] in ("succeeded", "failed"):
                            progress.update(task, description=f"Completed: {run['status']}")
                            break
                        progress.update(task, description=f"Status: {run['status']}")
                
                _output_results(config, run, "Evaluation Run Result")
                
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
    """List evaluation runs."""
    config: CLIConfig = ctx.obj["config"]
    
    params = {"limit": limit, "offset": offset}
    if status:
        params["status"] = status
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/eval/runs", params=params)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Evaluation Runs")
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
    
    params = {"include_results": include_results}
    
    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/eval/runs/{run_id}", params=params)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Evaluation Run: {run_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@evaluate_group.command(name="results")
@click.argument("run_id")
@click.option("--evaluator-type", help="Filter by evaluator type")
@click.option("--limit", default=100, help="Maximum results")
@click.option("--offset", default=0, help="Offset")
@click.pass_context
def evaluate_results(ctx: click.Context, run_id: str, evaluator_type: str | None, limit: int, offset: int) -> None:
    """Get evaluation results for a run."""
    config: CLIConfig = ctx.obj["config"]
    
    params = {"limit": limit, "offset": offset}
    if evaluator_type:
        params["evaluator_type"] = evaluator_type
    
    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/eval/runs/{run_id}/results", params=params)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), f"Results for run {run_id}")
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
def evaluate_grounding(ctx: click.Context, dataset_version_id: str, evaluators: tuple[str, ...], name: str | None, wait: bool) -> None:
    """Run grounding/hallucination evaluation on a dataset."""
    config: CLIConfig = ctx.obj["config"]
    
    payload = {
        "dataset_version_id": dataset_version_id,
        "evaluator_types": list(evaluators),
        "name": name or f"Grounding evaluation on {dataset_version_id}",
        "execution_mode": "inline" if wait else "queued",
    }
    
    with _get_client(config) as client:
        try:
            response = client.post("/api/v1/eval/runs", json=payload)
            response.raise_for_status()
            run = response.json()
            
            if wait and run.get("status") == "queued":
                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    console=console,
                ) as progress:
                    task = progress.add_task("Running grounding evaluation...", total=None)
                    import time
                    while True:
                        time.sleep(2)
                        resp = client.get(f"/api/v1/eval/runs/{run['id']}")
                        resp.raise_for_status()
                        run = resp.json()
                        if run["status"] in ("succeeded", "failed"):
                            progress.update(task, description=f"Completed: {run['status']}")
                            break
            
            _output_results(config, run, "Grounding Evaluation Result")
            
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)