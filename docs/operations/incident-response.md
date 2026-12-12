# Incident Response Playbook

## 1. Elevated Dead-Letter Queue (`dead_lettered` jobs)

1. Open **Operations -> Background Jobs** (`/operations/jobs`) and filter `status=dead_lettered`, or inspect `GET /api/v1/projects/{project_id}/operations/status`.
2. Inspect `last_error_code`, `sanitized_error`, and `attempts` + `correlation_id` in worker logs.
3. Confirm whether failure is permanent (`UNKNOWN_JOB_TYPE`, `NOT_IMPLEMENTED_PHASE_2`, `TRACE_NOT_FOUND`) or resolved downstream transient condition.
4. Authorized `OWNER` or `ADMIN` clicks **Replay** (or `POST /api/v1/projects/{project_id}/jobs/{job_id}/replay`), verifying `job.replayed` in **Operations -> Audit Logs**.

## 2. Redis Outage

- **Expected Symptoms**: `/api/v1/system/ready` reports `status="degraded"`, `rate_limiter_backend="degraded"`; login/register/refresh/replay fail closed (`503` + `Retry-After: 5`); trace ingestion stays fail-open with `X-RateLimit-Degraded: true` and writes `OutboxEvent` rows to PostgreSQL.
- **Action**: Restore Redis (`docker compose up -d redis`), confirm `/ready` returns `ready`, and watch `arp_outbox_pending_events` drain to `0`.

## 3. Database Outage or Schema Drift

- **Expected Symptoms**: `/api/v1/system/ready` returns `503 not_ready`; ingestion returns `503` without falsely returning `201`.
- **Action**: Restore PostgreSQL, run `docker compose run --rm migrate` (`python -m app.core.migrate`), confirm `/api/v1/system/ready` reports `migrations="head"`.

## 4. Suspected Credential or Session Compromise

- **API Key Compromise**: Revoke or rotate via **API Keys** (`/api-keys`) or `DELETE /api/v1/projects/{project_id}/api-keys/{key_id}` / `POST .../rotate`.
- **User Session / Refresh Reuse Alert**: Audit `session.reuse_detected` in **Audit Logs** (`/operations/audit-logs`); affected token families are automatically revoked, or call `POST /api/v1/auth/logout-all` / deactivate account (`POST /api/v1/auth/deactivate`).
