"""Full end-to-end integration tests against real PostgreSQL and FastAPI."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import func, select

from agent_reliability import AsyncClient, Client
from app.models import Span, Trace


def _register_and_login(
    http: httpx.Client,
    email: str,
    password: str = "StrongPass123!",
    name: str = "Test Engineer",
) -> tuple[dict, str]:
    reg = http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": name},
    )
    assert reg.status_code == 201, reg.text

    login = http.post(
        "/api/v1/auth/login",
        data={"username": email, "password": password},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return reg.json(), token


@pytest.mark.asyncio
async def test_full_phase1a_workflow_sync_and_async_sdk(live_api_url: str, db_session):
    """Execute the complete 20-step workflow with sync Client, then repeat with AsyncClient."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        # 1-2. Register and authenticate primary user
        _, user1_token = _register_and_login(http, "owner1@example.com", name="Owner One")
        auth1 = {"Authorization": f"Bearer {user1_token}"}

        # Register secondary org user for step 20
        _, user2_token = _register_and_login(http, "owner2@example.com", name="Owner Two")
        auth2 = {"Authorization": f"Bearer {user2_token}"}

        # 3. Create organization
        org_resp = http.post(
            "/api/v1/organizations/",
            json={"name": "Acme Agents", "slug": f"acme-{uuid.uuid4().hex[:8]}"},
            headers=auth1,
        )
        assert org_resp.status_code == 201, org_resp.text
        org_id = org_resp.json()["id"]

        # Create second organization for step 20
        org2_resp = http.post(
            "/api/v1/organizations/",
            json={"name": "Rival Org", "slug": f"rival-{uuid.uuid4().hex[:8]}"},
            headers=auth2,
        )
        assert org2_resp.status_code == 201, org2_resp.text

        # 4. Create project
        proj_resp = http.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={
                "name": "Support Agent",
                "description": "Production triage agent",
                "environment": "production",
            },
            headers=auth1,
        )
        assert proj_resp.status_code == 201, proj_resp.text
        project_id = proj_resp.json()["id"]

        # 5. Generate API key
        key_resp = http.post(
            f"/api/v1/projects/{project_id}/api-keys",
            json={"name": "sdk-ingest-key"},
            headers=auth1,
        )
        assert key_resp.status_code == 201, key_resp.text
        key_data = key_resp.json()
        key_id = key_data["id"]
        full_key = key_data["full_key"]
        assert len(full_key) > 8

        # 6-8. Sync SDK creates trace with nested spans and submits using ONLY project API key
        sync_client = Client(
            api_key=full_key,
            base_url=live_api_url,
            buffer_size=10,
            capture_content=True,
        )
        with sync_client.trace(
            "customer-support-run",
            environment="production",
            metadata={"ticket_id": "T-101"},
        ) as sync_trace:
            with sync_client.span("agent-orchestrator", span_type="agent") as root_span:
                time.sleep(0.01)
                with sync_client.span("retrieve-kb", span_type="retrieval") as child_span:
                    assert child_span.parent_span_id == root_span.span_id
                    time.sleep(0.005)
                with sync_client.span("generate-reply", span_type="llm") as llm_span:
                    assert llm_span.parent_span_id == root_span.span_id
                    llm_span.set_provider("openai", "gpt-4o")
                    llm_span.set_cost(input_tokens=120, output_tokens=80, cost=0.012)
                    time.sleep(0.005)

        sync_client.flush()
        # 9. Verify successful delivery
        assert sync_client.stats.delivered_traces == 1
        assert sync_client.stats.rejected_traces == 0
        sync_payload = sync_trace.to_dict(capture_content=True)
        sync_client.close()

        # 10. Verify persisted database records directly in PostgreSQL
        db_trace = (
            await db_session.execute(select(Trace).where(Trace.trace_id == sync_trace.trace_id))
        ).scalar_one_or_none()
        assert db_trace is not None
        assert str(db_trace.project_id) == project_id
        assert db_trace.status.value == "ended"
        assert db_trace.end_time is not None
        assert db_trace.duration_ms is not None and db_trace.duration_ms > 0
        assert db_trace.trace_metadata == {"ticket_id": "T-101"}

        db_spans = (
            await db_session.execute(select(Span).where(Span.trace_id == sync_trace.trace_id))
        ).scalars().all()
        assert len(db_spans) == 3

        # 11-14. Retrieve trace using authorized user credentials + explicit project_id
        get_resp = http.get(
            f"/api/v1/traces/{sync_trace.trace_id}",
            params={"project_id": project_id},
            headers=auth1,
        )
        assert get_resp.status_code == 200, get_resp.text
        tree = get_resp.json()
        assert tree["trace_id"] == sync_trace.trace_id
        assert tree["status"] == "ended"
        assert tree["duration_ms"] > 0
        assert len(tree["spans"]) == 1  # single root span
        root_node = tree["spans"][0]
        assert root_node["span_name"] == "agent-orchestrator"
        assert root_node["status"] == "ended"
        assert len(root_node["children"]) == 2
        llm_node = root_node["children"][1]
        assert llm_node["span_name"] == "generate-reply"
        assert llm_node["provider"] == "openai"
        assert llm_node["model"] == "gpt-4o"
        assert llm_node["input_tokens"] == 120
        assert llm_node["output_tokens"] == 80
        assert llm_node["total_tokens"] == 200
        assert llm_node["estimated_cost"] == pytest.approx(0.012)

        # 15. Verify analytics
        analytics_resp = http.get(
            "/api/v1/analytics",
            params={"project_id": project_id},
            headers=auth1,
        )
        assert analytics_resp.status_code == 200, analytics_resp.text
        metrics = analytics_resp.json()
        assert metrics["total_traces"] == 1
        assert metrics["successful_executions"] == 1
        assert metrics["failed_executions"] == 0
        assert metrics["total_input_tokens"] == 120
        assert metrics["total_output_tokens"] == 80
        assert metrics["total_tokens"] == 200
        assert metrics["estimated_cost_usd"] == pytest.approx(0.012)
        assert metrics["model_distribution"] == {"gpt-4o": 1}

        # 16-17. Submit duplicate trace and verify analytics are NOT inflated
        dup_resp = http.post(
            "/api/v1/traces/batch",
            json={"traces": [sync_payload]},
            headers={"X-API-Key": full_key},
        )
        assert dup_resp.status_code == 200, dup_resp.text
        assert dup_resp.json()["duplicates"] == 1
        assert dup_resp.json()["accepted"] == 0

        analytics_after_dup = http.get(
            f"/api/v1/projects/{project_id}/analytics",
            headers=auth1,
        )
        assert analytics_after_dup.status_code == 200
        assert analytics_after_dup.json()["total_traces"] == 1
        assert analytics_after_dup.json()["total_tokens"] == 200

        # Repeat ingestion workflow using AsyncClient
        async with AsyncClient(
            api_key=full_key,
            base_url=live_api_url,
            buffer_size=10,
        ) as async_client:
            async with async_client.trace("async-agent-run", environment="production") as atrace:
                async with async_client.span("async-root", span_type="agent") as aroot:
                    async with async_client.span("async-llm", span_type="llm") as allm:
                        assert allm.parent_span_id == aroot.span_id
                        allm.set_provider("anthropic", "claude-3-5-sonnet")
                        allm.set_cost(input_tokens=50, output_tokens=30, cost=0.004)
                        await asyncio.sleep(0.005)
            await async_client.flush()
            assert async_client.stats.delivered_traces == 1

        # Verify both sync + async traces appear in analytics and trace tree
        async_tree_resp = http.get(
            f"/api/v1/projects/{project_id}/traces/{atrace.trace_id}",
            headers=auth1,
        )
        assert async_tree_resp.status_code == 200
        async_tree = async_tree_resp.json()
        assert async_tree["status"] == "ended"
        assert len(async_tree["spans"]) == 1
        assert len(async_tree["spans"][0]["children"]) == 1
        assert async_tree["spans"][0]["children"][0]["total_tokens"] == 80

        combined_metrics = http.get(
            "/api/v1/analytics",
            params={"project_id": project_id},
            headers=auth1,
        ).json()
        assert combined_metrics["total_traces"] == 2
        assert combined_metrics["total_input_tokens"] == 170
        assert combined_metrics["total_output_tokens"] == 110
        assert combined_metrics["total_tokens"] == 280
        assert combined_metrics["model_distribution"] == {"gpt-4o": 1, "claude-3-5-sonnet": 1}

        # 20. Verify another organization cannot access or modify the trace
        forbidden_get = http.get(
            f"/api/v1/traces/{sync_trace.trace_id}",
            params={"project_id": project_id},
            headers=auth2,
        )
        assert forbidden_get.status_code == 403

        forbidden_finalize = http.post(
            f"/api/v1/traces/{sync_trace.trace_id}/finalize",
            params={"project_id": project_id},
            headers=auth2,
        )
        assert forbidden_finalize.status_code == 403

        # 18. Revoke API key
        revoke_resp = http.delete(
            f"/api/v1/projects/{project_id}/api-keys/{key_id}",
            headers=auth1,
        )
        assert revoke_resp.status_code == 204, revoke_resp.text

        # 19. Verify subsequent ingestion is rejected
        rejected_http = http.post(
            "/api/v1/traces/batch",
            json={"traces": [sync_payload]},
            headers={"X-API-Key": full_key},
        )
        assert rejected_http.status_code == 401

        revoked_sdk = Client(api_key=full_key, base_url=live_api_url, max_retries=2)
        with revoked_sdk.trace("after-revoke"):
            pass
        revoked_sdk.flush()
        assert revoked_sdk.stats.rejected_traces == 1
        assert revoked_sdk.stats.retried_attempts == 0
        revoked_sdk.close()


