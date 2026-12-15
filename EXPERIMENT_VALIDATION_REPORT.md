# Experiment Validation Report — Phase 4 (Section 4.3)

- **Baseline Commit**: `d32c402d48208b809454e169bceb5fdc3a5bb02b`
- **Machine-Readable Evidence**: [docs/validation/phase4/4_3_experiments.json](docs/validation/phase4/4_3_experiments.json)
- **Validation Harness**: [scripts/phase4_experiment_validation.py](scripts/phase4_experiment_validation.py)
- **Automated Regression Suite**: [apps/api/tests/unit/test_phase4_active_experiments_and_cli.py](apps/api/tests/unit/test_phase4_active_experiments_and_cli.py) (`7 passed in 1.57s`)

---

## 1. Active vs. Offline Experiment Separation

Previously (`ARP-P4-005`), `ExperimentService.create_experiment_run` and `execute_experiment_run` re-evaluated stored `DatasetItem.actual_output` strings regardless of `prompt_version_id`, `model`, retrieval strategy, or guardrail configuration.

Phase 4 introduced `apps/api/app/evaluation/experiment_executor.py` and wired active execution across `ExperimentService` (`inline`) and `execute_experiment_run` (`queued` via `BackgroundJob(job_type="experiment.run")`):

- **Offline Mode (`experiment_mode="offline"`)**: Evaluates persisted `DatasetItem.actual_output` without regeneration (`uses_static_output_score=0.0`, `mode="offline"`).
- **Active Mode (`experiment_mode="active"`)**: Renders the linked `PromptVersion.template_text`, applies configured retrieval (`full`, `top_k`, `none`, `lexical_rerank`, `reverse`), generates fresh per-item candidate outputs under bounded `ThreadPoolExecutor` concurrency (`max_concurrency`), enforces optional guardrail rules, and scores fresh outputs **without mutating immutable `DatasetItem` rows** (`dataset_items_untouched=true`).

---

## 2. Verified Active Experiment Configurations & Metrics

Dataset: 4-item immutable `DatasetVersion` (`content_hash="sha256-immutable-dataset-v1"`, `actual_output="STATIC_BASELINE_STORED_ANSWER"`).

| Run / Variant | Mode / Config | Status | Grounding Mean / Pass | Faithfulness Mean / Pass | Total Tokens (In/Out) | Cost (USD) | Mean Latency | Verdict vs Baseline |
|---|---|---|---|---|---|---|---|---|
| `baseline-grounded-full` (`pv1`, `local-grounded-v1`) | Active, `grounded_context`, `retrieval_strategy="full"`, `max_concurrency=2` | `succeeded` | `1.000` (`4/4`) | `1.000` (`4/4`) | `59` / `43` | `$0.000029` | `0.051 ms` | Baseline |
| Reproducibility Repeat (identical config) | Identical `config_sha256=b69858a7...f17187` | `succeeded` | `1.000` (`4/4`) | `1.000` (`4/4`) | `59` / `43` | `$0.000029` | `0.051 ms` | Exact parity (`identical_hashes=true`, `identical_metrics=true`) |
| `candidate-no-retrieval` (`pv2`, `local-grounded-v2`) | Active, `retrieval_strategy="none"` | `succeeded` | `0.000` (`0/4`) | `0.000` (`0/4`) | — | — | — | `regression` |
| `candidate-guardrail-block` (`pv1`, blocklist) | Active + `GuardrailEngine` (`block` on `PostgreSQL`/`Celery`) | `succeeded` | `0.500` (`2/4`) | — | — | — | — | Guardrail actively blocked 2 matching answers |
| `degraded-hallucinator` (`pv2`, `local-degraded-v1`, **queued worker**) | Active via `BackgroundJob(job_type="experiment.run")`, `degraded_hallucinator` | `succeeded` | `0.000` (`0/4`) | `0.000` (`0/4`) | — | `$0.000024` | `0.019 ms` | **`regression`** (`delta=-1.0`, paired `0 wins / 4 losses / 0 ties`) |
| `offline-static-dataset` | `experiment_mode="offline"` (evaluates `STATIC_BASELINE_STORED_ANSWER`) | `succeeded` | `0.000` (`0/4`) | — | — | — | — | Offline baseline verified untouched |
| `budget-exceeded` (`gpt-4o`, `max_cost_usd=0.000001`) | Budget cap enforced before completing batch | **`failed`** | — | — | — | Triggered cap | — | `error_code="BUDGET_EXCEEDED"` |
| `to-cancel` | `POST .../experiments/{exp_id}/runs/{run_id}/cancel` | **`cancelled`** | — | — | — | — | — | Linked `EvalRun` & `BackgroundJob` cancelled cleanly |

---

## 3. Controls, Retries, Paired Comparisons & CLI Exit Codes

- **Paired Comparison (`ExperimentService.compare_runs`)**: Matches items on `(dataset_item_id, evaluator_type)`:
  - Baseline vs `degraded-hallucinator`: `n_paired=4`, `mean_baseline=1.0`, `mean_candidate=0.0`, `mean_delta=-1.0`, `delta_ci_95=[-1.0, -1.0]`, `wins=0`, `losses=4`, `ties=0`.
  - Cost delta: `-$0.000005`; Mean latency delta: `-0.033 ms`.
- **Retries & Failure Attribution (`test_active_provider_retry_and_failure_attribution`)**:
  - Local HTTP test endpoint returned `503` on attempt 1 and `200` on attempt 2: request recovered in `attempts=2`, `provenance="external_provider"`, `failure_reason=null`.
  - Missing credentials (`provider="openai"`, unset env vars): failed cleanly with `failed_examples=1` and `MISSING_PROVIDER_CREDENTIALS` attribution without spoofing provider execution.
- **CLI Routes & CI Exit Codes (`ARP-P4-005` fixed)**:
  - Fixed all CLI command modules ([dataset.py](apps/api/app/cli/commands/dataset.py), [evaluate.py](apps/api/app/cli/commands/evaluate.py), [experiment.py](apps/api/app/cli/commands/experiment.py), [regression.py](apps/api/app/cli/commands/regression.py), [test.py](apps/api/app/cli/commands/test.py), [benchmark.py](apps/api/app/cli/commands/benchmark.py)) to use `/api/v1/projects/{project_id}/...`.
  - `arp regression compare` exits **`1`** when `verdict == "regression"` unless `--allow-regression` is set.
  - `arp test run` writes JUnit XML and exits **`1`** when evaluation thresholds or regression gates fail.
  - `arp benchmark run snli --limit 25 --min-accuracy 0.2` exited `0`; `--min-accuracy 0.99` exited `1`.
- **Limitation**: Live paid OpenAI/Anthropic API execution inside experiments remains **`BLOCKED_DEFERRED`** due to absent credentials in this workspace; external provider mechanics were tested against a controlled local HTTP server and local deterministic model strategies (`local-grounded-v1`, `local-grounded-v2`, `local-degraded-v1`).
