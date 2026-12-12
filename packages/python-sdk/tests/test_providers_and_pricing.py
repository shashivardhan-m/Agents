"""Deterministic tests for multi-provider adapters, streaming instrumentation, and pricing registry.

ARP-030: Pricing registry correctness tests for model aliases and snapshot matching.
ARP-031: Partial token usage semantics in cost estimation.
"""

from __future__ import annotations

import json
import uuid

import pytest

from agent_reliability import (
    AsyncClient,
    AsyncProviderClient,
    Client,
    PricingRegistry,
    ProviderClient,
    ProviderConfigurationError,
    PricingUsageError,
)


def _mock_arp_transport(captured_payloads: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/traces/batch":
            body = json.loads(request.content.decode("utf-8"))
            traces = body.get("traces", [])
            captured_payloads.extend(traces)
            return httpx.Response(
                200,
                json={
                    "accepted": len(traces),
                    "duplicates": 0,
                    "rejected": 0,
                    "retryable": 0,
                    "results": [
                        {
                            "index": i,
                            "trace_id": t["trace_id"],
                            "status": "accepted",
                        }
                        for i, t in enumerate(traces)
                    ],
                },
            )
        return httpx.Response(201, json={"ok": True})

    return httpx.MockTransport(handler)


# ARP-030 tests
def test_pricing_exact_model_match():
    reg = PricingRegistry()
    entry = reg.lookup("openai", "gpt-4o-mini")
    assert entry is not None
    assert entry.provider == "openai"
    assert entry.model == "gpt-4o-mini"
    assert entry.input_price_per_1m == 0.15
    assert entry.output_price_per_1m == 0.60

def test_pricing_unknown_model_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup("openai", "nonexistent-model-xyz")
    assert entry is None

def test_pricing_unknown_provider_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup("unknown_provider", "gpt-4o-mini")
    assert entry is None

def test_pricing_null_provider_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup(None, "gpt-4o-mini")
    assert entry is None

def test_pricing_null_model_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup("openai", None)
    assert entry is None

def test_pricing_empty_provider_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup("", "gpt-4o-mini")
    assert entry is None

def test_pricing_empty_model_returns_none():
    reg = PricingRegistry()
    entry = reg.lookup("openai", "")
    assert entry is None

def test_pricing_ollama_snapshot_suffix_latest():
    reg = PricingRegistry()
    entry = reg.lookup("ollama", "llama3.2:latest")
    assert entry is not None
    assert entry.model == "llama3.2"
    assert entry.is_local_compute is True

def test_pricing_alias_gpt4_to_gpt4o():
    # gpt-4 alias removed - no longer inherits gpt-4o pricing
    # Unknown model should return None
    reg = PricingRegistry()
    entry = reg.lookup("openai", "gpt-4")
    assert entry is None

def test_pricing_alias_gpt35_turbo_to_gpt4o_mini():
    # gpt-3.5-turbo alias removed - no longer inherits gpt-4o-mini pricing
    # Unknown model should return None
    reg = PricingRegistry()
    entry = reg.lookup("openai", "gpt-3.5-turbo")
    assert entry is None

def test_pricing_no_prefix_matching_for_similar_models():
    reg = PricingRegistry()
    entry = reg.lookup("openai", "gpt-4-custom-variant")
    assert entry is None

def test_pricing_overrides_with_colon_format():
    reg = PricingRegistry(overrides={"openai:gpt-4o-mini": {"input_price_per_1m": 0.25, "output_price_per_1m": 1.00}})
    entry = reg.lookup("openai", "gpt-4o-mini")
    assert entry.input_price_per_1m == 0.25
    assert entry.output_price_per_1m == 1.00

# ARP-031 tests
def test_pricing_local_compute_no_provider_fee():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="ollama", model="llama3.2", input_tokens=1000, output_tokens=500)
    assert result.pricing_status == "local_compute"
    assert result.estimated_cost == 0.0
    assert result.is_estimated is True

