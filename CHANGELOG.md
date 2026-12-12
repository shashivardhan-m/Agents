# Changelog

All notable changes to the Agent Reliability Platform will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-10 (Phase 1C Closure + Phase 1D)

### Added
- Worker fencing & ownership checks (`locked_by = worker:attempt`, `claim_version`), premature `available_at` claim guards, max-attempts DLQ enforcement, stale `_record_failure` protection, and locked project operational summary reconciliation (`reconcile_project_operational_summary`)
- Migration `005_phase1d_provenance` adding `traces.provenance` and `spans.{time_to_first_token_ms, is_streaming, finish_reason, provider_request_id, usage_source, pricing_version}`
- Python SDK provider adapters (`ProviderClient`, `AsyncProviderClient` for Groq, OpenAI, Anthropic, Gemini, Ollama), SSE streaming TTFT & interruption handling, hidden-reasoning stripping, and versioned `PricingRegistry` (`2026-12-09.v1`)
- Real AI reference applications under `examples/`: `rag-agent` (TF-IDF hybrid retrieval + corpus), `tool-calling-agent`, `research-agent`, and `failure-demo`
- Frontend Phase 1D execution telemetry cards (TTFT avg/p95, streaming count, provider & tool errors, provider distribution, provenance filter & badges) and Span Inspector extensions
- Ingestion path SQL optimizations (`joinedload(ApiKey.project)`, throttled conditional `last_used_at` updates, expanded async DB pool), sustained multi-project benchmark suite (`tests/load/run_phase1d_benchmark.py`), Docker failure suite (`scripts/verify_docker_failures.py`), and PostgreSQL disposable-DB backup/restore scripts (`scripts/backup_postgres.sh`, `scripts/restore_postgres.sh`)

### Fixed
- Resolved all 576 Ruff findings across `apps/api` and `packages/python-sdk`, eliminated `next` / `setuptools` / OS image CVEs via Alpine/Debian upgrades and `setuptools>=78.1.1`, and packaged SDK `.whl` & `.tar.gz` verified in an isolated venv

## [0.2.0] - 2026-12-09 (Phase 1B + Phase 1C)

### Added
- Next.js 16.5 App Router web console with `HttpOnly` BFF cookie sessions, double-submit CSRF protection, and strict BFF route/method allowlist (`/api/proxy/[...path]`)
- Interactive developer onboarding, overview analytics dashboard (p50/p95, currency-separated cost estimates, date-range filters), trace explorer, nested span tree & execution waterfall, API key management/rotation, and organization/project settings
- Transactional outbox + durable background job architecture (`BackgroundJob`, `OutboxEvent`, `JobAttempt`, `TraceProcessingSummary`, `ProjectOperationalSummary`) in Alembic migration `004_phase1c_ops_security`
- Outbox dispatcher (`FOR UPDATE SKIP LOCKED`), synchronous SQLAlchemy Celery worker `JobExecutor`, Celery Beat recovery/retention/heartbeat schedules, dead-letter queue, and admin-only job replay (`POST /api/v1/projects/{project_id}/jobs/{job_id}/replay`)
- Rotating hashed refresh-token session lifecycle (`UserSession`, reuse family revocation, Redis revoked-`sid` cache, `POST /auth/refresh`, `GET/DELETE /auth/sessions`, `POST /auth/logout-all`, `POST /auth/deactivate`)
- Redis Lua atomic sliding-window distributed rate limiting across 10 endpoint policies and configurable ingestion resource limits
- Tenant-scoped immutable security audit log endpoint (`GET /api/v1/organizations/{org_id}/audit-logs`) and org membership management (`GET/POST/PATCH/DELETE /organizations/{org_id}/members`)
- Prometheus instrumentation (`/api/v1/system/metrics`), separated liveness/readiness checks (`/health`, `/ready`), and optional Prometheus + Grafana Docker Compose `monitoring` profile
- Operations UI (`/operations/status`, `/operations/jobs`, `/operations/audit-logs`), Locust load benchmark suite (`tests/load/`), and operational runbooks under `docs/operations/`

### Security & Fixes
- Replaced `python-jose`/`ecdsa` with `PyJWT[crypto]` and upgraded `next`, `zod`, `vitest`, `eslint`, and `@playwright/test` (`npm audit` and `pip-audit` clean)
- Added `APP_ENV=production` startup security validation, `--no-proxy-headers` untrusted header protection, advisory-locked `migrate` Compose init container, `.env.production.example`, `docker-compose.prod.yml`, and hardened `scripts/create_archive.sh`

## [0.1.0] - 2024-01-01

### Added

#### Backend API
- Initial FastAPI backend implementation
- Database models for users, organizations, projects, API keys, traces, spans, events, audit logs
- RESTful API endpoints under `/api/v1`
- Authentication endpoints (register, login, logout, current user)
- Organization management endpoints
- Project management endpoints
- API key generation and revocation
- Trace ingestion with nested span support
- Batch trace ingestion endpoint
- Trace finalization endpoint
- Pagination support for trace listing
- Span hierarchy retrieval
- Analytics computation service
- PostgreSQL database with SQLAlchemy 2
- Alembic migrations
- Structured JSON logging

#### Python SDK
- Synchronous client with context managers
- Asynchronous client with async context managers
- Span creation with nested support
- Token usage tracking
- Error recording
- Bounded buffer with auto-flush
- Configurable timeouts and retries
- OpenTelemetry-compatible semantics

#### Documentation
- Architecture documentation with Mermaid diagrams
- 8 Architecture Decision Records
- README with quick start guide
- SECURITY.md with vulnerability reporting
- CONTRIBUTING.md with development guidelines

#### Infrastructure
- Docker Compose configuration
- PostgreSQL container with persistent volume
- Redis container for Celery broker
- API container with health checks
- Worker container placeholder
- Database migrations on startup

### Security
- API keys stored as bcrypt hashes
- Passwords hashed with Argon2id
- JWT token authentication
- Tenant isolation enforced at database layer
- Environment-based configuration (no hardcoded secrets)

### Development
- GitHub Actions CI/CD workflow
- Test scripts and Makefile
- Development convenience scripts

## [Unreleased]

### Planned

#### Phase 2
- Real LLM provider integration (OpenAI, Anthropic, Groq)
- OpenTelemetry trace ingestion
- Framework integrations (LangChain, CrewAI)
- Distributed tracing
- Advanced analytics dashboards

#### Phase 3
- Evidence-grounded evaluation engine
- Hallucination detection
- Claim extraction and verification
- Retrieval quality metrics
- Task completion evaluation

#### Phase 4
- Experiment management
- Datasets and benchmarks
- Prompt and model comparisons
- Statistical analysis
- Regression testing
- CI/CD quality gates

#### Phase 5
- Prompt injection evaluation
- Tool permission enforcement
- Incident detection
- Alerting and notifications
- SaaS features (multi-tenant billing, etc.)

#### Phase 6
- Cloud deployment
- Infrastructure as code (Terraform)
- Scalability testing
- Operational monitoring
- Backup and recovery
- SDK release
- External developer testing