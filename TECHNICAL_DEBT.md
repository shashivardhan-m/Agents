# Technical Debt Register (Post-Phase 5)

| ID | Category | Item | Impact | Planned Remediation |
| :--- | :--- | :--- | :--- | :--- |
| `ARP-TD-001` | External AI | Live external LLM provider execution & LLM-as-a-judge benchmark verification (`Section 5.3`) | `BLOCKED_DEFERRED` — no paid provider API keys configured in local validation environment. | Execute `tests/live_provider/` & LLM judge benchmarks once CI/staging provider keys are authorized. |
| `ARP-TD-003` | Usability | Independent external human onboarding evaluation | `PENDING_INDEPENDENT_HUMAN_FEEDBACK` — only clean-env simulated developer & Playwright onboarding testing completed. | Conduct moderated onboarding session with an uninvolved external developer prior to `v1.0.0`. |
| `ARP-TD-004` | Security / Git History | Pre-existing Gitleaks test-fixture matches in early git history (`31` historical hits) | No real credentials exist; all Phase 4 & Phase 5 changes scan `0` leaks (`gitleaks_exit=0`). | Maintain `.gitleaks.toml` path allowlist rules or rewrite historical dummy strings if required by release policy. |
| `ARP-TD-005` | Performance / Soak | Full 30-minute continuous soak test (`Section 5.14`) | Local verification ran `90.02s` (`7,663` requests, `5,954` persisted, `p95=33.56ms`) under Apple M3 8-CPU constraints (`PARTIAL`). | Execute a 30+ minute soak against staging multi-node infrastructure prior to Phase 6 traffic launch. |
| `ARP-TD-006` | Frontend Tooling | Next.js 16 `middleware.ts` deprecation warning & React 18 deprecation notice | Production build succeeds cleanly with warnings (`middleware-to-proxy`, React 19 upgrade). | Migrate `middleware.ts` to Next.js `proxy` convention and upgrade to React 19 before Next.js 17. |
| `ARP-TD-007` | Base Image OS | Upstream unfixed Debian 13 OS advisories (`47` HIGH, `0` CRITICAL in `python:3.11-slim`) | Covered by Trivy `--ignore-unfixed` policy; `pip-audit` shows `0` Python CVEs and `web` image shows `0` fixed or unfixed HIGH/CRITICAL CVEs. | Track Debian 13 security updates and rebuild runtime images on base image security refreshes. |

*Resolved in Phase 5*: `ARP-TD-002` (LangGraph `1.1.6`, CrewAI `1.15.52`, and OTLP/HTTP JSON + binary protobuf ingestion at `POST /api/v1/traces/otlp` implemented and verified live).
