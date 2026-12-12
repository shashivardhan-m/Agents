# Technical Debt Register

## Overview
This document tracks known technical debt, architectural shortcuts, and areas requiring future improvement. Each entry includes severity, impact, and remediation guidance.

---

## High Severity

### TD-001: Neural NLI Backend Not Implemented
- **Status**: Open
- **Component**: `app/evaluation/nli.py`
- **Description**: Only `LexicalNLIEngine` (deterministic heuristic) exists. No neural NLI backend using pretrained models (DeBERTa MNLI).
- **Impact**: Evaluation quality limited to lexical overlap; cannot handle semantic entailment, paraphrases, or complex reasoning.
- **Remediation**: Implement `NeuralNLIEngine` with Hugging Face transformers, support CPU/MPS/CUDA, batched inference, lazy loading.

### TD-002: Claim Extraction Limited to Sentence Splitting
- **Status**: Open
- **Component**: `app/evaluation/text.py` (`extract_claims`)
- **Description**: Claims extracted only by sentence/bullet splitting. No handling of multi-claim sentences, numerical claims, dates, negated statements, comparative claims, or compound claims.
- **Impact**: Granular evaluation impossible; claims like "Revenue increased 15% in Q3 and 20% in Q4" treated as single claim.
- **Remediation**: Implement semantic claim extraction using NLP (spaCy/stanza) or LLM-based decomposition.

### TD-003: RAG Metrics Are Lexical Proxies
- **Status**: Open
- **Component**: `app/evaluation/rag.py`
- **Description**: Context precision/recall, answer relevance use token overlap only. No semantic relevance via embeddings.
- **Impact**: Metrics correlate poorly with actual retrieval quality; cannot detect semantically relevant but lexically different contexts.
- **Remediation**: Integrate embedding model (e.g., `sentence-transformers/all-MiniLM-L6-v2`) for semantic similarity.

### TD-004: No LLM-as-a-Judge Implementation
- **Status**: Open
- **Component**: `app/evaluation/` (missing)
- **Description**: No provider-backed judge evaluators for grounding, correctness, relevance, task completion, safety.
- **Impact**: Cannot leverage SOTA LLM evaluation; limited to deterministic/heuristic metrics.
- **Remediation**: Implement judge evaluators with versioned prompts, structured output, schema validation, cost tracking.

### TD-005: Experiment Execution Only Evaluates Stored Outputs
- **Status**: Open
- **Component**: `app/services/experiments.py`, `app/workers/phase2_worker.py`
- **Description**: Experiments delegate to `eval.run` which evaluates existing outputs. No active model/prompt/agent variant execution.
- **Impact**: Cannot run true A/B comparisons with live model calls; experiments limited to offline evaluation.
- **Remediation**: Implement active execution mode with provider SDK integration, variant-specific output generation.

### TD-006: Dataset Import/Export Incomplete
- **Status**: Open
- **Component**: `app/services/datasets.py`, API routes
- **Description**: CSV/JSON/JSONL import/export not fully implemented; no schema validation, versioning, content hashing, duplicate detection.
- **Impact**: Dataset management workflows broken; cannot reliably version or share evaluation datasets.
- **Remediation**: Complete import/export with validation, versioning, hashing, deduplication.

### TD-007: CLI Not Implemented
- **Status**: Open
- **Component**: Missing (`packages/python-sdk/agent_reliability/cli.py` or similar)
- **Description**: No `arp` CLI with `evaluate`, `experiment run`, `regression compare`, `test`, `benchmark run` commands.
- **Impact**: No developer-facing automation; CI integration impossible.
- **Remediation**: Build CLI using Typer/Click with YAML/JSON config, dataset-driven execution, JUnit XML output.

### TD-008: Guardrail Enforcement Incomplete
- **Status**: Open
- **Component**: `app/guardrails/engine.py`, `app/services/guardrail.py`
- **Description**: Detection implemented but runtime enforcement (block/redact/warn) not integrated into SDK/reference agents. No adversarial evaluation datasets.
- **Impact**: Guardrails are advisory only; cannot prevent malicious tool execution or data leakage.
- **Remediation**: Implement SDK enforcement hooks, reference agent integration, adversarial test suites.

