#!/usr/bin/env python3
"""Phase 4 (Section 4.7) — Performance & Scalability Benchmark against isolated arp_phase4 stack."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

API_URL = os.getenv("PHASE4_API_URL", "http://127.0.0.1:28000")
PG_USER = os.getenv("PHASE4_PG_USER", "arp_user")
PG_DB = os.getenv("PHASE4_PG_DB", "arp_db_p4")
SUSTAINED_SECONDS = int(os.getenv("PHASE4_SUSTAINED_SECONDS", "60"))
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "validation" / "phase4"


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(p * len(sorted_vals)))
    return round(sorted_vals[idx], 3)


def _stats(latencies_ms: list[float], statuses: list[int], elapsed_s: float, unit_multiplier: int = 1) -> dict[str, Any]:
    s = sorted(latencies_ms)
    ok = sum(1 for c in statuses if c in {200, 201})
    r429 = sum(1 for c in statuses if c == 429)
    errs = sum(1 for c in statuses if c >= 500 or c == 0)
    other = len(statuses) - ok - r429 - errs
    return {
        "total_requests": len(statuses),
        "successful_requests": ok,
        "successful_units": ok * unit_multiplier,
        "http_429_count": r429,
        "http_429_rate": round(r429 / max(1, len(statuses)), 4),
        "error_count": errs + other,
        "error_rate": round((errs + other) / max(1, len(statuses)), 4),
        "duration_seconds": round(elapsed_s, 3),
        "successful_rps": round(ok / max(0.001, elapsed_s), 2),
        "successful_units_per_sec": round((ok * unit_multiplier) / max(0.001, elapsed_s), 2),
        "p50_ms": _pct(s, 0.50),
        "p95_ms": _pct(s, 0.95),
        "p99_ms": _pct(s, 0.99),
        "max_ms": round(max(s), 3) if s else 0.0,
    }


def _docker_stats_snapshot() -> dict[str, Any]:
    proc = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    rows = {}
    for line in proc.stdout.splitlines():
        if line.startswith("arp_p4_"):
            name, cpu, mem = line.split("\t")
            rows[name] = {"cpu": cpu, "mem": mem}
    return rows


def _pg_trace_count() -> int:
    out = subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", PG_DB, "-t", "-A", "-c", "SELECT count(*) FROM traces;"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return int(out)


def _pg_connections() -> int:
    out = subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", PG_DB, "-t", "-A", "-c", "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database();"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return int(out)


def _trace_payload(n_spans: int = 1, trace_id: str | None = None) -> dict[str, Any]:
    tid = trace_id or str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    root_id = str(uuid.uuid4())
    spans = []
    for i in range(n_spans):
        spans.append(
            {
                "span_id": root_id if i == 0 else str(uuid.uuid4()),
                "trace_id": tid,
                "parent_span_id": None if i == 0 else root_id,
                "span_name": f"span_{i}",
                "span_type": "agent" if i == 0 else "llm",
                "status": "ended",
                "start_time": now,
                "end_time": now,
                "attributes": {"input": "load query", "output": "load response"},
            }
        )
    return {
        "trace_id": tid,
        "name": f"perf_trace_{n_spans}spans",
        "start_time": now,
        "environment": "production",
        "spans": spans,
    }


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "hardware": {"os": os.uname().sysname, "arch": os.uname().machine, "cpus": os.cpu_count()},
        "workload_a_ingestion": {},
        "workload_b_evaluation": {},
        "workload_c_experiments": {},
        "workload_d_dashboard_analytics": {},
        "sustained_mixed_profile": {},
        "resource_snapshots": {},
    }

    report["resource_snapshots"]["baseline"] = _docker_stats_snapshot()

    with httpx.Client(base_url=API_URL, timeout=30.0) as client:
        tag = uuid.uuid4().hex[:8]
        email = f"p4-perf-{tag}@example.com"
        pw = "PerfStrongPass!9"
        client.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "Perf User"}).raise_for_status()
        tok = client.post("/api/v1/auth/login", data={"username": email, "password": pw}).json()["access_token"]
        hdrs = {"Authorization": f"Bearer {tok}"}
        org_id = client.post("/api/v1/organizations/", json={"name": f"PerfOrg {tag}", "slug": f"perf-{tag}"}, headers=hdrs).json()["id"]
        proj_id = client.post("/api/v1/projects/", json={"name": f"PerfProj {tag}", "org_id": org_id}, headers=hdrs).json()["id"]
        api_key = client.post(f"/api/v1/projects/{proj_id}/api-keys", json={"name": "perf-key"}, headers=hdrs).json()["full_key"]

        # ---- WORKLOAD A: Trace Ingestion Progressive Profiles ----
        tls = threading.local()

        def _thread_client() -> httpx.Client:
            c = getattr(tls, "client", None)
            if c is None:
                c = httpx.Client(base_url=API_URL, timeout=30.0)
                tls.client = c
            return c

        def _send_single(n_spans: int = 1):
            t0 = time.monotonic()
            try:
                r = _thread_client().post("/api/v1/traces/", json=_trace_payload(n_spans), headers={"X-API-Key": api_key})
                return r.status_code, (time.monotonic() - t0) * 1000.0
            except httpx.HTTPError:
                return 0, (time.monotonic() - t0) * 1000.0

        for label, workers, n_reqs in [
            ("smoke_1w_20r", 1, 20),
            ("normal_4w_80r", 4, 80),
            ("burst_16w_160r", 16, 160),
            ("stress_24w_240r", 24, 240),
        ]:
            before_pg = _pg_trace_count()
            t_start = time.monotonic()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                res = list(pool.map(lambda _: _send_single(1), range(n_reqs)))
            elapsed = time.monotonic() - t_start
            time.sleep(0.5)
            after_pg = _pg_trace_count()
            st = _stats([x[1] for x in res], [x[0] for x in res], elapsed)
            st["pg_persisted_delta"] = after_pg - before_pg
            st["pg_connections"] = _pg_connections()
            report["workload_a_ingestion"][label] = st

        # Multi-span (5 spans), Large valid payload (80 spans), Duplicate delivery & Batch (10 traces/req)
        before_ms = _pg_trace_count()
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=4) as pool:
            ms_res = list(pool.map(lambda _: _send_single(5), range(40)))
        ms_stats = _stats([x[1] for x in ms_res], [x[0] for x in ms_res], time.monotonic() - t0, unit_multiplier=5)
        ms_stats["pg_persisted_delta"] = _pg_trace_count() - before_ms
        report["workload_a_ingestion"]["multi_span_5x40"] = ms_stats

        # Large valid payload (80 spans)
        t0 = time.monotonic()
        r_large = client.post("/api/v1/traces/", json=_trace_payload(80), headers={"X-API-Key": api_key})
        report["workload_a_ingestion"]["large_payload_80_spans"] = {
            "status_code": r_large.status_code,
            "latency_ms": round((time.monotonic() - t0) * 1000.0, 3),
        }

        # Batch ingestion + Duplicate delivery
        dup_id = str(uuid.uuid4())
        before_batch = _pg_trace_count()
        t0 = time.monotonic()
        batch_lats, batch_codes = [], []
        for b in range(10):
            ts = time.monotonic()
            traces_list = [_trace_payload(2) for _ in range(9)] + [_trace_payload(2, trace_id=dup_id)]
            br = client.post("/api/v1/traces/batch", json={"traces": traces_list}, headers={"X-API-Key": api_key})
            batch_codes.append(br.status_code)
            batch_lats.append((time.monotonic() - ts) * 1000.0)
        b_stats = _stats(batch_lats, batch_codes, time.monotonic() - t0, unit_multiplier=10)
        b_stats["pg_persisted_delta"] = _pg_trace_count() - before_batch  # 10 batches * 9 new + 1 deduped = 91
        report["workload_a_ingestion"]["batch_10x10_with_duplicates"] = b_stats

        # ---- WORKLOAD B: Evaluation Throughput (Lexical vs Neural in Worker + Large Contexts) ----
        ds_id = client.post(f"/api/v1/projects/{proj_id}/datasets", json={"name": "PerfDS", "kind": "evaluation"}, headers=hdrs).json()["id"]
        perf_items = [
            {
                "external_id": f"p-{i}",
                "input_text": f"What is guarantee rule {i}?",
                "expected_output": f"Guarantee rule {i} enforces PostgreSQL ACID durability.",
                "actual_output": f"Guarantee rule {i} enforces PostgreSQL ACID durability.",
                "contexts": [f"Section {i}: The system strictly guarantees PostgreSQL ACID durability and fenced locking. " + ("Background detail. " * 25)],
            }
            for i in range(10)
        ]
        dsv_id = client.post(f"/api/v1/projects/{proj_id}/datasets/{ds_id}/versions", json={"items": perf_items, "status": "ready"}, headers=hdrs).json()["id"]

        for backend in ("lexical", "neural"):
            t0 = time.monotonic()
            r1 = client.post(
                f"/api/v1/projects/{proj_id}/evaluations/runs",
                json={"name": f"perf-{backend}-1", "dataset_version_id": dsv_id, "evaluator_types": ["grounding"], "config": {"nli_backend": backend}, "execution_mode": "queued"},
                headers=hdrs,
            )
            r2 = client.post(
                f"/api/v1/projects/{proj_id}/evaluations/runs",
                json={"name": f"perf-{backend}-2", "dataset_version_id": dsv_id, "evaluator_types": ["grounding"], "config": {"nli_backend": backend}, "execution_mode": "queued"},
                headers=hdrs,
            )
            ids = [r1.json()["id"], r2.json()["id"]]
            done = {}
            while len(done) < 2 and (time.monotonic() - t0) < 120:
                for rid in ids:
                    if rid not in done:
                        d = client.get(f"/api/v1/projects/{proj_id}/evaluations/runs/{rid}", headers=hdrs).json()
                        if d["status"] in {"succeeded", "failed"}:
                            done[rid] = d["status"]
                if len(done) < 2:
                    time.sleep(0.5)
            drain_s = time.monotonic() - t0
            report["workload_b_evaluation"][f"concurrent_2x10_{backend}"] = {
                "statuses": done,
                "total_examples": 20,
                "queue_drain_seconds": round(drain_s, 3),
                "examples_per_sec": round(20 / max(0.001, drain_s), 2),
            }

        # ---- WORKLOAD C: Simultaneous Experiments & Cancellation Under Load ----
        exp_id = client.post(
            f"/api/v1/projects/{proj_id}/experiments",
            json={"name": "Perf Exp", "experiment_type": "prompt", "dataset_version_id": dsv_id},
            headers=hdrs,
        ).json()["id"]
        t0 = time.monotonic()
        er1 = client.post(
            f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs",
            json={"variant_name": "v1", "model": "local-grounded-v1", "evaluator_types": ["grounding"], "config": {"candidate_strategy": "grounded_context"}, "execution_mode": "queued"},
            headers=hdrs,
        ).json()["id"]
        er2 = client.post(
            f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs",
            json={"variant_name": "v2", "model": "local-degraded-v1", "evaluator_types": ["grounding"], "config": {"candidate_strategy": "degraded_hallucinator"}, "execution_mode": "queued"},
            headers=hdrs,
        ).json()["id"]
        er3 = client.post(
            f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs",
            json={"variant_name": "v-cancel", "model": "local-grounded-v1", "evaluator_types": ["grounding"], "config": {"candidate_strategy": "grounded_context", "simulated_latency_ms": 200}, "execution_mode": "queued"},
            headers=hdrs,
        ).json()["id"]
        canc = client.post(f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs/{er3}/cancel", headers=hdrs).json()
        exp_done = {}
        while len(exp_done) < 2 and (time.monotonic() - t0) < 90:
            for eid in (er1, er2):
                if eid not in exp_done:
                    d = client.get(f"/api/v1/projects/{proj_id}/experiments/{exp_id}/runs/{eid}", headers=hdrs).json()
                    if d["status"] in {"succeeded", "failed", "cancelled"}:
                        exp_done[eid] = d["status"]
            if len(exp_done) < 2:
                time.sleep(0.5)
        report["workload_c_experiments"] = {
            "simultaneous_statuses": exp_done,
            "cancel_under_load_status": canc["status"],
            "drain_seconds": round(time.monotonic() - t0, 3),
        }

        # ---- WORKLOAD D: Dashboard & Analytics Endpoints ----
        sample_tid = client.get(f"/api/v1/projects/{proj_id}/traces", headers=hdrs).json()["data"][0]["trace_id"]
        for name, path in [
            ("trace_list", f"/api/v1/projects/{proj_id}/traces?limit=50"),
            ("trace_search", f"/api/v1/projects/{proj_id}/traces?search=perf_trace"),
            ("trace_detail", f"/api/v1/projects/{proj_id}/traces/{sample_tid}"),
            ("eval_runs", f"/api/v1/projects/{proj_id}/evaluations/runs"),
            ("experiments", f"/api/v1/projects/{proj_id}/experiments"),
            ("cost_analytics", f"/api/v1/projects/{proj_id}/analytics"),
            ("alert_history", f"/api/v1/projects/{proj_id}/alerts/incidents"),
        ]:
            lats, codes = [], []
            t0 = time.monotonic()
            for _ in range(30):
                ts = time.monotonic()
                r = client.get(path, headers=hdrs)
                codes.append(r.status_code)
                lats.append((time.monotonic() - ts) * 1000.0)
            report["workload_d_dashboard_analytics"][name] = _stats(lats, codes, time.monotonic() - t0)

        # ---- SUSTAINED MIXED PROFILE ----
        s_lats, s_codes = [], []
        before_sustained = _pg_trace_count()
        t_end = time.monotonic() + SUSTAINED_SECONDS
        t0 = time.monotonic()

        def _sustained_worker():
            with httpx.Client(base_url=API_URL, timeout=15.0) as c:
                while time.monotonic() < t_end:
                    ts = time.monotonic()
                    try:
                        r = c.post("/api/v1/traces/", json=_trace_payload(2), headers={"X-API-Key": api_key})
                        s_codes.append(r.status_code)
                    except httpx.HTTPError:
                        s_codes.append(0)
                    s_lats.append((time.monotonic() - ts) * 1000.0)
                    time.sleep(0.05)

        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_sustained_worker) for _ in range(6)]
            for f in futs:
                f.result()
        sust_elapsed = time.monotonic() - t0
        sust_stats = _stats(s_lats, s_codes, sust_elapsed)
        sust_stats["sustained_target_seconds"] = SUSTAINED_SECONDS
        sust_stats["pg_persisted_delta"] = _pg_trace_count() - before_sustained
        report["sustained_mixed_profile"] = sust_stats

    report["resource_snapshots"]["after_load"] = _docker_stats_snapshot()
    (OUT_DIR / "4_7_performance.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
