#!/usr/bin/env python3
"""Phase 4 (Section 4.5) — Controlled Reliability & Failure Injection against isolated arp_phase4 stack."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.evaluation.experiment_executor import execute_active_experiment_inputs
from app.evaluation.core import EvalInput
from app.evaluation.neural_nli import DEFAULT_REVISION, NeuralNLIConfig, NeuralNLIEngine
from app.models import (
    AlertIncident,
    AlertRule,
    BackgroundJob,
    EvalResult,
    EvalRun,
    JobAttempt,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
)
from app.services.alerts import should_fire
from app.services.notifications import (
    EmailConfig,
    NotificationPayload,
    NotificationService,
    WebhookAuthType,
    WebhookConfig,
)
from app.workers.executor import JobExecutor

API_URL = os.getenv("PHASE4_API_URL", "http://127.0.0.1:28000")
WEB_URL = os.getenv("PHASE4_WEB_URL", "http://127.0.0.1:23000")
PG_USER = os.getenv("PHASE4_PG_USER", "arp_user")
PG_DB = os.getenv("PHASE4_PG_DB", "arp_db_p4")
SYNC_DB_URL = os.getenv(
    "PHASE4_SYNC_DB_URL",
    f"postgresql+psycopg://{PG_USER}:arp_p4_secret_pass_123@127.0.0.1:25432/{PG_DB}",
)
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "validation" / "phase4"


def _docker(cmd: list[str]) -> str:
    return subprocess.run(["docker", *cmd], check=True, capture_output=True, text=True).stdout.strip()


def _wait_http(url: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=3.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1.0)
    raise TimeoutError(f"Service at {url} did not recover within {timeout_s}s")


def _pg_counts() -> dict[str, int]:
    sql = (
        "SELECT json_build_object("
        "'traces', (SELECT count(*) FROM traces),"
        "'spans', (SELECT count(*) FROM spans),"
        "'eval_runs', (SELECT count(*) FROM eval_runs),"
        "'eval_results', (SELECT count(*) FROM eval_results),"
        "'background_jobs', (SELECT count(*) FROM background_jobs),"
        "'alert_incidents', (SELECT count(*) FROM alert_incidents)"
        ");"
    )
    out = _docker(["exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", PG_DB, "-t", "-A", "-c", sql])
    return json.loads(out)


def _setup_tenant(client: httpx.Client) -> tuple[dict[str, str], str, str, str, str]:
    tag = uuid.uuid4().hex[:8]
    email = f"p4-rel-{tag}@example.com"
    pw = "RelStrongPass!9"
    client.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "Rel User"}).raise_for_status()
    tok = client.post("/api/v1/auth/login", data={"username": email, "password": pw}).json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}
    org_id = client.post("/api/v1/organizations/", json={"name": f"RelOrg {tag}", "slug": f"rel-{tag}"}, headers=hdrs).json()["id"]
    proj_id = client.post("/api/v1/projects/", json={"name": f"RelProj {tag}", "org_id": org_id}, headers=hdrs).json()["id"]
    full_key = client.post(f"/api/v1/projects/{proj_id}/api-keys", json={"name": "rel-key"}, headers=hdrs).json()["full_key"]
    ds_id = client.post(f"/api/v1/projects/{proj_id}/datasets", json={"name": "RelDS", "kind": "evaluation"}, headers=hdrs).json()["id"]
    dsv_id = client.post(
        f"/api/v1/projects/{proj_id}/datasets/{ds_id}/versions",
        json={
            "items": [
                {
                    "external_id": "rel-1",
                    "input_text": "Where are traces stored?",
                    "expected_output": "PostgreSQL.",
                    "actual_output": "Traces are stored in PostgreSQL.",
                    "contexts": ["Traces are stored in PostgreSQL."],
                }
            ],
            "status": "ready",
        },
        headers=hdrs,
    ).json()["id"]
    return hdrs, org_id, proj_id, full_key, dsv_id


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "infrastructure_failures": {},
        "job_processing_failures": {},
        "ai_specific_failures": {},
        "notification_failures": {},
    }
    report["db_counts_before"] = _pg_counts()

    with httpx.Client(base_url=API_URL, timeout=15.0) as client:
        hdrs, org_id, proj_id, api_key, dsv_id = _setup_tenant(client)

        # ---- 1. INFRASTRUCTURE FAILURES ----
        # 1a. Redis unavailable during ingestion & background processing
        _docker(["pause", "arp_p4_worker"])
        r_ev_pre = client.post(
            f"/api/v1/projects/{proj_id}/evaluations/runs",
            json={
                "name": "redis-outage-queued-eval",
                "dataset_version_id": dsv_id,
                "evaluator_types": ["grounding"],
                "config": {"nli_backend": "lexical"},
                "execution_mode": "queued",
            },
            headers=hdrs,
        )
        r_ev_pre.raise_for_status()
        queued_eval_id = r_ev_pre.json()["id"]

        _docker(["stop", "arp_p4_redis"])
        _docker(["unpause", "arp_p4_worker"])
        try:
            tr_id = str(uuid.uuid4())
            r_ing = client.post(
                "/api/v1/traces/",
                json={
                    "trace_id": tr_id,
                    "name": "redis_outage_trace",
                    "start_time": datetime.now(UTC).isoformat(),
                    "spans": [
                        {
                            "span_id": str(uuid.uuid4()),
                            "trace_id": tr_id,
                            "span_name": "step",
                            "span_type": "llm",
                            "status": "ended",
                            "start_time": datetime.now(UTC).isoformat(),
                        }
                    ],
                },
                headers={"X-API-Key": api_key},
            )
            r_ev_down = client.post(
                f"/api/v1/projects/{proj_id}/evaluations/runs",
                json={
                    "name": "redis-outage-failclosed-eval",
                    "dataset_version_id": dsv_id,
                    "evaluator_types": ["grounding"],
                    "config": {"nli_backend": "lexical"},
                    "execution_mode": "queued",
                },
                headers=hdrs,
            )
            assert r_ing.status_code == 201, r_ing.text
            assert r_ev_down.status_code == 503, r_ev_down.text
        finally:
            _docker(["start", "arp_p4_redis"])
            time.sleep(3.0)
            _docker(["restart", "arp_p4_dispatcher", "arp_p4_worker"])
            time.sleep(3.0)

        # Confirm trace survived Redis outage in PG and dispatcher+worker complete the queued eval once Redis returns!
        tr_persisted = client.get(f"/api/v1/projects/{proj_id}/traces/{tr_id}", headers=hdrs).status_code == 200
        recovered_eval = None
        for _ in range(30):
            r = client.get(f"/api/v1/projects/{proj_id}/evaluations/runs/{queued_eval_id}", headers=hdrs).json()
            if r["status"] in {"succeeded", "failed"}:
                recovered_eval = r
                break
            time.sleep(1.0)
        report["infrastructure_failures"]["redis_unavailable_ingestion_and_recovery"] = {
            "trace_ingest_status_without_redis": r_ing.status_code,
            "trace_persisted_in_pg": tr_persisted,
            "management_write_fail_closed_status_without_redis": r_ev_down.status_code,
            "prequeued_eval_status_after_redis_restart": recovered_eval["status"] if recovered_eval else "timeout",
            "passed": r_ing.status_code == 201 and tr_persisted and r_ev_down.status_code == 503 and recovered_eval is not None and recovered_eval["status"] == "succeeded",
        }

        # 1b. PostgreSQL unavailable during ingestion & evaluation, then recovery
        _docker(["stop", "arp_p4_postgres"])
        try:
            r_pg_down_trace = client.post(
                "/api/v1/traces/",
                json={
                    "trace_id": str(uuid.uuid4()),
                    "name": "pg_down",
                    "start_time": datetime.now(UTC).isoformat(),
                    "spans": [],
                },
                headers={"X-API-Key": api_key},
            )
            r_pg_down_eval = client.post(
                f"/api/v1/projects/{proj_id}/evaluations/runs",
                json={
                    "name": "pg-down-eval",
                    "dataset_version_id": dsv_id,
                    "evaluator_types": ["grounding"],
                    "execution_mode": "queued",
                },
                headers=hdrs,
            )
        finally:
            _docker(["start", "arp_p4_postgres"])
            _wait_http(f"{API_URL}/ready", timeout_s=45.0)
            _docker(["restart", "arp_p4_dispatcher", "arp_p4_worker", "arp_p4_beat"])
            time.sleep(5.0)
        r_pg_up_trace = client.post(
            "/api/v1/traces/",
            json={
                "trace_id": str(uuid.uuid4()),
                "name": "pg_recovered",
                "start_time": datetime.now(UTC).isoformat(),
                "spans": [],
            },
            headers={"X-API-Key": api_key},
        )
        report["infrastructure_failures"]["postgres_unavailable_and_recovery"] = {
            "ingest_status_during_outage": r_pg_down_trace.status_code,
            "eval_status_during_outage": r_pg_down_eval.status_code,
            "ingest_status_after_recovery": r_pg_up_trace.status_code,
            "passed": r_pg_down_trace.status_code >= 500 and r_pg_down_eval.status_code >= 500 and r_pg_up_trace.status_code == 201,
        }

        # 1c. Dispatcher, Worker, Beat, API, Web container termination/restart recovery
        _docker(["kill", "-s", "SIGKILL", "arp_p4_worker"])
        _docker(["kill", "-s", "SIGKILL", "arp_p4_dispatcher"])
        # Enqueue an eval run while worker & dispatcher are down
        ev_while_down = client.post(
            f"/api/v1/projects/{proj_id}/evaluations/runs",
            json={
                "name": "post-kill-recovery-eval",
                "dataset_version_id": dsv_id,
                "evaluator_types": ["grounding"],
                "config": {"nli_backend": "lexical"},
                "execution_mode": "queued",
            },
            headers=hdrs,
        ).json()
        _docker(["start", "arp_p4_dispatcher", "arp_p4_worker"])
        _docker(["restart", "arp_p4_beat", "arp_p4_api", "arp_p4_web"])
        _wait_http(f"{API_URL}/ready", timeout_s=45.0)
        _wait_http(f"{WEB_URL}/api/health", timeout_s=45.0)
        post_kill_status = None
        for _ in range(40):
            d = client.get(f"/api/v1/projects/{proj_id}/evaluations/runs/{ev_while_down['id']}", headers=hdrs).json()
            if d["status"] in {"succeeded", "failed"}:
                post_kill_status = d["status"]
                break
            time.sleep(1.0)
        report["infrastructure_failures"]["service_kill_and_restart_recovery"] = {
            "post_kill_eval_status": post_kill_status,
            "api_ready": True,
            "web_healthy": True,
            "passed": post_kill_status == "succeeded",
        }

        # 1d. DB connection exhaustion stress test (burst concurrent requests within pool limits)
        def _hit_ready(_):
            return httpx.get(f"{API_URL}/ready", timeout=10.0).status_code

        with ThreadPoolExecutor(max_workers=24) as pool:
            statuses = list(pool.map(_hit_ready, range(48)))
        report["infrastructure_failures"]["db_pool_burst_concurrency"] = {
            "requests": len(statuses),
            "http_200": sum(1 for s in statuses if s == 200),
            "errors": sum(1 for s in statuses if s != 200),
            "passed": all(s == 200 for s in statuses),
        }

    # ---- 2. JOB PROCESSING FAILURES (real PostgreSQL via host port 25432, using psycopg or docker exec psql / SQLAlchemy) ----
    # Run direct PG JobExecutor checks inside arp_p4_worker so we use the live worker PG driver cleanly!
    pg_job_script = """