### TD-009: Alerting Notifications Not Implemented
- **Status**: Open
- **Component**: `app/services/alerts.py`
- **Description**: Alert evaluation exists but webhook/Slack/email delivery, retries, SSRF protection, local test receiver missing.
- **Impact**: Alerts fire but never reach operators; no incident response automation.
- **Remediation**: Implement signed webhooks, Slack-compatible payload, SMTP email, retry logic, local test receiver.

### TD-010: OpenTelemetry Integration Incomplete
- **Status**: Open
- **Component**: `app/core/telemetry.py`, SDK providers
- **Description**: OTLP HTTP JSON/protobuf, W3C Trace Context, LangChain/LangGraph/CrewAI integrations missing or stubbed.
- **Impact**: Cannot export traces to standard observability backends; framework integrations non-functional.
- **Remediation**: Complete OTel SDK setup, propagators, framework instrumentation, streaming observability.

---

## Medium Severity

### TD-011: Frontend Pages Use Mock Data
- **Status**: Open
- **Component**: `apps/web/app/`, `apps/web/components/`
- **Description**: Many dashboard pages display sample/fabricated data instead of real backend API responses.
- **Impact**: Frontend appears functional but doesn't reflect actual system state; misleading for demos.
- **Remediation**: Connect all pages to real API endpoints; implement loading/empty/error states.

### TD-012: Python SDK Missing Key Capabilities
- **Status**: Open
- **Component**: `packages/python-sdk/agent_reliability/`
- **Description**: SDK lacks evaluation requests, dataset operations, experiment execution, guardrail enforcement, regression testing.
- **Impact**: Users cannot programmatically access core platform features.
- **Remediation**: Complete SDK surface area matching API capabilities.

### TD-013: No Benchmark Infrastructure
- **Status**: Open
- **Component**: Missing (`benchmarks/`)
- **Description**: No dedicated benchmark directory with datasets, runners, reports. No SNLI/FEVER/HaluEval/RAGTruth/BEIR integration.
- **Impact**: Cannot measure or demonstrate evaluation quality; no regression baselines.
- **Remediation**: Create `benchmarks/` with dataset downloaders, evaluation runners, report generators.

### TD-014: Missing Migration for Neural NLI Config
- **Status**: Open
- **Component**: `apps/api/migrations/`
- **Description**: No database schema for neural NLI model configuration, evaluator version tracking, benchmark results storage.
- **Impact**: Cannot persist neural model selection, version, or benchmark history.
- **Remediation**: Add Alembic migrations for new tables/columns.

### TD-015: Neural Inference Service Not Containerized
- **Status**: Open
- **Component**: `infrastructure/docker/`, `docker-compose.yml`
- **Description**: No Dockerfile or Compose service for neural inference (GPU/CPU worker profile).
- **Impact**: Neural NLI cannot run in production deployment; requires manual setup.
- **Remediation**: Add neural inference service to Compose with resource limits, model caching.

### TD-016: Security Scanning Not Integrated in CI
- **Status**: Open
- **Component**: `.github/workflows/`
- **Description**: No Gitleaks, pip-audit, npm audit, Trivy, or static analysis in CI pipelines.
- **Impact**: Vulnerabilities may reach production undetected.
- **Remediation**: Add security scanning workflows with fail thresholds.

### TD-017: Load Testing Not Automated
- **Status**: Open
- **Component**: Missing (`tests/load/`)
- **Description**: No reproducible load tests for trace ingestion, evaluation API, neural inference, experiment execution.
- **Impact**: Performance regressions undetected; no capacity planning data.
- **Remediation**: Create Locust/k6 scripts for sustained load testing with p50/p95/p99 reporting.

---

## Low Severity

### TD-018: Lexical NLI Heuristic Calibration Undocumented
- **Status**: Open
- **Component**: `app/evaluation/nli.py`
- **Description**: Thresholds (0.45, 0.35, 0.5, etc.) empirically tuned but not calibrated or documented.
- **Impact**: Behavior opaque; difficult to explain or adjust for domain-specific needs.
- **Remediation**: Document heuristic rationale; add calibration report; expose thresholds as config.

