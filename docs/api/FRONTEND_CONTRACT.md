# Frontend API Contract (Phase 1B + Phase 1C)

## Base URLs & Authentication Boundary

- **Browser to Next.js BFF**: `/api/auth/*` and `/api/proxy/*` (same-origin)
- **Next.js Server/BFF to FastAPI Backend**: `INTERNAL_API_URL` (Docker: `http://api:8000`, local dev: `http://127.0.0.1:8000`)
- **Public SDK Ingestion Endpoint (shown in onboarding snippets)**: `NEXT_PUBLIC_API_URL` (default `http://localhost:8000/api/v1`)

### Session, Refresh Rotation & CSRF Model

- FastAPI issues short-lived (`15m`) HS256 `access_token` (`sid`, `jti`, `type=access`) and rotating (`7d`) `refresh_token` stored only as SHA-256 hashes in PostgreSQL `user_sessions`.
- Next.js BFF Route Handlers store tokens exclusively in `HttpOnly`, `SameSite=Lax` cookies (`arp_session` + `arp_refresh`, `Secure` when `COOKIE_SECURE=true` or HTTPS) — never in `localStorage`.
- Non-HttpOnly CSRF double-submit token cookie (`arp_csrf`) is checked against `X-CSRF-Token` header on state-changing BFF mutations (`POST`, `PATCH`, `PUT`, `DELETE`).
- `/api/proxy/[...path]` transparently attempts `/api/v1/auth/refresh` once on `401` and clears session cookies if refresh fails or session was revoked.
- Server-side `middleware.ts` checks session cookie presence on protected routes (`/`, `/traces`, `/api-keys`, `/settings`, `/onboarding`, `/docs`, `/operations/*`) before rendering protected UI.

### Strict BFF Proxy Allowlist (`/api/proxy/[...path]`)

- Only explicit management and read endpoints are forwarded; traversal segments (`..`, encoded dots/slashes/backslashes), `/v1/auth/*`, `/v1/traces*` ingestion routes, and `/v1/system/metrics` are rejected with `403`.
- Disallowed HTTP methods return `405`. Request bodies exceeding `1 MiB` (`1,048,576` bytes) return `413`. Upstream calls use a `15s` timeout (`504`), `redirect: 'manual'`, `Cache-Control: no-store`, and `X-Request-ID` propagation.

---

## Endpoints

### Authentication
- `POST /api/auth/register` -> forwards to `POST /api/v1/auth/register` (`{ email, password, name? }`) -> `201 UserResponse`
- `POST /api/auth/login` -> forwards to `POST /api/v1/auth/login` (`x-www-form-urlencoded`: `username`, `password`), sets `arp_session`, `arp_refresh`, and `arp_csrf` cookies -> `200 { user }`
- `POST /api/auth/refresh` -> rotates `arp_refresh` cookie via `POST /api/v1/auth/refresh` -> `200 { ok }`
- `POST /api/auth/logout` -> calls `POST /api/v1/auth/logout` with Bearer token & clears cookies -> `200 { message }`
- `GET /api/auth/session` -> calls `GET /api/v1/auth/me` (with transparent refresh fallback) -> `200 { user }` or `401`
- `GET/DELETE /api/auth/sessions` -> lists active sessions or revokes a session ID (`DELETE /api/v1/auth/sessions/{session_id}`)

### Organizations, Members & Projects (via `/api/proxy/v1/...`)
- `GET /api/v1/organizations/` -> `{ organizations: OrganizationMembershipSummary[], total }`
- `POST /api/v1/organizations/` -> `201 OrganizationResponse`
- `PATCH /api/v1/organizations/{org_id}` -> `200 OrganizationResponse` (`owner` / `admin`)
- `GET/POST /api/v1/organizations/{org_id}/members` & `PATCH/DELETE /api/v1/organizations/{org_id}/members/{member_id}`
- `GET /api/v1/organizations/{org_id}/audit-logs?project_id=&action=&outcome=&start_date=&end_date=&limit=&offset=` -> `{ data: AuditLogResponse[], meta }` (`owner` / `admin`)
- `GET /api/v1/organizations/{org_id}/projects` -> `{ projects: ProjectSummary[], total }`
- `POST /api/v1/organizations/{org_id}/projects` -> `201 ProjectResponse`
- `GET /api/v1/projects/{project_id}` -> `200 ProjectResponse`
- `PATCH /api/v1/projects/{project_id}` -> `200 ProjectResponse` (`{ name?, description?, environment? }`)

### API Keys (Project-Scoped, Never Returns Stored Hashes or Stored Plaintext)
- `GET /api/v1/projects/{project_id}/api-keys` -> `{ data: ApiKeyResponse[], total }`
- `POST /api/v1/projects/{project_id}/api-keys` -> `201 ApiKeyCreationResponse` (includes `full_key` once)
- `POST /api/v1/projects/{project_id}/api-keys/{key_id}/rotate` -> `201 ApiKeyCreationResponse` (revokes old key and reveals new `full_key` once)
- `DELETE /api/v1/projects/{project_id}/api-keys/{key_id}` -> `204 No Content`

### Operational Jobs & Status (Phase 1C)
- `GET /api/v1/projects/{project_id}/jobs?status=&job_type=&error_code=&trace_id=&limit=&offset=` -> `BackgroundJobListResponse`
- `GET /api/v1/projects/{project_id}/jobs/{job_id}` -> `BackgroundJobDetailResponse` (with ordered `JobAttemptResponse[]`)
- `POST /api/v1/projects/{project_id}/jobs/{job_id}/replay` -> `JobReplayResponse` (`owner` / `admin` only, audit logged)
- `GET /api/v1/projects/{project_id}/operations/status` -> `ProjectOperationsStatusResponse`
- `PATCH /api/v1/projects/{project_id}/operations/retention` -> `ProjectOperationsStatusResponse` (`owner` / `admin` only)

### Overview Analytics (Date-Range Filtered)
- `GET /api/v1/projects/{project_id}/analytics?start_date=...&end_date=...` -> `TraceMetricsResponse`:
  - `total_traces`, `successful_executions`, `failed_executions`, `in_progress_executions`
  - `success_rate`, `failure_rate`
  - `avg_duration_ms`, `p50_duration_ms`, `p95_duration_ms`
  - `total_input_tokens`, `total_output_tokens`, `total_tokens`
  - `cost_by_currency: Record<string, number>`, `known_cost_spans`, `unknown_cost_spans`
  - `model_distribution: Record<string, number>`, `available_models`, `available_providers`
  - `recent_failed_executions: TraceResponse[]`
- `GET /api/v1/projects/{project_id}/analytics/volume?start_date=...&end_date=...&bucket=hour|day` -> `{ bucket: "hour" | "day", data: { date, count, errors }[] }`

### Trace Explorer & Detail
- `GET /api/v1/projects/{project_id}/traces?limit=&offset=&status=&search=&start_date=&end_date=&model=&provider=&sort_by=&sort_order=` -> `{ data: TraceResponse[], meta: PaginationMeta }`
- `GET /api/v1/projects/{project_id}/traces/{trace_id}` -> `TraceTreeResponse` (nested `SpanTreeResponse[]` tree, token sums, `cost_by_currency`, `sanitized_error`)
- `POST /api/v1/projects/{project_id}/traces/{trace_id}/finalize` -> `{ status, trace_id, duration_ms }`

### Error Format
- `{ detail: string | ValidationIssue[], request_id?: string }` (never raw SQL/DB exceptions)
