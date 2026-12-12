"""Multi-user, multi-organization, multi-project security and tenant isolation tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
import pytest


def _setup_tenant(http: httpx.Client, email: str, slug_prefix: str) -> dict:
    http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Password123!", "name": slug_prefix},
    )
    token = http.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "Password123!"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    org = http.post(
        "/api/v1/organizations/",
        json={"name": f"{slug_prefix} Org", "slug": f"{slug_prefix}-{uuid.uuid4().hex[:8]}"},
        headers=headers,
    ).json()

    p1 = http.post(
        f"/api/v1/organizations/{org['id']}/projects",
        json={"name": f"{slug_prefix}-p1", "environment": "development"},
        headers=headers,
    ).json()
    p2 = http.post(
        f"/api/v1/organizations/{org['id']}/projects",
        json={"name": f"{slug_prefix}-p2", "environment": "production"},
        headers=headers,
    ).json()

    k1 = http.post(
        f"/api/v1/projects/{p1['id']}/api-keys",
        json={"name": "k1"},
        headers=headers,
    ).json()
    k2 = http.post(
        f"/api/v1/projects/{p2['id']}/api-keys",
        json={"name": "k2"},
        headers=headers,
    ).json()

    return {
        "headers": headers,
        "org_id": org["id"],
        "p1_id": p1["id"],
        "p2_id": p2["id"],
        "k1": k1["full_key"],
        "k1_id": k1["id"],
        "k2": k2["full_key"],
    }


def _ingest_sample_trace(http: httpx.Client, api_key: str, name: str) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    trace_id = str(uuid.uuid4())
    span_id = str(uuid.uuid4())
    resp = http.post(
        "/api/v1/traces/",
        json={
            "trace_id": trace_id,
            "name": name,
            "status": "started",
            "start_time": now.isoformat(),
            "environment": "development",
            "spans": [
                {
                    "span_id": span_id,
                    "span_name": f"{name}-span",
                    "span_type": "llm",
                    "status": "ended",
                    "start_time": now.isoformat(),
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                }
            ],
        },
        headers={"X-API-Key": api_key},
    )
    assert resp.status_code == 201, resp.text
    return trace_id, span_id


def test_api_key_cannot_read_traces_spans_analytics_or_admin_resources(live_api_url: str):
    """Ingestion API keys must be rejected on all reading and administrative endpoints."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        tenant = _setup_tenant(http, "apikey-sec@example.com", "apikeysec")
        trace_id, _ = _ingest_sample_trace(http, tenant["k1"], "secret-trace")
        api_headers = {"X-API-Key": tenant["k1"]}

        blocked_gets = [
            f"/api/v1/traces/?project_id={tenant['p1_id']}",
            f"/api/v1/traces/{trace_id}?project_id={tenant['p1_id']}",
            f"/api/v1/traces/{trace_id}/spans?project_id={tenant['p1_id']}",
            f"/api/v1/analytics?project_id={tenant['p1_id']}",
            "/api/v1/organizations/",
            f"/api/v1/organizations/{tenant['org_id']}",
            f"/api/v1/projects/?org_id={tenant['org_id']}",
            f"/api/v1/projects/{tenant['p1_id']}",
            f"/api/v1/projects/{tenant['p1_id']}/traces",
            f"/api/v1/projects/{tenant['p1_id']}/analytics",
            f"/api/v1/projects/{tenant['p1_id']}/api-keys",
            f"/api/v1/api-keys/?project_id={tenant['p1_id']}",
        ]
        for url in blocked_gets:
            resp = http.get(url, headers=api_headers)
            assert resp.status_code == 401, f"Expected 401 for {url}, got {resp.status_code}"

        # API key also cannot finalize traces, create projects/orgs, or create/revoke keys
        assert (
            http.post(
                f"/api/v1/traces/{trace_id}/finalize?project_id={tenant['p1_id']}",
                headers=api_headers,
            ).status_code
            == 401
        )
        assert (
            http.post(
                f"/api/v1/projects/{tenant['p1_id']}/api-keys",
                json={"name": "escalate"},
                headers=api_headers,
            ).status_code
            == 401
        )
        assert (
            http.delete(
                f"/api/v1/api-keys/{tenant['k1_id']}",
                headers=api_headers,
            ).status_code
            == 401
        )


