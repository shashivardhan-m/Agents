# Feature Completion & Verification Matrix (Phase 4)

| Domain | Capability | Runtime Status | Evidence |
| :--- | :--- | :---: | :--- |
| **Core Telemetry** | SDK trace/span ingestion, batching, deduplication, PG + Redis outbox | `VERIFIED_RUNTIME` | `DOCKER_E2E_VALIDATION_REPORT.md`, `PERFORMANCE_VALIDATION_REPORT.md` |
| **Auth & Multi-Tenancy** | Register, OAuth2 JWT login, sessions, RBAC (`owner`/`admin`/`viewer`), API keys + revocation, cross-tenant `403` isolation | `VERIFIED_RUNTIME` | `4_4_docker_e2e.json`, `4_6_security.json` |
| **AI Evaluation** | Lexical NLI, DeBERTa neural NLI (`fa280487...` CPU/MPS, batched), claim grounding, conflict-first detection, BEIR SciFact RAG metrics, agent/tool evaluators | `VERIFIED_RUNTIME` | `AI_EVALUATION_BENCHMARK_REPORT.md` (`3,000` labeled items) |
| **External LLM Execution** | Live external provider calls & LLM judge | `BLOCKED_DEFERRED` | `PHASE_4_VALIDATION.md` Section 4.2 (no credentials) |
| **Experiments & CLI** | Immutable dataset versions, active baseline/candidate generation, budgets, cancellation, paired CIs, `arp_cli` exit codes | `VERIFIED_RUNTIME` | `EXPERIMENT_VALIDATION_REPORT.md` |
| **Guardrails & Tool Policies** | `block`, `redact`, `warn`, `monitor` actions; prompt injection; PII/secret redaction; `ToolPermissionEngine` parameter denial | `VERIFIED_RUNTIME` | `FINAL_SECURITY_VALIDATION.md` |
| **Alerts & Webhooks** | Threshold rules, deduplication, cooldowns, SSRF protection, `ALLOW_PRIVATE_WEBHOOKS`, timestamped HMAC delivery & retries | `VERIFIED_RUNTIME` | `RELIABILITY_VALIDATION_REPORT.md`, `4_4_docker_e2e.json` |
| **Frontend & BFF** | Next.js 16 Dashboard across all Phase 1 & Phase 2 views (`Traces`, `Datasets`, `Evaluations`, `Experiments`, `Prompts`, `Guardrails`, `Alerts`, `API Keys`), Chromium Playwright | `VERIFIED_RUNTIME` | `DOCKER_E2E_VALIDATION_REPORT.md`, `docs/validation/phase4/screenshots/*.png` |
| **Backup & DR** | `pg_dump` / `pg_restore`, 17-table parity, hash integrity, API boot & cross-tenant check | `VERIFIED_RUNTIME` | `DISASTER_RECOVERY_REPORT.md` |
| **Framework Adapters** | Plain Python SDK & LangChain (`LangChainTracingHandler`) | `VERIFIED_RUNTIME` | `DEVELOPER_ONBOARDING_REPORT.md` |
| **Unimplemented Adapters** | LangGraph, CrewAI, OpenTelemetry OTLP endpoint (`/api/v1/traces/otlp`) | `NOT_IMPLEMENTED` | `DEVELOPER_ONBOARDING_REPORT.md`, `TECHNICAL_DEBT.md` |
