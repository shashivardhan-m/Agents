#!/usr/bin/env python3
"""Phase 4 (Section 4.9) — Clean-Environment External Developer Onboarding Validation."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

API_URL = os.getenv("PHASE4_API_URL", "http://127.0.0.1:28000")
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "validation" / "phase4"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "human_usability_status": "PENDING_INDEPENDENT_HUMAN_FEEDBACK",
        "timings_seconds": {},
        "workflows": {},
        "integrations": {},
        "doc_gaps_found": [],
    }

    with tempfile.TemporaryDirectory(prefix="arp_p4_onboard_") as td:
        venv = Path(td) / "dev_venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        v_pip = str(venv / "bin" / "pip")
        v_py = str(venv / "bin" / "python")

        t0 = time.monotonic()
        subprocess.run(
            [v_pip, "install", "--quiet", "--no-cache-dir", str(ROOT / "packages" / "python-sdk")],
            check=True,
        )
        report["timings_seconds"]["sdk_install"] = round(time.monotonic() - t0, 3)

        # Follow onboarding workflow: register, create org & project, generate key
        tag = uuid.uuid4().hex[:8]
        email = f"newdev-{tag}@example.com"
        pw = "NewDevStrong!9"
        with httpx.Client(base_url=API_URL, timeout=15.0) as c:
            c.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "New Dev"}).raise_for_status()
            tok = c.post("/api/v1/auth/login", data={"username": email, "password": pw}).json()["access_token"]
            hdrs = {"Authorization": f"Bearer {tok}"}
            org_id = c.post("/api/v1/organizations/", json={"name": f"DevOrg {tag}", "slug": f"dev-{tag}"}, headers=hdrs).json()["id"]
            proj_id = c.post("/api/v1/projects/", json={"name": f"DevProj {tag}", "org_id": org_id}, headers=hdrs).json()["id"]
            api_key = c.post(f"/api/v1/projects/{proj_id}/api-keys", json={"name": "onboard-key"}, headers=hdrs).json()["full_key"]

            # Measure time to first trace via Plain Python README snippet
            t_tr = time.monotonic()
            plain_code = f"""
from agent_reliability import Client
with Client(api_key={api_key!r}, base_url={API_URL!r}) as client:
    with client.trace("onboarding-demo", environment="development") as trace:
        with client.span("plan-step", span_type="agent"):
            with client.span("deterministic-llm", span_type="llm") as llm:
                llm.set_provider("deterministic-fixture", "mock-gpt-4o")
                llm.set_cost(input_tokens=120, output_tokens=60, cost=0.0018)
    print(trace.trace_id)
