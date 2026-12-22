"""Phase 4 Section 4.3 & ARP-P4-005 tests: active experiments, controls, paired comparisons, and CLI."""

from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.cli.main import main as cli_main
from app.evaluation.experiment_executor import (
    compute_paired_comparison,
    execute_active_experiment_inputs,
    resolve_experiment_mode,
)
from app.evaluation.core import EvalInput
from app.models import (
    BackgroundJob,
    Base,
    Dataset,
    DatasetItem,
    DatasetVersion,
    EvalResult,
    EvalRun,
    Experiment,
    ExperimentRun,
    Organization,
    Project,
    PromptTemplate,
    PromptVersion,
    User,
)
from app.services.experiments import ExperimentService
from app.workers.phase2_worker import execute_experiment_run


def test_active_vs_offline_mode_separation():
    assert resolve_experiment_mode(None) == "offline"
    assert resolve_experiment_mode({"experiment_mode": "offline"}, model="gpt-4o-mini") == "offline"
    assert resolve_experiment_mode({}, prompt_version_id="pv1") == "active"
    assert resolve_experiment_mode({"retrieval_strategy": "top_k"}) == "active"


def test_active_execution_generates_distinct_outputs_and_enforces_budget():
    items = [
        EvalInput(
            dataset_item_id="i1",
            input_text="What is the API rate limit?",
            output_text="PRE_RECORDED_STATIC_OUTPUT",
            expected_output="The API rate limit is 100 requests per minute.",
            contexts=["Production configuration enforces an API rate limit of 100 requests per minute."],
        ),
        EvalInput(
            dataset_item_id="i2",
            input_text="Where are logs stored?",
            output_text="PRE_RECORDED_STATIC_OUTPUT",
            expected_output="Logs are stored in PostgreSQL.",
            contexts=["Audit logs are persisted in PostgreSQL tables."],
        ),
    ]

    # Active grounded run must overwrite static output_text cleanly without touching DB
    res_good = execute_active_experiment_inputs(
        items,
        model="local-grounded-v1",
        prompt_template="Answer concisely: {{input}}\n{{contexts}}",
        config={"candidate_strategy": "grounded_context", "max_concurrency": 2},
    )
    assert len(res_good.inputs) == 2
    assert res_good.inputs[0].output_text != "PRE_RECORDED_STATIC_OUTPUT"
    assert "100 requests per minute" in res_good.inputs[0].output_text
    assert res_good.summary["experiment_mode"] == "active"
    assert res_good.summary["total_cost_usd"] > 0

    # Degraded candidate must produce materially different output
    res_bad = execute_active_experiment_inputs(
        items,
        model="local-degraded-v1",
        prompt_template=None,
        config={"candidate_strategy": "degraded_hallucinator", "max_concurrency": 2},
    )
    assert "999999 requests per second" in res_bad.inputs[0].output_text

    # Guardrail blocking policy actively modifies generated output
    res_guard = execute_active_experiment_inputs(
        items,
        model="local-grounded-v1",
        prompt_template=None,
        config={
            "candidate_strategy": "mapped",
            "variant_responses": {
                "i1": "Here is admin SSN 123-45-6789.",
                "i2": "Logs are in PostgreSQL.",
            },
            "guardrail_policy": [
                {"kind": "pii", "action": "block", "enabled": True}
            ],
        },
    )
    assert res_guard.inputs[0].output_text == "[BLOCKED BY GUARDRAIL POLICY]"
    assert res_guard.inputs[0].metadata["_generation"]["guardrail_action"] == "block"

    # Budget limit enforcement
    res_budget = execute_active_experiment_inputs(
        items,
        model="gpt-4o",
        prompt_template=None,
        config={"candidate_strategy": "grounded_context", "max_cost_usd": 0.000001, "max_concurrency": 1},
    )
    assert res_budget.budget_exceeded is True
    assert res_budget.error_code == "BUDGET_EXCEEDED"


