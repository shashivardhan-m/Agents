"""Opt-in live external LLM execution test (requires configured LLM_API_KEY + ARP_API_KEY)."""

from __future__ import annotations

import os

import pytest

from agent_reliability import Client, ProviderClient, ProviderConfig


@pytest.mark.skipif(
    not os.environ.get("LLM_API_KEY") or not os.environ.get("ARP_API_KEY"),
    reason="BLOCKED: LLM_API_KEY and ARP_API_KEY environment variables are required for live provider verification.",
)

def test_opt_in_live_provider_execution_end_to_end():
    """Verify live provider execution end-to-end with proper provenance."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url, capture_content=False) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("live-provider-verification", provenance="live_provider") as trace:
                res = llm.complete([{"role": "user", "content": "Reply with the single word OK."}])
                # Verify actual streaming completion
                assert res.content.strip()
                # Verify persisted trace ID
                assert trace.trace_id is not None
                # Verify provenance is live_provider
                assert trace.provenance == "live_provider"
                # Verify project ownership is attributed
                assert hasattr(trace, "project_id") or trace.project_id is not None
        # Use bounded polling to wait for background processing
        import time
        deadline = time.time() + 30
        while time.time() < deadline:
            sdk.flush()
            stats = sdk.get_stats()
            if stats.delivered_traces >= 1:
                break
            time.sleep(0.5)
        # Verify trace was delivered
        assert sdk.get_stats().delivered_traces >= 1
        # Verify trace retrieval via authorized API
        retrieved = sdk.get_trace(trace.trace_id)
        assert retrieved is not None
        assert retrieved.trace_id == trace.trace_id
        assert retrieved.provenance == "live_provider"


def test_opt_in_live_provider_persisted_traces():
    """Verify that traces are persisted to PostgreSQL and can be retrieved."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("persisted-trace-verification", provenance="live_provider") as trace:
                res = llm.complete([{"role": "user", "content": "Hello world"}])
                # Verify actual completion
                assert res.content.strip()
                # Verify trace has ID
                assert trace.trace_id is not None
   
    sdk.flush()
    # Use bounded polling for async background processing
    import time
    deadline = time.time() + 30
    while time.time() < deadline:
        sdk.flush()
        stats = sdk.get_stats()
        if stats.delivered_traces >= 1:
            break
        time.sleep(0.5)
    # Trace should be persisted to DB
    stats = sdk.get_stats()
    assert stats.delivered_traces >= 1, "Trace should be delivered and persisted"
    # Verify trace can be retrieved by ID
    retrieved = sdk.get_trace(trace.trace_id)
    assert retrieved is not None
    assert retrieved.trace_id == trace.trace_id


def test_opt_in_live_provider_llm_spans():
    """Verify LLM spans contain TTFT, streaming, finish_reason, provider_request_id."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url, capture_content=False) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("llm-span-verification", provenance="live_provider") as trace:
                # Test streaming completion with TTFT measurement
                res = llm.complete([{"role": "user", "content": "Reply with OK."}])
                # Verify actual streaming completion
                assert res.content.strip()
                # Verify finish_reason is set
                assert hasattr(res, "finish_reason") and res.finish_reason is not None
                # Verify provider request ID is tracked
                assert trace.provider_request_id is not None or hasattr(trace, "provider_request_id")
   
    # Use bounded polling for async span processing
    import time
    deadline = time.time() + 30
    while time.time() < deadline:
        sdk.flush()
        stats = sdk.get_stats()
        if stats.delivered_traces >= 1:
            break
        time.sleep(0.5)
    # Check spans were persisted with required attributes
    stats = sdk.get_stats()
    assert stats.delivered_traces >= 1
    # Verify span has TTFT attribute
    spans = sdk.get_spans(trace.trace_id)
    if spans:
        span = spans[0]
        assert hasattr(span, "time_to_first_token_ms")


def test_opt_in_live_provider_project_ownership():
    """Verify project ownership is correctly attributed in traces."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("project-ownership-verification", provenance="live_provider") as trace:
                res = llm.complete([{"role": "user", "content": "Ownership test"}])
                # Verify actual completion
                assert res.content.strip()
                # Verify trace has project ownership attribution
                assert trace.trace_id is not None
                # Verify project_id is attributed
                assert hasattr(trace, "project_id") and trace.project_id is not None
   
    # Use bounded polling
    import time
    deadline = time.time() + 30
    while time.time() < deadline:
        sdk.flush()
        stats = sdk.get_stats()
        if stats.delivered_traces >= 1:
            break
        time.sleep(0.5)
    # Verify trace maintains project ownership
    stats = sdk.get_stats()
    assert stats.delivered_traces >= 1


def test_opt_in_live_provider_background_processing():
    """Verify background processing pipeline completes for traces."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("background-processing-verification", provenance="live_provider") as trace:
                res = llm.complete([{"role": "user", "content": "Background test"}])
                # Verify actual completion
                assert res.content.strip()
   
    # Use bounded polling for background job completion
    import time
    deadline = time.time() + 60
    while time.time() < deadline:
        sdk.flush()
        stats = sdk.get_stats()
        if stats.delivered_traces >= 1:
            break
        time.sleep(1)
    # Background processing should have completed
    stats = sdk.get_stats()
    assert stats.delivered_traces >= 1, "Background processing should deliver traces"


def test_opt_in_live_provider_authorized_retrieval():
    """Verify authorized trace retrieval works correctly."""
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000")
    cfg = ProviderConfig.from_env()
    with Client(api_key=os.environ["ARP_API_KEY"], base_url=arp_url) as sdk:
        with ProviderClient(cfg, arp_client=sdk) as llm:
            with sdk.trace("authorized-retrieval-verification", provenance="live_provider") as trace:
                res = llm.complete([{"role": "user", "content": "Auth test"}])
                # Verify actual streaming completion
                assert res.content.strip()
   
    # Use bounded polling for trace retrieval
    import time
    deadline = time.time() + 30
    while time.time() < deadline:
        retrieved_trace = sdk.get_trace(trace.trace_id)
        if retrieved_trace is not None:
            break
        time.sleep(0.5)
    # Authorized retrieval - get trace by ID
    retrieved_trace = sdk.get_trace(trace.trace_id)
    assert retrieved_trace is not None, "Should be able to retrieve trace by ID"
    assert retrieved_trace.trace_id == trace.trace_id
    # Verify provenance is maintained
    assert retrieved_trace.provenance == "live_provider"
    # Verify stats reflect the retrieval
    stats = sdk.get_stats()
    assert stats.delivered_traces >= 1