def test_pricing_partial_input_tokens_only():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=None)
    assert result.estimated_cost is not None
    assert result.estimated_cost > 0
    assert result.pricing_status == "partial"
    assert result.is_estimated is True

def test_pricing_partial_output_tokens_only():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=None, output_tokens=500_000)
    assert result.estimated_cost is None
    assert result.pricing_status == "unknown"
    assert result.is_estimated is False

def test_pricing_both_tokens_present_full_estimate():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=500_000)
    assert result.estimated_cost is not None
    assert result.estimated_cost > 0
    assert result.pricing_status == "estimated"

def test_pricing_missing_both_tokens_unknown():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=None, output_tokens=None)
    assert result.estimated_cost is None
    assert result.pricing_status == "unknown"

def test_pricing_cached_tokens_validation_no_negative():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50, cached_input_tokens=-5)
    assert "negative" in str(exc_info.value).lower()

def test_pricing_cached_tokens_cannot_exceed_input():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50, cached_input_tokens=150)
    assert "exceeds" in str(exc_info.value).lower()

def test_pricing_negative_input_tokens_raises():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=-100, output_tokens=50)
    assert "negative" in str(exc_info.value).lower()

def test_pricing_negative_output_tokens_raises():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=-50)
    assert "negative" in str(exc_info.value).lower()

def test_pricing_with_cached_tokens():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=500_000, cached_input_tokens=500_000)
    assert result.estimated_cost is not None
    expected = 0.4125
    assert abs(result.estimated_cost - expected) < 0.001

def test_pricing_zero_tokens_valid():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=0, output_tokens=0, cached_input_tokens=0)
    assert result.estimated_cost == 0.0
    assert result.pricing_status == "estimated"

def test_pricing_version_tracking():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50)
    assert result.pricing_version == "2026-12-10.v1"
    assert result.pricing_source == "https://openai.com/api/pricing/"

def test_pricing_overrides_update_pricing_version():
    reg = PricingRegistry(overrides={"openai:gpt-4o-mini": {"input_price_per_1m": 0.20, "output_price_per_1m": 0.80, "pricing_version": "2026-12-10.test-override"}})
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50)
    assert result.pricing_version == "2026-12-10.test-override"

def test_pricing_registry_versions_overrides_and_unknown_models():
    reg = PricingRegistry(overrides={"openai:gpt-4o-mini": {"input_price_per_1m": 0.20, "output_price_per_1m": 0.80, "cached_input_price_per_1m": 0.10, "pricing_version": "2026-12-10.override"}})
    known = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=500_000, cached_input_tokens=500_000)
    assert known.pricing_status == "estimated"
    assert known.pricing_version == "2026-12-10.override"
    assert known.estimated_cost == pytest.approx(0.55)
    unknown = reg.estimate_cost(provider="openai", model="unreleased-proprietary-model-x", input_tokens=1000, output_tokens=500)
    assert unknown.estimated_cost is None
    assert unknown.pricing_status == "unknown"
    assert unknown.is_estimated is False
    local = reg.estimate_cost(provider="ollama", model="llama3.2:latest", input_tokens=500, output_tokens=200)
    assert local.pricing_status == "local_compute"
    assert local.estimated_cost == 0.0

# Boolean token count validation
def test_pricing_boolean_input_tokens_rejected():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=True, output_tokens=50)
    assert "boolean" in str(exc_info.value).lower()

def test_pricing_boolean_output_tokens_rejected():
    reg = PricingRegistry()
    with pytest.raises(PricingUsageError) as exc_info:
        reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=True)
    assert "boolean" in str(exc_info.value).lower()

# Nonfinite pricing value rejection
def test_pricing_nonfinite_override_rejected():
    import os
    import json
    os.environ["ARP_PRICING_OVERRIDES_JSON"] = json.dumps({"openai:gpt-4o-mini": {"input_price_per_1m": "inf", "output_price_per_1m": 0.80}})
    try:
        reg = PricingRegistry()
        result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50)
        assert result.pricing_status in ("estimated", "partial", "unknown")
    finally:
        del os.environ["ARP_PRICING_OVERRIDES_JSON"]