import json, time, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app.core.database import get_sync_engine
from app.models import BackgroundJob, JobAttempt, JobStatus, EvalRun, DatasetVersion, EvalResult, Organization, Project
from app.workers.executor import JobExecutor

eng = get_sync_engine()
SessionLocal = sessionmaker(bind=eng, expire_on_commit=False)

out = {}
with SessionLocal() as db:
    proj = db.execute(select(Project).limit(1)).scalar_one()
    org_id, proj_id = proj.org_id, proj.id
    dsv = db.execute(select(DatasetVersion).where(DatasetVersion.item_count > 0).limit(1)).scalar_one()

    # Duplicate delivery & concurrent claim test
    ev1 = EvalRun(id=str(uuid.uuid4()), org_id=org_id, project_id=proj_id, name="dup-test", dataset_version_id=dsv.id, evaluator_types=["grounding"], config={"nli_backend": "lexical"}, status="queued")
    job1_id = str(uuid.uuid4())
    db.add(ev1)
    db.flush()
    db.add(BackgroundJob(id=job1_id, org_id=org_id, project_id=proj_id, job_type="eval.run", status=JobStatus.PENDING, idempotency_key=f"p4-dup:{job1_id}", job_metadata={"eval_run_id": ev1.id}))
    db.commit()

def _run_exec(_):
    return JobExecutor(SessionLocal, worker_id=f"p4-w-{uuid.uuid4().hex[:6]}").execute_job(job1_id)