### TD-019: Evidence Chunking Strategy Fixed
- **Status**: Open
- **Component**: `app/evaluation/grounding.py` (`assess_claims`)
- **Description**: Evidence flattened to sentences with no configurable chunking strategy (sliding window, semantic chunks, etc.).
- **Impact**: Long documents may lose context; short sentences may lack sufficient evidence.
- **Remediation**: Implement configurable chunking (sentence, paragraph, sliding window, semantic).

### TD-020: Claim Status Classification Missing "Conflicting" and "Unverifiable"
- **Status**: Open
- **Component**: `app/evaluation/grounding.py` (`assess_claims`)
- **Description**: Only `supported`, `contradicted`, `unsupported` statuses. No `conflicting_evidence` or `unverifiable`.
- **Impact**: Nuanced evidence scenarios forced into wrong category; reduces evaluation fidelity.
- **Remediation**: Add 5-class classification with proper logic for conflicting/unverifiable.

### TD-021: No Cost Tracking for Evaluations
- **Status**: Open
- **Component**: `app/services/evaluation.py`, `app/workers/phase2_worker.py`
- **Description**: Evaluation runs don't record compute cost, token usage, or latency per evaluator.
- **Impact**: Cannot optimize evaluation spend or compare cost-effectiveness of evaluators.
- **Remediation**: Add cost/latency tracking to `EvalRun`, `EvalResult`, and aggregate metrics.

### TD-022: Dataset Version Content Hash Not Enforced
- **Status**: Open
- **Component**: `app/models/__init__.py` (`DatasetVersion.content_hash`)
- **Description**: `content_hash` column exists but not computed/verified on version creation.
- **Impact**: Immutable version guarantee not enforced; silent corruption possible.
- **Remediation**: Compute SHA-256 of all items on version finalize; verify on read.

### TD-023: Experiment Baseline Comparison Limited
- **Status**: Open
- **Component**: `app/services/experiments.py`, `app/evaluation/core.py` (`compare_aggregates`)
- **Description**: Only compares aggregate metrics; no per-example paired comparisons, confidence intervals, or statistical tests.
- **Impact**: Cannot detect significant regressions at example level; false positives/negatives likely.
- **Remediation**: Implement paired bootstrap, McNemar's test, or permutation tests for per-example comparisons.

### TD-024: Guardrail Rule Versioning Missing
- **Status**: Open
- **Component**: `app/models/__init__.py` (`GuardrailRule`)
- **Description**: Rules have no version field; updates overwrite history.
- **Impact**: Cannot audit which rule version triggered an incident; no rollback.
- **Remediation**: Add versioning with immutable history; link decisions to rule version.

### TD-025: Alert Rule Metric Definitions Not Centralized
- **Status**: Open
- **Component**: `app/services/alerts.py` (`_sync_compute_metrics`)
- **Description**: Metric computations duplicated/hardcoded in alert evaluation; no shared metric registry.
- **Impact**: Inconsistent metric definitions between dashboards, alerts, and experiments.
- **Remediation**: Centralize metric definitions in a registry with versioned computation logic.

---

## Architectural Debt

### TD-026: Sync/Async Database Session Mixing
- **Status**: Open
- **Component**: `app/workers/executor.py`, `app/workers/phase2_worker.py`
- **Description**: Workers use sync SQLAlchemy sessions while API uses async. Dual maintenance burden; potential for drift.
- **Impact**: Bug fixes must be applied twice; async advantages (connection pooling, concurrency) lost in workers.
- **Remediation**: Migrate workers to async SQLAlchemy or unify on sync with proper pooling.

### TD-027: Evaluation Registry Hardcoded
- **Status**: Open
- **Component**: `app/evaluation/registry.py`
- **Description**: All evaluators registered at import time; no plugin/discovery mechanism for custom evaluators.
- **Impact**: Users cannot add domain-specific evaluators without modifying core code.
- **Remediation**: Implement entry-point-based plugin system or dynamic registration API.

### TD-028: No Multi-Region Deployment Support
- **Status**: Open
- **Component**: `infrastructure/`, `docker-compose.yml`
- **Description**: Single-region PostgreSQL/Redis; no read replicas, failover, or multi-region data residency.
- **Impact**: Cannot meet enterprise DR or data sovereignty requirements.
- **Remediation**: Document single-region limitation; design multi-region architecture for future.