def test_explicit_project_selection_and_multi_project_isolation(live_api_url: str):
    """User auth requires explicit project_id and scopes traces/spans/analytics strictly to that project."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        tenant = _setup_tenant(http, "multiproj@example.com", "multiproj")
        t1_id, _ = _ingest_sample_trace(http, tenant["k1"], "p1-trace")
        t2_id, _ = _ingest_sample_trace(http, tenant["k2"], "p2-trace")

        # Missing explicit project_id must fail (no implicit first-project selection)
        assert http.get("/api/v1/traces/", headers=tenant["headers"]).status_code == 422
        assert http.get("/api/v1/analytics", headers=tenant["headers"]).status_code == 422

        # Listing P1 only sees t1; listing P2 only sees t2
        p1_list = http.get(
            "/api/v1/traces/",
            params={"project_id": tenant["p1_id"]},
            headers=tenant["headers"],
        )
        assert p1_list.status_code == 200
        assert [t["trace_id"] for t in p1_list.json()["data"]] == [t1_id]

        p2_list = http.get(
            "/api/v1/traces/",
            params={"project_id": tenant["p2_id"]},
            headers=tenant["headers"],
        )
        assert p2_list.status_code == 200
        assert [t["trace_id"] for t in p2_list.json()["data"]] == [t2_id]

        # Querying t1 under P2's project_id must return 404 (including spans and finalize!)
        assert (
            http.get(
                f"/api/v1/traces/{t1_id}",
                params={"project_id": tenant["p2_id"]},
                headers=tenant["headers"],
            ).status_code
            == 404
        )
        assert (
            http.get(
                f"/api/v1/traces/{t1_id}/spans",
                params={"project_id": tenant["p2_id"]},
                headers=tenant["headers"],
            ).status_code
            == 404
        )
        assert (
            http.post(
                f"/api/v1/traces/{t1_id}/finalize",
                params={"project_id": tenant["p2_id"]},
                headers=tenant["headers"],
            ).status_code
            == 404
        )

        # Finalize t1 under its own project_id succeeds and updates duration
        fin = http.post(
            f"/api/v1/traces/{t1_id}/finalize",
            params={"project_id": tenant["p1_id"]},
            headers=tenant["headers"],
        )
        assert fin.status_code == 200
        assert fin.json()["status"] == "finalized"


def test_cross_organization_isolation_and_trace_id_collision(live_api_url: str):
    """Users from Org B cannot view, modify, or overwrite Org A resources or traces."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as http:
        tenant_a = _setup_tenant(http, "org-a@example.com", "orga")
        tenant_b = _setup_tenant(http, "org-b@example.com", "orgb")

        trace_a, _ = _ingest_sample_trace(http, tenant_a["k1"], "org-a-trace")

        # Tenant B cannot read Org A, Project A1, API keys, traces, spans, or analytics
        assert http.get(f"/api/v1/organizations/{tenant_a['org_id']}", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/organizations/{tenant_a['org_id']}/projects", headers=tenant_b["headers"]).status_code == 403
        assert http.post(
            f"/api/v1/organizations/{tenant_a['org_id']}/projects",
            json={"name": "hijack"},
            headers=tenant_b["headers"],
        ).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}/traces", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}/traces/{trace_a}", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}/traces/{trace_a}/spans", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}/analytics", headers=tenant_b["headers"]).status_code == 403
        assert http.get(f"/api/v1/projects/{tenant_a['p1_id']}/api-keys", headers=tenant_b["headers"]).status_code == 403
        assert http.delete(f"/api/v1/api-keys/{tenant_a['k1_id']}", headers=tenant_b["headers"]).status_code == 403

        # Tenant B's API key cannot overwrite Tenant A's trace_id
        now = datetime.now(timezone.utc)
        collision = http.post(
            "/api/v1/traces/",
            json={
                "trace_id": trace_a,
                "name": "overwrite-attempt",
                "status": "ended",
                "start_time": now.isoformat(),
                "environment": "development",
                "spans": [],
            },
            headers={"X-API-Key": tenant_b["k1"]},
        )
        assert collision.status_code == 409

        # Unauthenticated requests rejected
        assert http.get("/api/v1/organizations/").status_code == 401
        assert http.post("/api/v1/traces/", json={}).status_code == 401