with ThreadPoolExecutor(max_workers=2) as pool:
    c_res = list(pool.map(_run_exec, range(2)))
dup_res = JobExecutor(SessionLocal, worker_id="p4-w-dup").execute_job(job1_id)

with SessionLocal() as db:
    res_count = db.query(EvalResult).filter(EvalResult.eval_run_id == ev1.id).count()
out["concurrent_and_duplicate_delivery"] = {
    "concurrent_outcomes": [r["status"] for r in c_res],
    "duplicate_outcome": dup_res["status"],
    "eval_results_count": res_count,
    "passed": sorted([r["status"] for r in c_res]) in (["already_locked", "succeeded"], ["skipped_duplicate", "succeeded"]) and dup_res["status"] == "skipped_duplicate" and res_count == 1,
}

# Stale worker completion & expired lease recovery
with SessionLocal() as db:
    ev2 = EvalRun(id=str(uuid.uuid4()), org_id=org_id, project_id=proj_id, name="stale-test", dataset_version_id=dsv.id, evaluator_types=["grounding"], config={"nli_backend": "lexical"}, status="queued")
    job2_id = str(uuid.uuid4())
    db.add(ev2)
    db.flush()
    db.add(BackgroundJob(id=job2_id, org_id=org_id, project_id=proj_id, job_type="eval.run", status=JobStatus.RUNNING, idempotency_key=f"p4-stale:{job2_id}", locked_by="dead-worker:1", lease_expires_at=datetime.now(UTC) - timedelta(seconds=60), version=1, job_metadata={"eval_run_id": ev2.id}))
    db.commit()

