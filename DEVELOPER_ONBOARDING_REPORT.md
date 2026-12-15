# Phase 4 — External Developer Usability & Onboarding Report (Section 4.9)

> Simulated clean-environment developer onboarding executed from a fresh Python `venv` against the live isolated `arp_phase4` stack (`scripts/phase4_onboarding.py`). Raw evidence: `docs/validation/phase4/4_9_onboarding.json`.
>
> **Independent Human Usability Status**: `PENDING_INDEPENDENT_HUMAN_FEEDBACK` (simulated developer validation does not substitute for independent external human testing).

## 1. Onboarding Timings & Core Workflow Verification

| Metric / Workflow Step | Measured Result |
| :--- | :--- |
| Clean `venv` SDK installation (`pip install ./packages/python-sdk`) | `5.004 s` |
| Time to first trace (register -> org -> project -> API key -> trace persisted) | `0.181 s` |
| Time to first inline evaluation run | `0.055 s` |
| Core workflows (`evaluation`, `experiment`, `alert_rule`) | `evaluation_status="succeeded"`, `experiment_status="succeeded"`, `alert_rule_created=true` |

## 2. Framework & Protocol Integration Matrix

| Integration | Status | Runtime Verification Details |
| :--- | :---: | :--- |
| Plain Python SDK (`agent_reliability.Client`) | `VERIFIED_RUNTIME` | Ingested `onboarding-demo` (`trace_id=f3f5914a-4509-48cb-a191-1bd088891614`, `span_count=1`) |
| LangChain (`LangChainTracingHandler` + `langchain-core` `RunnableLambda`) | `VERIFIED_RUNTIME` | Fixed `ARP-P4-010` (`super().__init__()` + valid `TraceProvenance.USER_SUBMITTED`); `traces_captured=1`, output `"Answer grounded: What is ARP?"` |
| LangGraph | `NOT_IMPLEMENTED_IN_SDK` | No LangGraph-specific instrumentation module in `packages/python-sdk` |
| CrewAI | `NOT_IMPLEMENTED_IN_SDK` | No CrewAI-specific instrumentation module in `packages/python-sdk` |
| OpenTelemetry OTLP (`/api/v1/traces/otlp`) | `NOT_IMPLEMENTED` | Only stub comments in `apps/api/app/api/v1/traces.py`; live POST probe returned HTTP `405` |

## 3. Documentation Gaps Identified & Remediated

1. **Stale `orjson` claim (`README.md` line 43)** — **Fixed**: `README.md` listed `orjson` under SDK Tech Stack even though `orjson` was removed from `packages/python-sdk/pyproject.toml` during dependency remediation; updated to `stdlib json`.
2. **CLI vs SDK Authentication Model (`4_9_onboarding.json`)**: API endpoints used by the UI and CLI require JWT Bearer tokens via `POST /api/v1/auth/login` (OAuth2 form fields `username`/`password`), whereas trace ingestion uses `X-API-Key` (`arp_*`).
