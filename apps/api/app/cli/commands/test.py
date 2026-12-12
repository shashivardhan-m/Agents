"""Test command for running test suites with JUnit XML output."""

from __future__ import annotations

import json
import sys
import time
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


def _generate_junit_xml(test_results: dict[str, Any], output_path: Path) -> None:
    """Generate JUnit XML from test results."""
    import xml.etree.ElementTree as ET
    from datetime import datetime
    
    testsuite = ET.Element("testsuite")
    testsuite.set("name", "arp-test-suite")
    testsuite.set("timestamp", datetime.utcnow().isoformat() + "Z")
    
    tests = test_results.get("tests", [])
    testsuite.set("tests", str(len(tests)))
    
    failures = sum(1 for t in tests if t.get("status") == "failed")
    errors = sum(1 for t in tests if t.get("status") == "error")
    testsuite.set("failures", str(failures))
    testsuite.set("errors", str(errors))
    testsuite.set("time", str(test_results.get("duration", 0)))
    
    for test in tests:
        testcase = ET.SubElement(testsuite, "testcase")
        testcase.set("name", test.get("name", "unknown"))
        testcase.set("classname", test.get("classname", "arp"))
        testcase.set("time", str(test.get("duration", 0)))
        
        if test.get("status") == "failed":
            failure = ET.SubElement(testcase, "failure")
            failure.set("message", test.get("message", "Test failed"))
            failure.text = test.get("details", "")
        elif test.get("status") == "error":
            error = ET.SubElement(testcase, "error")
            error.set("message", test.get("message", "Test error"))
            error.text = test.get("details", "")
        elif test.get("status") == "skipped":
            skipped = ET.SubElement(testcase, "skipped")
            skipped.set("message", test.get("message", "Test skipped"))
    
    tree = ET.ElementTree(testsuite)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)


@click.group(name="test")
def test_group() -> None:
    """Run test suites and generate reports."""
    pass


@test_group.command(name="run")
@click.option("--suite", "suite_name", help="Test suite name")
@click.option("--config-file", type=click.Path(exists=True), help="Test config file")
@click.option("--eval-run-id", help="Evaluation run ID to test against")
@click.option("--experiment-id", help="Experiment ID to test")
@click.option("--thresholds-file", type=click.Path(exists=True), help="Pass/fail thresholds")
@click.option("--junit-output", type=click.Path(), help="JUnit XML output file")
@click.option("--fail-on-regression", is_flag=True, help="Exit with error on regression")
@click.option("--wait/--no-wait", default=True)
@click.pass_context
def test_run(
    ctx: click.Context,
    suite_name: str | None,
    config_file: str | None,
    eval_run_id: str | None,
    experiment_id: str | None,
    thresholds_file: str | None,
    junit_output: str | None,
    fail_on_regression: bool,
    wait: bool,
) -> None:
    """Run a test suite."""
    config: CLIConfig = ctx.obj["config"]
    
    test_config = {}
    if config_file:
        path = Path(config_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml
                test_config = yaml.safe_load(f) or {}
            elif path.suffix == ".json":
                import json
                test_config = json.load(f)
    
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
        "suite_name": suite_name,
        "config": test_config,
        "eval_run_id": eval_run_id,
        "experiment_id": experiment_id,
        "thresholds": thresholds,
        "fail_on_regression": fail_on_regression,
        "execution_mode": "inline" if wait else "queued",
    }
    
    with _get_client(config) as client:
        try:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task("Running test suite...", total=None)
                
                response = client.post("/api/v1/tests/run", json=payload)
                response.raise_for_status()
                result = response.json()
                
                run_id = result.get("run_id") or result.get("id")
                progress.update(task, description=f"Test run started: {run_id}")
                
                if wait and result.get("status") == "queued":
                    import time
                    while True:
                        time.sleep(3)
                        resp = client.get(f"/api/v1/tests/runs/{run_id}")
                        resp.raise_for_status()
                        result = resp.json()
                        if result["status"] in ("succeeded", "failed"):
                            progress.update(task, description=f"Completed: {result['status']}")
                            break
                        progress.update(task, description=f"Status: {result['status']}")
                
                _output_results(config, result, "Test Run Result")
                
                # Generate JUnit XML if requested
                if junit_output and result.get("tests"):
                    out_path = Path(junit_output)
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    _generate_junit_xml(result, out_path)
                    console.print(f"[green]JUnit XML saved to {junit_output}[/green]")
                
                # Exit with error code if failed and fail-on-regression
                if fail_on_regression:
                    has_regression = result.get("has_regression", False)
                    has_failure = result.get("status") == "failed"
                    if has_regression or has_failure:
                        console.print("[red]Test failed or regression detected[/red]")
                        sys.exit(1)
                
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@test_group.command(name="list")
@click.option("--limit", default=20)
@click.option("--offset", default=0)
@click.pass_context
def test_list(ctx: click.Context, limit: int, offset: int) -> None:
    """List test runs."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/tests/runs", params={"limit": limit, "offset": offset})
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("items", []), "Test Runs")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)


@test_group.command(name="suites")
@click.pass_context
def test_suites(ctx: click.Context) -> None:
    """List available test suites."""
    config: CLIConfig = ctx.obj["config"]
    
    with _get_client(config) as client:
        try:
            response = client.get("/api/v1/tests/suites")
            response.raise_for_status()
            data = response.json()
            _output_results(config, data.get("suites", []), "Available Test Suites")
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)