# ADR-007: SDK Design

## Status

Accepted

## Context

We need a Python SDK that makes it easy for developers to instrument their AI agents with minimal code changes. The SDK must support both synchronous and asynchronous execution patterns.

## Decision

We will implement an SDK with:
1. Context managers and decorators
2. Synchronous and async support
3. Bounded local buffering with auto-flush
4. Configurable content capture
5. OpenTelemetry-compatible trace semantics

## Alternatives Considered

### OpenTracing API
- **Pros**: Standard, many languages have implementations
- **Cons**: Less active development, more verbose API
- **Decision**: OpenTelemetry concepts better documented and adopted

### LangChain Callbacks
- **Pros**: Integrates with LangChain ecosystem
- **Cons**: LangChain-specific, not general purpose
- **Decision**: Build standalone SDK that can integrate with LangChain

### Direct HTTP Client
- **Pros**: Simple, no abstractions
- **Cons**: No context management, manual span creation
- **Decision**: Rejected; developers need ease of use

## Design Principles

1. **Non-intrusive**: SDK failures should not break customer application
2. **Zero-config start**: Sensible defaults for quick adoption
3. **Explicit control**: Advanced users can customize behavior
4. **Type-safe**: Full Python type annotations
5. **Observable**: Log what happens without exposing secrets

## API Design

### Basic Usage (Sync)

```python
from agent_reliability import Client

client = Client(api_key="project-api-key", base_url="http://localhost:8000")

with client.trace("customer-support-agent") as trace:
    with client.span("retrieve-documents", span_type="retrieval") as span:
        documents = retrieve_documents()
        span.set_attribute("doc_count", str(len(documents)))
    
    with client.span("generate-answer", span_type="llm") as span:
        response = llm_call(documents)
        span.set_attribute("provider", "groq")
        span.set_attribute("model", "llama-3.1-70b-versatile")
        span.set_token_usage(input_tokens=150, output_tokens=75)
        span.set_attribute("finish_reason", response.finish_reason)

client.flush()
```

### Async Usage

```python
import asyncio
from agent_reliability import AsyncClient

async def main():
    client = AsyncClient(api_key="key", base_url="http://localhost:8000")
    
    async with client.trace("async-agent") as trace:
        async with client.span("async-operation", span_type="custom") as span:
            await some_async_work()
            span.set_attribute("completed", "true")
    
    await client.flush()

asyncio.run(main())
```

### Decorator Support

```python
@client.trace("rag-pipeline")
def rag_pipeline(query: str):
    docs = retrieve(query)
    answer = generate(query, docs)
    return answer

# Automatically creates trace + spans
result = rag_pipeline("What is the refund policy?")
```

## Buffer Management

### Bounded Buffer
```python
class Client:
    def __init__(self, buffer_size: int = 100, auto_flush: bool = True):
        self._buffer = deque(maxlen=buffer_size)
        self._auto_flush = auto_flush
    
    def flush(self):
        """Send all buffered spans to server"""
        if self._buffer:
            self._send_batch(list(self._buffer))
            self._buffer.clear()
```

### Flush Behavior
- **auto_flush**: Flush after each trace ends
- **exit()**: Automatic flush on context exit
- **SIGINT/SIGTERM**: Graceful shutdown flush
- **Buffer full**: Automatic flush (drop oldest if needed)

## Error Handling

```python
def _send_batch(self, spans: List[Span]):
    try:
        response = http_client.post("/api/v1/traces/batch", json=spans)
        response.raise_for_status()
    except Exception as e:
        # Log locally but don't raise
        self._logger.warning(f"Trace ingestion failed: {e}")
        # Store failed batch in separate file for retry
        self._write_to_error_log(spans)
```

## Sensitive Data Handling

### Opt-in Content Capture
```python
client = Client(
    api_key="key",
    capture_content=False,  # Default: don't store prompt/response text
)
```

### Redaction in Transmission
```python
def sanitize_payload(data: dict) -> dict:
    # Remove obvious secrets before sending
    sanitized = data.copy()
    for key, value in sanitized.items():
        if any(sensitive in key.lower() for sensitive in ['key', 'password', 'secret']):
            sanitized[key] = "***REDACTED***"
    return sanitized
```

## Retry Strategy

```python
class Client:
    def __init__(self, max_retries: int = 3, base_delay: float = 0.5):
        self._max_retries = max_retries
        self._base_delay = base_delay
    
    def _send_with_retry(self, payload: dict):
        for attempt in range(self._max_retries + 1):
            try:
                return self._http_client.post(...)
            except (ConnectionError, TimeoutError) as e:
                if attempt == self._max_retries:
                    raise
                delay = self._base_delay * (2 ** attempt)  # Exponential backoff
                time.sleep(delay)
```

## Dependencies

- **httpx**: For HTTP client with sync/async support
- **orjson**: Fast JSON serialization
- **typing-extensions**: Modern type hints

## Consequences

### Positive
- Easy instrumentation for developers
- Non-blocking operation
- Graceful degradation on failures
- OpenTelemetry-compatible semantics

### Negative
- Need to manage buffer memory
- Async context isolation requires care
- Network failures must be handled gracefully