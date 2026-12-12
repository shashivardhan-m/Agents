"""Reproducible Phase 1D sustained performance benchmark & DB reconciliation runner.

Measures separately:
- Offered request rate (req/s)
- Successful request rate (2xx req/s)
- Accepted traces/s and accepted spans/s
- HTTP 429 rate and non-429 error rate
- p50, p95, p99 latency (ms)
- Background worker throughput, outbox drain time, and DB count reconciliation
- Resource utilization snapshot (docker stats)
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
SDK_ROOT = REPO_ROOT / "packages" / "python-sdk"
if str(SDK_ROOT) not in sys.path:
    sys.path.insert(0, str(SDK_ROOT))

from agent_reliability import AsyncClient, Client  # noqa: E402


def _create_projects(api_url: str, count: int) -> list[dict[str, str]]:
    email = f"bench-{uuid.uuid4().hex[:8]}@example.com"
    pw = "BenchPassword123!"
    projects: list[dict[str, str]] = []
    with httpx.Client(base_url=api_url, timeout=20.0) as client:
        reg = client.post("/api/v1/auth/register", json={"email": email, "password": pw})
        assert reg.status_code == 201, reg.text
        tokens = client.post("/api/v1/auth/login", data={"username": email, "password": pw}).json()
        headers = {"Authorization": f"Bearer {tokens['access_token']}"}
        org = client.post(
            "/api/v1/organizations/",
            json={"name": "Perf Benchmark Org", "slug": f"perf-{uuid.uuid4().hex[:8]}"},
            headers=headers,
        ).json()
        for i in range(count):
            proj = client.post(
                f"/api/v1/organizations/{org['id']}/projects",
                json={"name": f"Perf Proj {i}", "environment": "production"},
                headers=headers,
            ).json()
            key = client.post(
                f"/api/v1/projects/{proj['id']}/api-keys",
                json={"name": f"perf-key-{i}"},
                headers=headers,
            ).json()
            projects.append(
                {
                    "org_id": org["id"],
                    "project_id": proj["id"],
                    "api_key": key["full_key"],
                    "access_token": tokens["access_token"],
                }
            )
    return projects


def _build_trace(span_count: int) -> dict[str, Any]:
    tid = str(uuid.uuid4())
    now = datetime.now(UTC)
    root_id = str(uuid.uuid4())
    spans = []
    for i in range(span_count):
        sid = root_id if i == 0 else str(uuid.uuid4())
        spans.append(
            {
                "span_id": sid,
                "parent_span_id": None if i == 0 else root_id,
                "span_name": f"bench-span-{i}",
                "span_type": "llm" if i > 0 else "agent",
                "status": "ended",
                "start_time": (now + timedelta(milliseconds=i * 3)).isoformat(),
                "end_time": (now + timedelta(milliseconds=i * 3 + 2)).isoformat(),
                "provider": "deterministic-bench" if i > 0 else None,
                "model": "bench-model-v1" if i > 0 else None,
                "input_tokens": 50 if i > 0 else None,
                "output_tokens": 25 if i > 0 else None,
                "total_tokens": 75 if i > 0 else None,
            }
        )
    return {
        "trace_id": tid,
        "name": "perf-bench-trace",
        "status": "ended",
        "environment": "production",
        "provenance": "deterministic_fixture",
        "start_time": now.isoformat(),
        "end_time": (now + timedelta(milliseconds=span_count * 3 + 5)).isoformat(),
        "spans": spans,
    }


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


def _run_http_stage(
    *,
    name: str,
    api_url: str,
    projects: list[dict[str, str]],
    workers: int,
    duration_seconds: float,
    span_count: int,
    batch_size: int = 1,
    pacing_seconds: float = 0.0,
) -> dict[str, Any]:
    stop_at = time.monotonic() + duration_seconds
    lock = threading.Lock()
    latencies_ms: list[float] = []
    offered_reqs = 0
    ok_reqs = 0
    rate_limited_429 = 0
    other_errors = 0
    accepted_traces = 0
    accepted_spans = 0

    def _worker(worker_idx: int) -> None:
        nonlocal offered_reqs, ok_reqs, rate_limited_429, other_errors, accepted_traces, accepted_spans
        api_key = projects[worker_idx % len(projects)]["api_key"]
        with httpx.Client(
            base_url=api_url,
            timeout=15.0,
            headers={"X-API-Key": api_key},
        ) as client:
            while time.monotonic() < stop_at:
                t0 = time.perf_counter()
                try:
                    if batch_size <= 1:
                        payload = _build_trace(span_count)
                        resp = client.post("/api/v1/traces/", json=payload)
                        delta_traces = 1 if resp.status_code == 201 else 0
                    else:
                        payload = {"traces": [_build_trace(span_count) for _ in range(batch_size)]}
                        resp = client.post("/api/v1/traces/batch", json=payload)
                        delta_traces = (
                            int(resp.json().get("accepted", 0))
                            if resp.status_code == 200
                            else 0
                        )
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    with lock:
                        offered_reqs += 1
                        latencies_ms.append(elapsed)
                        if resp.status_code in (200, 201):
                            ok_reqs += 1
                            accepted_traces += delta_traces
                            accepted_spans += delta_traces * span_count
                        elif resp.status_code == 429:
                            rate_limited_429 += 1
                        else:
                            other_errors += 1
                except Exception:
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    with lock:
                        offered_reqs += 1
                        latencies_ms.append(elapsed)
                        other_errors += 1
                if pacing_seconds > 0:
                    time.sleep(pacing_seconds)

    start_wall = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_worker, i) for i in range(workers)]
        for fut in futures:
            fut.result()
    elapsed_wall = max(0.001, time.perf_counter() - start_wall)

    sorted_lats = sorted(latencies_ms)
    return {
        "stage": name,
        "projects": len(projects),
        "workers": workers,
        "duration_s": round(elapsed_wall, 2),
        "spans_per_trace": span_count,
        "batch_size": batch_size,
        "offered_requests": offered_reqs,
        "successful_requests": ok_reqs,
        "rate_limited_429": rate_limited_429,
        "non_429_errors": other_errors,
        "offered_rps": round(offered_reqs / elapsed_wall, 2),
        "successful_rps": round(ok_reqs / elapsed_wall, 2),
        "accepted_traces": accepted_traces,
        "accepted_traces_per_sec": round(accepted_traces / elapsed_wall, 2),
        "accepted_spans": accepted_spans,
        "accepted_spans_per_sec": round(accepted_spans / elapsed_wall, 2),
        "http_429_rate": round(rate_limited_429 / offered_reqs, 4) if offered_reqs else 0.0,
        "non_429_error_rate": round(other_errors / offered_reqs, 4) if offered_reqs else 0.0,
        "p50_ms": _percentile(sorted_lats, 50.0),
        "p95_ms": _percentile(sorted_lats, 95.0),
        "p99_ms": _percentile(sorted_lats, 99.0),
    }


def _run_concurrent_sdk_stage(
    *,
    api_url: str,
    project: dict[str, str],
    sync_traces: int = 20,
    async_traces: int = 20,
) -> dict[str, Any]:
    """Exercise concurrent synchronous and asynchronous SDK clients end-to-end."""
    t0 = time.perf_counter()

    def _run_sync(idx: int) -> int:
        with Client(
            api_key=project["api_key"],
            base_url=api_url,
            buffer_size=25,
            timeout=15.0,
        ) as client:
            for j in range(5):
                with client.trace(
                    name=f"sdk-sync-bench-{idx}-{j}",
                    provenance="deterministic_fixture",
                ):
                    with client.span("step", span_type="llm") as sp:
                        sp.set_provider("bench", "sdk-sync")
                        sp.set_cost(input_tokens=10, output_tokens=5)
            client.flush()
            return client.stats.delivered_traces

    with ThreadPoolExecutor(max_workers=4) as pool:
        sync_delivered = sum(pool.map(_run_sync, range(sync_traces // 5)))

    async def _run_async() -> int:
        async with AsyncClient(
            api_key=project["api_key"],
            base_url=api_url,
            buffer_size=25,
            timeout=15.0,
        ) as client:
            for j in range(async_traces):
                async with client.trace(
                    name=f"sdk-async-bench-{j}",
                    provenance="deterministic_fixture",
                ):
                    async with client.span("step", span_type="retrieval") as sp:
                        sp.set_attribute("top_k", 3)
            await client.flush()
            return client.stats.delivered_traces

    async_delivered = asyncio.run(_run_async())
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "stage": "concurrent_sync_and_async_sdk",
        "sync_delivered": sync_delivered,
        "async_delivered": async_delivered,
        "total_accepted_traces": sync_delivered + async_delivered,
        "duration_s": elapsed,
    }


def _docker_stats_snapshot() -> list[dict[str, str]]:
    proc = subprocess.run(
        [
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}",
        ],
        capture_output=True,
        text=True,
    )
    rows: list[dict[str, str]] = []
    if proc.returncode == 0:
        for line in proc.stdout.strip().splitlines():
            parts = line.split("|")
            if len(parts) == 4:
                rows.append(
                    {
                        "container": parts[0],
                        "cpu_pct": parts[1],
                        "mem_usage": parts[2],
                        "mem_pct": parts[3],
                    }
                )
    return rows


def main() -> int:
    api_url = os.environ.get("ARP_LOAD_API_URL", "http://127.0.0.1:18000")
    projects = _create_projects(api_url, count=6)
    http_projects = projects[:5]
    headers = {"Authorization": f"Bearer {projects[0]['access_token']}"}

    # 1. Warm-up (10s across first 2 projects) - discarded from metrics below
    warmup = _run_http_stage(
        name="warmup_discarded",
        api_url=api_url,
        projects=http_projects[:2],
        workers=4,
        duration_seconds=10.0,
        span_count=3,
        batch_size=1,
        pacing_seconds=0.05,
    )

    # 2. Sustained moderate single-trace workload (60s across 5 projects)
    stage_moderate = _run_http_stage(
        name="sustained_moderate_single_60s",
        api_url=api_url,
        projects=http_projects,
        workers=10,
        duration_seconds=60.0,
        span_count=3,
        batch_size=1,
        pacing_seconds=0.08,
    )

    # 3. Sustained high-throughput batch workload (60s across 5 projects, batch=25, spans=5)
    stage_batch = _run_http_stage(
        name="sustained_batch_100tps_60s",
        api_url=api_url,
        projects=http_projects,
        workers=5,
        duration_seconds=60.0,
        span_count=5,
        batch_size=25,
        pacing_seconds=0.45,
    )

    # 4. Larger trace payload stage (20 spans/trace over 30s)
    stage_large = _run_http_stage(
        name="larger_traces_20spans_30s",
        api_url=api_url,
        projects=http_projects,
        workers=5,
        duration_seconds=30.0,
        span_count=20,
        batch_size=1,
        pacing_seconds=0.05,
    )

    # 5. Concurrent Sync + Async Python SDK clients on dedicated 6th project
    stage_sdk = _run_concurrent_sdk_stage(
        api_url=api_url,
        project=projects[5],
        sync_traces=20,
        async_traces=20,
    )

    # 6. Wait for background worker drain across all 6 benchmark projects
    drain_start = time.monotonic()
    ops_by_project: list[dict[str, Any]] = []
    with httpx.Client(base_url=api_url, headers=headers, timeout=15.0) as client:
        deadline = drain_start + 240.0
        while time.monotonic() < deadline:
            pending_total = 0
            snapshots: list[dict[str, Any]] = []
            for p in projects:
                r = client.get(f"/api/v1/projects/{p['project_id']}/operations/status")
                if r.status_code == 200:
                    data = r.json()
                    snapshots.append(data)
                    bl = data.get("backlog_counts", {})
                    pending_total += (
                        bl.get("pending", 0) + bl.get("dispatched", 0) + bl.get("running", 0)
                    )
                    pending_total += int(data.get("pending_outbox_count", 0))
            ops_by_project = snapshots
            if len(snapshots) == len(projects) and pending_total == 0:
                break
            time.sleep(0.5)
    drain_seconds = round(time.monotonic() - drain_start, 2)

    expected_accepted_traces = (
        warmup["accepted_traces"]
        + stage_moderate["accepted_traces"]
        + stage_batch["accepted_traces"]
        + stage_large["accepted_traces"]
        + stage_sdk["total_accepted_traces"]
    )
    db_persisted_traces = 0
    processed_jobs_succeeded = 0
    with httpx.Client(base_url=api_url, headers=headers, timeout=15.0) as client:
        for p, ops in zip(projects, ops_by_project, strict=False):
            m = client.get(f"/api/v1/projects/{p['project_id']}/analytics")
            if m.status_code == 200:
                db_persisted_traces += int(m.json().get("total_traces", 0))
            processed_jobs_succeeded += int(ops.get("backlog_counts", {}).get("succeeded", 0))

    stats = _docker_stats_snapshot()

    report = {
        "environment": {
            "machine": platform.machine(),
            "system": platform.system(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "api_url": api_url,
        },
        "warmup": warmup,
        "stages": [stage_moderate, stage_batch, stage_large, stage_sdk],
        "reconciliation": {
            "expected_accepted_traces": expected_accepted_traces,
            "db_persisted_traces": db_persisted_traces,
            "processed_jobs_succeeded": processed_jobs_succeeded,
            "worker_drain_seconds": drain_seconds,
            "exact_match": expected_accepted_traces == db_persisted_traces == processed_jobs_succeeded,
        },
        "docker_stats": stats,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
