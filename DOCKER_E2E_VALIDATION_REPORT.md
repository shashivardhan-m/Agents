# Phase 4 — Complete Docker User Journey & Browser Validation Report (Section 4.4)

> Recorded from isolated Docker Compose execution (`docker-compose.phase4.yml`, Compose project `arp_phase4`, `APP_ENV=staging`) against live PostgreSQL, Redis, FastAPI, Outbox Dispatcher, Celery Worker, Celery Beat, Next.js Frontend, Prometheus, and Grafana. Zero mocks were used.

## 1. Environment & Container Verification

| Service | Container | Non-Root UID | Port Binding | Runtime Verification |
| :--- | :--- | :--- | :--- | :--- |
| PostgreSQL 16 | `arp_p4_postgres` | `postgres` (default) | `127.0.0.1:25432->5432` | Healthy, migrations applied via `arp_p4_migrate` |
| Redis 7 | `arp_p4_redis` | `redis` (default) | `127.0.0.1:26379->6379` | Healthy, RDB persistence volume |
| API (FastAPI) | `arp_p4_api` | `1000` (`arp`) | `127.0.0.1:28000->8000` | Minimal image (`[neural]` omitted); rejects `nli_backend="neural"` with HTTP `422` |
| Worker (Celery) | `arp_p4_worker` | `1000` (`arp`) | internal | `INSTALL_NEURAL=true` (`torch 2.15.0+cpu`, `transformers 5.27.1`), HF cache volume |
| Dispatcher | `arp_p4_dispatcher` | `1000` (`arp`) | internal | Healthy, transactional outbox relay |
| Scheduler | `arp_p4_beat` | `1000` (`arp`) | internal | Running |
| Web (Next.js) | `arp_p4_web` | `1001` (`nextjs`) | `127.0.0.1:23000->3000` | Healthy, BFF proxy validated across all pages |
| Monitoring | `arp_p4_prometheus`, `arp_p4_grafana` | unprivileged | `29090`, `23001` | Running alongside stack |

Note: `infrastructure/docker/worker/Dockerfile` adds `ARG INSTALL_NEURAL=false` so the CI minimal security/build path remains slim by default while runtime neural deployments can explicitly opt into CPU `torch` + `transformers` (`INSTALL_NEURAL=true`).

## 2. Complete 34-Step User Journey Results (`scripts/phase4_docker_e2e.py`)

Command: `/Applications/Utilities/anaconda3/bin/python3 scripts/phase4_docker_e2e.py`
Exit code: `0` — **34/34 steps passed**. Evidence JSON: `docs/validation/phase4/4_4_docker_e2e.json`.

