# Phase 4 — Reliability & Controlled Failure Injection Report (Section 4.5)

> Executed exclusively against the isolated `arp_phase4` validation stack (`docker-compose.phase4.yml`) using `PYTHONPATH=.:apps/api /Applications/Utilities/anaconda3/bin/python3 scripts/phase4_reliability.py`. Raw evidence stored in `docs/validation/phase4/4_5_reliability.json`.

## 1. Before & After PostgreSQL Row Counts

| Table | Before Failure Injection | After Recovery |
| :--- | :---: | :---: |
| `traces` | 30 | 32 |
| `spans` | 73 | 74 |
| `eval_runs` | 40 | 44 |
| `eval_results` | 112 | 116 |
| `background_jobs` | 71 | 78 |
| `alert_incidents` | 4 | 4 |

## 2. Infrastructure Failure Matrix

| Scenario | Observed Runtime Behavior | Outcome |
| :--- | :--- | :--- |
| Redis unavailable during ingestion & background eval queuing | `trace_ingest` (`fail_closed=False`) succeeded with HTTP `201` and trace persisted durably in PostgreSQL; `management_write` (`fail_closed=True`) failed closed with HTTP `503` (zero silent drop); pre-queued eval recovered to `succeeded` after Redis & workers restarted. | PASS |
| PostgreSQL unavailable during ingestion & evaluation | Both trace ingest and eval creation rejected with HTTP `500` during PG outage; after PostgreSQL restart and `/ready` green, trace ingest succeeded with HTTP `201`. | PASS |
| Worker + Dispatcher SIGKILL & API/Web/Beat restart | Queued evaluation submitted while dispatcher & worker were down recovered to `succeeded` once services restarted; `/ready` and `/api/health` green. | PASS |
| Database connection pool burst (24 workers, 48 requests) | All `48/48` concurrent `/ready` probes returned HTTP `200` with `0` errors. | PASS |

## 3. Job Processing Failure Matrix (Live PostgreSQL `JobExecutor`)

| Scenario | Observed Runtime Behavior | Outcome |
| :--- | :--- | :--- |
| Concurrent & duplicate `eval.run` delivery | Concurrent `ThreadPoolExecutor` workers resolved `["succeeded", "skipped_duplicate"]`; subsequent redelivery returned `"skipped_duplicate"`; exactly `1` `EvalResult` row created. | PASS |
| Stale worker fencing & expired lease recovery | Hijacked lock version returned `"stale_owner"` without corrupting newer owner state; expired `RUNNING` job (`lease_expires_at` in past) reclaimed and executed to `"succeeded"`. | PASS |
| Invalid `eval_run_id` payload | Transitioned directly to permanent `"dead_lettered"` terminal state. | PASS |

## 4. AI-Specific Failure Matrix

| Scenario | Observed Behavior | Outcome |
| :--- | :--- | :--- |
| Provider timeout (`timeout_seconds=0.1`) | Caught and recorded `PROVIDER_REQUEST_FAILED: timed out`, `failed_examples=1`, `attempts=1`. | PASS |
| Provider rate limit (HTTP `429`, `max_retries=1`) | Retried cleanly (`attempts=2`), then recorded bounded failure `PROVIDER_REQUEST_FAILED`. | PASS |
| Provider server error (HTTP `500`, `max_retries=1`) | Retried cleanly (`attempts=2`), then recorded bounded failure `PROVIDER_REQUEST_FAILED`. | PASS |
| Malformed provider JSON (`NOT_JSON{{{`) | Handled cleanly without crash; `failed_examples=1`, `failure_reason` captured. | PASS |
| Missing `usage` + unknown model pricing | Inferred token counts (`input_tokens > 0`), flagged `unknown_pricing=True`, `failed_examples=0`. | PASS |
| Docker worker DeBERTa load failure & inference timeout | Non-existent model raised explicit `RuntimeError` (no lexical fallback); slow inference raised `TimeoutError` at `0.01s`. | PASS |

Note: Interrupted streaming and invalid external LLM judge outputs are additionally covered in unit tests and Section 4.1 (`test_phase4_regressions.py` / `test_phase4_active_experiments_and_cli.py`); live paid external provider failure modes remain `BLOCKED_DEFERRED` due to no configured provider API keys.

## 5. Notification Failure Matrix (`ARP-P4-009` Verified)

| Scenario | Observed Behavior | Outcome |
| :--- | :--- | :--- |
| Webhook timeout (`0.2s` client vs `1.5s` server) | Bounded retry exhaustion: `attempts=3`, `success=False`. | PASS |
| Webhook HTTP `502` retry exhaustion | Bounded retry exhaustion: `attempts=3`, `success=False`, `error="HTTP 502"`. | PASS |
| SMTP receiver unavailable (`127.0.0.1:19999`) | Clean error return: `success=False`, `Email send failed: [Errno 61] Connection refused`. | PASS |
| Alert deduplication & cooldown (`15m`) | Suppressed duplicate alert while open incident existed (`open_incident_deduped=True`), suppressed within cooldown (`cooldown_suppressed=True`), and fired cleanly after `20m` (`fires_after_cooldown=True`). | PASS |

## 6. Reliability Findings Summary

- No silent loss of acknowledged ingested traces during Redis disruption (`trace_ingest` persisted directly to PostgreSQL outbox while non-durable management writes fail-closed with HTTP `503`).
- Strict idempotency and optimistic version fencing prevented duplicate `EvalResult` rows and stale-worker overwrites.
- Previously discovered webhook bug (`ARP-P4-009`) resolved prior to validation and verified under timeout and `502` failure injection.
