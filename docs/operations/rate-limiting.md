# Distributed Rate Limiting & Resource Limits

## Algorithm & Non-Sensitive Key Derivation

Rate limits are enforced via an atomic Redis ZSET sliding-window Lua script (`apps/api/app/core/rate_limiter.py`).

- **No raw secrets in Redis**: API keys are hashed (`sha256(api_key)[:16]`) paired with `project_id` (`arp:rl:<policy>:proj:<project_id>:k:<digest>`).
- **Proxy safety**: Client IP extraction ignores `X-Forwarded-For` unless the TCP peer matches configured `TRUSTED_PROXY_IPS` CIDRs and uvicorn `--proxy-headers` is explicitly enabled in production.

## Endpoint Policies (Per-Minute Defaults)

| Policy | Default / min | Scope | Redis Outage Behavior |
|--------|---------------|-------|-----------------------|
| `register` | `10` | Client IP | **Fail-Closed (`503`)** |
| `login` | `20` | Client IP | **Fail-Closed (`503`)** |
| `refresh` | `30` | Client IP | **Fail-Closed (`503`)** |
| `api_key_create` | `20` | Project + User | **Fail-Closed (`503`)** |
| `management_write` | `120` | User | **Fail-Closed (`503`)** |
| `job_replay` | `30` | Project + User | **Fail-Closed (`503`)** |
| `trace_ingest` | `600` | Project + Key Hash | **Fail-Open** (`X-RateLimit-Degraded: true`) + bounded DB concurrency semaphore |
| `batch_ingest` | `120` | Project + Key Hash | **Fail-Open** (`X-RateLimit-Degraded: true`) + bounded DB concurrency semaphore |
| `management_read` | `300` | User | **Fail-Open** (`X-RateLimit-Degraded: true`) |
| `analytics` | `120` | Project + User | **Fail-Open** (`X-RateLimit-Degraded: true`) |

Rate-limited requests return `HTTP 429` with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`. The Python SDK classifies HTTP `429` as transient retryable and honors `Retry-After`.

## Ingestion Resource Limits

Configured in `Settings` (`apps/api/app/core/config.py`) and enforced before DB writes (`apps/api/app/core/limits.py`):

- `MAX_INGEST_BODY_BYTES` (`2097152` bytes -> `413 Content Too Large`)
- `MAX_BATCH_TRACES` (`100` traces)
- `MAX_SPANS_PER_TRACE` (`500` spans)
- `MAX_SPAN_DEPTH` (`256` levels)
- `MAX_ATTRIBUTES_PER_SPAN` (`64` keys)
- `MAX_ATTRIBUTE_VALUE_BYTES` (`8192` bytes serialized)
- `MAX_METADATA_NESTING_DEPTH` (`8` levels)
- `MAX_STRING_LENGTH` (`4096` chars)
- `MAX_CONCURRENT_INGESTIONS` (`32` in-flight asyncio semaphore)
- Frontend BFF proxy body cap (`1048576` bytes -> `413`).
