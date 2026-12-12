"""Benchmark command for running standard benchmarks."""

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


@click.group(name="benchmark")
def benchmark_group() -> None:
    """Run standard benchmarks."""
    pass


@benchmark_group.command(name="list")
@click.pass_context
def benchmark_list(ctx: click.Context) -> None:
    """List available benchmarks."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/benchmarks")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("benchmarks", []), "Available Benchmarks")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@benchmark_group.command(name="run")
@click.argument("benchmark_name")
@click.option("--config-file", type=click.Path(exists=True), help="Benchmark config file")
@click.option("--dataset-path", type=click.Path(exists=True), help="Custom dataset path")
@click.option("--evaluators", "-e", multiple=True, help="Evaluators to run")
@click.option("--limit", type=int, help="Limit number of examples")
@click.option("--output-file", type=click.Path(), help="Output results to file")
@click.option("--wait/--no-wait", default=True)
@click.pass_context
def benchmark_run(
    ctx: click.Context,
    benchmark_name: str,
    config_file: str | None,
    dataset_path: str | None,
    evaluators: tuple[str, ...],
    limit: int | None,
    output_file: str | None,
    wait: bool,
) -> None:
    """Run a benchmark."""
    config: CLIConfig = ctx.obj["config"]
    
    benchmark_config = {}
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml
                benchmark_config = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                import json
                benchmark_config = json.load(f)
    
    payload = {
        "benchmark_name": benchmark_name,
        "config": benchmark_config,
        "dataset_path": dataset_path,
        "evaluators": list(evaluators) if evaluators else None,
        "limit": limit,
        "execution_mode": "inline" if wait else "queued",
    }
    
    with _get_client(config) as client:
        try:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task(f"Running benchmark {benchmark_name}...", total=None)
                
                response = client.post("/api/v1/benchmarks/run", json=payload)
                response.raise_for_status()
                result = response.json()
                
                run_id = result.get("run_id") or result.get("id")
                progress.update(task, description=f"Benchmark started: {run_id}")
                
                if wait and result.get("status") == "queued":
                    import time
                    while True:
                        time.sleep(5)
                        resp = client.get(f"/api/v1/benchmarks/runs/{run_id}")
                        resp.raise_for_status()
                        result = resp.json()
                        if result["status"] in ("succeeded", "failed"):
                            progress.update(task, description=f"Completed: {result['status']}")
                            break
                        progress.update(task, description=f"Status: {result['status']}")
                
                _output_results(config, result, f"Benchmark Result: {benchmark_name}")
                
                if output_file:
                    out_path = Path(output_file)
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(out_path, "w") as f:
                        if out_path.suffix in (".yaml", ".yml"):
                            import yaml
                            yaml.safe_dump(result, f, default_flow_style=False)
                        else:
                            json.dump(result, f, indent=2, default=str)
                    console.print(f"[green]Results saved to {output_file}[/green]")
                
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@benchmark_group.command(name="runs")
@click.option("--benchmark-name", help="Filter by benchmark name")
@click.option("--limit", default=20)
@click.option("--offset", default=0)
@click.pass_context
def benchmark_runs(ctx: click.Context, benchmark_name: str | None, limit: int, offset: int) -> None:
    """List benchmark runs."""
    config: CLIConfig = ctx.obj["config"]
    
    params = {"limit": limit, "offset": offset}
    if benchmark_name:
        params["benchmark_name"] = benchmark_name
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/benchmarks/runs", params=params)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Benchmark Runs")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)