# ADR-004: Trace and Span Data Modeling

## Status

Accepted

## Context

We need to model trace data that is compatible with OpenTelemetry standards while supporting our specific use case of AI agent tracing.

## Decision

We will model traces, spans, and events as separate tables with explicit foreign key relationships, using UUIDs for identifiers.

## Alternatives Considered

### Single JSON Document
- **Pros**: Simple schema, flexible structure
- **Cons**: Difficult to query spans, no indexing, analytics hard
- **Decision**: Rejected; we need to query spans by project, model, provider

### Time-Series Database (Prometheus, InfluxDB)
- **Pros**: Optimized for metrics
- **Cons**: Not designed for hierarchical trace data
- **Decision**: Rejected; traces are not simple time-series

### Document Store (MongoDB)
- **Pros**: Embedded spans, flexible schema
- **Cons**: No ACID transactions across documents, analytics difficult
- **Decision**: Rejected; we need relational integrity for tenant isolation

## Data Model

### Trace Entity
```sql
trace_id UUID PRIMARY KEY           -- OTLP-compatible 16-byte identifier
project_id UUID REFERENCES projects   -- Tenant scope
name VARCHAR(255)                     -- Trace name from SDK
status VARCHAR(50)                    -- 'created', 'started', 'ended', 'error'
start_time TIMESTAMP                  -- UTC
end_time TIMESTAMP                    -- UTC, NULL while running
duration INTERVAL                     -- Computed: end_time - start_time
environment VARCHAR(50)               -- 'development', 'staging', 'production'
metadata JSONB                        -- Custom trace-level metadata
created_at TIMESTAMP DEFAULT NOW()
```

### Span Entity
```sql
span_id UUID PRIMARY KEY              -- OTLP-compatible 8-byte identifier
trace_id UUID REFERENCES traces       -- Required for span lookups
parent_span_id UUID REFERENCES spans  -- NULL for root spans
span_name VARCHAR(255)                 -- Operation name
span_type VARCHAR(50)                  -- 'llm', 'agent', 'tool', 'retrieval', etc.
status VARCHAR(50)                    -- 'created', 'started', 'ended', 'error'
start_time TIMESTAMP                  -- UTC
end_time TIMESTAMP                    -- UTC
duration INTERVAL                     -- Computed
provider VARCHAR(100)                 -- 'openai', 'anthropic', 'groq', etc.
model VARCHAR(100)                    -- Model identifier
input_tokens INTEGER                  -- From provider response
output_tokens INTEGER                 -- From provider response
total_tokens INTEGER                  -- Sum of input + output
estimated_cost NUMERIC(10, 6)         -- Model pricing lookup, 0 if unknown
currency VARCHAR(3) DEFAULT 'USD'
error_type VARCHAR(100)               -- Exception type if span failed
sanitized_error TEXT                  -- Safe error message
attributes JSONB                      -- Additional span attributes
```

### Event Entity
```sql
event_id UUID PRIMARY KEY
span_id UUID REFERENCES spans
event_type VARCHAR(100)               -- 'exception', 'message', 'custom'
timestamp TIMESTAMP
attributes JSONB
```

## Span Types

| Type | Description | Example |
|------|-------------|---------|
| `llm` | Language model call | Chat completion |
| `agent` | Agent decision/execution | Agent thinks, acts |
| `tool` | External tool call | Search, database query |
| `retrieval` | Document retrieval | RAG retrieval |
| `embedding` | Embedding generation | Vector embedding |
| `chain` | Internal chain of calls | Thought → Action → Observation |
| `custom` | User-defined span | Custom logic |

## Identifier Generation

- **Trace ID**: UUIDv4 or OTLP-compatible 16-byte random
- **Span ID**: UUIDv4 or OTLP-compatible 8-byte random
- SDKs generate IDs; server accepts both formats

## OTLP Compatibility

- Trace IDs: 16-byte or 32-byte hex strings
- Span IDs: 8-byte hex strings
- Trace flags: Support sampled/not sampled
- Resource attributes: Preserved in trace metadata