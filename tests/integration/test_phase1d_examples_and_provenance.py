"""PostgreSQL integration tests for RAG, tool-calling, research, failure-demo, and provenance."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from pathlib import Path

import httpx

from agent_reliability import Client, ProviderClient, ProviderConfig

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_examples_provenance_analytics_and_waterfall_fields(
    clean_database,
    live_api_url: str,
):
    with httpx.Client(base_url=live_api_url, timeout=15.0) as http:
        slug = f"ex-{uuid.uuid4().hex[:8]}"
        email = f"{slug}@example.com"
        reg = http.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "StrongPassword123!", "name": "Ex Tester"},
        )
        assert reg.status_code == 201
        login = http.post(
            "/api/v1/auth/login",
            data={"username": email, "password": "StrongPassword123!"},
        )
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        org = http.post("/api/v1/organizations/", json={"name": f"Org {slug}", "slug": slug}, headers=headers)
        assert org.status_code == 201
        org_id = org.json()["id"]
        proj = http.post(
            f"/api/v1/organizations/{org_id}/projects",
            json={"name": "AI Apps", "environment": "development"},
            headers=headers,
        )
        assert proj.status_code == 201
        project_id = proj.json()["id"]
        key_resp = http.post(
            f"/api/v1/projects/{project_id}/api-keys",
            json={"name": "examples-key"},
            headers=headers,
        )
        assert key_resp.status_code == 201
        api_key = key_resp.json()["full_key"]

    rag_mod = _load_module("ex_rag_mod", "examples/rag-agent/main.py")
    tool_mod = _load_module("ex_tool_mod", "examples/tool-calling-agent/main.py")
    res_mod = _load_module("ex_res_mod", "examples/research-agent/main.py")
    fail_mod = _load_module("ex_fail_mod", "examples/failure-demo/main.py")

    with Client(api_key=api_key, base_url=live_api_url, capture_content=True) as sdk:
        rag_out = rag_mod.run_rag_query(
            "How does transactional outbox survive Redis outage?",
            arp_client=sdk,
            provider_config=ProviderConfig(
                provider="groq",
                model="llama-3.3-70b-versatile",
                base_url="https://api.fixture.local/openai/v1",
                api_key="fixture-key",
            ),
            llm_transport=rag_mod._build_local_test_double_transport(),
            provenance="deterministic_fixture",
        )
        assert rag_out["citations"]

        tool_out = tool_mod.run_tool_calling_agent(
            "Compute 15% of 120",
            arp_client=sdk,
            provider_config=ProviderConfig(
                provider="openai",
                model="gpt-4o-mini",
                base_url="https://api.fixture.local/v1",
                api_key="fixture-key",
            ),
            llm_transport=tool_mod._build_local_tool_double(),
            provenance="deterministic_fixture",
        )
        assert "18.0" in tool_out["answer"]

        res_out = res_mod.run_research_workflow(
            "ARP telemetry",
            arp_client=sdk,
            provider_config=ProviderConfig(
                provider="groq",
                model="llama-3.3-70b-versatile",
                base_url="https://api.fixture.local/openai/v1",
                api_key="fixture-key",
            ),
            llm_transport=res_mod._build_local_research_double(),
            provenance="deterministic_fixture",
        )
        assert res_out["sources"]

        # Streaming span with TTFT
        sse = (
            'data: {"id":"stream-ex","choices":[{"delta":{"content":"Hi "}}]}\n\n'
            'data: {"id":"stream-ex","choices":[{"delta":{"content":"there"},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":10,"completion_tokens":4,"total_tokens":14}}\n\n'
            "data: [DONE]\n\n"
        )
        with sdk.trace("stream-demo", provenance="deterministic_fixture"):
            with ProviderClient(
                ProviderConfig(
                    provider="groq",
                    model="llama-3.3-70b-versatile",
                    base_url="https://api.fixture.local/openai/v1",
                    api_key="fixture-key",
                ),
                arp_client=sdk,
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=sse)),
            ) as llm:
                list(llm.stream([{"role": "user", "content": "hi"}]))

        failures = fail_mod.run_failure_demonstrations(sdk)
        assert len(failures) == 7
        for item in failures.values():
            assert item["status"] == "captured_error"

        sdk.flush()
        stats = sdk.get_stats()
        assert stats.delivered_traces == 11
        assert stats.rejected_traces == 0

    with httpx.Client(base_url=live_api_url, timeout=15.0) as http:
        metrics = http.get(
            f"/api/v1/projects/{project_id}/analytics", headers=headers
        )
        assert metrics.status_code == 200, metrics.text
        m = metrics.json()
        assert m["total_traces"] == 11
        assert m["provenance_breakdown"]["deterministic_fixture"] == 4
        assert m["provenance_breakdown"]["failure_demo"] == 7
        assert m["streaming_spans"] >= 2
        assert m["avg_ttft_ms"] is not None
        assert m["tool_error_spans"] >= 2
        assert m["provider_error_spans"] >= 5
        assert m["provider_distribution"]["groq"] >= 1

        filtered_fix = http.get(
            f"/api/v1/projects/{project_id}/traces",
            params={"provenance": "deterministic_fixture"},
            headers=headers,
        ).json()
        assert filtered_fix["meta"]["total"] == 4
        assert all(t["provenance"] == "deterministic_fixture" for t in filtered_fix["data"])

        tree = http.get(
            f"/api/v1/projects/{project_id}/traces/{rag_out['trace_id']}",
            headers=headers,
        ).json()
        assert tree["provenance"] == "deterministic_fixture"
        assert tree["span_count"] >= 4
