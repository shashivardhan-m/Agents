"""CI/CD test gate command for automated quality and regression assertions."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import click
import httpx

from app.cli.client import console, get_client, output_results, require_project_id
from app.cli.config import CLIConfig


def _generate_junit_xml(test_results: dict[str, Any], output_path: Path) -> None:
    """Write JUnit XML report compatible with CI test publishers."""
    tests = test_results.get("tests", [])
    failures = sum(1 for t in tests if t.get("status") == "failed")
    testsuite = ET.Element(
        "testsuite",
        name=test_results.get("suite", "arp-ci-gate"),
        tests=str(len(tests)),
        failures=str(failures),
        errors="0",
        time=str(test_results.get("duration_seconds", 0.0)),
    )
    for t in tests:
        tc = ET.SubElement(
            testsuite,
            "testcase",
            name=str(t.get("name", "gate")),
            classname="arp.ci",
            time="0.0",
        )
        if t.get("status") == "failed":
            fail = ET.SubElement(tc, "failure", message=str(t.get("message", "Gate failed")))
            fail.text = str(t.get("details", ""))
    ET.ElementTree(testsuite).write(output_path, encoding="utf-8", xml_declaration=True)


@click.group(name="test")
def test_group() -> None:
    """CI/CD evaluation and regression quality gates."""


@test_group.command(name="run")
@click.option("--eval-run-id", help="Evaluation run ID to validate against thresholds")
@click.option("--baseline-eval-run-id", help="Baseline evaluation run ID for regression check")
@click.option("--candidate-eval-run-id", help="Candidate evaluation run ID for regression check")
@click.option("--thresholds-file", type=click.Path(exists=True), help="JSON/YAML gate thresholds")
@click.option("--junit-output", type=click.Path(), help="Optional JUnit XML report output path")
@click.option(
    "--fail-on-regression",
    is_flag=True,
    default=True,
    help="Exit 1 on regression or threshold failure",
)
@click.pass_context
def test_run(
    ctx: click.Context,
    eval_run_id: str | None,
    baseline_eval_run_id: str | None,
    candidate_eval_run_id: str | None,
    thresholds_file: str | None,
    junit_output: str | None,
    fail_on_regression: bool,
) -> None:
    """Validate an evaluation run or regression pair against CI thresholds."""
    config: CLIConfig = ctx.obj["config"]
    project_id = require_project_id(config)

    thresholds: dict[str, Any] = {}
    if thresholds_file:
        path = Path(thresholds_file)
        with open(path) as f:
            if path.suffix in (".yaml", ".yml"):
                import yaml

                thresholds = yaml.safe_load(f) or {}
            else:
                thresholds = json.load(f)

    checks: list[dict[str, Any]] = []
    overall_passed = True

    with get_client(config) as client:
        try:
            if eval_run_id:
                resp = client.get(f"/api/v1/projects/{project_id}/evaluations/runs/{eval_run_id}")
                resp.raise_for_status()
                run = resp.json()
                status_ok = run.get("status") == "succeeded"
                checks.append(
                    {
                        "name": f"eval_run_status:{eval_run_id}",
                        "status": "passed" if status_ok else "failed",
                        "message": f"status={run.get('status')}",
                    }
                )
                if not status_ok:
                    overall_passed = False

                agg = run.get("aggregate_metrics") or {}
                min_score = thresholds.get("min_mean_score")
                min_pass_rate = thresholds.get("min_pass_rate")
                for ev_name, metrics in agg.items():
                    if min_score is not None and metrics.get("mean_score") is not None:
                        ok = float(metrics["mean_score"]) >= float(min_score)
                        checks.append(
                            {
                                "name": f"{ev_name}:min_mean_score",
                                "status": "passed" if ok else "failed",
                                "message": f"{metrics['mean_score']} >= {min_score}",
                            }
                        )
                        if not ok:
                            overall_passed = False
                    if min_pass_rate is not None and metrics.get("pass_rate") is not None:
                        ok = float(metrics["pass_rate"]) >= float(min_pass_rate)
                        checks.append(
                            {
                                "name": f"{ev_name}:min_pass_rate",
                                "status": "passed" if ok else "failed",
                                "message": f"{metrics['pass_rate']} >= {min_pass_rate}",
                            }
                        )
                        if not ok:
                            overall_passed = False

            if baseline_eval_run_id and candidate_eval_run_id:
                comp_resp = client.post(
                    f"/api/v1/projects/{project_id}/experiments/regressions/compare",
                    json={
                        "baseline_eval_run_id": baseline_eval_run_id,
                        "candidate_eval_run_id": candidate_eval_run_id,
                        "thresholds": thresholds or None,
                    },
                )
                comp_resp.raise_for_status()
                comp = comp_resp.json()
                reg_ok = comp.get("verdict") != "regression"
                checks.append(
                    {
                        "name": "regression_comparison",
                        "status": "passed" if reg_ok else "failed",
                        "message": f"verdict={comp.get('verdict')}",
                        "details": json.dumps(comp.get("regressions") or []),
                    }
                )
                if not reg_ok and fail_on_regression:
                    overall_passed = False

            if not checks:
                console.print(
                    "[red]Error: Provide --eval-run-id or "
                    "--baseline-eval-run-id + --candidate-eval-run-id.[/red]"
                )
                sys.exit(1)

            summary = {
                "passed": overall_passed,
                "checks": checks,
            }
            output_results(config, summary, "CI Gate Results")
            if junit_output:
                _generate_junit_xml({"tests": checks}, Path(junit_output))
            if not overall_passed:
                sys.exit(1)
        except httpx.HTTPStatusError as e:
            console.print(f"[red]Error: {e.response.status_code} - {e.response.text}[/red]")
            sys.exit(1)
        except httpx.RequestError as e:
            console.print(f"[red]Connection error: {e}[/red]")
            sys.exit(1)
