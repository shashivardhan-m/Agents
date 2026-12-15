# Integration Validation Report (Phase 5 — Section 5.2)

**Baseline Commit**: `dfe61b4bba0a87c1865782da5caefebaac77f683`
**Machine-Readable Evidence**: [`docs/validation/phase5/5_2_integrations.json`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/docs/validation/phase5/5_2_integrations.json)
**Validation Harness**: [`scripts/phase5_integrations_validation.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/scripts/phase5_integrations_validation.py)
**Integration Tests**:
- [`packages/python-sdk/tests/test_phase5_integrations.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/packages/python-sdk/tests/test_phase5_integrations.py)
- [`apps/api/tests/unit/test_phase5_otlp.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/tests/unit/test_phase5_otlp.py)

---

## 1. Summary Matrix

| Integration | Scope Verified | Status | Evidence & Test Commands |
|---|---|---|---|
| **OpenTelemetry OTLP/HTTP JSON** | `POST /api/v1/traces/otlp` with `resourceSpans`, `scopeSpans`, GenAI semantic attributes, span events, span links, error status + redaction, payload size limits, idempotent replay | `VERIFIED_RUNTIME` | `pytest apps/api/tests/unit/test_phase5_otlp.py -v` (`3 passed`) |
| **OpenTelemetry OTLP/HTTP Protobuf** | Stdlib zero-dependency protobuf wire decoder in [`apps/api/app/services/otlp.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/app/services/otlp.py) verified against official `opentelemetry-exporter-otlp-proto-http` 1.x bytes & malformed wire rejection (`422`) | `VERIFIED_RUNTIME` | `scripts/phase5_integrations_validation.py` + `test_parse_otlp_protobuf_and_reject_malformed` |
| **Distributed Tracing (2 Services)** | W3C `traceparent` + `x-arp-trace-id` / `x-arp-parent-span-id` across independent HTTP services (`gateway-service` -> `rag-worker`), same-project distributed span merge, cross-tenant conflict rejection (`409`) | `VERIFIED_RUNTIME` | `5_2_integrations.json` (`span_count=2`, child nested under parent) + `test_w3c_traceparent_roundtrip_and_client_propagation` |
| **LangGraph (`1.1.6`)** | Graph root, node spans, state snapshots, conditional routing branch decisions (`langgraph.route_decision`), tool calls, nested subgraphs, sync (`invoke`), async (`ainvoke`), streaming (`stream`), error attribution | `VERIFIED_RUNTIME` | `test_langgraph_sync_routing_nested_subgraph_and_stream`, `test_langgraph_async_and_error_attribution` |
| **CrewAI (`1.15.52`)** | `BaseEventListener` ([`crewai_integration.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/packages/python-sdk/agent_reliability/crewai_integration.py)): sequential crew kickoff, tasks, agents, `@tool` calls, hierarchical manager + coworker delegation (`crewai.delegation`), unrecoverable error attribution | `VERIFIED_RUNTIME` | `test_crewai_sequential_hierarchical_and_failure` |
| **LangChain** | `LangChainTracingHandler` chain/LLM/tool callbacks + streaming token callbacks | `VERIFIED_RUNTIME` | Existing `packages/python-sdk/tests/` (`73 passed`) |

---

## 2. Detailed Implementation Verification

### 2.1 OpenTelemetry OTLP Ingestion (`POST /api/v1/traces/otlp`)
- **Protocols**: Accepts both `application/json` (returning `{"partialSuccess": {"rejectedSpans": 0}, ...}`) and `application/x-protobuf` (returning binary `ExportTraceServiceResponse{}` `b""` with HTTP 200).
- **W3C Context & Deterministic Mapping**:
  - Maps 16-byte/32-hex `traceId` natively to canonical UUID (`str(uuid.UUID(hex=trace_hex))`).
  - Maps 8-byte/16-hex `spanId` and `parentSpanId` deterministically via UUIDv5 namespace (`a4b8f19c-4f2d-4f63-9c12-71c94c8e2a10`) keyed on `{trace_uuid}:{span_hex}` so retries remain idempotent and independent downstream services align parent-child links identically regardless of arrival order.
- **Live 2-Service Official `OTLPSpanExporter` Run** (`docs/validation/phase5/5_2_integrations.json`):
  - Propagated header: `00-6cd1049e0a8b769c7a8abd006561b398-2eb1eaa39432dbc3-03`
  - Merged `trace_id`: `6cd1049e-0a8b-769c-7a8a-bd006561b398`
  - Merged services: `["rag-worker", "gateway-service"]`
  - Tree structure: root `gateway.invoke_agent` (`span_type="agent"`) -> child `rag-worker.synthesize` (`span_type="llm"`, `provider="openai"`, `model="gpt-4o-mini"`, `total_tokens=112`, `otel.events=1`, `otel.links=1`).
- **Tenant & Payload Protection**:
  - Cross-project trace ID collisions raise `ConflictError` (HTTP `409`).
  - Malformed protobuf varints/truncated payloads and invalid JSON raise `ValidationError` (HTTP `422`).
  - Enforces `settings.MAX_INGEST_BODY_BYTES` and `settings.MAX_SPANS_PER_TRACE`.

### 2.2 LangGraph (`agent_reliability.langgraph_integration.LangGraphTracingHandler`)
- Uses thread/async-safe `run_id` / `parent_run_id` span indexing (no LIFO stack assumption for parallel supersteps or nested subgraphs).
- Real execution verified against `langgraph==1.1.6` & `langchain-core`:
  - `invoke`, `ainvoke`, and `stream` produced full span trees including `node:prepare`, conditional router `route:*` with `langgraph.route_decision="finish"`, nested subgraph node `node:sub_double`, and `tool:add_bonus`.
  - Unhandled exceptions inside async node steps mark both failing node span and trace `status="error"` with `sanitized_error`.

### 2.3 CrewAI (`agent_reliability.crewai_integration.CrewAITracingListener`)
- Uses CrewAI's native `crewai.events.BaseEventListener` bus (`crewai==1.15.52`) to subscribe to crew kickoff, task, agent execution, tool usage, LLM call, and A2A/coworker delegation events.
- Executed live with a local deterministic `BaseLLM` subclass (no external API calls):
  - Sequential kickoff captured `crew:*`, `task:*`, `agent:Researcher`, and `tool:lookup_fact`.
  - Hierarchical kickoff (`Process.hierarchical`, manager + coworker `Analyst`) captured delegation tool usage with `crewai.delegation=True`.
  - Failing LLM calls properly marked trace/span `status="error"`.
  - **Operational Note**: CrewAI prompts interactively for AMP telemetry (`View trace? [y/N]`) unless `CREWAI_DISABLE_TELEMETRY=true` / `tracing=False` is set in headless/CI environments; documented in SDK integration guides.