| Step | Action | Outcome | Evidence / Identifier |
| :--- | :--- | :--- | :--- |
| 01 | Register owner user | PASS | `user_id=f9cf7ae4-a6d3-4396-9890-a0a5b8edc4ce` |
| 02 | Authenticate (`/api/v1/auth/login`) | PASS | JWT Bearer token obtained (`secret` redacted) |
| 03 | Create organization | PASS | `org_id=d85915bd-fdb9-4bfb-a415-36c15ffb0772` |
| 04 | Create project | PASS | `project_id=4e64d604-54e0-4e70-9b2d-47cf0892bc9b` |
| 05 | Generate API key | PASS | `key_id=a06735f9-bdd5-4c96-afbd-bae6c41dd62c`, `prefix=05gaxgcP` |
| 06 | Install Python SDK in fresh clean venv | PASS | `pip install ./packages/python-sdk` into temp venv |
| 07 | Connect `examples/rag-agent/main.py` | PASS | Connected to live `127.0.0.1:28000` |
| 08 | Execute example agent | PASS | `trace_id=7d5071e6-067e-4eac-901d-51ade20cb68d` (`deterministic_fixture`) |
| 09 | Ingest multi-span nested SDK trace | PASS | `trace_id=909e6c24-0242-41c4-afb7-e1094ccab81f` |
| 10 | Verify PostgreSQL persistence | PASS | `traces=14`, `spans=49` observed |
| 11 | Verify background job processing | PASS | `eval_run_id=73f878b3-f204-4fbe-8e9a-d31119f1f26a`, `job_id=c8541072-2dab-4cd0-a834-c1c5a5c8966e`, `status=succeeded` |
| 12 | Inspect traces & detail waterfall in Playwright | PASS | `/traces` and `/traces/909e6c24-...` matched real trace & span data |
| 13 | Create dataset from trace | PASS | `dataset_id=34c748a2-5fc5-4c6e-a084-35ba2c936327` |
| 14 | Import labeled benchmark items (`v2`) | PASS | `item_count=2` |
| 15 | Create immutable content-hashed version | PASS | `version_id=3e2bd1a7-e765-4a76-a1a6-006251b305c0`, `sha256=6249e389c072100e...` |
| 16 | Execute lexical evaluation | PASS | `eval_run_id=6f2c8a72-9dd2-4c9d-ac6a-139898912911`, `grounding=0.5`, `faithfulness=0.5` |
| 17 | Execute neural NLI evaluation & minimal API check | PASS | Worker `bf2bcf64-ff9a-45a7-8a25-f535ef24c0b5` (`grounding=0.5`, `faithfulness=0.5`); minimal API rejected inline neural with HTTP `422` |
| 18 | Inspect claim-level NLI evidence | PASS | `claim_count=4`; DeBERTa `cross-encoder/nli-deberta-v3-small` (`fa280487...`) classified `"The server does not use any rate limit at all."` as `contradicted` (`contradiction=0.9999`) |
| 19 | Create prompt versions (`v1` & `v2`) | PASS | `prompt_id=a47970eb-...`, `pv1=252efec1-...`, `pv2=1035e50e-...` |
| 20 | Execute active baseline & candidate experiments | PASS | `baseline_run=9d30303e-...`, `candidate_run=d34dfa41-...` |
| 21 | Compare experiment results | PASS | `comparison_id=a03ed5ff-3472-443f-8aa3-5cd3b2937d20`, `verdict=regression` |
| 22 | Trigger regression failure thresholds | PASS | Detected `-1.0` `mean_score_delta` & `-1.0` `pass_rate_delta` on both `faithfulness` and `grounding` |
| 23 | Verify CLI regression gate exit code | PASS | `arp_cli regression check` exited with code `1` |
| 24 | Create guardrail rule | PASS | `rule_id=da696aa6-0e05-472d-9a19-4cae91ea4e52`, `action=block` |
| 25 | Execute policy-violating request | PASS | Enforced `action=block`, `blocked=True`, `allowed=False` |
| 26 | Verify guardrail decision persistence | PASS | `decision_id=5bd3348a-83c2-44a1-965c-07a2984f819c` |
| 27 | Create alert rule | PASS | `rule_id=297b13ea-befe-4b04-92c1-ad00d2166ce3` |
| 28 | Trigger alert evaluation | PASS | `fired_count=1`, `incident_id=19c2f2ee-ca2c-49e7-a09f-388265880975` |
| 29 | Verify webhook notification delivery | PASS | `received_count=1` on host receiver with `X-Webhook-Signature` HMAC present (`ALLOW_PRIVATE_WEBHOOKS=true` in staging only) |
| 30 | Inspect all frontend routes via Playwright | PASS | Zero page errors, zero 5xx API responses; screenshots saved in `docs/validation/phase4/screenshots/*.png` (`overview`, `traces`, `trace_detail`, `datasets`, `evaluations`, `experiments`, `prompts`, `guardrails`, `alerts`, `api_keys`) |
| 31 | Verify RBAC viewer role enforcement | PASS | Viewer read HTTP `200`, viewer write denied HTTP `403` |
| 32 | Revoke API key | PASS | HTTP `204` |
| 33 | Verify revoked API key rejection | PASS | Trace ingestion rejected HTTP `401` |
| 34 | Verify cross-tenant access denial | PASS | Tenant B denied HTTP `403` on project, traces, and eval runs |

## 3. Repository Playwright Spec Execution

- Command: `cd apps/web && E2E_BASE_URL=http://127.0.0.1:23000 E2E_API_URL=http://127.0.0.1:28000 npx playwright test`
- Result: `1 passed (10.3s)` (Chromium 1440x900).

## 4. Defects Discovered & Remediated During Docker E2E

1. **`ARP-P4-009` (P1 — Notifications)**: Fixed inline webhook dispatch (`channels: [{"type": "webhook", "url": ..., "secret": ...}]`), added `ALLOW_PRIVATE_WEBHOOKS` (defaults `False`), hardened SSRF IPv4-mapped/loopback checks, `X-Webhook-Timestamp` + HMAC replay validation, and bounded exponential backoff.
2. **`ARP-P4-011` (P1 — Claim Grounding)**: Inline numeric citation markers (`[0]`, `[1, 2]`) degraded DeBERTa NLI inference to `neutral`; stripped citation brackets cleanly before NLI claim scoring while preserving original `claim_text`.
3. **`ARP-P4-012` (P1 — Frontend BFF Proxy Allowlist)**: Playwright browser verification caught `Unable to load data / Route is not permitted via BFF proxy` across all Phase 2 UI views (`/datasets`, `/evaluations`, `/experiments`, `/prompts`, `/guardrails`, `/alerts`) because Phase 2 paths were omitted from `apps/web/lib/proxy-policy.ts`. Added tight UUID-scoped allowlist rules for all Phase 2 Quality & Safety endpoints plus Vitest regression tests (`apps/web/__tests__/phase2-evaluation-platform.test.tsx`).