@pytest.mark.asyncio
async def test_atomic_rollback_and_concurrent_duplicate_idempotency(live_api_url: str, db_session):
    """Failed span insert rolls back trace; concurrent duplicate submissions produce exactly one trace."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        _, token = _register_and_login(http, "atomic@example.com")
        auth = {"Authorization": f"Bearer {token}"}
        org_id = http.post(
            "/api/v1/organizations/",
            json={"name": "Atomic Org", "slug": f"atomic-{uuid.uuid4().hex[:8]}"},
            headers=auth,
        ).json()["id"]
        project_id = http.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={"name": "Atomic Proj", "environment": "development"},
            headers=auth,
        ).json()["id"]
        full_key = http.post(
            f"/api/v1/projects/{project_id}/api-keys",
            json={"name": "key"},
            headers=auth,
        ).json()["full_key"]

        # Seed trace 1 with a known span_id
        now = datetime.now(timezone.utc)
        existing_span_id = str(uuid.uuid4())
        trace1_id = str(uuid.uuid4())
        r1 = http.post(
            "/api/v1/traces/",
            json={
                "trace_id": trace1_id,
                "name": "seed-trace",
                "status": "ended",
                "start_time": now.isoformat(),
                "end_time": (now + timedelta(milliseconds=10)).isoformat(),
                "environment": "development",
                "spans": [
                    {
                        "span_id": existing_span_id,
                        "span_name": "seed-span",
                        "span_type": "custom",
                        "status": "ended",
                        "start_time": now.isoformat(),
                        "end_time": (now + timedelta(milliseconds=5)).isoformat(),
                    }
                ],
            },
            headers={"X-API-Key": full_key},
        )
        assert r1.status_code == 201, r1.text

        # Attempt trace 2 with a colliding span_id -> span insert fails -> trace 2 MUST roll back
        trace2_id = str(uuid.uuid4())
        r2 = http.post(
            "/api/v1/traces/",
            json={
                "trace_id": trace2_id,
                "name": "should-rollback",
                "status": "ended",
                "start_time": now.isoformat(),
                "end_time": (now + timedelta(milliseconds=20)).isoformat(),
                "environment": "development",
                "spans": [
                    {
                        "span_id": existing_span_id,
                        "span_name": "colliding-span",
                        "span_type": "custom",
                        "status": "ended",
                        "start_time": now.isoformat(),
                    }
                ],
            },
            headers={"X-API-Key": full_key},
        )
        assert r2.status_code == 409

    # Verify trace 2 does NOT exist in PostgreSQL
    rolled_back = (
        await db_session.execute(select(Trace).where(Trace.trace_id == trace2_id))
    ).scalar_one_or_none()
    assert rolled_back is None

    # Concurrent duplicate ingestion of trace3_id
    trace3_id = str(uuid.uuid4())
    span3_id = str(uuid.uuid4())
    payload = {
        "trace_id": trace3_id,
        "name": "concurrent-trace",
        "status": "ended",
        "start_time": now.isoformat(),
        "end_time": (now + timedelta(milliseconds=50)).isoformat(),
        "environment": "development",
        "spans": [
            {
                "span_id": span3_id,
                "span_name": "work",
                "span_type": "llm",
                "status": "ended",
                "start_time": now.isoformat(),
                "end_time": (now + timedelta(milliseconds=40)).isoformat(),
                "input_tokens": 25,
                "output_tokens": 15,
                "total_tokens": 40,
            }
        ],
    }

    async with httpx.AsyncClient(base_url=live_api_url, timeout=10.0) as async_http:
        responses = await asyncio.gather(
            *(
                async_http.post(
                    "/api/v1/traces/",
                    json=payload,
                    headers={"X-API-Key": full_key},
                )
                for _ in range(8)
            )
        )
    assert all(resp.status_code == 201 for resp in responses), [r.text for r in responses]

    trace_count = (
        await db_session.execute(
            select(func.count(Trace.trace_id)).where(Trace.trace_id == trace3_id)
        )
    ).scalar_one()
    span_count = (
        await db_session.execute(
            select(func.count(Span.span_id)).where(Span.trace_id == trace3_id)
        )
    ).scalar_one()
    assert trace_count == 1
    assert span_count == 1
