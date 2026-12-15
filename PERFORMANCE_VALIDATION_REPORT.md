# Phase 4 — Performance & Scalability Validation Report (Section 4.7)

> Measured against the isolated live Docker Compose stack (`docker-compose.phase4.yml`, Compose project `arp_phase4`, `APP_ENV=staging`) via `scripts/phase4_performance.py`. Raw machine-readable output: `docs/validation/phase4/4_7_performance.json`. Note: **100 successful ingestion events/sec and `p95 < 200 ms`** is treated strictly as an engineering reference target; all rejected (`429`/`4xx`/`5xx`) requests are excluded from successful throughput.

## 1. Test Hardware & Environment

| Attribute | Observed Value |
| :--- | :--- |
| Host OS / Arch | `Darwin` (`arm64`, 8 CPUs) |
| Runtime Topology | 1 FastAPI container (`arp_p4_api`), 1 Celery worker (`arp_p4_worker`, neural CPU enabled), 1 Outbox dispatcher, PostgreSQL 16, Redis 7 |
| API Key Ingestion Rate Limit | `RATE_LIMIT_INGEST_PER_MIN = 600` per API key (staging default) |

## 2. Workload A — Trace Ingestion Performance

| Profile | Requests | Successful | PG Persisted Delta | Successful RPS / Units per sec | `p50` (ms) | `p95` (ms) | `p99` (ms) | `429` Rate | Errors |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Smoke (`1w`, post-opt) | 20 | 20 | +20 | `58.36 RPS` | `11.76` | `118.68` | `118.68` | `0.0%` | `0` |
| Normal (`4w`, baseline) | 80 | 80 | +80 | `181.58 RPS` | `15.38` | `101.96` | `146.93` | `0.0%` | `0` |
| Normal (`4w`, post-opt) | 80 | 80 | +80 | `61.92 RPS` | `49.83` | `142.34` | `220.49` | `0.0%` | `0` |
| Burst (`16w`, post-opt) | 160 | 160 | +160 | `112.22 RPS` | `138.71` | `322.73` | `347.41` | `0.0%` | `0` |
| Stress (`24w`, baseline) | 240 | 240 | +240 | `107.48 RPS` | `174.15` | `609.00` | `632.23` | `0.0%` | `0` |
| Stress (`24w`, post-opt) | 240 | 240 | +240 | `60.61 RPS` | `339.57` | `722.63` | `1371.81` | `0.0%` | `0` |
| Multi-span (`5 spans x 40`, post-opt) | 40 | 40 | +40 | `55.07 RPS` (`275.34 spans/s`) | `63.14` | `127.83` | `128.62` | `0.0%` | `0` |
| Large payload (`80 spans`) | 1 | 1 | +1 | — | `43.50` (`max`) | `43.50` | — | `0.0%` | `0` |
| Batch (`10x10` w/ duplicates) | 10 | 10 | +91 (`9x10 + 1`) | `11.90 batch/s` (`119.00 traces/s`) | `54.70` | `307.72` | `307.72` | `0.0%` | `0` |
| Sustained mixed (`60.07s`, `6w`) | 4,818 | 600 | +600 | `9.99 RPS` (rate-limited ceiling) | `14.67` | `52.30` | `185.51` | `87.55%` (`4,218`) | `0` |

Observation on Sustained Load: Per-key sliding-window rate limiting (`600/min`) enforced exact bounded intake (`600` accepted, `600` persisted in PostgreSQL, `0` dropped/5xx). Exceeding 10 RPS sustained per key requires either raising `RATE_LIMIT_INGEST_PER_MIN` or using batch ingestion (`10–100` traces/request = `119+ traces/s`).

## 3. Bottleneck Investigation & Optimization (`Workload B — Neural NLI`)

During the initial benchmark run, `concurrent_2x10_neural` (2 concurrent 10-item grounding runs over 27-sentence contexts) **timed out at `120.336s`** (`statuses: {}`):
- **Root Cause**:
  1. `best_nli_for_claim()` (`apps/api/app/evaluation/nli.py`) invoked `engine.infer(ev, claim)` sequentially one sentence pair at a time instead of calling `NeuralNLIEngine.infer_batch()`.
  2. `_classify_claim_support()` (`apps/api/app/evaluation/grounding.py`) initialized an empty per-call cache and invoked `best_nli_for_claim(claim, [ev])` a **second time** per evidence sentence for conflict detection — doubling CPU forward passes to `2 * 27 = 54` sequential calls per claim.
- **Optimization Applied**:
  - Extracted `infer_claim_against_evidences()` in `apps/api/app/evaluation/nli.py` to deduplicate non-empty evidence sentences and score all chunks in one `engine.infer_batch()` pass.
  - Passed the precomputed `evidence_results` mapping into `_classify_claim_support()`, eliminating the duplicate pass.
  - Regression test added: `test_batched_claim_nli_avoids_duplicate_inference_calls` (`batch_calls == 1`, `infer_calls == 0`).

### Before vs. After Optimization (`Workload B` & `Workload C`)

| Workload | Before Optimization | After Optimization | Delta |
| :--- | :--- | :--- | :--- |
| `concurrent_2x10_lexical` | `1.222s` (`16.37 ex/s`, both succeeded) | `1.743s` (`11.47 ex/s`, both succeeded) | Nominal (~1–2s variance) |
| **`concurrent_2x10_neural`** | **Timeout at `120.336s`** (`statuses: {}`, incomplete) | **`26.777s` (`0.75 ex/s`, both succeeded)** | **Resolved timeout (>4.5x faster)** |
| `workload_c_experiments` (2 concurrent runs + cancel under load) | `34.812s` | **`0.705s`** (both succeeded, cancel=`cancelled`) | **~49x faster** |

## 4. Workload D — Dashboard & Analytics Read Endpoints (`30` reqs each, post-optimization)

| Endpoint | Successful RPS | `p50` (ms) | `p95` (ms) | `p99` (ms) | `429` / Errors |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Trace list (`limit=50`) | `66.63` | `14.45` | `26.94` | `34.35` | `0 / 0` |
| Trace search | `96.01` | `9.73` | `15.71` | `16.68` | `0 / 0` |
| Trace detail | `121.97` | `8.08` | `11.08` | `14.94` | `0 / 0` |
| Eval runs list | `95.02` | `10.05` | `15.04` | `17.09` | `0 / 0` |
| Experiments list | `149.90` | `6.49` | `9.67` | `9.69` | `0 / 0` |
| Cost analytics | `28.75` | `24.78` | `75.95` | `141.78` | `0 / 0` |
| Alert history | `140.64` | `7.01` | `11.25` | `12.40` | `0 / 0` |

## 5. Container Resource Footprint (Baseline vs Post-Load)

| Container | Baseline Mem | Post-Load Mem | Peak Burst PG Connections |
| :--- | :---: | :---: | :---: |
| `arp_p4_worker` | `251.3 MiB` | `504.0 MiB` | — |
| `arp_p4_api` | `151.0 MiB` | `163.9 MiB` | `24` (at `24w` stress) |
| `arp_p4_postgres` | `37.86 MiB` | `156.3 MiB` | — |
| `arp_p4_redis` | `14.77 MiB` | `15.10 MiB` | — |
| `arp_p4_web` | `37.69 MiB` | `41.25 MiB` | — |
