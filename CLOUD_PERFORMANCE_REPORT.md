# Cloud Performance & Sustained Load Report (Phase 6 — Section 6.12)

**Status**: `PARTIAL` (Local Baseline + Production Compose Smoke Verified; **Cloud Staging 30-Minute Sustained Load NOT_STARTED** awaiting AWS provisioning approval)
**Reference Phase 5 Hardware Baseline**: [`docs/validation/phase5/5_14_load_and_otlp_pg.json`](docs/validation/phase5/5_14_load_and_otlp_pg.json) (macOS `27.2.1` arm64, Apple M3 8 CPU / 16 GiB RAM)

---

## 1. Local Baseline vs Pending Cloud Staging Comparison

| Metric / Workload | Phase 5 Local Docker Baseline | Phase 6 Local Prod Stack (`docker-compose.production.yml`) | AWS Cloud Staging Target (`6.12`) |
|---|---|---|---|
| **Single-Key Burst (`120` reqs)** | `111.2 RPS`, `120` persisted, `0` 429s, `p95=597.52ms` | Verified HTTPS ingestion via Caddy | Planned (`>= 30 min` mix) |
| **Multi-Key (`8` keys, `240` reqs)** | `273.35 RPS`, `240` persisted, `0` 429s, `p95=39.60ms` | — | Planned |
| **Batch (`25` traces/req, `40` reqs)** | `455.42 traces/s`, `1,000` persisted, `p95=301.35ms` | — | Planned |
| **Sustained Mixed Load** | `90.02s`, `7,663` reqs, `5,954` persisted (`66.14 RPS`), `1,709` HTTP `429` (`22.3%`), `0` errors, `p95=33.56ms` | — | **Deferred until staging EC2 (`c6i.2xlarge` or `t3.xlarge`) approved** |
| **Neural Worker Pool Isolation** | Combined single worker container | Separate `worker-neural` (`-Q neural`, concurrency=1) & `worker-ops` (`-Q ops,celery`, concurrency=2) | Isolates heavy DeBERTa inference from HTTP API & trace ingestion |

---

## 2. Cloud Abort Thresholds & Test Guardrails (Pre-Configured for Stage Execution)

When staging load testing (`>= 30 min`) executes post-approval, stop test runners immediately if any threshold breaches:
- HTTP `5xx` error rate `> 1.0%` over any 1-minute window (excluding expected HTTP `429` rate-limiting responses — never counted as successful RPS, and production rate limits are never disabled).
- API p95 latency `> 2.0s` sustained across 3 consecutive intervals (`ArpHighHttpLatencyP95` alert).
- Outbox pending queue depth grows unbounded beyond `1,000` events without draining.
- EC2 host memory utilization `> 90%` or root/data disk free space `< 15%`.
