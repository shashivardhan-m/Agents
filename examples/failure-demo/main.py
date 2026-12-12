"""Deterministic simulated failure demonstration exercising 7 provider & agent error modes."""

from __future__ import annotations

import argparse
import json
import os
from typing import Any

import httpx

from agent_reliability import Client, ProviderClient, ProviderConfig, ProviderExecutionError


def run_failure_demonstrations(arp_client: Client) -> dict[str, dict[str, Any]]:
    """Run all 7 deterministic simulated failure scenarios tagged provenance=failure_demo."""
    outcomes: dict[str, dict[str, Any]] = {}

    scenarios: list[tuple[str, str, callable]] = []

    def _run_llm_failure(
        scenario_name: str,
        handler,
        *,
        streaming: bool = False,
        max_retries: int = 0,
    ) -> dict[str, Any]:
        cfg = ProviderConfig(
            provider="groq",
            model="llama-3.3-70b-versatile",
            base_url="https://api.sim-failure.local/openai/v1",
            api_key="sim-failure-key",
            max_retries=max_retries,
        )
        err_type = "none"
        with arp_client.trace(
            f"failure-demo:{scenario_name}",
            provenance="failure_demo",
            metadata={"simulated": True, "scenario": scenario_name},
        ) as trace:
            with ProviderClient(
                cfg, arp_client=arp_client, transport=httpx.MockTransport(handler)
            ) as llm:
                try:
                    if streaming:
                        list(llm.stream([{"role": "user", "content": "trigger failure"}]))
                    else:
                        llm.complete([{"role": "user", "content": "trigger failure"}])
                except ProviderExecutionError as exc:
                    err_type = exc.error_type
                    # Trace exits with status=error when re-raised; re-raise cleanly
                    raise
        return {"trace_id": trace.trace_id, "error_type": err_type}

    def run_timeout() -> dict[str, Any]:
        def h(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Simulated upstream read timeout", request=req)

        try:
            _run_llm_failure("provider-timeout", h)
        except ProviderExecutionError as exc:
            return {"status": "captured_error", "error_type": exc.error_type}
        return {"status": "unexpected_success"}

    def run_auth_401() -> dict[str, Any]:
        def h(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"error": {"message": "Invalid API key"}})

        try:
            _run_llm_failure("provider-auth-401", h, max_retries=2)
        except ProviderExecutionError as exc:
            return {
                "status": "captured_error",
                "error_type": exc.error_type,
                "retry_count": exc.retry_count,
            }
        return {"status": "unexpected_success"}

    def run_rate_limit_429() -> dict[str, Any]:
        def h(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": "0"})

        try:
            _run_llm_failure("provider-rate-limit-429", h, max_retries=1)
        except ProviderExecutionError as exc:
            return {
                "status": "captured_error",
                "error_type": exc.error_type,
                "retry_count": exc.retry_count,
            }
        return {"status": "unexpected_success"}

    def run_tool_exception() -> dict[str, Any]:
        with arp_client.trace(
            "failure-demo:tool-exception",
            provenance="failure_demo",
            metadata={"simulated": True},
        ) as trace:
            try:
                with arp_client.span("unsafe-tool-blocked", span_type="tool"):
                    raise RuntimeError("Simulated tool execution exception")
            except RuntimeError as exc:
                return {"trace_id": trace.trace_id, "status": "captured_error", "error": str(exc)}

    def run_retrieval_failure() -> dict[str, Any]:
        with arp_client.trace(
            "failure-demo:retrieval-failure",
            provenance="failure_demo",
            metadata={"simulated": True},
        ) as trace:
            try:
                with arp_client.span("vector-index-query", span_type="retrieval"):
                    raise ConnectionError("Simulated vector store connection failure")
            except ConnectionError as exc:
                return {"trace_id": trace.trace_id, "status": "captured_error", "error": str(exc)}

    def run_interrupted_stream() -> dict[str, Any]:
        def h(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text='data: {"id":"s-int","choices":[{"delta":{"content":"partial"}}]}\n\n',
            )

        try:
            _run_llm_failure("interrupted-stream", h, streaming=True)
        except ProviderExecutionError as exc:
            return {"status": "captured_error", "error_type": exc.error_type}
        return {"status": "unexpected_success"}

    def run_invalid_response() -> dict[str, Any]:
        def h(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"unexpected_schema": True})

        try:
            _run_llm_failure("invalid-provider-response", h)
        except ProviderExecutionError as exc:
            return {"status": "captured_error", "error_type": exc.error_type}
        return {"status": "unexpected_success"}

    scenarios.extend(
        [
            ("provider_timeout", "simulated", run_timeout),
            ("authentication_failure", "simulated", run_auth_401),
            ("rate_limit_429", "simulated", run_rate_limit_429),
            ("tool_exception", "simulated", run_tool_exception),
            ("retrieval_failure", "simulated", run_retrieval_failure),
            ("interrupted_stream", "simulated", run_interrupted_stream),
            ("invalid_provider_response", "simulated", run_invalid_response),
        ]
    )

    for name, _kind, fn in scenarios:
        outcomes[name] = fn()
    return outcomes


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic failure demonstration traces.")
    parser.parse_args()
    arp_key = os.environ.get("ARP_API_KEY", "").strip()
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000").strip()
    if not arp_key:
        print("ARP_API_KEY must be set.")
        return 2

    with Client(api_key=arp_key, base_url=arp_url, capture_content=False) as client:
        outcomes = run_failure_demonstrations(client)
        client.flush()
        print(json.dumps(outcomes, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
