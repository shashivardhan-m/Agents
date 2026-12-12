"""Dataset command for managing datasets."""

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


@click.group(name="dataset")
def dataset_group() -> None:
    """Manage datasets and versions."""
    pass


@dataset_group.command(name="create")
@click.option("--name", required=True, help="Dataset name")
@click.option("--description", help="Dataset description")
@click.option("--kind", default="evaluation", type=click.Choice(["evaluation", "regression", "golden", "custom"]))
@click.pass_context
def dataset_create(ctx: click.Context, name: str, description: str | None, kind: str) -> None:
    """Create a new dataset."""
    config: CLIConfig = ctx.obj["config"]
    
    payload = {"name": name, "description": description, "kind": kind}
    
    with _get_client(config) as client:
        try:
            response = client.post("/api/v1/datasets", json=payload)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, "Dataset Created")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="list")
@click.option("--limit", default=20)
@click.option("--offset", default=0)
@click.pass_context
def dataset_list(ctx: click.Context, limit: int, offset: int) -> None:
    """List datasets."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/datasets", params={"limit": limit, "offset": offset})
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Datasets")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="get")
@click.argument("dataset_id")
@click.pass_context
def dataset_get(ctx: click.Context, dataset_id: str) -> None:
    """Get dataset details."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/datasets/{dataset_id}")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Dataset: {dataset_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="versions")
@click.argument("dataset_id")
@click.pass_context
def dataset_versions(ctx: click.Context, dataset_id: str) -> None:
    """List dataset versions."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get(f"/api/v1/datasets/{dataset_id}/versions")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), f"Versions for dataset {dataset_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="import")
@click.argument("dataset_id")
@click.option("--file", "file_path", required=True, type=click.Path(exists=True), help="Input file (CSV/JSON/JSONL)")
@click.option("--format", "file_format", type=click.Choice(["csv", "json", "jsonl"]), help="File format (auto-detected from extension)")
@click.option("--external-id-field", default="external_id", help="Field name for external ID")
@click.option("--max-items", default=10000, help="Maximum items to import")
@click.option("--wait/--no-wait", default=True)
@click.pass_context
def dataset_import(
    ctx: click.Context,
    dataset_id: str,
    file_path: str,
    file_format: str | None,
    external_id_field: str,
    max_items: int,
    wait: bool,
) -> None:
    """Import items into a dataset version."""
    config: CLIConfig = ctx.obj["config"]
    
    path = Path(file_path)
    
    # Auto-detect format
    if not file_format:
        if path.suffix == ".csv":
            file_format = "csv"
        elif path.suffix == ".jsonl":
            file_format = "jsonl"
        elif path.suffix == ".json":
            file_format = "json"
        else:
            console.print("[red]Error: Could not detect format. Use --format option.[/red]")
            sys.exit(1)
    
    # Read file
    with open(path, "rb") as f:
        file_content = f.read()
    
    files = {"file": (path.name, file_content)}
    data = {
        "format": file_format,
        "external_id_field": external_id_field,
        "max_items": max_items,
    }
    
    with _get_client(config) as client:
        try:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task("Importing dataset...", total=None)
                
                response = client.post(
                    f"/api/v1/datasets/{dataset_id}/import",
                    files=files,
                    data=data,
                )
                response.raise_for_status()
                result = response.json()
                
                version_id = result.get("version_id")
                progress.update(task, description=f"Import completed: version {version_id}")
                
                if result.get("errors"):
                    console.print("[yellow]Import warnings:[/yellow]")
                    for err in result["errors"]:
                        console.print(f"  - {err}")
                
                _output_results(config, result, "Import Result")
                
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="export")
@click.argument("version_id")
@click.option("--format", "export_format", default="jsonl", type=click.Choice(["csv", "json", "jsonl"]))
@click.option("--output", "-o", type=click.Path(), help="Output file path")
@click.option("--limit", type=int, help="Limit number of items")
@click.pass_context
def dataset_export(
    ctx: click.Context,
    version_id: str,
    export_format: str,
    output: str | None,
    limit: int | None,
) -> None:
    """Export dataset version to file."""
    config: CLIConfig = ctx.obj["config"]
    
    params = {"format": export_format}
    if limit:
        params["limit"] = limit
    
    with _get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/datasets/versions/{version_id}/export",
                params=params,
            )
            response.raise_for_status()
            
            if output:
                out_path = Path(output)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(response.content)
                console.print(f"[green]Exported to {output}[/green]")
            else:
                # Print to stdout
                console.print(response.text)
                
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="items")
@click.argument("version_id")
@click.option("--limit", default=100)
@click.option("--offset", default=0)
@click.option("--query", help="Search query")
@click.option("--tags", multiple=True, help="Filter by tags")
@click.option("--has-expected", is_flag=True, help="Only items with expected output")
@click.option("--has-actual", is_flag=True, help="Only items with actual output")
@click.pass_context
def dataset_items(
    ctx: click.Context,
    version_id: str,
    limit: int,
    offset: int,
    query: str | None,
    tags: tuple[str, ...],
    has_expected: bool,
    has_actual: bool,
) -> None:
    """List dataset items."""
    config: CLIConfig = ctx.obj["config"]
    
    params = {"limit": limit, "offset": offset}
    if query:
        params["query"] = query
    if tags:
        params["tags"] = ",".join(tags)
    if has_expected:
        params["has_expected"] = "true"
    if has_actual:
        params["has_actual"] = "true"
    
    with _get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/datasets/versions/{version_id}/items",
                params=params,
            )
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), f"Items for version {version_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="verify")
@click.argument("version_id")
@click.pass_context
def dataset_verify(ctx: click.Context, version_id: str) -> None:
    """Verify dataset version content hash."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.post(f"/api/v1/datasets/versions/{version_id}/verify")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Verification Result for {version_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="diff")
@click.argument("version_a_id")
@click.argument("version_b_id")
@click.pass_context
def dataset_diff(ctx: click.Context, version_a_id: str, version_b_id: str) -> None:
    """Compare two dataset versions."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/datasets/versions/{version_a_id}/diff",
                params={"other_version_id": version_b_id},
            )
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, f"Diff: {version_a_id} vs {version_b_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="from-trace")
@click.option("--trace-id", required=True, help="Trace ID")
@click.option("--dataset-name", required=True, help="Name for new dataset")
@click.option("--dataset-description", help="Dataset description")
@click.option("--include-spans", multiple=True, help="Span types to include (llm, tool, retrieval, etc.)")
@click.pass_context
def dataset_from_trace(
    ctx: click.Context,
    trace_id: str,
    dataset_name: str,
    dataset_description: str | None,
    include_spans: tuple[str, ...],
) -> None:
    """Create dataset from trace."""
    config: CLIConfig = ctx.obj["config"]
    
    payload = {
        "trace_id": trace_id,
        "dataset_name": dataset_name,
        "dataset_description": dataset_description,
        "include_spans": list(include_spans) if include_spans else None,
    }
    
    with _get_client(config) as client:
        try:
            response = client.post("/api/v1/datasets/from-trace", json=payload)
            response.raise_for_status()
            data = response.json()
            _output_results(config, data, "Dataset Created from Trace")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)