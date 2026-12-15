#!/usr/bin/env python3
"""Phase 4 (Section 4.3) — Active Experiment & CLI Validation Harness."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB as PGJSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.evaluation.experiment_executor import (
    config_checksum,
    execute_active_experiment_inputs,
    resolve_experiment_mode,
)
from app.models import (
    BackgroundJob,
    Base,
    Dataset,
    DatasetItem,
    DatasetVersion,
    EvalResult,
    Experiment,
    Organization,
    Project,
    PromptTemplate,
    PromptVersion,
    User,
)
from app.services.experiments import ExperimentService
from app.workers.phase2_worker import execute_experiment_run

OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "validation" / "phase4"


class _AsyncSessionAdapter:
    def __init__(self, sync_session):
        self._db = sync_session

    def add(self, obj):
        return self._db.add(obj)

    def query(self, *args, **kwargs):
        return self._db.query(*args, **kwargs)

    async def execute(self, stmt, *args, **kwargs):
        return self._db.execute(stmt, *args, **kwargs)

    async def flush(self):
        self._db.flush()

    async def commit(self):
        self._db.commit()

    async def refresh(self, obj):
        self._db.refresh(obj)


@compiles(PGJSONB, "sqlite")
def _compile_jsonb(_type, _compiler, **_kw):
    return "JSON"


async def main() -> dict[str, Any]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        db_file = Path(td) / "phase4_4_3.db"
        sync_eng = create_engine(f"sqlite+pysqlite:///{db_file}")
        Base.metadata.create_all(sync_eng)
        SessionLocal = sessionmaker(bind=sync_eng, expire_on_commit=False)

        org_id = str(uuid.uuid4())
        proj_id = str(uuid.uuid4())
        user_id = str(uuid.uuid4())
        ds_id = str(uuid.uuid4())
        ver_id = str(uuid.uuid4())
        prompt_id = str(uuid.uuid4())
        pv1_id = str(uuid.uuid4())
        pv2_id = str(uuid.uuid4())
        exp_id = str(uuid.uuid4())

        sample_items = [
            (
                "What database stores platform traces?",
                "The platform stores traces in PostgreSQL.",
                "STATIC_BASELINE_STORED_ANSWER",
                ["The Agent Reliability Platform stores telemetry traces in PostgreSQL."],
            ),
            (
                "How are background evaluations scheduled?",
                "Background evaluations use Celery and Redis.",
                "STATIC_BASELINE_STORED_ANSWER",
                ["Celery workers process evaluation jobs dispatched over Redis."],
            ),
            (
                "What default port does the FastAPI service expose inside containers?",
                "FastAPI listens on port 8000.",
                "STATIC_BASELINE_STORED_ANSWER",
                ["The API service container runs uvicorn on port 8000."],
            ),
            (
                "Which NLI model backs neural claim grounding?",
                "cross-encoder/nli-deberta-v3-small backs neural grounding.",
                "STATIC_BASELINE_STORED_ANSWER",
                ["Neural grounding uses cross-encoder/nli-deberta-v3-small pinned to revision fa280487."],
            ),
        ]

        with SessionLocal() as raw_db:
            db = _AsyncSessionAdapter(raw_db)
            db.add(Organization(id=org_id, name="Phase4 Org", slug=f"p4-{org_id[:6]}"))
            db.add(Project(id=proj_id, org_id=org_id, name="Phase4 Project"))
            db.add(User(id=user_id, email="validator@example.com", hashed_password="x", name="Validator"))
            db.add(Dataset(id=ds_id, org_id=org_id, project_id=proj_id, name="Phase4 Eval Set", kind="evaluation"))
            ver = DatasetVersion(
                id=ver_id,
                dataset_id=ds_id,
                version=1,
                status="ready",
                item_count=len(sample_items),
                content_hash="sha256-immutable-dataset-v1",
            )
            db.add(ver)
            for idx, (inp_t, exp_t, act_t, ctxs) in enumerate(sample_items):
                db.add(
                    DatasetItem(
                        id=str(uuid.uuid4()),
                        dataset_id=ds_id,
                        version_id=ver_id,
                        external_id=f"ex-{idx+1}",
                        input_text=inp_t,
                        expected_output=exp_t,
                        actual_output=act_t,
                        contexts=ctxs,
                    )
                )
            db.add(PromptTemplate(id=prompt_id, org_id=org_id, project_id=proj_id, name="Grounded QA"))
            db.add(PromptVersion(id=pv1_id, prompt_id=prompt_id, version=1, template_text="Answer faithfully using context:\n{{contexts}}"))
            db.add(PromptVersion(id=pv2_id, prompt_id=prompt_id, version=2, template_text="Answer concise:\n{{contexts}}"))
            exp = Experiment(
                id=exp_id,
                org_id=org_id,
                project_id=proj_id,
                name="Phase4 Active Matrix",
                experiment_type="prompt",
                dataset_version_id=ver_id,
            )
            db.add(exp)
            await db.commit()

            svc = ExperimentService(db)  # type: ignore[arg-type]

            # 1. Baseline Active Run (grounded prompt v1, local-grounded-v1, full retrieval)
            base_run, base_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="baseline-grounded-full",
                model="local-grounded-v1",
                prompt_version_id=pv1_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding", "faithfulness"],
                config={"candidate_strategy": "grounded_context", "retrieval_strategy": "full", "max_concurrency": 2},
                execution_mode="inline",
            )
            await db.commit()

            # 2. Reproducibility Check (identical config + prompt + model -> identical hash & metrics)
            repro_run, repro_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="baseline-grounded-full",
                model="local-grounded-v1",
                prompt_version_id=pv1_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding", "faithfulness"],
                config={"candidate_strategy": "grounded_context", "retrieval_strategy": "full", "max_concurrency": 2},
                execution_mode="inline",
            )
            await db.commit()

            # 3. Retrieval Strategy Variant (retrieval_strategy="none")
            noret_run, noret_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="candidate-no-retrieval",
                model="local-grounded-v2",
                prompt_version_id=pv2_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding", "faithfulness"],
                config={"candidate_strategy": "grounded_context", "retrieval_strategy": "none"},
                baseline_experiment_run_id=base_run.id,
                execution_mode="inline",
            )
            await db.commit()

            # 4. Guardrail Policy Variant (redact/block PII)
            guard_run, guard_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="candidate-guardrail-block",
                model="local-grounded-v1",
                prompt_version_id=pv1_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding"],
                config={
                    "candidate_strategy": "grounded_context",
                    "guardrail_policy": [{"kind": "blocklist", "action": "block", "config": {"terms": ["PostgreSQL", "Celery"]}, "enabled": True}],
                },
                execution_mode="inline",
            )
            await db.commit()

            # 5. Offline Evaluation Separation Check
            off_run, off_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="offline-static-dataset",
                model=None,
                prompt_version_id=None,
                dataset_version_id=ver_id,
                evaluator_types=["grounding"],
                config={"experiment_mode": "offline"},
                execution_mode="inline",
            )
            await db.commit()

            # 6. Budget Enforcement Check
            budget_run, budget_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="budget-exceeded",
                model="gpt-4o",
                prompt_version_id=pv1_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding"],
                config={"candidate_strategy": "grounded_context", "max_cost_usd": 0.000001, "max_concurrency": 1},
                execution_mode="inline",
            )
            await db.commit()

            # 7. Queued Deliberately Degraded Candidate + Worker Execution + Comparison
            deg_run, deg_eval = await svc.create_experiment_run(
                experiment=exp,
                created_by=user_id,
                variant_name="degraded-hallucinator",
                model="local-degraded-v1",
                prompt_version_id=pv2_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding", "faithfulness"],
                config={"candidate_strategy": "degraded_hallucinator"},
                baseline_experiment_run_id=base_run.id,
                execution_mode="queued",
            )
            await db.commit()

        # Worker executes queued degraded run
        with SessionLocal() as sdb:
            job = sdb.execute(select(BackgroundJob).where(BackgroundJob.id == deg_eval.job_id)).scalar_one()
            worker_out = execute_experiment_run(sdb, job)
            sdb.commit()

        # Compare Baseline vs Degraded & inspect per-example outputs
        with SessionLocal() as raw_db:
            db = _AsyncSessionAdapter(raw_db)
            svc = ExperimentService(db)  # type: ignore[arg-type]
            comp = await svc.compare_runs(
                project_id=proj_id,
                org_id=org_id,
                created_by=user_id,
                baseline_eval_run_id=base_eval.id,
                candidate_eval_run_id=deg_eval.id,
                baseline_experiment_run_id=base_run.id,
                candidate_experiment_run_id=deg_run.id,
            )
            await db.commit()

            base_results = raw_db.execute(select(EvalResult).where(EvalResult.eval_run_id == base_eval.id, EvalResult.evaluator_type == "grounding")).scalars().all()
            deg_eval_refreshed = raw_db.execute(select(type(deg_eval)).where(type(deg_eval).id == deg_eval.id)).scalar_one()
            deg_results = raw_db.execute(select(EvalResult).where(EvalResult.eval_run_id == deg_eval.id, EvalResult.evaluator_type == "grounding")).scalars().all()
            off_results = raw_db.execute(select(EvalResult).where(EvalResult.eval_run_id == off_eval.id, EvalResult.evaluator_type == "grounding")).scalars().all()
            ds_items_after = raw_db.execute(select(DatasetItem).where(DatasetItem.version_id == ver_id)).scalars().all()

            # Cancellation test on newly queued run
            exp_obj = raw_db.execute(select(Experiment).where(Experiment.id == exp_id)).scalar_one()
            canc_run, _ = await svc.create_experiment_run(
                experiment=exp_obj,
                created_by=user_id,
                variant_name="to-cancel",
                model="local-grounded-v1",
                prompt_version_id=pv1_id,
                dataset_version_id=ver_id,
                evaluator_types=["grounding"],
                config={"candidate_strategy": "grounded_context"},
                execution_mode="queued",
            )
            await db.flush()
            cancelled_run = await svc.cancel_experiment_run(project_id=proj_id, experiment_id=exp_id, run_id=canc_run.id)
            await db.commit()

        # 8. CLI benchmark subprocess check (both pass & fail exit code 1)
        env = {"PATH": "", "PYTHONPATH": ".:apps/api"}
        import os
        cli_env = {**os.environ, "PYTHONPATH": ".:apps/api"}
        cli_pass = subprocess.run(
            [sys.executable, "-m", "app.cli.main", "--output", "json", "benchmark", "run", "snli", "--limit", "25", "--min-accuracy", "0.2"],
            env=cli_env,
            capture_output=True,
            text=True,
        )
        cli_fail = subprocess.run(
            [sys.executable, "-m", "app.cli.main", "--output", "json", "benchmark", "run", "snli", "--limit", "25", "--min-accuracy", "0.99"],
            env=cli_env,
            capture_output=True,
            text=True,
        )

        report = {
            "baseline_run": {
                "id": base_run.id,
                "eval_run_id": base_eval.id,
                "status": base_run.status,
                "aggregate": base_eval.aggregate_metrics,
                "telemetry": base_eval.summary.get("experiment_telemetry"),
                "sample_generated_output": (base_results[0].metrics or {}).get("generation", {}).get("generated_output"),
            },
            "reproducibility": {
                "base_sha256": base_run.metrics["attribution"]["config_sha256"],
                "repro_sha256": repro_run.metrics["attribution"]["config_sha256"],
                "identical_hashes": base_run.metrics["attribution"]["config_sha256"] == repro_run.metrics["attribution"]["config_sha256"],
                "identical_metrics": base_eval.aggregate_metrics == repro_eval.aggregate_metrics,
            },
            "retrieval_none_variant": {
                "id": noret_run.id,
                "aggregate": noret_eval.aggregate_metrics,
                "comparison_verdict": (noret_run.comparison or {}).get("verdict"),
            },
            "guardrail_block_variant": {
                "id": guard_run.id,
                "aggregate": guard_eval.aggregate_metrics,
            },
            "offline_separation": {
                "id": off_run.id,
                "mode": (off_eval.summary or {}).get("experiment_telemetry", {}).get("experiment_mode"),
                "uses_static_output_score": off_results[0].score,
                "dataset_items_untouched": all(i.actual_output == "STATIC_BASELINE_STORED_ANSWER" for i in ds_items_after),
            },
            "budget_enforcement": {
                "status": budget_run.status,
                "error_code": budget_eval.error_code,
                "error": budget_eval.sanitized_error,
            },
            "degraded_candidate_queued_worker": {
                "worker_status": worker_out["status"],
                "aggregate": deg_eval_refreshed.aggregate_metrics,
                "sample_generated_output": (deg_results[0].metrics or {}).get("generation", {}).get("generated_output"),
                "regression_verdict": comp.verdict,
                "regressions": comp.regressions,
                "paired_comparison": comp.delta_metrics.get("paired_comparison"),
            },
            "cancellation": {
                "run_id": cancelled_run.id,
                "status": cancelled_run.status,
            },
            "cli_exit_codes": {
                "benchmark_pass_exit_code": cli_pass.returncode,
                "benchmark_fail_threshold_exit_code": cli_fail.returncode,
            },
        }
        (OUT_DIR / "4_3_experiments.json").write_text(json.dumps(report, indent=2, default=str))
        print(json.dumps(report, indent=2, default=str))
        sync_eng.dispose()
        return report


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
