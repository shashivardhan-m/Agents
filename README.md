# Agent Reliability Platform

A production-oriented, open-source platform for observing, evaluating, testing, securing, and optimizing AI agents.

## Overview

The Agent Reliability Platform (ARP) provides infrastructure for developer teams to:

- **Distributed agent tracing**: End-to-end visibility into agent execution flows with nested span hierarchies
- **LLM observability**: Provider and model metrics, token consumption, and cost tracking
- **Evidence-grounded evaluation**: Infrastructure for validating AI outputs
- **Automated regression testing**: Framework for detecting agent behavior drift

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                          CLIENT APPLICATIONS                            │
│  ┌────────────────────┐        ┌──────────────────────────────────────┐ │
│  │     Python SDK     │        │      Next.js 14 Web + BFF Proxy      │ │
│  │ (Sync / Async HTTP)│        │ (HttpOnly Cookie + CSRF Protection)  │ │
│  └─────────┬──────────┘        └──────────────────┬───────────────────┘ │
└────────────┼──────────────────────────────────────┼─────────────────────┘
             │ POST /api/v1/traces (X-API-Key)      │ /api/proxy/* (JWT Bearer)
             └───────────────────┬──────────────────┘
                                 ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                            FASTAPI BACKEND                              │
│          Router -> Service -> Repository -> PostgreSQL                  │
└────────────────────────────────┬────────────────────────────────────────┘
                                 │
        ┌────────────────────────┴────────────────────────┐
        ▼                                                 ▼
PostgreSQL 16 (Durable Persistence)     Redis 7 / Celery Worker (Phase 1C)
```

## Technology Stack

| Layer | Technology |
|-------|------------|
| Frontend | Next.js 16.5.1 (App Router), TypeScript (strict), Tailwind CSS, TanStack Query, Zod 4, Recharts |
| Backend | FastAPI, Pydantic v2, PyJWT, SQLAlchemy 2, Alembic, PostgreSQL 16 |
| SDK | Python 3.10+, HTTPX, stdlib `json` (`ContextVar`-isolated execution state) |
| Async Processing | Redis 7, Transactional Outbox (`FOR UPDATE SKIP LOCKED`), Celery 5.7 Worker + Beat |
| Monitoring | Prometheus (`/api/v1/system/metrics`), Grafana 11.3 (`--profile monitoring` optional profile) |
| Infrastructure | Docker, Docker Compose, Vitest 4.1, Playwright 1.65, Locust |

## Local Installation

### Prerequisites

- Docker and Docker Compose
- Python 3.12+
- Node.js 20+

### Quick Start (Complete Application)

1. Copy environment configuration if customizing defaults:
```bash
cp .env.example .env
```

2. Start PostgreSQL, Redis, advisory-locked `migrate`, FastAPI (`api`), `dispatcher`, `worker`, `beat`, and Next.js (`web`):
```bash
docker compose up -d --build postgres redis migrate api dispatcher worker beat web
# Or with optional Prometheus + Grafana monitoring profile:
GRAFANA_ADMIN_USER=arp_ops GRAFANA_ADMIN_PASSWORD=arp_ops_local_pass docker compose --profile monitoring up -d --build
# Or using Makefile:
make start
```

3. Verify service health and readiness:
```bash
curl -fsS http://127.0.0.1:8000/api/v1/system/health
curl -fsS http://127.0.0.1:8000/api/v1/system/ready
curl -fsS http://127.0.0.1:3000/api/health
```

### Production Compose Overlay

Review [.env.production.example](.env.production.example) and start with explicit non-default credentials behind a TLS-terminating proxy:
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config --quiet
```

### Backend-Only Development Startup

PostgreSQL and Redis remain bound to `127.0.0.1` only. To run the backend stack without the frontend:
```bash
docker compose up -d --build postgres redis migrate api dispatcher worker beat
# Or using Makefile:
make start-backend
```

Manual database migration verification:
```bash
cd apps/api && alembic upgrade head && alembic current && alembic check
```

### Service Ports

| Service | Host Binding | Purpose |
|---------|--------------|---------|
| Web Frontend | `0.0.0.0:3000` | Next.js dashboard & BFF (`/api/auth/*`, `/api/proxy/*`) |
| API | `0.0.0.0:8000` | FastAPI OpenAPI & ingestion server |
| PostgreSQL | `127.0.0.1:5432` | Private local-only database access |
| Redis | `127.0.0.1:6379` | Private local-only Redis access |

## SDK Installation

```bash
pip install -e ./packages/python-sdk
```

## Usage

### Deterministic Python SDK Example (No Paid LLM Key Required)

```python
from agent_reliability import Client

with Client(
    api_key="your-project-api-key",
    base_url="http://localhost:8000",
) as client:
    with client.trace("support-agent-demo", environment="development") as trace:
        with client.span("plan-step", span_type="agent"):
            with client.span("deterministic-llm", span_type="llm") as llm:
                llm.set_provider("deterministic-fixture", "mock-gpt-4o")
                llm.set_cost(input_tokens=120, output_tokens=60, cost=0.0018)
    print("Submitted trace:", trace.trace_id)
```

### Generating an API Key

1. Register and sign in at `http://localhost:3000`
2. Create an organization and project (or follow `/onboarding`)
3. Generate a project API key (secret is displayed once at creation time)
4. Configure the Python SDK with `api_key` and verify persisted traces in **Overview** and **Traces**

## Development

### Project Structure

```
agent-reliability-platform/
├── apps/
│   ├── api/           # FastAPI backend
│   └── web/           # Next.js frontend
├── packages/
│   └── python-sdk/    # Python SDK
├── tests/             # Shared tests
└── docs/              # Documentation
```

### Running Tests

```bash
# Backend unit tests
cd apps/api && pytest tests/unit/ -v

# Python SDK tests
cd packages/python-sdk && pytest tests/ -v

# Real PostgreSQL integration & security tests (requires PostgreSQL on 127.0.0.1:5432)
pytest tests/integration tests/security -v

# Frontend lint, typecheck, Vitest unit tests, and production build
cd apps/web && npm run lint && npm run typecheck && npm test && npm run build

# Full-stack Playwright E2E against running Docker/local services
cd apps/web && E2E_BASE_URL=http://127.0.0.1:3000 E2E_API_URL=http://127.0.0.1:8000 npm run test:e2e
```

### Running Locally Without Docker

Backend (Python, with PostgreSQL running on `127.0.0.1:5432`):
```bash
cd apps/api
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend (Next.js):
```bash
cd apps/web
npm ci
INTERNAL_API_URL=http://127.0.0.1:8000 COOKIE_SECURE=false npm run dev
```

## Configuration

Key environment variables:

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | JWT signing key (min 32 chars) | Dev fallback in Compose |
| `DATABASE_URL` | PostgreSQL async connection URL | `postgresql+asyncpg://arp_user:arp_password@...` |
| `REDIS_HOST` | Redis hostname | `localhost` (`redis` in Compose) |
| `INTERNAL_API_URL` | Server-side BFF target for FastAPI | `http://127.0.0.1:8000` (`http://api:8000` in Compose) |
| `NEXT_PUBLIC_API_URL` | Public API URL shown in SDK snippets | `http://localhost:8000/api/v1` |
| `COOKIE_SECURE` | Set `Secure` attribute on auth/CSRF cookies | `false` for local HTTP |

## Security

- API keys use public prefix lookup + constant-time SHA-256 hash verification (`arp_...`); plaintext secrets are revealed once on creation/rotation only
- Passwords hashed with Argon2id
- Short-lived PyJWT (`15m`) access tokens + SHA-256 hashed rotating refresh sessions with reuse detection and Redis/PostgreSQL revocation
- Browser auth tokens are stored in `HttpOnly` SameSite=Lax cookies via Next.js `/api/auth/*` BFF routes; state-changing `/api/proxy/*` requests enforce double-submit CSRF tokens (`arp_csrf`) and a strict method+UUID allowlist
- Redis Lua sliding-window rate limiting across 10 policies plus configurable body, batch, span, depth, and concurrency limits
- Organization/project RBAC and tenant scoping enforced server-side across traces, analytics, jobs, and immutable audit logs

## Known Limitations & Phase 5 Capabilities

- **Live External LLM Provider Verification**: Adapters and opt-in live tests (`tests/live_provider/test_live_llm_execution.py`) are implemented for Groq, OpenAI, Anthropic, Gemini, and Ollama, and remain `BLOCKED_DEFERRED` when no live `LLM_API_KEY` is configured in the environment. Deterministic fixtures demonstrate the integration path and never label fixtures as live external calls.
- **Implemented AI Evaluation, Experiments & Security**: Claim-level grounding (lexical NLI, DeBERTa neural NLI, QA-aware `hybrid_grounding` at `82.8%` held-out HaluEval accuracy), prompt/experiment regression testing, guardrails (`monitor`/`warn`/`block`/`redact`), alerts/webhooks, LangGraph `1.1.6`, CrewAI `1.15.52`, and OTLP/HTTP JSON + binary protobuf (`POST /api/v1/traces/otlp`) are implemented and verified.
- **Single-Region Deployment**: Local Docker Compose requires TLS termination at an upstream reverse proxy in production environments.

## Audit, Operations & Status Documentation

- [PHASE_5_VALIDATION.md](PHASE_5_VALIDATION.md) — Phase 5 AI quality, integration, UI/UX, accessibility, load & CI validation summary
- [AI_QUALITY_IMPROVEMENT_REPORT.md](AI_QUALITY_IMPROVEMENT_REPORT.md) — Held-out HaluEval, FEVER, SNLI, and MultiNLI evaluation benchmarks
- [INTEGRATION_VALIDATION_REPORT.md](INTEGRATION_VALIDATION_REPORT.md) — LangGraph, CrewAI, OTLP JSON/protobuf & distributed W3C tracing validation
- [UI_UX_VALIDATION_REPORT.md](UI_UX_VALIDATION_REPORT.md) & [ACCESSIBILITY_REPORT.md](ACCESSIBILITY_REPORT.md) — Design system, responsive `375..1920px`, & WCAG 2.2 AA (`0` axe violations)
- [FRONTEND_PERFORMANCE_REPORT.md](FRONTEND_PERFORMANCE_REPORT.md) — Chrome Lighthouse metrics (`Perf 98–100`, `A11y 98–100`)
- [FEATURE_COMPLETION_MATRIX.md](FEATURE_COMPLETION_MATRIX.md), [TECHNICAL_DEBT.md](TECHNICAL_DEBT.md), [FINAL_VERIFICATION_REPORT.md](FINAL_VERIFICATION_REPORT.md)
- [docs/integrations/README.md](docs/integrations/README.md) — Integration guides (Plain Python, LangChain, LangGraph, CrewAI, OpenTelemetry OTLP)
- [PHASE_1A_CLOSURE.md](PHASE_1A_CLOSURE.md) — Phase 1A remediation & regression verification
- [PHASE_1B_AUDIT.md](PHASE_1B_AUDIT.md) — Phase 1B full-stack frontend audit & evidence
- [PHASE_1C_AUDIT.md](PHASE_1C_AUDIT.md) — Phase 1C operational reliability, security, load, and failure-recovery audit
- [PHASE_1C_CLOSURE.md](PHASE_1C_CLOSURE.md) — Phase 1C closure (worker fencing, Ruff, container failure injection, scans)
- [PHASE_1D_AUDIT.md](PHASE_1D_AUDIT.md) — Phase 1D LLM integration, real AI demos, benchmarks, backup/restore & final release gate
- [docs/development/QUICKSTART.md](docs/development/QUICKSTART.md) — Step-by-step developer quick-start & troubleshooting
- [docs/providers/README.md](docs/providers/README.md) — LLM provider adapters & versioned pricing registry (`2026-12-09.v1`)
- [docs/performance/PHASE_1D_BENCHMARK.md](docs/performance/PHASE_1D_BENCHMARK.md) — Sustained multi-project benchmark & DB reconciliation report
- [docs/api/FRONTEND_CONTRACT.md](docs/api/FRONTEND_CONTRACT.md) — Backend & Next.js BFF API contract
- Operational Runbooks:
  - [docs/operations/worker-recovery.md](docs/operations/worker-recovery.md)
  - [docs/operations/rate-limiting.md](docs/operations/rate-limiting.md)
  - [docs/operations/monitoring.md](docs/operations/monitoring.md)
  - [docs/operations/session-security.md](docs/operations/session-security.md)
  - [docs/operations/incident-response.md](docs/operations/incident-response.md)
  - [docs/operations/backup-and-restore.md](docs/operations/backup-and-restore.md)

## License

MIT License
### Active experiment limits

Use `max_cost_usd` (legacy alias `budget_usd`), `max_total_tokens` and/or
`max_examples`. Set `LLM_ENDPOINT_URL` and `LLM_API_KEY` on the server for
OpenAI-compatible providers. Experiment requests cannot supply credentials or endpoint overrides.
Capped generations run one at a time without retries. External calls reserve prompt
bytes plus 32 framing tokens and the full requested output before dispatch. Unknown
prices block cost-capped calls. Provider tokenization, fees and failed requests can
differ from estimates. Set a provider-side spending limit for a billing guarantee.

Phase 5 validation now reports classification and calibration on answered pairs only,
with coverage and abstention counts over all pairs. Historical reports predate this
change and require a fresh run before comparison.
