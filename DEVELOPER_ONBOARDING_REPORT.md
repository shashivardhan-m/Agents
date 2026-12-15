# External Developer Usability & Onboarding Report (Phase 4–6)

> **Independent Human Usability Status**: `PENDING` — Simulated clean-environment developer onboarding and Phase 5 Playwright UI onboarding verification completed, while **live uninvolved external human developer testing remains pending** until cloud staging access is approved.
> Simulated Phase 4 evidence: `docs/validation/phase4/4_9_onboarding.json`.

---

## 1. Automated Clean-Environment & Framework Matrix

| Metric / Integration | Status | Verification Details |
|---|---|---|
| Clean `venv` SDK installation (`pip install ./packages/python-sdk`) | `VERIFIED_RUNTIME` | `5.004 s` |
| Time to first trace (register -> org -> project -> API key -> trace) | `VERIFIED_RUNTIME` | `0.181 s` |
| Time to first inline evaluation run | `VERIFIED_RUNTIME` | `0.055 s` |
| Plain Python SDK (`agent_reliability.Client`), LangChain, LangGraph `1.1.6`, CrewAI `1.15.52`, OpenTelemetry OTLP (JSON + protobuf) | `VERIFIED_RUNTIME` | See [`INTEGRATION_VALIDATION_REPORT.md`](INTEGRATION_VALIDATION_REPORT.md) |

---

## 2. Independent Developer Usability Testing Guide (Phase 6 — Section 6.15)

Use this exact 11-step protocol when an uninvolved external developer tests the deployed staging URL (`https://<staging-domain>`):

1. Open the deployed platform URL (`https://<staging-domain>`) in a fresh browser profile.
2. Sign up (with the provided invite code if `ALLOW_PUBLIC_REGISTRATION=false`) or sign in using test credentials.
3. Create a new workspace organization and project.
4. Generate a project API key (`/api-keys` or `/onboarding`).
5. Create a clean virtualenv (`python -m venv /tmp/dev_test && source /tmp/dev_test/bin/activate`) and install the SDK (`pip install agent-reliability-sdk` / wheel).
6. Connect a minimal Python, LangGraph, or OpenTelemetry agent targeting `base_url="https://<staging-domain>"` and your `X-API-Key`.
7. Execute the agent and record wall-clock **Time to First Trace**.
8. Open **Traces -> Execution Graph** in the browser and inspect span attributes and cost/token breakdown.
9. Run a claim-grounding evaluation (**Evaluations**) and record **Time to First Evaluation**.
10. Create/compare baseline vs candidate experiment variants (**Experiments**).
11. Configure an alert rule (**Alerts**) matching latency/grounding thresholds.

### Observation Sheet (To Be Completed Live by Independent Evaluator — Never Fabricated)

- **Tester Profile**: `[pending]`
- **Completion Rate (`x / 11` steps)**: `[pending]`
- **Time to First Trace**: `[pending]`
- **Time to First Evaluation**: `[pending]`
- **Documentation / Setup Friction Points**: `[pending]`
- **Configuration Failures**: `[pending]`
- **Raw Developer Feedback**: `[pending]`
