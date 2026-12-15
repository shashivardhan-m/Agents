# Framework & Telemetry Integration Guides

All integrations below are verified against real runtime executions (see [`INTEGRATION_VALIDATION_REPORT.md`](../../INTEGRATION_VALIDATION_REPORT.md)).

---

## 1. Plain Python (`agent_reliability.Client`)

```python
from agent_reliability import Client

with Client(api_key="your-project-api-key", base_url="http://localhost:8000") as client:
    with client.trace("rag-workflow", environment="production") as trace:
        with client.span("retrieve", span_type="retriever") as sp:
            sp.set_output({"docs": 3})
        with client.span("synthesize", span_type="llm") as llm:
            llm.set_provider("openai", "gpt-4o-mini")
            llm.set_cost(input_tokens=180, output_tokens=64)
```

---

## 2. LangChain (`LangChainTracingHandler`)

```python
from agent_reliability import Client, LangChainTracingHandler

with Client(api_key="your-project-api-key", base_url="http://localhost:8000") as client:
    handler = LangChainTracingHandler(client=client, name="langchain-pipeline")
    # Pass callbacks=[handler] to any chain, runnable, or agent invoke/stream call
```

---

## 3. LangGraph (`LangGraphTracingHandler`)

Captures graph roots, `node:*` spans, conditional router `route:*` branch decisions (`langgraph.route_decision`), tool spans, nested subgraphs, async `ainvoke`, streaming `stream`, and unhandled node error attribution:

```python
from agent_reliability import Client
from agent_reliability.langgraph_integration import LangGraphTracingHandler

with Client(api_key="your-project-api-key", base_url="http://localhost:8000") as client:
    tracer = LangGraphTracingHandler(client, name="langgraph-copilot", auto_flush=True)
    result = compiled_graph.invoke(initial_state, config={"callbacks": [tracer]})
```

---

## 4. CrewAI (`CrewAITracingListener`)

Subscribes via `crewai.events.BaseEventListener` for sequential and `Process.hierarchical` workflows, coworker delegation, tool execution, and failure attribution. Set `CREWAI_DISABLE_TELEMETRY=true` in CI/non-interactive runners to avoid CrewAI's interactive prompt:

```python
import os
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"

from agent_reliability import Client
from agent_reliability.crewai_integration import CrewAITracingListener

with Client(api_key="your-project-api-key", base_url="http://localhost:8000") as client:
    with CrewAITracingListener(client, trace_name="research-crew", environment="staging"):
        crew.kickoff()
```

---

## 5. OpenTelemetry OTLP (`POST /api/v1/traces/otlp`) & W3C Propagation

Configure official OTLP/HTTP exporters (`application/x-protobuf` or `application/json`):

```python
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

exporter = OTLPSpanExporter(
    endpoint="http://localhost:8000/api/v1/traces/otlp",
    headers={"x-api-key": "your-project-api-key"},
)
```

For multi-service HTTP propagation using the Python SDK helpers:

```python
from agent_reliability import extract_trace_context, inject_trace_headers

# Upstream service:
headers = inject_trace_headers(client=client)

# Downstream service receiving `request.headers`:
ctx = extract_trace_context(request.headers)
with downstream_client.trace("downstream", trace_id=ctx["trace_id"], parent_span_id=ctx["parent_span_id"]):
    ...
```