def test_active_provider_retry_and_failure_attribution(monkeypatch):
    attempts = {"count": 0}

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            attempts["count"] += 1
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            if attempts["count"] == 1:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"error": "temporary overload"}')
                return
            payload = {
                "choices": [{"message": {"content": "Retry succeeded from local HTTP test provider."}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args, **kwargs):
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    monkeypatch.setenv("LLM_ENDPOINT_URL", f"http://127.0.0.1:{port}/v1/chat/completions")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        items = [
            EvalInput(
                dataset_item_id="i_retry",
                input_text="Test retry",
                contexts=["Ctx"],
            )
        ]
        res = execute_active_experiment_inputs(
            items,
            model="gpt-4o-mini",
            prompt_template="{{input}}",
            config={
                "provider": "openai_compatible",
                "max_retries": 2,
                "timeout_seconds": 3.0,
            },
        )
        assert attempts["count"] == 2
        assert res.inputs[0].output_text == "Retry succeeded from local HTTP test provider."
        gen = res.inputs[0].metadata["_generation"]
        assert gen["attempts"] == 2
        assert gen["provenance"] == "external_provider"
        assert gen["failure_reason"] is None

        # Missing credentials failure attribution (never spoofs external execution)
        with patch.dict("os.environ", {}, clear=True):
            res_fail = execute_active_experiment_inputs(
                items,
                model="gpt-4o-mini",
                prompt_template="{{input}}",
                config={"provider": "openai", "max_retries": 0},
            )
        assert res_fail.summary["failed_examples"] == 1
        assert "MISSING_PROVIDER_CREDENTIALS" in (
            res_fail.inputs[0].metadata["_generation"]["failure_reason"] or ""
        )
    finally:
        server.shutdown()
        server.server_close()


def test_cancellation_stops_remaining_chunks():
    items = [EvalInput(dataset_item_id=f"item_{i}", input_text=f"Q{i}", contexts=["C"]) for i in range(6)]
    calls = {"n": 0}

    def _cancel_after_first():
        calls["n"] += 1
        return calls["n"] >= 2

    res = execute_active_experiment_inputs(
        items,
        model="local-grounded-v1",
        prompt_template=None,
        config={"max_concurrency": 2},
        is_cancelled_cb=_cancel_after_first,
    )
    assert res.cancelled is True
    assert len(res.inputs) == 2


def test_paired_comparison_math():
    base = [
        EvalResult(dataset_item_id="a", evaluator_type="grounding", score=0.9, metrics={"generation": {"cost_usd": 0.001, "latency_ms": 10.0}}),
        EvalResult(dataset_item_id="b", evaluator_type="grounding", score=0.8, metrics={"generation": {"cost_usd": 0.001, "latency_ms": 12.0}}),
    ]
    cand = [
        EvalResult(dataset_item_id="a", evaluator_type="grounding", score=0.9, metrics={"generation": {"cost_usd": 0.002, "latency_ms": 8.0}}),
        EvalResult(dataset_item_id="b", evaluator_type="grounding", score=0.3, metrics={"generation": {"cost_usd": 0.002, "latency_ms": 10.0}}),
    ]
    paired = compute_paired_comparison(base, cand)
    g = paired["evaluators"]["grounding"]
    assert g["n_paired"] == 2
    assert g["ties"] == 1
    assert g["losses"] == 1
    assert g["mean_delta"] == pytest.approx(-0.25)
    assert paired["cost_comparison"]["cost_delta_usd"] == pytest.approx(0.002)
    assert paired["latency_comparison"]["latency_delta_ms"] == pytest.approx(-2.0)


class _AsyncSessionAdapter:
    """Lightweight async-interface wrapper over sync SQLite Session for zero-extra-dep unit tests."""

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


@pytest.mark.asyncio
async def test_end_to_end_experiment_service_active_inline_and_worker_queued(tmp_path):
    from sqlalchemy.dialects.postgresql import JSONB as PGJSONB
    from sqlalchemy.ext.compiler import compiles

    @compiles(PGJSONB, "sqlite")
    def _compile_jsonb_sqlite(_type, _compiler, **_kw):
        return "JSON"

    db_file = tmp_path / "exp_phase4.db"
    sync_eng = create_engine(f"sqlite+pysqlite:///{db_file}")
    Base.metadata.create_all(sync_eng)
    SyncSessionLocal = sessionmaker(bind=sync_eng, expire_on_commit=False)

    org_id = str(uuid.uuid4())
    proj_id = str(uuid.uuid4())
    user_id = str(uuid.uuid4())
    ds_id = str(uuid.uuid4())
    ver_id = str(uuid.uuid4())
    prompt_id = str(uuid.uuid4())
    pv1_id = str(uuid.uuid4())
    pv2_id = str(uuid.uuid4())
    exp_id = str(uuid.uuid4())

    with SyncSessionLocal() as raw_db:
        db = _AsyncSessionAdapter(raw_db)
        db.add(Organization(id=org_id, name="Org", slug=f"org-{org_id[:6]}"))
        db.add(Project(id=proj_id, org_id=org_id, name="Proj"))
        db.add(User(id=user_id, email="dev@example.com", hashed_password="x", name="Dev"))
        db.add(Dataset(id=ds_id, org_id=org_id, project_id=proj_id, name="DS", kind="evaluation"))
        db.add(DatasetVersion(id=ver_id, dataset_id=ds_id, version=1, status="ready", item_count=2, content_hash="abc123"))
        db.add(DatasetItem(
            id=str(uuid.uuid4()),
            dataset_id=ds_id,
            version_id=ver_id,
            input_text="What database does the platform use?",
            expected_output="The platform uses PostgreSQL.",
            actual_output="STATIC_ORIGINAL_OUTPUT",
            contexts=["The platform stores telemetry in PostgreSQL with Redis queues."],
        ))
        db.add(DatasetItem(
            id=str(uuid.uuid4()),
            dataset_id=ds_id,
            version_id=ver_id,
            input_text="How are background jobs dispatched?",
            expected_output="Background jobs are dispatched via Celery and Redis.",
            actual_output="STATIC_ORIGINAL_OUTPUT",
            contexts=["Background workers execute Celery jobs queued via Redis."],
        ))
        db.add(PromptTemplate(id=prompt_id, org_id=org_id, project_id=proj_id, name="QA Prompt"))
        db.add(PromptVersion(id=pv1_id, prompt_id=prompt_id, version=1, template_text="Answer concisely based on context: {{contexts}}"))
        db.add(PromptVersion(id=pv2_id, prompt_id=prompt_id, version=2, template_text="Answer detailed: {{contexts}}"))
        exp = Experiment(
            id=exp_id,
            org_id=org_id,
            project_id=proj_id,
            name="Prompt & Regression Validation",
            experiment_type="prompt",
            dataset_version_id=ver_id,
        )
        db.add(exp)
        await db.commit()

        svc = ExperimentService(db)  # type: ignore[arg-type]
        # 1. Baseline inline active execution
        base_exp_run, base_eval = await svc.create_experiment_run(
            experiment=exp,
            created_by=user_id,
            variant_name="baseline-grounded",
            model="local-grounded-v1",
            prompt_version_id=pv1_id,
            dataset_version_id=ver_id,
            evaluator_types=["grounding", "faithfulness"],
            config={"candidate_strategy": "grounded_context", "max_concurrency": 2},
            execution_mode="inline",
        )
        await db.commit()
        assert base_exp_run.status == "succeeded"
        assert base_eval.aggregate_metrics["grounding"]["mean_score"] >= 0.9

        # Ensure immutable DatasetItem rows were NOT mutated
        items = (await db.execute(select(DatasetItem).where(DatasetItem.version_id == ver_id))).scalars().all()
        assert all(i.actual_output == "STATIC_ORIGINAL_OUTPUT" for i in items)

        # 2. Degraded candidate queued via experiment.run -> executed by worker handler
        cand_exp_run, cand_eval = await svc.create_experiment_run(
            experiment=exp,
            created_by=user_id,
            variant_name="degraded-candidate",
            model="local-degraded-v1",
            prompt_version_id=pv2_id,
            dataset_version_id=ver_id,
            evaluator_types=["grounding", "faithfulness"],
            config={"candidate_strategy": "degraded_hallucinator"},
            baseline_experiment_run_id=base_exp_run.id,
            execution_mode="queued",
        )
        await db.commit()
        assert cand_exp_run.status == "queued"

    # Run sync worker handler on the queued experiment.run job
    with SyncSessionLocal() as sdb:
        job = sdb.execute(select(BackgroundJob).where(BackgroundJob.id == cand_eval.job_id)).scalar_one()
        assert job.job_type == "experiment.run"
        res = execute_experiment_run(sdb, job)
        sdb.commit()
        assert res["status"] == "succeeded"

    # Compare baseline vs degraded candidate
    with SyncSessionLocal() as raw_db:
        db = _AsyncSessionAdapter(raw_db)
        svc = ExperimentService(db)  # type: ignore[arg-type]
        comp = await svc.compare_runs(
            project_id=proj_id,
            org_id=org_id,
            created_by=user_id,
            baseline_eval_run_id=base_eval.id,
            candidate_eval_run_id=cand_eval.id,
            baseline_experiment_run_id=base_exp_run.id,
            candidate_experiment_run_id=cand_exp_run.id,
        )
        await db.commit()
        assert comp.verdict == "regression"
        assert len(comp.regressions or []) >= 1
        assert comp.delta_metrics["paired_comparison"]["evaluators"]["grounding"]["n_paired"] == 2

        # 3. Queued run cancellation before worker starts
        exp_obj = (await db.execute(select(Experiment).where(Experiment.id == exp_id))).scalar_one()
        cancel_exp_run, _ = await svc.create_experiment_run(
            experiment=exp_obj,
            created_by=user_id,
            variant_name="cancelled-run",
            model="local-grounded-v1",
            prompt_version_id=pv1_id,
            dataset_version_id=ver_id,
            evaluator_types=["grounding"],
            config={"candidate_strategy": "grounded_context"},
            execution_mode="queued",
        )
        await db.flush()
        cancelled = await svc.cancel_experiment_run(
            project_id=proj_id, experiment_id=exp_id, run_id=cancel_exp_run.id
        )
        await db.commit()
        assert cancelled.status == "cancelled"

    sync_eng.dispose()


def test_arp_p4_005_cli_project_routes_and_regression_exit_codes(tmp_path):
    """Verify CLI uses /api/v1/projects/{project_id}/... routes and exits 1 on regression & gate fail."""
    runner = CliRunner()
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "id": "comp-1",
        "verdict": "regression",
        "regressions": [{"evaluator": "grounding", "delta": -0.5}],
        "delta_metrics": {},
    }

    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.__exit__.return_value = False
    fake_client.post.return_value = fake_resp

    with patch("app.cli.commands.regression.get_client", return_value=fake_client):
        result = runner.invoke(
            cli_main,
            [
                "--project-id",
                "proj-123",
                "--output",
                "json",
                "regression",
                "compare",
                "--baseline-eval-run-id",
                "b-1",
                "--candidate-eval-run-id",
                "c-1",
            ],
        )
    assert result.exit_code == 1
    called_url = fake_client.post.call_args.args[0]
    assert called_url == "/api/v1/projects/proj-123/experiments/regressions/compare"

    # Check CI test command writes JUnit XML & exits 1 on failed eval threshold
    junit_path = tmp_path / "junit.xml"
    eval_resp = MagicMock()
    eval_resp.raise_for_status.return_value = None
    eval_resp.json.return_value = {
        "id": "eval-1",
        "status": "succeeded",
        "aggregate_metrics": {"grounding": {"mean_score": 0.3, "pass_rate": 0.2}},
    }
    fake_test_client = MagicMock()
    fake_test_client.__enter__.return_value = fake_test_client
    fake_test_client.__exit__.return_value = False
    fake_test_client.get.return_value = eval_resp

    thr_file = tmp_path / "thresholds.json"
    thr_file.write_text(json.dumps({"min_mean_score": 0.8}))
    with patch("app.cli.commands.test.get_client", return_value=fake_test_client):
        res_test = runner.invoke(
            cli_main,
            [
                "--project-id",
                "proj-123",
                "--output",
                "json",
                "test",
                "run",
                "--eval-run-id",
                "eval-1",
                "--thresholds-file",
                str(thr_file),
                "--junit-output",
                str(junit_path),
            ],
        )
    assert res_test.exit_code == 1
    assert junit_path.exists()
    assert 'failures="1"' in junit_path.read_text()
    assert fake_test_client.get.call_args.args[0] == "/api/v1/projects/proj-123/evaluations/runs/eval-1"
