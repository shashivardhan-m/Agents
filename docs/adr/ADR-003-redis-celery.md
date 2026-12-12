# ADR-003: Redis and Celery for Async Processing

## Status

Accepted

## Context

Trace ingestion must be fast and non-blocking, but background processing is required for:
- Sensitive data redaction
- Analytics computation
- Trace finalization
- Audit logging

## Decision

We will use Redis as the Celery broker and result backend, with Celery workers for background task processing.

## Alternatives Considered

### RabbitMQ
- **Pros**: Mature, robust, widely used
- **Cons**: More complex setup, not needed for our scale
- **Decision**: Redis is simpler and sufficient for our needs

### Direct SQL Processing
- **Pros**: No additional service
- **Cons**: Request cannot return until processing complete, slower ingestion
- **Decision**: Rejected; we need non-blocking ingestion

### Cloud Task Queues (Cloud Tasks, SQS)
- **Pros**: Managed service
- **Cons**: Vendor lock-in, not suitable for local development
- **Decision**: Redis provides both local dev and production viability

### Apache Kafka
- **Pros**: High throughput, durable
- **Cons**: Heavyweight for our use case, operational overhead
- **Decision**: Rejected; we need simplicity over extreme scale

## Consequences

### Positive
- Fire-and-forget trace ingestion
- Retry with exponential backoff
- Visible task queue in Redis
- Familiar pattern for Python developers
- Easy local development with Docker

### Negative
- Additional service to manage
- Potential data loss if Redis fails
- Task timeout handling required

## Celery Configuration

```python
# Tasks are idempotent, keyed by trace_id
@app.task(bind=True, max_retries=3, acks_late=True)
def process_trace(self, trace_id):
    try:
        # Processing logic
        pass
    except Exception as e:
        raise self.retry(exc=e, countdown=60)
```

## Task Types

1. `process_trace`: Normalize, validate, compute durations
2. `redact_span`: Scan for API keys, passwords, PII
3. `update_analytics`: Aggregate daily/weekly metrics
4. `send_webhook`: Notify external systems (future)