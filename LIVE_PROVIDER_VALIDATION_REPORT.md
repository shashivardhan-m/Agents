# Live External LLM Provider Validation Report (Phase 6 — Section 6.10)

**Status**: `BLOCKED_DEFERRED`

---

## 1. Execution Status & Cost Protection

No external paid LLM provider API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, or `LLM_API_KEY`) have been provisioned in the local or staging validation environment, and no unapproved external API charges were incurred.

- **Provenance Enforcement Verified**: Traces created via SDK fixtures and local Compose tests are strictly recorded with `provenance: "deterministic_fixture"` (never labeled `live_provider`).
- **Demo Workspace Guard Verified**: With `DEMO_RESTRICTED_MODE=true` in [`docker-compose.production.yml`](docker-compose.production.yml), attempting to run an active experiment against `provider="openai"` on `"Demo Sandbox Project"` was rejected with `403 Forbidden` (`demo_paid_provider_blocked_403: true` in [`docs/validation/phase6/6_x_local_prod_validation.json`](docs/validation/phase6/6_x_local_prod_validation.json)).

---

## 2. Approved Execution Procedure (Once Staging Credentials Are Supplied)

```bash
export LLM_PROVIDER="groq"          # Or openai / anthropic / gemini
export LLM_API_KEY="<ssm-secret>"   # Injected at runtime, never committed
export LLM_MODEL="llama-3.3-70b-versatile"
pytest tests/live_provider/test_live_llm_execution.py -v
```