def _hijack(jid, ver, tok):
    with SessionLocal() as s:
        j = s.execute(select(BackgroundJob).where(BackgroundJob.id == jid)).scalar_one()
        j.version = ver + 10
        j.locked_by = "newer-worker:99"
        s.commit()

stale_res = JobExecutor(SessionLocal, worker_id="p4-stale").execute_job(job2_id, on_after_claim=_hijack)
# Restore job2 back to expired RUNNING so recovery succeeds
with SessionLocal() as db:
    j2 = db.execute(select(BackgroundJob).where(BackgroundJob.id == job2_id)).scalar_one()
    j2.lease_expires_at = datetime.now(UTC) - timedelta(seconds=60)
    db.commit()
rec_res = JobExecutor(SessionLocal, worker_id="p4-recover").execute_job(job2_id)
out["expired_lease_and_stale_fencing"] = {
    "stale_outcome": stale_res["status"],
    "recovery_outcome": rec_res["status"],
    "passed": stale_res["status"] == "stale_owner" and rec_res["status"] == "succeeded",
}

# Invalid payload -> permanent dead letter
with SessionLocal() as db:
    job3_id = str(uuid.uuid4())
    db.add(BackgroundJob(id=job3_id, org_id=org_id, project_id=proj_id, job_type="eval.run", status=JobStatus.PENDING, idempotency_key=f"p4-bad:{job3_id}", job_metadata={"eval_run_id": "nonexistent-eval-id"}))
    db.commit()
