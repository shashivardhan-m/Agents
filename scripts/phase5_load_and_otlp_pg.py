#!/usr/bin/env python3
"""Phase 5 (Sections 5.2 PG & 5.14) — Live PostgreSQL OTLP & Controlled Sustained Load Benchmark."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

API_URL = os.getenv("P5_API_URL", "http://127.0.0.1:38000")
PG_USER = os.getenv("P5_PG_USER", "arp_user")
PG_DB = os.getenv("P5_PG_DB", "arp_db_p5")
SUSTAINED_SECONDS = int(os.getenv("P5_SUSTAINED_SECONDS", "90"))
OUT_PATH = Path(__file__).resolve().parent.parent / "docs" / "validation" / "phase5" / "5_14_load_and_otlp_pg.json"


def _pb_varint(v: int) -> bytes:
    out = bytearray()
    while v > 0x7F:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def _pb_bytes(f: int, b: bytes) -> bytes:
    return _pb_varint((f << 3) | 2) + _pb_varint(len(b)) + b


def _pb_fixed64(f: int, v: int) -> bytes:
    return _pb_varint((f << 3) | 1) + struct.pack("<Q", v)


def _pb_kv(k: str, s: str | None = None, i: int | None = None) -> bytes:
    val = _pb_bytes(1, s.encode()) if s is not None else (_pb_varint(3 << 3) + _pb_varint(i or 0))
    return _pb_bytes(1, k.encode()) + _pb_bytes(2, val)


def _otlp_pb(trace_hex: str, span_hex: str, parent_hex: str, svc: str, span_name: str) -> bytes:
    ns0 = int(time.time() * 1_000_000_000)
    span = b"".join(
        [
            _pb_bytes(1, bytes.fromhex(trace_hex)),
            _pb_bytes(2, bytes.fromhex(span_hex)),
            _pb_bytes(4, bytes.fromhex(parent_hex)) if parent_hex else b"",
            _pb_bytes(5, span_name.encode()),
            _pb_varint(6 << 3) + _pb_varint(3),
            _pb_fixed64(7, ns0),
            _pb_fixed64(8, ns0 + 25_000_000),
            _pb_bytes(9, _pb_kv("gen_ai.system", s="openai")),
            _pb_bytes(9, _pb_kv("gen_ai.request.model", s="gpt-4o-mini")),
            _pb_bytes(9, _pb_kv("gen_ai.usage.input_tokens", i=42)),
            _pb_bytes(9, _pb_kv("gen_ai.usage.output_tokens", i=18)),
        ]
    )
    res = _pb_bytes(1, _pb_kv("service.name", s=svc))
    ss = _pb_bytes(2, span)
    return _pb_bytes(1, _pb_bytes(1, res) + _pb_bytes(2, ss))


def _pg_trace_count() -> int:
    out = subprocess.run(
        [
            "docker",
            "exec",
            "arp_p5_postgres",
            "psql",
            "-U",
            PG_USER,
            "-d",
            PG_DB,
            "-t",
            "-A",
            "-c",
            "SELECT count(*) FROM traces;",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return int(out)


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(p * len(s)))], 2)


def _summarize(latencies: list[float], codes: list[int], elapsed: float, unit_mult: int = 1) -> dict[str, Any]:
    ok = sum(1 for c in codes if c in (200, 201))
    r429 = sum(1 for c in codes if c == 429)
    err = len(codes) - ok - r429
    return {
        "requests": len(codes),
        "accepted_requests": ok,
        "accepted_traces": ok * unit_mult,
        "http_429_count": r429,
        "http_429_rate": round(r429 / max(1, len(codes)), 4),
        "other_errors": err,
        "duration_s": round(elapsed, 2),
        "accepted_rps": round(ok / max(0.01, elapsed), 2),
        "accepted_traces_per_sec": round((ok * unit_mult) / max(0.01, elapsed), 2),
        "p50_ms": _pct(latencies, 0.50),
        "p95_ms": _pct(latencies, 0.95),
        "p99_ms": _pct(latencies, 0.99),
    }


def _trace_body() -> dict[str, Any]:
    tid = str(uuid.uuid4())
    now = datetime.now(UTC).isoformat()
    return {
        "trace_id": tid,
        "name": "p5_load_trace",
        "start_time": now,
        "end_time": now,
        "status": "ended",
        "environment": "staging",
        "provenance": "deterministic_fixture",
        "spans": [
            {
                "span_id": str(uuid.uuid4()),
                "trace_id": tid,
                "span_name": "agent_step",
                "span_type": "agent",
                "status": "ended",
                "start_time": now,
                "end_time": now,
            }
        ],
    }


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(base_url=API_URL, timeout=30.0) as client:
        tag = uuid.uuid4().hex[:8]
        email = f"p5-load-{tag}@example.com"
        pw = "LoadStrongPass!5"
        client.post("/api/v1/auth/register", json={"email": email, "password": pw, "name": "Load Runner"}).raise_for_status()
        tok = client.post("/api/v1/auth/login", data={"username": email, "password": pw}).json()["access_token"]
        hdrs = {"Authorization": f"Bearer {tok}"}
        org_id = client.post("/api/v1/organizations/", json={"name": f"LoadOrg {tag}", "slug": f"load-{tag}"}, headers=hdrs).json()["id"]

        # Create 8 projects & distinct API keys for multi-key test
        keys: list[tuple[str, str]] = []
        for idx in range(8):
            pid = client.post("/api/v1/projects/", json={"name": f"LoadProj-{idx}", "org_id": org_id}, headers=hdrs).json()["id"]
            akey = client.post(f"/api/v1/projects/{pid}/api-keys", json={"name": f"key-{idx}"}, headers=hdrs).json()["full_key"]
            keys.append((pid, akey))

        primary_pid, primary_key = keys[0]

        # 1. Live PostgreSQL OTLP JSON + Protobuf 2-service distributed trace merge verification
        trace_hex = uuid.uuid4().hex
        root_hex = "1010101010101010"
        child_hex = "2020202020202020"
        ns0 = int(time.time() * 1_000_000_000)
        otlp_json = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "edge-gateway"}}]},
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": trace_hex,
                                    "spanId": root_hex,
                                    "name": "edge.dispatch",
                                    "startTimeUnixNano": str(ns0),
                                    "endTimeUnixNano": str(ns0 + 50_000_000),
                                    "status": {"code": 1},
                                }
                            ]
                        }
                    ],
                }
            ]
        }
        r_j = client.post("/api/v1/traces/otlp", json=otlp_json, headers={"X-API-Key": primary_key})
        r_j.raise_for_status()
        pb = _otlp_pb(trace_hex, child_hex, root_hex, "pg-worker", "worker.generate")
        r_p = client.post("/api/v1/traces/otlp", content=pb, headers={"Content-Type": "application/x-protobuf", "X-API-Key": primary_key})
        r_p.raise_for_status()
        trace_uuid = str(uuid.UUID(hex=trace_hex))
        tree = client.get(f"/api/v1/projects/{primary_pid}/traces/{trace_uuid}", headers=hdrs).json()
        otlp_pg_check = {
            "trace_id": trace_uuid,
            "span_count": tree["span_count"],
            "services": tree["metadata"]["services"],
            "root_span": tree["spans"][0]["span_name"],
            "child_span": tree["spans"][0]["children"][0]["span_name"],
        }

        tls = threading.local()

        def _tc() -> httpx.Client:
            c = getattr(tls, "c", None)
            if c is None:
                c = httpx.Client(base_url=API_URL, timeout=30.0)
                tls.c = c
            return c

        # 2. Single-key single-span throughput (respecting live rate limits)
        before_sk = _pg_trace_count()
        t0 = time.monotonic()
        def _send_single(key: str):
            s0 = time.monotonic()
            r = _tc().post("/api/v1/traces/", json=_trace_body(), headers={"X-API-Key": key})
            return r.status_code, (time.monotonic() - s0) * 1000.0

        with ThreadPoolExecutor(max_workers=8) as pool:
            sk_res = list(pool.map(lambda _: _send_single(primary_key), range(120)))
        sk_elapsed = time.monotonic() - t0
        time.sleep(0.5)
        persisted_sk = _pg_trace_count() - before_sk
        single_key = {**_summarize([x[1] for x in sk_res], [x[0] for x in sk_res], sk_elapsed, 1), "persisted_traces": persisted_sk}

        # 3. Multi-key (8 distinct API keys) throughput
        before_mk = _pg_trace_count()
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=8) as pool:
            mk_res = list(pool.map(lambda i: _send_single(keys[i % len(keys)][1]), range(240)))
        mk_elapsed = time.monotonic() - t0
        time.sleep(0.5)
        persisted_mk = _pg_trace_count() - before_mk
        multi_key = {**_summarize([x[1] for x in mk_res], [x[0] for x in mk_res], mk_elapsed, 1), "persisted_traces": persisted_mk}

        # 4. Batch ingestion throughput (25 traces per batch across 8 keys)
        before_b = _pg_trace_count()
        t0 = time.monotonic()
        def _send_batch(i: int):
            s0 = time.monotonic()
            r = _tc().post(
                "/api/v1/traces/batch",
                json={"traces": [_trace_body() for _ in range(25)]},
                headers={"X-API-Key": keys[i % len(keys)][1]},
            )
            return r.status_code, (time.monotonic() - s0) * 1000.0

        with ThreadPoolExecutor(max_workers=4) as pool:
            b_res = list(pool.map(_send_batch, range(40)))
        b_elapsed = time.monotonic() - t0
        time.sleep(0.5)
        persisted_b = _pg_trace_count() - before_b
        batch_ingest = {**_summarize([x[1] for x in b_res], [x[0] for x in b_res], b_elapsed, 25), "persisted_traces": persisted_b}

        # 5. Controlled sustained mixed load test across multi-keys
        before_sus = _pg_trace_count()
        stop_at = time.monotonic() + SUSTAINED_SECONDS
        sus_lat: list[float] = []
        sus_codes: list[int] = []
        lock = threading.Lock()

        def _worker_loop(idx: int):
            key = keys[idx % len(keys)][1]
            c = httpx.Client(base_url=API_URL, timeout=30.0)
            try:
                while time.monotonic() < stop_at:
                    s0 = time.monotonic()
                    try:
                        r = c.post("/api/v1/traces/", json=_trace_body(), headers={"X-API-Key": key})
                        dt = (time.monotonic() - s0) * 1000.0
                        code = r.status_code
                    except httpx.HTTPError:
                        dt = (time.monotonic() - s0) * 1000.0
                        code = 0
                    with lock:
                        sus_lat.append(dt)
                        sus_codes.append(code)
                    time.sleep(0.05)
            finally:
                c.close()

        t0 = time.monotonic()
        threads = [threading.Thread(target=_worker_loop, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        sus_elapsed = time.monotonic() - t0
        time.sleep(1.0)
        persisted_sus = _pg_trace_count() - before_sus
        sustained = {**_summarize(sus_lat, sus_codes, sus_elapsed, 1), "persisted_traces": persisted_sus}

        stats_raw = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        docker_stats = {
            line.split("\t")[0]: {"cpu": line.split("\t")[1], "mem": line.split("\t")[2]}
            for line in stats_raw
            if line.startswith("arp_p5_")
        }

    out = {
        "hardware": {"os": os.uname().sysname, "arch": os.uname().machine, "cpus": os.cpu_count()},
        "otlp_pg_distributed_merge": otlp_pg_check,
        "single_key_ingestion": single_key,
        "multi_key_ingestion": multi_key,
        "batch_ingestion_25": batch_ingest,
        "sustained_multi_key": sustained,
        "docker_stats": docker_stats,
    }
    OUT_PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