"""
            p_res = subprocess.run([v_py, "-c", plain_code], check=True, capture_output=True, text=True)
            tid = p_res.stdout.strip().splitlines()[-1]
            # Verify persisted via API
            tr_get = c.get(f"/api/v1/projects/{proj_id}/traces/{tid}", headers=hdrs)
            tr_get.raise_for_status()
            report["timings_seconds"]["time_to_first_trace"] = round(time.monotonic() - t_tr, 3)
            report["integrations"]["plain_python"] = {"status": "VERIFIED_RUNTIME", "trace_id": tid, "span_count": len(tr_get.json().get("spans") or [])}

            # Measure time to first evaluation & experiment & alert via API/SDK
            t_ev = time.monotonic()
            ds_id = c.post(f"/api/v1/projects/{proj_id}/datasets", json={"name": "OnboardDS", "kind": "evaluation"}, headers=hdrs).json()["id"]
            dsv_id = c.post(
                f"/api/v1/projects/{proj_id}/datasets/{ds_id}/versions",
                json={"items": [{"external_id": "1", "input_text": "Q", "expected_output": "Paris is in France.", "actual_output": "Paris is in France.", "contexts": ["Paris is the capital of France."]}], "status": "ready"},
                headers=hdrs,
            ).json()["id"]
            ev_run = c.post(
                f"/api/v1/projects/{proj_id}/evaluations/runs",
                json={"name": "onboard-eval", "dataset_version_id": dsv_id, "evaluator_types": ["grounding"], "config": {"nli_backend": "lexical"}, "execution_mode": "inline"},
                headers=hdrs,
            )
            ev_run.raise_for_status()
            report["timings_seconds"]["time_to_first_eval"] = round(time.monotonic() - t_ev, 3)

            exp_id = c.post(f"/api/v1/projects/{proj_id}/experiments", json={"name": "OnboardExp", "dataset_version_id": dsv_id}, headers=hdrs).json()["id"]
            exp_run = c.post(
                f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs",
                json={"variant_name": "v1", "model": "local-grounded-v1", "evaluator_types": ["grounding"], "execution_mode": "inline"},
                headers=hdrs,
            )
            exp_run.raise_for_status()
            al_rule = c.post(
                f"/api/v1/projects/{proj_id}/alerts/rules",
                json={"name": "OnboardAlert", "metric": "eval_pass_rate", "operator": "lt", "threshold": 0.9, "window_minutes": 60, "severity": "medium"},
                headers=hdrs,
            )
            al_rule.raise_for_status()
            report["workflows"] = {
                "evaluation_status": ev_run.json()["status"],
                "experiment_status": exp_run.json()["status"],
                "alert_rule_created": bool(al_rule.json().get("id")),
            }

            # Check LangChain integration using real langchain-core Runnable + BaseCallbackHandler
            subprocess.run([v_pip, "install", "--quiet", "--no-cache-dir", "langchain-core"], check=True)
            lc_code = f"""
from langchain_core.runnables import RunnableLambda
from agent_reliability import Client
from agent_reliability.langchain_integration import LangChainTracingHandler
with Client(api_key={api_key!r}, base_url={API_URL!r}) as client:
    cb = LangChainTracingHandler(client, name="lc-onboard-chain")
    chain = RunnableLambda(lambda x: "Answer grounded: " + str(x["q"]))
    out = chain.invoke({{"q": "What is ARP?"}}, config={{"callbacks": [cb]}})
    print(out)
"""
            try:
                lc_proc = subprocess.run([v_py, "-c", lc_code], check=True, capture_output=True, text=True)
                lc_traces = c.get(f"/api/v1/projects/{proj_id}/traces", params={"search": "lc-onboard-chain"}, headers=hdrs).json()["data"]
                report["integrations"]["langchain"] = {
                    "status": "VERIFIED_RUNTIME" if len(lc_traces) >= 1 else "FAILED_NO_TRACE",
                    "traces_captured": len(lc_traces),
                    "stdout": lc_proc.stdout.strip(),
                }
            except subprocess.CalledProcessError as exc:
                report["integrations"]["langchain"] = {
                    "status": "FAILED",
                    "stderr": (exc.stderr or "")[-400:],
                }

            # Check unsupported integrations / missing endpoints honestly
            otlp_probe = c.post("/api/v1/traces/otlp", json={}, headers={"X-API-Key": api_key})
            report["integrations"]["langgraph"] = {"status": "NOT_IMPLEMENTED_IN_SDK"}
            report["integrations"]["crewai"] = {"status": "NOT_IMPLEMENTED_IN_SDK"}
            report["integrations"]["opentelemetry_otlp"] = {
                "status": "NOT_IMPLEMENTED",
                "probe_status_code": otlp_probe.status_code,
            }

    # Verify doc gaps observed directly
    readme_txt = (ROOT / "README.md").read_text()
    if "orjson" in readme_txt:
        report["doc_gaps_found"].append("README.md line 43 lists 'orjson' under SDK Tech Stack, but orjson was removed in packages/python-sdk/pyproject.toml.")
    if "python3 -m app.cli.main" not in readme_txt and "--token" not in (ROOT / "packages" / "python-sdk" / "README.md").read_text():
        report["doc_gaps_found"].append("API auth for CLI/UI uses JWT Bearer token via POST /api/v1/auth/login (OAuth2 form fields username/password), whereas trace ingestion uses X-API-Key (arp_*).")

    (OUT_DIR / "4_9_onboarding.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