### TD-029: API Key Scopes Not Implemented
- **Status**: Open
- **Component**: `app/models/__init__.py` (`APIKey`), `app/core/dependencies.py`
- **Description**: API keys have no granular scopes (ingest-only, read-only, admin); all keys have full project access.
- **Impact**: Least-privilege principle violated; ingestion keys can delete data.
- **Remediation**: Add scope column to `APIKey`; enforce in dependency injection.

### TD-030: Soft Delete Not Implemented for Critical Entities
- **Status**: Open
- **Component**: `app/models/__init__.py` (`Trace`, `EvalRun`, `Dataset`, etc.)
- **Description**: Deletes are hard (CASCADE); no recovery from accidental deletion.
- **Impact**: Data loss risk; no audit trail for deletions.
- **Remediation**: Add `deleted_at` soft-delete columns; filter by default; add purge job.

---

## Dependency Debt

### TD-031: Transformers Not in Dependencies
- **Status**: Open
- **Component**: `apps/api/pyproject.toml`
- **Description**: `transformers`, `torch`, `accelerate`, `sentence-transformers` not declared (needed for neural NLI, embeddings).
- **Impact**: Neural features cannot be installed; optional dependency group missing.
- **Remediation**: Add `[neural]` optional dependency group with pinned versions.

### TD-032: Frontend Dependencies Outdated
- **Status**: Open
- **Component**: `apps/web/package.json`
- **Description**: Next.js, React, Tailwind, TypeScript versions may have security updates available.
- **Impact**: Potential vulnerabilities; missing new features/performance.
- **Remediation**: Run `npm audit` and update to latest compatible versions.

### TD-033: Celery Version Pinning
- **Status**: Open
- **Component**: `apps/api/pyproject.toml`
- **Description**: `celery>=5.3.0` unpinned; major version upgrades may break worker compatibility.
- **Impact**: Unpredictable worker behavior on dependency update.
- **Remediation**: Pin to specific minor version (e.g., `celery==5.3.6`).

---

## Documentation Debt

### TD-034: API Documentation Not Generated
- **Status**: Open
- **Component**: `apps/api/`
- **Description**: No OpenAPI/Swagger generation configured; API docs manual or missing.
- **Impact**: SDK consumers lack accurate reference; frontend/backend contract drift likely.
- **Remediation**: Add `fastapi.openapi` customization; generate OpenAPI spec; publish to docs.

### TD-035: Architecture Diagrams Missing
- **Status**: Open
- **Component**: `docs/`
- **Description**: No system architecture, DB relationship, or sequence diagrams in documentation.
- **Impact**: Onboarding difficult; design discussions lack visual reference.
- **Remediation**: Create Mermaid diagrams for architecture, ERD, key sequences.

### TD-036: Evaluator Methodology Not Documented
- **Status**: Open
- **Component**: `docs/`
- **Description**: No documentation of how grounding, NLI, faithfulness, RAG metrics are computed; thresholds, formulas, assumptions.
- **Impact**: Users cannot interpret scores; cannot customize for domain needs.
- **Remediation**: Write evaluator methodology guide with math, examples, configuration.

---

## Remediation Priority

| Priority | Items | Target |
|----------|-------|--------|
| P0 (Blocker) | TD-001, TD-002, TD-003, TD-004, TD-005, TD-006, TD-007 | Stage 1 |
| P1 (Critical) | TD-008, TD-009, TD-010, TD-011, TD-012, TD-013 | Stage 1-2 |
| P2 (Important) | TD-014, TD-015, TD-016, TD-017, TD-026, TD-027 | Stage 2-3 |
| P3 (Quality) | TD-018, TD-019, TD-020, TD-021, TD-022, TD-023, TD-024, TD-025 | Stage 3 |
| P4 (Future) | TD-028, TD-029, TD-030, TD-031, TD-032, TD-033, TD-034, TD-035, TD-036 | Post-release |

---

## Tracking
- **Last Audit**: 2026-12-12
- **Next Review**: After Stage 1 completion
- **Owner**: Platform Team

---

## Independent Source Review Findings (2026-12-12)

