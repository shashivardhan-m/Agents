"""PostgreSQL integration tests for ARP-011, ARP-012, ARP-013, and ARP-014."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select

from agent_reliability import AsyncClient, Client
from app.models import Span, Trace


def _bootstrap_project(http: httpx.Client, email: str) -> dict:
    http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Password123!", "name": "Tester"},
    )
    token = http.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "Password123!"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    org_id = http.post(
        "/api/v1/organizations/",
        json={"name": "PartA Org", "slug": f"parta-{uuid.uuid4().hex[:8]}"},
        headers=headers,
    ).json()["id"]
    project_id = http.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "PartA Project", "environment": "development"},
        headers=headers,
    ).json()["id"]
    full_key = http.post(
        f"/api/v1/projects/{project_id}/api-keys",
        json={"name": "parta-key"},
        headers=headers,
    ).json()["full_key"]
    return {"headers": headers, "org_id": org_id, "project_id": project_id, "api_key": full_key}


@pytest.mark.asyncio
async def test_idempotency_canonical_retry_vs_conflicting_payload_and_concurrency(
    live_api_url: str, db_session
):
    """ARP-012: identical retries succeed without inflating analytics; conflicting payloads return 409."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        ctx = _bootstrap_project(http, "arp012@example.com")
        api_key = ctx["api_key"]
        project_id = ctx["project_id"]

        start = datetime(2026, 2, 1, 10, 0, 0, tzinfo=timezone.utc)
        end = start + timedelta(milliseconds=120)
        trace_id = str(uuid.uuid4())
        s1_id = str(uuid.uuid4())
        s2_id = str(uuid.uuid4())

        base_payload = {
            "trace_id": trace_id,
            "name": "canonical-run",
            "status": "ended",
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "environment": "development",
            "metadata": {"b": 2, "a": 1},
            "created_at": start.isoformat(),
            "spans": [
                {
                    "span_id": s1_id,
                    "span_name": "root",
                    "span_type": "agent",
                    "status": "ended",
                    "start_time": start.isoformat(),
                    "end_time": end.isoformat(),
                    "attributes": {"y": "2", "x": "1"},
                },
                {
                    "span_id": s2_id,
                    "parent_span_id": s1_id,
                    "span_name": "llm",
                    "span_type": "llm",
                    "status": "ended",
                    "start_time": (start + timedelta(milliseconds=10)).isoformat(),
                    "end_time": end.isoformat(),
                    "input_tokens": 30,
                    "output_tokens": 20,
                    "total_tokens": 50,
                },
            ],
        }

        r_first = http.post("/api/v1/traces/", json=base_payload, headers={"X-API-Key": api_key})
        assert r_first.status_code == 201, r_first.text

        # Retry with reordered metadata/attributes, reordered spans, Z timestamp, different created_at
        canonical_retry = {
            "trace_id": trace_id,
            "name": "canonical-run",
            "status": "ended",
            "start_time": "2026-02-01T10:00:00Z",
            "end_time": "2026-02-01T10:00:00.120000Z",
            "environment": "development",
            "metadata": {"a": 1, "b": 2},
            "created_at": (end + timedelta(seconds=60)).isoformat(),
            "spans": [base_payload["spans"][1], base_payload["spans"][0]],
        }
        r_retry = http.post(
            "/api/v1/traces/batch",
            json={"traces": [canonical_retry]},
            headers={"X-API-Key": api_key},
        )
        assert r_retry.status_code == 200, r_retry.text
        assert r_retry.json()["duplicates"] == 1

        # Conflicting payload with same trace_id MUST return 409 and NOT overwrite DB
        conflicting = dict(base_payload, name="tampered-name")
        r_conflict = http.post("/api/v1/traces/", json=conflicting, headers={"X-API-Key": api_key})
        assert r_conflict.status_code == 409, r_conflict.text

        # Conflicting payload inside batch MUST be rejected (409)
        r_batch_conflict = http.post(
            "/api/v1/traces/batch",
            json={"traces": [conflicting]},
            headers={"X-API-Key": api_key},
        )
        assert r_batch_conflict.status_code == 200
        assert r_batch_conflict.json()["rejected"] == 1
        assert r_batch_conflict.json()["results"][0]["http_status"] == 409

        # Analytics untouched
        metrics = http.get(
            "/api/v1/analytics", params={"project_id": project_id}, headers=ctx["headers"]
        ).json()
        assert metrics["total_traces"] == 1
        assert metrics["total_tokens"] == 50

    # Persisted trace keeps original name
    persisted = (
        await db_session.execute(select(Trace).where(Trace.trace_id == trace_id))
    ).scalar_one()
    assert persisted.name == "canonical-run"

    # Concurrent conflicting submissions for a brand new trace_id: 1 wins (201), others reject (409)
    race_trace_id = str(uuid.uuid4())
    async with httpx.AsyncClient(base_url=live_api_url, timeout=10.0) as async_http:
        tasks = [
            async_http.post(
                "/api/v1/traces/",
                json={
                    "trace_id": race_trace_id,
                    "name": f"variant-{i}",
                    "status": "ended",
                    "start_time": start.isoformat(),
                    "end_time": end.isoformat(),
                    "environment": "development",
                    "spans": [],
                },
                headers={"X-API-Key": api_key},
            )
            for i in range(6)
        ]
        results = await asyncio.gather(*tasks)

    codes = [res.status_code for res in results]
    assert codes.count(201) == 1
    assert codes.count(409) == 5

    count = (
        await db_session.execute(
            select(func.count(Trace.trace_id)).where(Trace.trace_id == race_trace_id)
        )
    ).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_mixed_batch_delivery_semantics_sync_and_async_sdk(live_api_url: str, db_session):
    """ARP-013: valid traces persist even when mixed with invalid traces; SDK stats match PostgreSQL."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        ctx = _bootstrap_project(http, "arp013@example.com")
        api_key = ctx["api_key"]
        project_id = ctx["project_id"]

    # Sync Client mixed batch: 2 valid traces + 1 invalid cycle trace + 1 schema-invalid trace
    sync_client = Client(api_key=api_key, base_url=live_api_url, buffer_size=20, max_retries=2)
    with sync_client.trace("sync-valid-1") as t1:
        with sync_client.span("step", span_type="llm") as sp:
            sp.set_token_usage(input_tokens=10, output_tokens=5)
    with sync_client.trace("sync-valid-2") as t2:
        with sync_client.span("tool-step", span_type="tool"):
            pass

    now = datetime.now(timezone.utc)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    invalid_cycle_trace = {
        "trace_id": str(uuid.uuid4()),
        "name": "bad-cycle",
        "status": "ended",
        "start_time": now.isoformat(),
        "end_time": now.isoformat(),
        "environment": "development",
        "spans": [
            {
                "span_id": a,
                "parent_span_id": b,
                "span_name": "a",
                "span_type": "custom",
                "status": "ended",
                "start_time": now.isoformat(),
            },
            {
                "span_id": b,
                "parent_span_id": a,
                "span_name": "b",
                "span_type": "custom",
                "status": "ended",
                "start_time": now.isoformat(),
            },
        ],
    }
    invalid_schema_trace = {
        "trace_id": "not-a-uuid",
        "name": "bad-schema",
        "start_time": now.isoformat(),
        "spans": [],
    }
    sync_client._telemetry.enqueue(invalid_cycle_trace)
    sync_client._telemetry.enqueue(invalid_schema_trace)

    sync_client.flush()
    sync_stats = sync_client.get_stats()
    sync_client.close()

    assert sync_stats.delivered_traces == 2
    assert sync_stats.rejected_traces == 2
    assert sync_stats.retried_attempts == 0
    assert sync_stats.buffered_traces == 0

    # AsyncClient mixed batch: 1 valid + 1 duplicate (t1) + 1 missing-parent invalid
    async_client = AsyncClient(
        api_key=api_key, base_url=live_api_url, buffer_size=20, max_retries=2
    )
    async with async_client.trace("async-valid-3") as t3:
        async with async_client.span("async-llm", span_type="llm") as asp:
            asp.set_token_usage(input_tokens=20, output_tokens=10)

    # Enqueue duplicate of t1 and invalid missing-parent trace
    async_client._telemetry.enqueue(t1.to_dict(capture_content=False))
    async_client._telemetry.enqueue(
        {
            "trace_id": str(uuid.uuid4()),
            "name": "missing-parent",
            "status": "ended",
            "start_time": now.isoformat(),
            "environment": "development",
            "spans": [
                {
                    "span_id": str(uuid.uuid4()),
                    "parent_span_id": str(uuid.uuid4()),
                    "span_name": "orphan",
                    "span_type": "custom",
                    "status": "ended",
                    "start_time": now.isoformat(),
                }
            ],
        }
    )
    await async_client.flush()
    async_stats = async_client.get_stats()
    await async_client.close()

    assert async_stats.delivered_traces == 2  # t3 accepted + t1 duplicate
    assert async_stats.duplicate_traces == 1
    assert async_stats.rejected_traces == 1
    assert async_stats.retried_attempts == 0
    assert async_stats.buffered_traces == 0

    # Verify exact PostgreSQL persistence matches delivered unique traces (t1, t2, t3)
    persisted_ids = set(
        (
            await db_session.execute(
                select(Trace.trace_id).where(Trace.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    assert persisted_ids == {t1.trace_id, t2.trace_id, t3.trace_id}


@pytest.mark.asyncio
async def test_api_error_responses_sanitize_db_and_credential_details(live_api_url: str):
    """ARP-014: API error responses never leak SQL, DSNs, credentials, or internal tracebacks."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        ctx = _bootstrap_project(http, "arp014@example.com")
        api_key = ctx["api_key"]

        # 1. Validation error on registration must not echo password input
        bad_reg = http.post(
            "/api/v1/auth/register",
            json={"email": "not-an-email", "password": "pw"},
        )
        assert bad_reg.status_code == 422
        assert "pw" not in str(bad_reg.json())
        assert bad_reg.json().get("request_id")

        # 2. Colliding span_id across two traces triggers IntegrityError -> sanitized 409
        now = datetime.now(timezone.utc)
        shared_span_id = str(uuid.uuid4())
        r1 = http.post(
            "/api/v1/traces/",
            json={
                "trace_id": str(uuid.uuid4()),
                "name": "t1",
                "status": "ended",
                "start_time": now.isoformat(),
                "environment": "development",
                "spans": [
                    {
                        "span_id": shared_span_id,
                        "span_name": "s1",
                        "span_type": "custom",
                        "status": "ended",
                        "start_time": now.isoformat(),
                    }
                ],
            },
            headers={"X-API-Key": api_key},
        )
        assert r1.status_code == 201

        r2 = http.post(
            "/api/v1/traces/",
            json={
                "trace_id": str(uuid.uuid4()),
                "name": "t2",
                "status": "ended",
                "start_time": now.isoformat(),
                "environment": "development",
                "spans": [
                    {
                        "span_id": shared_span_id,
                        "span_name": "s2",
                        "span_type": "custom",
                        "status": "ended",
                        "start_time": now.isoformat(),
                    }
                ],
            },
            headers={"X-API-Key": api_key},
        )
        assert r2.status_code == 409
        body = r2.json()
        assert body["request_id"]
        for forbidden in ("INSERT", "SELECT", "asyncpg", "psycopg", "Key (", "spans_pkey", "postgresql"):
            assert forbidden.lower() not in body["detail"].lower()
