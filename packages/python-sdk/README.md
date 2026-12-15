# Agent Reliability Platform Python SDK

Synchronous and asynchronous Python instrumentation clients, real LLM provider adapters (`Groq`, `OpenAI`, `Anthropic`, `Gemini`, `Ollama`), streaming TTFT capture, and a versioned pricing registry.

## Installation

```bash
pip install -e ./packages/python-sdk
# Or build & install from wheel:
pip install packages/python-sdk/dist/agent_reliability_sdk-*.whl
```

## Quick Start (Custom Spans)

```python
from agent_reliability import Client

with Client(api_key="your-project-api-key", base_url="http://localhost:8000") as client:
    with client.trace("support-agent", provenance="user_submitted") as trace:
        with client.span("llm-call", span_type="llm") as span:
            span.set_provider("openai", "gpt-4o")
            span.set_cost(input_tokens=100, output_tokens=50, cost=0.005)
```

## LLM Provider Adapters & Streaming

```python
from agent_reliability import Client, ProviderClient, ProviderConfig

cfg = ProviderConfig.from_env()  # Reads LLM_PROVIDER, LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
with Client(api_key="arp-key", base_url="http://localhost:8000") as client:
    with client.trace("rag-qa", provenance="live_provider"):
        with ProviderClient(cfg, arp_client=client) as llm:
            resp = llm.complete([{"role": "user", "content": "Summarize ARP outbox."}])
```

- **Streaming**: `llm.stream(messages)` / `await async_llm.stream(messages)` record `time_to_first_token_ms`, `is_streaming=True`, `finish_reason`, and provider-reported tokens; interrupted or cancelled streams mark spans as `status="error"`.
- **Pricing**: `PricingRegistry` (default version `2026-12-09.v1`) distinguishes `provider_reported`, `estimated`, and `unknown` cost without coercing unknown prices to `0.0`.
- **Privacy**: Authorization headers are never logged or attached to spans; hidden reasoning fields (`reasoning`, `thinking`, `<think>...</think>`) are stripped; raw prompts/responses are disabled unless `capture_content=True`.

## Concurrency & Context Isolation

Both `Client` and `AsyncClient` use `contextvars.ContextVar` with immutable span stacks and token-based restoration (`reset()`), isolating concurrent threads and `asyncio.Task`s sharing a single client instance.

## Framework Integrations & Distributed Tracing

- **LangChain**: `from agent_reliability import LangChainTracingHandler`
- **LangGraph**: `from agent_reliability.langgraph_integration import LangGraphTracingHandler` (supports sync `invoke`, async `ainvoke`, streaming `stream`, conditional router branch tags, subgraphs, and error attribution)
- **CrewAI**: `from agent_reliability.crewai_integration import CrewAITracingListener` (subscribes to CrewAI's native `BaseEventListener` bus for sequential and hierarchical crews, task/agent/tool spans, and delegation; set `CREWAI_DISABLE_TELEMETRY=true` in CI/non-interactive shells)
- **W3C Distributed Propagation**: `inject_trace_headers`, `extract_trace_context`, `format_traceparent`, `parse_traceparent` propagate `traceparent` + `x-arp-trace-id` / `x-arp-parent-span-id` across independent HTTP services
- **OpenTelemetry OTLP**: Configure official OTLP/HTTP exporters (`OTLPSpanExporter`) to target `POST /api/v1/traces/otlp` (`application/json` or `application/x-protobuf`) with `X-API-Key` authentication; see [`../../docs/integrations/README.md`](../../docs/integrations/README.md)

## Delivery Guarantees & Observability

- **Best-effort at-least-once delivery** for buffered traces within `buffer_size` and `max_retries`.
- **Not exactly-once transport**: process crashes before `flush()`, permanent 4xx rejections (`400`, `401`, `403`, `404`, `409`, `422`) or `501`, and buffer saturation under `overflow_policy` (`drop_oldest`, `drop_newest`, `raise`) are tracked via `client.get_stats()` (`TelemetryStats`) and `on_telemetry_event` callbacks.
- Retried batches are deduplicated idempotently by canonical `trace_id` + `payload_hash` on the backend (`409` on conflicting payloads).
- Only transient network/timeout errors, HTTP `429`, and HTTP `500`/`502`/`503`/`504` are retried using bounded exponential backoff with jitter and `Retry-After` support.
