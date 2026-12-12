# ADR-009: Transactional Outbox, Distributed Rate Limiting, and Rotating Session Lifecycle

- **Status**: Accepted
- **Date**: 2026-12-09
- **Phase**: 1C (Operational Reliability, Security Hardening, Failure Recovery)

## Context

Phase 1B delivered synchronous and asynchronous SDK ingestion and an interactive developer console, while background Celery workers, distributed rate limiting, audit persistence, and session revocation remained deferred. Without atomic job scheduling, Redis outages or API crashes between PostgreSQL commit and Celery publication could permanently lose accepted trace processing work. Similarly, long-lived stateless JWTs without server-side session tracking could not support logout revocation, refresh-token reuse detection, or account deactivation invalidation.

## Decision

1. **Transactional Outbox (`OutboxEvent` + `BackgroundJob`)**:
   - Trace ingestion atomically inserts the trace, its spans, a `BackgroundJob` (`trace.process`), and an `OutboxEvent` inside one PostgreSQL transaction (`apps/api/app/services/trace.py`).
   - A dedicated `dispatcher` container (`OutboxDispatcher` in `apps/api/app/workers/dispatcher.py`) polls due pending outbox events with `SELECT ... FOR UPDATE SKIP LOCKED`, claims finite leases, publishes task IDs to Celery/Redis, recovers stale claims/abandoned running jobs, and remains idempotent across duplicate deliveries (`TraceProcessingSummary` / `ProjectOperationalSummary` upserts).
   - Synchronous SQLAlchemy (`psycopg2` + `JobExecutor`) is used inside Celery workers to avoid `asyncpg` event-loop conflicts across preforked worker processes.

2. **Short-Lived Access JWT + Rotating Hashed Refresh Sessions**:
   - `POST /api/v1/auth/login` creates a `UserSession` record storing only the SHA-256 hash (`refresh_token_hash`) and `token_family_id`, returning a 15-minute `access_token` (`sid`, `jti`, `type=access`) and an opaque 7-day `refresh_token`.
   - Next.js BFF `/api/auth/*` keeps both tokens in `HttpOnly`, `SameSite=Lax` cookies and transparently refreshes expired access tokens.
   - `POST /api/v1/auth/refresh` locks the session row (`FOR UPDATE`), detects reuse of already-rotated/revoked refresh tokens, and revokes the entire session family. Redis maintains `arp:revoked_sid:<sid>` alongside authoritative PostgreSQL `revoked_at` checks.

3. **Redis Sliding-Window Rate Limiter & Endpoint-Specific Failure Mode**:
   - A Lua atomic sorted-set sliding-window limiter enforces per-policy limits across registration, login, refresh, API key creation, single/batch ingestion, management reads/writes, analytics, and job replay.
   - Subjects never store raw API secrets in Redis (prefix/SHA-256 digests are used instead).
   - Auth and administrative mutations fail closed (`503`) if Redis is unavailable; telemetry ingestion and read routes degrade fail-open while recording `arp_rate_limiter_degraded` / `/ready` operational signals.

4. **Advisory-Locked Migration Initialization**:
   - A one-shot `migrate` service acquires PostgreSQL advisory lock `8421001`, runs `alembic upgrade head`, verifies `head` matches, and gates dependent API, dispatcher, worker, and beat services via `service_completed_successfully`.

## Consequences

- Accepted trace processing survives Redis outages and worker crashes cleanly with at-least-once delivery and idempotent PostgreSQL side effects (explicitly not claiming exactly-once transport).
- Security boundaries remain authoritative server-side across direct API calls and Next.js `/api/proxy/*` allowlists.
- Requires PostgreSQL and Redis for full distributed readiness; local development keeps single-node non-HA defaults while `APP_ENV=production` rejects weak secrets or insecure cookie/CORS settings at startup.