bad_res = JobExecutor(SessionLocal, worker_id="p4-bad").execute_job(job3_id)
out["invalid_payload_dead_letter"] = {
    "outcome": bad_res["status"],
    "passed": bad_res["status"] == "dead_lettered",
}
print(json.dumps(out))
"""
    job_out = json.loads(
        _docker(["exec", "arp_p4_worker", "python", "-c", pg_job_script]).splitlines()[-1]
    )
    report["job_processing_failures"] = job_out

    # ---- 3. AI-SPECIFIC FAILURES ----
    # 3a. Local test HTTP server testing timeout, 429, 500, malformed JSON, truncated stream
    mode_box = {"mode": "timeout"}

    class _AIHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            m = mode_box["mode"]
            if m == "timeout":
                time.sleep(0.4)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
            elif m == "rate_limit":
                self.send_response(429)
                self.end_headers()
                self.wfile.write(b'{"error":"rate_limit_exceeded"}')
            elif m == "server_error":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error":"internal"}')
            elif m == "malformed":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"NOT_JSON{{{")
            elif m == "missing_usage":
                b = b'{"choices":[{"message":{"content":"Answer without usage field."}}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        def log_message(self, *args, **kwargs):
            return

    ai_srv = HTTPServer(("127.0.0.1", 0), _AIHandler)
    ai_port = ai_srv.server_address[1]
    threading.Thread(target=ai_srv.serve_forever, daemon=True).start()
    try:
        one_item = [EvalInput(dataset_item_id="ai-fail-1", input_text="Ping?", contexts=["Pong."])]
        for mname in ("timeout", "rate_limit", "server_error", "malformed", "missing_usage"):
            mode_box["mode"] = mname
            r_ai = execute_active_experiment_inputs(
                one_item,
                model="unknown-custom-model-v9" if mname == "missing_usage" else "gpt-4o-mini",
                prompt_template="{{input}}",
                config={
                    "provider": "openai_compatible",
                    "endpoint_url": f"http://127.0.0.1:{ai_port}/v1/chat/completions",
                    "timeout_seconds": 0.1 if mname == "timeout" else 2.0,
                    "max_retries": 1 if mname in {"rate_limit", "server_error"} else 0,
                },
            )
            gen = r_ai.inputs[0].metadata["_generation"]
            report["ai_specific_failures"][f"provider_{mname}"] = {
                "failed_examples": r_ai.summary["failed_examples"],
                "failure_reason": gen["failure_reason"],
                "unknown_pricing": gen["unknown_pricing"],
                "attempts": gen["attempts"],
                "passed": (
                    (gen["unknown_pricing"] is True and gen["failure_reason"] is None and gen["input_tokens"] > 0)
                    if mname == "missing_usage"
                    else (r_ai.summary["failed_examples"] == 1 and bool(gen["failure_reason"]))
                ),
            }
    finally:
        ai_srv.shutdown()
        ai_srv.server_close()

    # Neural load failure & timeout inside Docker worker
    worker_ai_out = json.loads(
        _docker([
            "exec",
            "arp_p4_worker",
            "python",
            "-c",
            (
                "import json, time\n"
                "from app.evaluation.neural_nli import DEFAULT_REVISION, NeuralNLIConfig, NeuralNLIEngine\n"
                "res = {}\n"
                "try:\n"
                "    NeuralNLIEngine(NeuralNLIConfig(model_id='cross-encoder/does-not-exist-p4')).infer('A','B')\n"
                "    res['load_failure'] = False\n"
                "except RuntimeError:\n"
                "    res['load_failure'] = True\n"
                "eng = NeuralNLIEngine(NeuralNLIConfig(revision=DEFAULT_REVISION, inference_timeout_seconds=0.01))\n"
                "eng._ensure_loaded()\n"
                "orig = eng._model\n"
                "def _slow(**kw): time.sleep(0.15); return orig(**kw)\n"
                "eng._model = _slow\n"
                "try:\n"
                "    eng.infer('A','B')\n"
                "    res['timeout'] = False\n"
                "except TimeoutError:\n"
                "    res['timeout'] = True\n"
                "print(json.dumps(res))\n"
            ),
        ]).splitlines()[-1]
    )
    report["ai_specific_failures"]["docker_neural_failures"] = {
        **worker_ai_out,
        "passed": worker_ai_out["load_failure"] and worker_ai_out["timeout"],
    }

    # ---- 4. NOTIFICATION FAILURES ----
    async def _run_notif_tests() -> dict[str, Any]:
        n_res: dict[str, Any] = {}
        nmode = {"mode": "timeout"}

        class _NH(BaseHTTPRequestHandler):
            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if nmode["mode"] == "timeout":
                    time.sleep(1.5)
                    self.send_response(200)
                    self.end_headers()
                else:
                    self.send_response(502)
                    self.end_headers()
                    self.wfile.write(b"bad gateway")

            def log_message(self, *args, **kwargs):
                return

        nsrv = HTTPServer(("127.0.0.1", 0), _NH)
        nport = nsrv.server_address[1]
        threading.Thread(target=nsrv.serve_forever, daemon=True).start()
        try:
            svc = NotificationService()
            svc.register_webhook("slow", WebhookConfig(url=f"http://127.0.0.1:{nport}/h", timeout=0.2, allow_private_ips=True))
            svc.set_email_config(EmailConfig(smtp_host="127.0.0.1", smtp_port=19999, username="u", password="p", from_email="a@b.com", use_tls=True, timeout=1))
            payload = NotificationPayload(
                alert_id="a1", alert_name="Test", severity="high", metric="eval_pass_rate",
                value=0.2, threshold=0.8, operator="lt", project_id="p1", org_id="o1",
                fired_at=datetime.now(UTC), message="Alert fired",
            )
            r_to = await svc.send_webhook("slow", payload)
            nmode["mode"] = "502"
            r_502 = await svc.send_webhook("slow", payload)
            r_smtp = await svc.send_email(payload, ["ops@example.com"])
            n_res["webhook_timeout"] = {**r_to, "passed": r_to["success"] is False and r_to.get("attempts") == 3}
            n_res["webhook_retry_exhaustion_502"] = {**r_502, "passed": r_502["success"] is False and r_502.get("attempts") == 3}
            n_res["smtp_unavailable"] = {**r_smtp, "passed": r_smtp["success"] is False}
        finally:
            nsrv.shutdown()
            nsrv.server_close()

        # Deduplication & cooldown check via should_fire
        rule = AlertRule(
            id="r1", org_id="o1", project_id="p1", name="R", metric="eval_pass_rate",
            operator="lt", threshold=0.8, cooldown_minutes=15, enabled=True,
        )
        now = datetime.now(UTC)
        dedupe_blocked = should_fire(rule, 0.2, open_incident_exists=True, last_fired_at=None, now=now)
        cooldown_blocked = should_fire(rule, 0.2, open_incident_exists=False, last_fired_at=now - timedelta(minutes=5), now=now)
        cooldown_expired = should_fire(rule, 0.2, open_incident_exists=False, last_fired_at=now - timedelta(minutes=20), now=now)
        n_res["dedupe_and_cooldown"] = {
            "open_incident_deduped": not dedupe_blocked,
            "cooldown_suppressed": not cooldown_blocked,
            "fires_after_cooldown": cooldown_expired,
            "passed": (not dedupe_blocked) and (not cooldown_blocked) and cooldown_expired,
        }
        return n_res

    report["notification_failures"] = asyncio.run(_run_notif_tests())
    report["db_counts_after"] = _pg_counts()
    (OUT_DIR / "4_5_reliability.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
