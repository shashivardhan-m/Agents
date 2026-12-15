"""Shared HTTP client and output helpers for the Agent Reliability Platform CLI."""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import httpx
from rich.console import Console
from rich.table import Table

from app.cli.config import CLIConfig

console = Console()


def require_project_id(config: CLIConfig, project_id: str | None = None) -> str:
    """Resolve project ID from option, CLI config, or ARP_PROJECT_ID, exiting 1 if absent."""
    pid = project_id or config.project_id or os.getenv("ARP_PROJECT_ID")
    if not pid:
        console.print("[red]Error: Project ID is required (--project-id or ARP_PROJECT_ID).[/red]")
        sys.exit(1)
    return str(pid)


def get_client(config: CLIConfig) -> httpx.Client:
    """Build an authenticated synchronous HTTPX client for the API server."""
    headers: dict[str, str] = {}
    token = (
        config.access_token
        or os.getenv("ARP_ACCESS_TOKEN")
        or config.api_key
        or os.getenv("ARP_API_KEY")
    )
    if token:
        if token.startswith("arp_"):
            headers["X-API-Key"] = token
        else:
            headers["Authorization"] = f"Bearer {token}"
    if config.org_id:
        headers["X-Organization-ID"] = config.org_id
    if config.project_id:
        headers["X-Project-ID"] = config.project_id

    return httpx.Client(
        base_url=config.api_url.rstrip("/"),
        headers=headers,
        timeout=config.timeout,
    )


def output_results(config: CLIConfig, data: Any, title: str | None = None) -> None:
    """Render structured CLI output in table, JSON, or YAML format."""
    if config.output_format == "json":
        console.print_json(json.dumps(data, indent=2, default=str))
        return
    if config.output_format == "yaml":
        import yaml

        console.print(yaml.safe_dump(data, default_flow_style=False))
        return

    if title:
        console.print(f"[bold]{title}[/bold]")
    if isinstance(data, list):
        if not data:
            console.print("No results")
            return
        table = Table()
        for key in data[0].keys():
            table.add_column(str(key))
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
