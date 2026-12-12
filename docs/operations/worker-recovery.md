# Worker Reliability & Failure Recovery

## Durable Background Architecture

Trace ingestion commits **atomically** in PostgreSQL inside a single database transaction:

1. Validated `Trace` row (`traces`)
2. Validated `Span` hierarchy rows (`spans`)
3. Durable `BackgroundJob` (`background_jobs`, `status=pending`, `idempotency_key=trace.process:<trace_id>`)
4. Transactional `OutboxEvent` (`outbox_events`, `status=pending`) containing identifiers only (`job_id`, `trace_id`, `project_id`, `org_id`, `correlation_id`) — never prompts or secrets.

PostgreSQL is the authoritative source of truth for accepted work. Redis and Celery act as asynchronous transport and execution layers.

## Job State Machine

| State | Meaning | Allowed Transitions |
|-------|---------|---------------------|
| `pending` | Accepted or re-armed for dispatch | `dispatched`, `running`, `cancelled` |
| `dispatched` | Published to Celery broker | `running`, `retry_scheduled`, `dead_lettered`, `cancelled` |
| `running` | Claimed by a worker with `lease_expires_at` | `succeeded`, `retry_scheduled`, `failed`, `dead_lettered` |
| `retry_scheduled` | Backoff elapsed via `available_at` | `pending`, `dispatched`, `running`, `dead_lettered`, `cancelled` |
| `succeeded` | Terminal completion (idempotent summary written) | *(terminal)* |
| `dead_lettered` | Permanent failure or exhausted `max_attempts` | `pending` (authorized replay only), `cancelled` |
| `failed` | Explicit non-terminal failure marker | `pending` (authorized replay only), `cancelled` |
| `cancelled` | Administratively cancelled | *(terminal)* |

## Delivery & Idempotency Semantics

- **Delivery guarantee**: **At-least-once** delivery from transactional outbox to Celery workers (`acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`). We do **not** claim exactly-once delivery at the transport layer; instead, workers enforce **idempotent side effects** in PostgreSQL.
- **Duplicate prevention**: `JobExecutor` acquires `SELECT ... FOR UPDATE` on `background_jobs`, skips terminal `succeeded`/`dead_lettered`/`cancelled` rows, and skips active `running` leases (`lease_expires_at > now`). `TraceProcessingSummary` & `ProjectOperationalSummary` rollups increment **only** on first insertion (`ON CONFLICT DO NOTHING RETURNING trace_id`).
- **Synchronous SQLAlchemy in workers**: Celery workers execute via synchronous SQLAlchemy (`get_sync_engine()`) per task, preventing `asyncpg` cross-event-loop reuse failures.

## Failure Recovery Flows

1. **Redis Outage**:
   - `OutboxDispatcher.dispatch_once()` catches broker failures, leaves `outbox_events.status = pending`, increments `attempt_count`, and backs off `min(60, 2^attempt)` seconds.
   - Once Redis returns, pending outbox events drain automatically without losing accepted traces.
2. **Worker Crash / Lost Ack**:
   - Celery re-queues unacknowledged tasks on lost connections (`task_acks_late=True`, `task_reject_on_worker_lost=True`).
   - Periodic Beat task `app.workers.tasks.recover_abandoned_jobs` resets expired `RUNNING` leases (`lease_expires_at < now`) back to `pending` and re-arms `outbox_events` (or transitions to `dead_lettered` once `attempt_count >= max_attempts`).
3. **Permanent Failure & Authorized Replay**:
   - `PermanentJobError` (e.g., unsupported type or Phase 2 extension stub) dead-letters immediately with redacted `sanitized_error`.
   - `OWNER` / `ADMIN` users inspect `/operations/jobs` and trigger `POST /api/v1/projects/{project_id}/jobs/{job_id}/replay`, which re-arms `BackgroundJob` + `OutboxEvent` and records `job.replayed` in `audit_logs`. Developers receive `403`.