### ARP-041: Fragile Runtime Monkey-Patching for NLI Backend Selection
- **Status**: Fixed
- **Component**: `app/evaluation/nli.py`, `app/evaluation/__init__.py`, `app/evaluation/grounding.py`
- **Description**: Backend selection relied on monkey-patching `get_nli_engine()` at runtime. This was fragile, broke under concurrency, and prevented reliable testing.
- **Impact**: NLI backend cannot be reliably swapped; tests may use wrong backend; production behavior non-deterministic.
- **Remediation**: Implemented explicit dependency injection via `NLIEngine` protocol; pass engine instance to evaluators via config; removed global state monkey-patching.

### ARP-042: Missing Gold-Label Classification Accuracy and Meaningful Benchmark Validation
- **Status**: Fixed
- **Component**: `benchmarks/runner.py`, `benchmarks/datasets.py`
- **Description**: Benchmark runner executed evaluations but did not compute classification accuracy against gold labels (SNLI/MultiNLI/FEVER). No confusion matrices, per-class metrics, or statistical significance testing.
- **Impact**: Cannot verify neural NLI quality; benchmark runs produce scores but no ground-truth validation.
- **Remediation**: Added gold-label comparison in runner; compute accuracy, F1, per-class metrics, confusion matrices; output validation reports.

### ARP-043: Missing Pinned Dataset Checksums
- **Status**: Fixed
- **Component**: `benchmarks/datasets.py`, `benchmarks/configs.yaml`
- **Description**: Dataset downloads had no integrity verification (SHA-256 checksums). Versions can drift silently; reproducibility not guaranteed.
- **Impact**: Benchmark results non-reproducible; dataset corruption undetected.
- **Remediation**: Pinned dataset versions with SHA-256 checksums in configs; verify on download; fail if mismatch.

### ARP-044: Benchmark Random Seed Recorded but Not Applied to Sampling
- **Status**: Fixed
- **Component**: `benchmarks/runner.py`
- **Description**: Random seed logged in benchmark metadata but not passed to dataset sampling (`random.sample`, `DataLoader` shuffle, etc.).
- **Impact**: Benchmark runs non-deterministic; cannot reproduce exact example selection.
- **Remediation**: Applied seed to all RNG sources (Python `random`, NumPy, PyTorch); use seeded samplers.

### ARP-045: Implementation Status Documents Inconsistent with Actual Source
- **Status**: Fixed
- **Component**: `FINAL_IMPLEMENTATION_PLAN.md`, `FEATURE_COMPLETION_MATRIX.md`, `FINAL_VERIFICATION_REPORT.md`
- **Description**: Planning documents claimed features "completed" (neural NLI, LLM judges, benchmarks, CLI) but source review showed gaps.
- **Impact**: False confidence; blockers discovered late; planning unreliable.
- **Remediation**: Audited each claimed feature against actual source; updated matrices with verified status only; removed aspirational checkmarks.

### ARP-046: Benchmark Runner Imports `run_evaluators_on_inputs` from Package That Does Not Export It
- **Status**: Fixed
- **Component**: `benchmarks/runner.py`, `app/evaluation/__init__.py`
- **Description**: `from app.evaluation import run_evaluators_on_inputs` failed because `app/evaluation/__init__.py` did not export this function.
- **Impact**: Benchmark runner cannot execute; import error at runtime.
- **Remediation**: Exported `run_evaluators_on_inputs` from `app/evaluation/__init__.py`.

### ARP-047: Grounding Imports `best_nli_for_claim` Directly, Preventing Reliable Backend Switching Through Monkey-Patching
- **Status**: Fixed
- **Component**: `app/evaluation/grounding.py`
- **Description**: `from app.evaluation.nli import best_nli_for_claim` created hard dependency on lexical implementation. Monkey-patching `get_nli_engine` didn't affect already-imported `best_nli_for_claim`.
- **Impact**: Neural NLI backend could not be used for grounding even if monkey-patch applied; grounding always used lexical NLI.
- **Remediation**: Refactored grounding to accept `NLIEngine` instance via dependency injection; removed direct import of `best_nli_for_claim`; updated all evaluators (grounding, nli, faithfulness) to use injected NLI engine.