# Technical Debt Register (Post-Phase 4)

| ID | Category | Item | Impact | Planned Remediation |
| :--- | :--- | :--- | :--- | :--- |
| `ARP-TD-001` | External AI | Live external LLM provider execution & LLM-as-a-judge benchmark verification (`Section 4.2`) | `BLOCKED_DEFERRED` — no paid provider API keys configured in local validation environment. | Execute `tests/live_provider/` & LLM judge benchmarks once CI/staging provider keys are authorized. |
| `ARP-TD-002` | SDK Integrations | LangGraph, CrewAI, and OpenTelemetry OTLP HTTP JSON/protobuf trace ingestion | Listed in validation checklist but not implemented in SDK/API (`POST /api/v1/traces/otlp` returns `405`). | Implement dedicated SDK adapters & OTLP ingestion router if required by Phase 5 roadmap. |
| `ARP-TD-003` | Usability | Independent external human onboarding evaluation | `PENDING_INDEPENDENT_HUMAN_FEEDBACK` — only clean-env simulated developer testing completed. | Conduct moderated onboarding session with an uninvolved developer. |
| `ARP-TD-004` | Security / Git History | Pre-existing Gitleaks test-fixture / CI dummy secret matches (`31` historical commits) | No real credentials exist; all Phase 4 changes scan `0` leaks, but unconfigured repo-wide history scans still flag test constants. | Maintain `.gitleaks.toml` path/allowlist exclusions or rotate historical test dummy strings if policy requires. |
| `ARP-TD-005` | Performance / Rate Limit | Sustained single-key ingestion ceiling (`RATE_LIMIT_INGEST_PER_MIN=600`) | Caps single-key sustained RPS at `10 RPS`; batch endpoint achieves `119+ traces/s`. | Document batch SDK defaults and tune `RATE_LIMIT_INGEST_PER_MIN` per production tier. |
| `ARP-TD-006` | Frontend Tooling | Next.js 16 `middleware.ts` deprecation warning & React 18 deprecation notice | Build succeeds cleanly with warnings (`middleware-to-proxy`, React 19 upgrade). | Migrate `middleware.ts` to Next.js `proxy` convention and upgrade to React 19 in Phase 5 UI polish. |
