"""Dataset command for managing evaluation datasets."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import click
import httpx

from app.cli.client import console, get_client, output_results, require_project_id
from app.cli.config import CLIConfig


@click.group(name="dataset")
def dataset_group() -> None:
    """Manage datasets and immutable versions."""


@dataset_group.command(name="create")
@click.option("--name", required=True, help="Dataset name")
@click.option("--description", help="Dataset description")
@click.option("--kind", default="evaluation", help="Dataset kind (evaluation, rag, agent)")
@click.pass_context
def dataset_create(ctx: click.Context, name: str, description: str | None, kind: str) -> None:
    """Create a new dataset in the active project."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)
    payload = {"name": name, "description": description, "kind": kind}

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/datasets",
                json=payload,
            )
            response.raise_for_status()
            output_results(config, response.json(), f"Dataset Created: {name}")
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
    """List datasets in the active project."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/projects/{project_id}/datasets",
                params={"limit": limit, "offset": offset},
            )
            response.raise_for_status()
            data = response.json()
            output_results(config, data.get("data", []), "Datasets")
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
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/datasets/{dataset_id}")
            response.raise_for_status()
            output_results(config, response.json(), f"Dataset: {dataset_id}")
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
    """List versions of a dataset."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(f"/api/v1/projects/{project_id}/datasets/{dataset_id}/versions")
            response.raise_for_status()
            output_results(config, response.json(), f"Versions for Dataset {dataset_id}")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


def _load_items_file(path: Path, external_id_field: str, max_items: int) -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    if path.suffix == ".jsonl":
        for line in path.read_text().splitlines():
            if line.strip():
                raw.append(json.loads(line))
    elif path.suffix == ".json":
        loaded = json.loads(path.read_text())
        raw = loaded if isinstance(loaded, list) else loaded.get("items", [])
    elif path.suffix == ".csv":
        with open(path, newline="") as f:
            raw = list(csv.DictReader(f))
    else:
        raise ValueError(f"Unsupported dataset format: {path.suffix}")

    items: list[dict[str, Any]] = []
    for row in raw[:max_items]:
        ext_val = row.get(external_id_field)
        in_val = (
            row.get("input_text") or row.get("input") or row.get("question") or row.get("premise")
        )
        exp_val = row.get("expected_output") or row.get("expected") or row.get("hypothesis")
        item: dict[str, Any] = {
            "external_id": str(ext_val) if ext_val is not None else None,
            "input_text": in_val,
            "expected_output": exp_val,
            "actual_output": row.get("actual_output") or row.get("output") or row.get("answer"),
            "context_text": row.get("context_text") or row.get("context"),
            "contexts": row.get("contexts"),
            "tags": row.get("tags"),
            "metadata": row.get("metadata")
            or {
                k: v
                for k, v in row.items()
                if k
                not in {
                    external_id_field,
                    "input_text",
                    "input",
                    "question",
                    "expected_output",
                    "expected",
                    "actual_output",
                    "output",
                    "context_text",
                    "context",
                    "contexts",
                    "tags",
                    "metadata",
                }
            },
        }
        items.append({k: v for k, v in item.items() if v is not None})
    return items


@dataset_group.command(name="import")
@click.argument("dataset_id")
@click.option("--file", "file_path", required=True, type=click.Path(exists=True))
@click.option("--external-id-field", default="external_id")
@click.option("--max-items", default=500, type=int)
@click.pass_context
def dataset_import(
    ctx: click.Context,
    dataset_id: str,
    file_path: str,
    external_id_field: str,
    max_items: int,
) -> None:
    """Import items from JSON/JSONL/CSV as a new immutable dataset version."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)
    items = _load_items_file(Path(file_path), external_id_field, max_items)

    with get_client(config) as client:
        try:
            response = client.post(
                f"/api/v1/projects/{project_id}/datasets/{dataset_id}/versions",
                json={"items": items, "status": "ready"},
            )
            response.raise_for_status()
            output_results(
                config, response.json(), f"Imported Dataset Version ({len(items)} items)"
            )
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@dataset_group.command(name="items")
@click.argument("dataset_id")
@click.argument("version_id")
@click.option("--limit", default=100)
@click.option("--offset", default=0)
@click.pass_context
def dataset_items(
    ctx: click.Context, dataset_id: str, version_id: str, limit: int, offset: int
) -> None:
    """List items inside a dataset version."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            response = client.get(
                f"/api/v1/projects/{project_id}/datasets/{dataset_id}/versions/{version_id}/items",
                params={"limit": limit, "offset": offset},
            )
            response.raise_for_status()
            output_results(config, response.json(), f"Dataset Items ({version_id})")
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
@click.pass_context
def dataset_from_trace(
    ctx: click.Context,
    trace_id: str,
    dataset_name: str,
    dataset_description: str | None,
) -> None:
    """Create a dataset and initial version from a persisted trace."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    with get_client(config) as client:
        try:
            trace_resp = client.get(f"/api/v1/traces/{trace_id}")
            trace_resp.raise_for_status()
            trace_data = trace_resp.json()
            spans = trace_data.get("spans") or []
            contexts: list[str] = []
            input_text = None
            actual_output = None
            for sp in spans:
                attrs = sp.get("attributes") or {}
                if input_text is None:
                    input_text = attrs.get("input") or attrs.get("prompt")
                out_val = attrs.get("output") or attrs.get("response") or attrs.get("completion")
                if out_val:
                    actual_output = out_val
                if attrs.get("context"):
                    contexts.append(str(attrs["context"]))
            ds_resp = client.post(
                f"/api/v1/projects/{project_id}/datasets",
                json={
                    "name": dataset_name,
                    "description": dataset_description,
                    "kind": "evaluation",
                },
            )
            ds_resp.raise_for_status()
            ds = ds_resp.json()
            ver_resp = client.post(
                f"/api/v1/projects/{project_id}/datasets/{ds['id']}/versions",
                json={
                    "items": [
                        {
                            "external_id": trace_id,
                            "input_text": input_text,
                            "actual_output": actual_output,
                            "contexts": contexts or None,
                            "metadata": {"source_trace_id": trace_id},
                        }
                    ],
                    "status": "ready",
                },
            )
            ver_resp.raise_for_status()
            output_results(
                config,
                {"dataset": ds, "version": ver_resp.json()},
                f"Created Dataset from Trace {trace_id}",
            )
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
