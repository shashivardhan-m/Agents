# API Reference

## Overview

The Agent Reliability Platform API is versioned at `/api/v1` and provides RESTful endpoints for all platform functionality.

## Authentication

### Registration

```http
POST /api/v1/auth/register
Content-Type: application/json

{
  "email": "user@example.com",
  "password": "securepassword123",
  "name": "John Doe"
}
```

**Response**: `201 Created`

```json
{
  "id": "uuid",
  "email": "user@example.com",
  "name": "John Doe",
  "status": "active",
  "created_at": "2024-01-01T00:00:00Z",
  "updated_at": "2024-01-01T00:00:00Z"
}
```

### Login

```http
POST /api/v1/auth/login
Content-Type: application/x-www-form-urlencoded

username=user@example.com&password=securepassword123
```

**Response**: `200 OK`

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer",
  "expires_in": 1800
}
```

### Get Current User

```http
GET /api/v1/auth/me
Authorization: Bearer <token>
```

**Response**: `200 OK`

```json
{
  "id": "uuid",
  "email": "user@example.com",
  "name": "John Doe",
  "status": "active",
  "created_at": "2024-01-01T00:00:00Z",
  "updated_at": "2024-01-01T00:00:00Z"
}
```

## Organizations

### Create Organization

```http
POST /api/v1/organizations
Authorization: Bearer <token>
Content-Type: application/json

{
  "name": "My Organization",
  "slug": "my-org"
}
```

**Response**: `201 Created`

### List Organizations

```http
GET /api/v1/organizations
Authorization: Bearer <token>
```

**Response**: `200 OK`

```json
{
  "organizations": [
    {
      "id": "uuid",
      "name": "My Organization",
      "slug": "my-org",
      "role": "owner",
      "status": "active",
      "created_at": "2024-01-01T00:00:00Z"
    }
  ],
  "total": 1
}
```

## Projects

### Create Project

```http
POST /api/v1/projects
Authorization: Bearer <token>
Content-Type: application/json

{
  "name": "My Project",
  "description": "A test project",
  "environment": "development"
}
```

### List Projects

```http
GET /api/v1/projects
Authorization: Bearer <token>
```

## API Keys

### Create API Key

```http
POST /api/v1/api-keys
Authorization: Bearer <token>
Content-Type: application/json

{
  "name": "CI/CD Key"
}
```

**Response**: `201 Created`

> **Important**: The `full_key` is only shown once. Store it securely!

### List API Keys

```http
GET /api/v1/api-keys
Authorization: Bearer <token>
```

### Revoke API Key

```http
DELETE /api/v1/api-keys/{key_id}
Authorization: Bearer <token>
```

## Traces

### Ingest a Trace

```http
POST /api/v1/traces
X-API-Key: abc12345
Content-Type: application/json

{
  "trace_id": "uuid",
  "name": "customer-support-agent",
  "start_time": "2024-01-01T00:00:00.000Z",
  "environment": "production",
  "metadata": {
    "session_id": "session-123"
  },
  "spans": [
    {
      "span_id": "uuid",
      "trace_id": "uuid",
      "span_name": "generate-answer",
      "span_type": "llm",
      "start_time": "2024-01-01T00:00:01.000Z",
      "end_time": "2024-01-01T00:00:02.000Z",
      "provider": "openai",
      "model": "gpt-4",
      "input_tokens": 150,
      "output_tokens": 75,
      "estimated_cost": 0.01,
      "currency": "USD"
    }
  ]
}
```

### Batch Ingest Traces

```http
POST /api/v1/traces/batch
X-API-Key: <full-project-api-key>
Content-Type: application/json

