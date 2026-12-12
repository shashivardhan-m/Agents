"""Locust workload definition for Agent Reliability Platform ingestion benchmarking."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

from locust import HttpUser, between, task


def _build_trace_payload(*, span_count: int = 3) -> dict:
    tid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    root_id = str(uuid.uuid4())
    spans = []
    for i in range(span_count):
        sid = root_id if i == 0 else str(uuid.uuid4())
        spans.append(
            {
                "span_id": sid,
                "parent_span_id": None if i == 0 else root_id,
                "span_name": f"load-span-{i}",
                "span_type": "llm" if i > 0 else "agent",
                "status": "ended",
                "start_time": (now + timedelta(milliseconds=i * 5)).isoformat(),
                "end_time": (now + timedelta(milliseconds=i * 5 + 4)).isoformat(),
                "provider": "deterministic-load" if i > 0 else None,
                "model": "mock-gpt-4o" if i > 0 else None,
                "input_tokens": 64 if i > 0 else None,
                "output_tokens": 32 if i > 0 else None,
                "total_tokens": 96 if i > 0 else None,
            }
        )
    return {
        "trace_id": tid,
        "name": "locust-load-trace",
        "status": "ended",
        "environment": "production",
        "start_time": now.isoformat(),
        "end_time": (now + timedelta(milliseconds=25)).isoformat(),
        "spans": spans,
    }


class TraceIngestorUser(HttpUser):
    wait_time = between(0.05, 0.2)

    def on_start(self) -> None:
        self.api_key = os.environ["ARP_LOAD_API_KEY"]
        self.span_count = int(os.environ.get("ARP_LOAD_SPAN_COUNT", "3"))

    @task(4)
    def ingest_single_trace(self) -> None:
        payload = _build_trace_payload(span_count=self.span_count)
        with self.client.post(
            "/api/v1/traces/",
            json=payload,
            headers={"X-API-Key": self.api_key},
            name="POST /api/v1/traces/",
            catch_response=True,
        ) as resp:
            if resp.status_code in (201, 429):
                # 429 is expected rate-limiter enforcement under high load; track separately
                if resp.status_code == 429:
                    resp.failure("HTTP 429 Rate Limited")
                else:
                    resp.success()
            else:
                resp.failure(f"HTTP {resp.status_code}")

    @task(1)
    def ingest_batch_traces(self) -> None:
        traces = [_build_trace_payload(span_count=self.span_count) for _ in range(5)]
        with self.client.post(
            "/api/v1/traces/batch",
            json={"traces": traces},
            headers={"X-API-Key": self.api_key},
            name="POST /api/v1/traces/batch (5)",
            catch_response=True,
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 429:
                resp.failure("HTTP 429 Rate Limited")
            else:
                resp.failure(f"HTTP {resp.status_code}")