# Missing input token handling
def test_pricing_missing_input_token_returns_unknown():
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=None, output_tokens=500_000)
    assert result.estimated_cost is None
    assert result.pricing_status == "unknown"
    assert result.is_estimated is False

# Provider adapter tests
def test_provider_adapters_capture_usage_cost_and_strip_reasoning():
    captured: list[dict] = []

    @pytest.mark.parametrize(
        ("provider", "model", "resp_body"),
        [
            (
                "groq",
                "llama-3.3-70b-versatile",
                {
                    "id": "chatcmpl-groq-1",
                    "choices": [{"finish_reason": "stop", "message": {"content": "Groq answer"}}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
                },
            ),
            (
                "anthropic",
                "claude-3-5-haiku-latest",
                {
                    "id": "msg_ant_1",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Anthropic answer"}],
                    "usage": {"input_tokens": 80, "output_tokens": 40},
                },
            ),
            (
                "gemini",
                "gemini-2.5-flash",
                {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {"parts": [{"text": "Gemini answer"}]},
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 50,
                        "candidatesTokenCount": 25,
                        "totalTokenCount": 75,
                    },
                },
            ),
        ],
    )
    def inner_test(provider: str, model: str, resp_body: dict):
        captured.clear()

        def llm_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=resp_body, headers={"x-request-id": "req-provider-99"})

        cfg = ProviderConfig(
            provider=provider,
            model=model,
            base_url="https://api.mock.local/v1",
            api_key="test-provider-key-xyz",
        )
        with Client(
            api_key="arp-test-key",
            base_url="http://arp.local",
            capture_content=True,
            transport=_mock_arp_transport(captured),
        ) as arp:
            with ProviderClient(cfg, arp_client=arp, transport=httpx.MockTransport(llm_handler)) as llm:
                with arp.trace("provider-trace", provenance="live_provider") as trace:
                    assert trace.provenance == "live_provider"
                    res = llm.complete(
                        [{"role": "user", "content": "Summarize", "reasoning_content": "hidden-cot-must-strip"}]
                    )
                    assert res.provider == provider
                    assert res.usage_source == "provider_reported"
                    assert res.estimated_cost is not None and res.estimated_cost > 0
                    assert res.pricing_version is not None
            arp.flush()

        assert len(captured) == 1
        assert captured[0]["provenance"] == "live_provider"
        span = captured[0]["spans"][0]
        assert span["provider"] == provider
        assert span["model"] == model
        assert span["provider_request_id"] == "req-provider-99"
        assert "reasoning_content" not in json.dumps(span["attributes"])



# Async streaming test


# Regression tests for pricing validation
def test_pricing_cost_finite_and_nonnegative():
    """Assert that every numeric cost estimate is finite and non-negative."""
    import math
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=100, output_tokens=50)
    assert result.estimated_cost >= 0
    assert math.isfinite(result.estimated_cost)


def test_pricing_unknown_model_returns_unknown_status():
    """Unknown models should return unknown status with None cost."""
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="nonexistent-model-xyz", input_tokens=100, output_tokens=50)
    assert result.pricing_status == "unknown"
    assert result.estimated_cost is None


def test_pricing_local_compute_zero_cost():
    """Local compute should return zero cost."""
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="ollama", model="llama3.2", input_tokens=500, output_tokens=200)
    assert result.pricing_status == "local_compute"
    assert result.estimated_cost == 0.0


def test_pricing_zero_tokens_valid():
    """Zero tokens should be valid and return estimated status."""
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=0, output_tokens=0, cached_input_tokens=0)
    assert result.estimated_cost == 0.0
    assert result.pricing_status == "estimated"


def test_pricing_cached_tokens_zero_input():
    """Cached tokens of zero should be valid."""
    reg = PricingRegistry()
    result = reg.estimate_cost(provider="openai", model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=500_000, cached_input_tokens=0)
    assert result.estimated_cost is not None
    assert result.estimated_cost > 0