{
  "traces": [ ... ]
}
```

**Response**: `200 OK` (explicit per-trace outcomes — valid traces persist even if other traces in the batch are rejected)

```json
{
  "accepted": 1,
  "duplicates": 0,
  "rejected": 1,
  "retryable": 0,
  "results": [
    { "index": 0, "trace_id": "uuid", "status": "accepted", "http_status": 201, "detail": null },
    { "index": 1, "trace_id": "uuid", "status": "rejected", "http_status": 422, "detail": "Cycle detected in span hierarchy" }
  ]
}
```

#### Idempotency & Conflict Semantics

- Retrying an identical trace payload for the same `(project_id, trace_id)` succeeds idempotently (`duplicate` in batch, `201` in single ingestion) without creating duplicate spans or inflating analytics.
- Canonical comparison normalizes timestamps to UTC ISO-8601, sorts `metadata`/`attributes` dictionary keys and spans (`span_id`), rounds floating-point durations/costs, and ignores client-supplied `created_at`.
- Submitting a **conflicting** payload for an existing `trace_id` (or colliding across projects) returns HTTP `409 Conflict` (`rejected` in batch) and preserves existing persisted data.

### List Traces

```http
GET /api/v1/traces?limit=20&offset=0&status=ended
X-API-Key: abc12345
```

**Response**: `200 OK`

```json
{
  "data": [
    {
      "trace_id": "uuid",
      "project_id": "uuid",
      "name": "customer-support-agent",
      "status": "ended",
      "start_time": "2024-01-01T00:00:00Z",
      "end_time": "2024-01-01T00:00:05Z",
      "duration_ms": 5000,
      "environment": "production",
      "created_at": "2024-01-01T00:00:00Z"
    }
  ],
  "meta": {
    "total": 1,
    "page": 1,
    "page_size": 20,
    "has_next": false,
    "has_prev": false
  }
}
```

### Get Trace

```http
GET /api/v1/traces/{trace_id}
X-API-Key: abc12345
```

### Finalize Trace

```http
POST /api/v1/traces/{trace_id}/finalize
X-API-Key: abc12345
```

### Ingest OpenTelemetry Traces (OTLP/HTTP JSON & Protobuf)

```http
POST /api/v1/traces/otlp
X-API-Key: abc12345
Content-Type: application/json # or application/x-protobuf (ExportTraceServiceRequest)
```

Accepts `resourceSpans`, `scopeSpans`, GenAI semantic conventions (`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.*`), span events, and span links. Deterministic UUIDv5 mapping binds 32-hex OTLP trace IDs and 16-hex span IDs across distributed services within the same project while rejecting cross-tenant `trace_id` collisions (`409 Conflict`). Malformed payloads or invalid protobuf wire bytes return `422 Unprocessable Entity`.

## Analytics

### Get Project Metrics

```http
GET /api/v1/analytics?project_id=uuid
Authorization: Bearer <token>
```

**Response**: `200 OK`

```json
{
  "total_traces": 100,
  "successful_executions": 95,
  "failed_executions": 5,
  "in_progress_executions": 0,
  "avg_duration_ms": 2450,
  "p50_duration_ms": 2100,
  "p95_duration_ms": 5200,
  "total_input_tokens": 15000,
  "total_output_tokens": 7500,
  "total_tokens": 22500,
  "estimated_cost_usd": 12.5,
  "model_distribution": {
    "gpt-4": 80,
    "gpt-3.5-turbo": 20
  }
}
```

## Phase 1C Session, Operations, Audit & System Endpoints

- `POST /api/v1/auth/refresh` — Rotate opaque refresh token (`{"refresh_token": "..."}`), returning a new 15-minute access token and rotated refresh token; detects replay attacks and revokes token families.
- `POST /api/v1/auth/logout`, `POST /api/v1/auth/logout-all`, `GET /api/v1/auth/sessions`, `DELETE /api/v1/auth/sessions/{session_id}`, `POST /api/v1/auth/deactivate` — Full server-backed session revocation and deactivation.
- `GET /api/v1/organizations/{org_id}/members`, `POST/PATCH/DELETE` — Organization membership & RBAC role management (`OWNER` escalation prevented).
- `GET /api/v1/organizations/{org_id}/audit-logs` — Read-only tenant-scoped audit trail (`OWNER`/`ADMIN`).
- `POST /api/v1/projects/{project_id}/api-keys/{key_id}/rotate` — Rotate API key safely while revoking the old credential.
- `GET /api/v1/projects/{project_id}/jobs`, `GET /api/v1/projects/{project_id}/jobs/{job_id}`, `POST /api/v1/projects/{project_id}/jobs/{job_id}/replay` — Background job monitoring and authorized dead-letter replay.
- `GET /api/v1/projects/{project_id}/operations/status`, `PATCH /api/v1/projects/{project_id}/operations/retention` — Project ingestion/backlog health and retention policies.
- `GET /api/v1/system/health` — Process liveness (`200`).
- `GET /api/v1/system/ready` — Dependency readiness (`200` / `503`) checking PostgreSQL, Alembic schema head, Redis, Celery worker heartbeat, outbox dispatcher heartbeat, and queue backlog.
- `GET /api/v1/system/metrics` — Prometheus exposition format (`Bearer METRICS_TOKEN` enforced when configured).

## Error Responses

Errors return sanitized JSON with a correlation `request_id` (raw SQL statements and internal stack traces are never returned to clients; HTTP `429` includes `Retry-After` and `X-RateLimit-*` headers):

### 401 Unauthorized

```json
{
  "detail": "Invalid or expired token",
  "request_id": "uuid"
}
```

### 403 Forbidden

```json
{
  "detail": "Access denied to this resource"
}
```

### 404 Not Found

```json
{
  "detail": "Resource not found"
}
```

### 422 Validation Error

```json
{
  "detail": [
    {
      "loc": ["body", "email"],
      "msg": "value is not a valid email address",
      "type": "value_error.email"
    }
  ]
}
```