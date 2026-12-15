"""Synchronous Phase 2 job handlers used by the Celery JobExecutor.

Shared pure evaluators (app.evaluation / app.guardrails) do the scoring;
this module only adapts them to the sync SQLAlchemy session used by workers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.evaluation import compare_aggregates
from app.evaluation.experiment_executor import (
    execute_active_experiment_inputs,
    resolve_experiment_mode,
)
from app.guardrails.engine import GuardrailEngine
from app.models import (
    AlertIncident,
    AlertRule,
    BackgroundJob,
    ClaimAssessment,
    DatasetItem,
    EvalResult,
    EvalRun,
    ExperimentRun,
    GuardrailDecision,
    GuardrailRule,
    PromptVersion,
    RegressionComparison,
    Span,
    Trace,
)
from app.services.alerts import evaluate_condition, should_fire
from app.services.evaluation import (
    input_from_dataset_item,
    input_from_trace,
    run_evaluators_on_inputs,
)
from app.workers.registry import PermanentJobError

_LEGACY_EVALUATORS: dict[str, list[str]] = {
    "eval.hallucination": ["grounding", "faithfulness", "nli"],
    "eval.retrieval": ["context_precision", "context_recall", "answer_relevance"],
    "eval.task_completion": ["task_completion", "exact_match", "tool_call"],
}


def _sync_experiment_from_eval(db: Session, eval_run: EvalRun) -> None:
    links = list(
        db.execute(select(ExperimentRun).where(ExperimentRun.eval_run_id == str(eval_run.id)))
        .scalars()
        .all()
    )
    for link in links:
        link.status = eval_run.status
        link.metrics = eval_run.aggregate_metrics
        if eval_run.status == "succeeded":
            link.completed_at = datetime.now(UTC)
        # regression vs the experiment's baseline run, if configured
        from app.models import Experiment

        exp = db.execute(
            select(Experiment).where(Experiment.id == link.experiment_id)
        ).scalar_one_or_none()
        baseline_id = exp.baseline_experiment_run_id if exp else None
        if baseline_id and eval_run.status == "succeeded":
            baseline = db.execute(
                select(ExperimentRun).where(ExperimentRun.id == baseline_id)
            ).scalar_one_or_none()
            if (
                baseline is not None
                and baseline.eval_run_id
                and str(baseline.eval_run_id) != str(eval_run.id)
            ):
                base_eval = db.execute(
                    select(EvalRun).where(EvalRun.id == str(baseline.eval_run_id))
                ).scalar_one_or_none()
                if base_eval is not None and base_eval.status == "succeeded":
                    result = compare_aggregates(
                        {"evaluators": base_eval.aggregate_metrics or {}},
                        {"evaluators": eval_run.aggregate_metrics or {}},
                        None,
                    )
                    comp = RegressionComparison(
                        id=str(uuid.uuid4()),
                        org_id=str(eval_run.org_id),
                        project_id=str(eval_run.project_id),
                        baseline_eval_run_id=str(base_eval.id),
                        candidate_eval_run_id=str(eval_run.id),
                        baseline_experiment_run_id=str(baseline.id),
                        candidate_experiment_run_id=str(link.id),
                        verdict=result["verdict"],
                        delta_metrics=result["delta_metrics"],
                        regressions=result["regressions"],
                        improvements=result["improvements"],
                        thresholds=result["thresholds"],
                    )
                    db.add(comp)
                    db.flush()
                    link.comparison = {
                        "verdict": result["verdict"],
                        "delta_metrics": result["delta_metrics"],
                        "regressions": result["regressions"],
                        "comparison_id": comp.id,
                    }
        db.flush()


def execute_eval_run(
    db: Session,
    job: BackgroundJob,
    *,
    override_inputs: list[Any] | None = None,
    telemetry_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    meta = job.job_metadata or {}
    eval_run_id = meta.get("eval_run_id")
    run: EvalRun | None = None
    if eval_run_id:
        run = db.execute(select(EvalRun).where(EvalRun.id == str(eval_run_id))).scalar_one_or_none()
        if run is None:
            raise PermanentJobError("EVAL_RUN_NOT_FOUND", "Linked evaluation run no longer exists")
        if run.status == "cancelled":
            return {"eval_run_id": str(run.id), "status": "cancelled"}
        if run.status == "succeeded":
            return {
                "eval_run_id": str(run.id),
                "status": "already_succeeded",
                "summary": run.summary,
                "aggregate": run.aggregate_metrics,
            }
        evaluator_types = list(run.evaluator_types or [])
    else:
        evaluator_types = _LEGACY_EVALUATORS.get(job.job_type) or ["grounding", "task_completion"]

    if override_inputs is not None:
        inputs = list(override_inputs)
    else:
        inputs = []
        dataset_version_id = (run.dataset_version_id if run else None) or meta.get(
            "dataset_version_id"
        )
        if dataset_version_id:
            items = list(
                db.execute(
                    select(DatasetItem)
                    .where(DatasetItem.version_id == str(dataset_version_id))
                    .order_by(DatasetItem.created_at, DatasetItem.id)
                )
                .scalars()
                .all()
            )
            inputs.extend(input_from_dataset_item(i) for i in items)

        trace_id = job.trace_id or (run.trace_id if run else None) or meta.get("trace_id")
        if trace_id:
            trace = db.execute(
                select(Trace).where(
                    Trace.trace_id == str(trace_id), Trace.project_id == str(job.project_id)
                )
            ).scalar_one_or_none()
            if trace is not None:
                spans = list(
                    db.execute(
                        select(Span).where(Span.trace_id == str(trace_id)).order_by(Span.start_time)
                    )
                    .scalars()
                    .all()
                )
                inputs.append(input_from_trace(trace, spans))

    if run is not None:
        run.status = "running"
        run.started_at = run.started_at or datetime.now(UTC)
        # drop any partial results from a prior crashed attempt (idempotent re-run)
        db.query(ClaimAssessment).filter(ClaimAssessment.eval_run_id == str(run.id)).delete(
            synchronize_session=False
        )
        db.query(EvalResult).filter(EvalResult.eval_run_id == str(run.id)).delete(
            synchronize_session=False
        )
        db.flush()

    try:
        per_input, aggregate = run_evaluators_on_inputs(
            inputs, evaluator_types, (run.config if run else meta.get("config")) or {}
        )
    except (RuntimeError, NotImplementedError, ValueError) as exc:
        raise PermanentJobError("EVALUATOR_BACKEND_UNAVAILABLE", str(exc)) from exc

    if run is not None:
        for inp, outcomes in per_input:
            gen_meta = (
                (inp.metadata or {}).get("_generation") if isinstance(inp.metadata, dict) else None
            )
            for outcome in outcomes:
                merged_metrics = dict(outcome.metrics or {})
                if isinstance(gen_meta, dict):
                    merged_metrics["generation"] = gen_meta
                result = EvalResult(
                    id=str(uuid.uuid4()),
                    eval_run_id=str(run.id),
                    project_id=str(run.project_id),
                    dataset_item_id=inp.dataset_item_id,
                    trace_id=inp.trace_id or run.trace_id,
                    span_id=inp.span_id,
                    evaluator_type=outcome.evaluator_type,
                    score=outcome.score,
                    passed=outcome.passed,
                    verdict=outcome.verdict,
                    rationale=outcome.rationale,
                    evidence=outcome.evidence,
                    metrics=merged_metrics or None,
                )
                db.add(result)
                db.flush()
                for claim in outcome.claims:
                    db.add(
                        ClaimAssessment(
                            id=str(uuid.uuid4()),
                            eval_run_id=str(run.id),
                            eval_result_id=str(result.id),
                            project_id=str(run.project_id),
                            dataset_item_id=inp.dataset_item_id,
                            trace_id=inp.trace_id or run.trace_id,
                            claim_text=claim.claim_text,
                            claim_index=claim.claim_index,
                            support_status=claim.support_status,
                            support_score=claim.support_score,
                            nli_label=claim.nli_label,
                            nli_scores=claim.nli_scores,
                            evidence_texts=claim.evidence_texts,
                            rationale=claim.rationale,
                        )
                    )
        run.aggregate_metrics = aggregate.get("evaluators")
        summary_payload = dict(aggregate.get("overall") or {})
        if telemetry_summary is not None:
            summary_payload["experiment_telemetry"] = telemetry_summary
        run.summary = summary_payload
        if inputs:
            run.status = "succeeded"
            run.error_code = None
            run.sanitized_error = None
        else:
            run.status = "failed"
            run.error_code = "NO_INPUTS"
            run.sanitized_error = (
                "No dataset items or trace inputs were available for this evaluation run."
            )
        run.completed_at = datetime.now(UTC)
        db.flush()
        _sync_experiment_from_eval(db, run)

    return {
        "eval_run_id": str(run.id) if run else None,
        "job_type": job.job_type,
        "input_count": len(inputs),
        "summary": aggregate.get("overall"),
        "aggregate": aggregate.get("evaluators"),
        "status": run.status if run else "completed_ephemeral",
    }


def execute_experiment_run(db: Session, job: BackgroundJob) -> dict[str, Any]:
    meta = job.job_metadata or {}
    exp_run_id = meta.get("experiment_run_id")
    if not exp_run_id:
        raise PermanentJobError(
            "MISSING_EXPERIMENT_RUN", "experiment.run job requires experiment_run_id"
        )
    exp_run = db.execute(
        select(ExperimentRun).where(ExperimentRun.id == str(exp_run_id))
    ).scalar_one_or_none()
    if exp_run is None:
        raise PermanentJobError("EXPERIMENT_RUN_NOT_FOUND", "Experiment run no longer exists")
    if exp_run.status == "cancelled":
        return {"experiment_run_id": str(exp_run_id), "status": "cancelled"}

    if exp_run.eval_run_id:
        eval_run = db.execute(
            select(EvalRun).where(EvalRun.id == str(exp_run.eval_run_id))
        ).scalar_one_or_none()
        if eval_run is None:
            raise PermanentJobError("EVAL_RUN_NOT_FOUND", "Linked evaluation run no longer exists")
        if eval_run.status == "cancelled":
            exp_run.status = "cancelled"
            exp_run.completed_at = exp_run.completed_at or datetime.now(UTC)
            db.flush()
            return {
                "experiment_run_id": str(exp_run_id),
                "eval_run_id": str(eval_run.id),
                "status": "cancelled",
            }
        if eval_run.status == "succeeded" and exp_run.status == "succeeded":
            return {
                "experiment_run_id": str(exp_run_id),
                "eval_run_id": str(eval_run.id),
                "status": "already_succeeded",
            }

        exp_run.status = "running"
        eval_run.status = "running"
        eval_run.started_at = eval_run.started_at or datetime.now(UTC)
        db.flush()

        cfg = dict(eval_run.config or meta.get("config") or {})
        mode = resolve_experiment_mode(
            cfg,
            prompt_version_id=exp_run.prompt_version_id,
            model=exp_run.model,
        )

        raw_inputs = []
        ds_ver_id = (
            exp_run.dataset_version_id
            or eval_run.dataset_version_id
            or meta.get("dataset_version_id")
        )
        if ds_ver_id:
            items = list(
                db.execute(
                    select(DatasetItem)
                    .where(DatasetItem.version_id == str(ds_ver_id))
                    .order_by(DatasetItem.created_at, DatasetItem.id)
                )
                .scalars()
                .all()
            )
            raw_inputs.extend(input_from_dataset_item(i) for i in items)

        override_inputs = raw_inputs
        telemetry_summary: dict[str, Any] = {
            "experiment_mode": "offline",
            "total_examples": len(raw_inputs),
        }

        if mode == "active" and raw_inputs:
            prompt_template: str | None = cfg.get("prompt_template")
            if exp_run.prompt_version_id:
                pv = db.execute(
                    select(PromptVersion).where(PromptVersion.id == str(exp_run.prompt_version_id))
                ).scalar_one_or_none()
                if pv is not None:
                    prompt_template = pv.template_text

            def _is_cancelled() -> bool:
                status_val = db.execute(
                    select(ExperimentRun.status).where(ExperimentRun.id == str(exp_run_id))
                ).scalar_one_or_none()
                return status_val == "cancelled"

            active_res = execute_active_experiment_inputs(
                raw_inputs,
                model=exp_run.model,
                prompt_template=prompt_template,
                config=cfg,
                is_cancelled_cb=_is_cancelled,
            )
            if active_res.cancelled:
                now = datetime.now(UTC)
                exp_run.status = "cancelled"
                exp_run.completed_at = now
                eval_run.status = "cancelled"
                eval_run.completed_at = now
                db.flush()
                return {
                    "experiment_run_id": str(exp_run_id),
                    "eval_run_id": str(eval_run.id),
                    "status": "cancelled",
                    "completed_examples": len(active_res.inputs),
                }
            if active_res.budget_exceeded:
                raise PermanentJobError(
                    active_res.error_code or "BUDGET_EXCEEDED",
                    active_res.error_message or "Experiment budget exceeded",
                )
            override_inputs = active_res.inputs
            telemetry_summary = active_res.summary

        pseudo = BackgroundJob(
            id=job.id,
            org_id=job.org_id,
            project_id=job.project_id,
            trace_id=job.trace_id,
            job_type="eval.run",
            status=job.status,
            attempt_count=job.attempt_count,
            max_attempts=job.max_attempts,
            idempotency_key=job.idempotency_key,
            job_metadata={"eval_run_id": str(eval_run.id)},
            version=job.version,
        )
        result = execute_eval_run(
            db,
            pseudo,
            override_inputs=override_inputs,
            telemetry_summary=telemetry_summary,
        )
        refreshed = db.execute(
            select(ExperimentRun).where(ExperimentRun.id == str(exp_run_id))
        ).scalar_one_or_none()
        if refreshed is not None:
            metrics_blob = dict(refreshed.metrics or {})
            metrics_blob["experiment_telemetry"] = telemetry_summary
            refreshed.metrics = metrics_blob
            db.flush()
        return {
            "experiment_run_id": str(exp_run_id),
            "eval_run_id": str(exp_run.eval_run_id),
            "status": refreshed.status if refreshed else exp_run.status,
            "experiment_telemetry": telemetry_summary,
            **result,
        }
    exp_run.status = "failed"
    db.flush()
    return {
        "experiment_run_id": str(exp_run_id),
        "status": "failed",
        "reason": "no_linked_eval_run",
    }


def execute_security_scan(db: Session, job: BackgroundJob) -> dict[str, Any]:
    meta = job.job_metadata or {}
    rules = list(
        db.execute(
            select(GuardrailRule).where(
                GuardrailRule.project_id == str(job.project_id), GuardrailRule.enabled.is_(True)
            )
        )
        .scalars()
        .all()
    )
    engine = GuardrailEngine()
    texts: list[str] = []
    if meta.get("text"):
        texts.append(str(meta["text"]))
    trace_id = job.trace_id or meta.get("trace_id")
    if trace_id:
        spans = list(db.execute(select(Span).where(Span.trace_id == str(trace_id))).scalars().all())
        for span in spans:
            attrs = span.attributes or {}
            for key in ("input", "output", "prompt", "response", "completion", "answer", "text"):
                if attrs.get(key):
                    texts.append(str(attrs[key]))
    if not texts and not trace_id and not meta.get("text"):
        raise PermanentJobError("NO_SCAN_INPUT", "security.analysis job requires text or trace_id")

    decisions = 0
    blocked = 0
    for text in texts:
        result = engine.scan(text, rules)
        db.add(
            GuardrailDecision(
                id=str(uuid.uuid4()),
                org_id=str(job.org_id),
                project_id=str(job.project_id),
                trace_id=str(trace_id) if trace_id else None,
                action_taken=result.action,
                score=result.score,
                input_hash=result.input_hash,
                matched_patterns=[f.to_dict() for f in result.findings],
                redacted_text=result.redacted_text,
                details={"source": "security.analysis", "finding_count": len(result.findings)},
            )
        )
        decisions += 1
        blocked += 1 if result.action == "block" else 0
    db.flush()
    return {"decisions_recorded": decisions, "blocked": blocked, "texts_scanned": len(texts)}


def _sync_compute_metrics(
    db: Session, project_id: str, window_minutes: int
) -> dict[str, float | None]:
    since = datetime.now(UTC) - timedelta(minutes=int(window_minutes))
    pid = str(project_id)
    decided = int(
        db.execute(
            select(func.count(EvalResult.id)).where(
                EvalResult.project_id == pid,
                EvalResult.passed.is_not(None),
                EvalResult.created_at >= since,
            )
        ).scalar_one()
        or 0
    )
    passed = int(
        db.execute(
            select(func.count(EvalResult.id)).where(
                EvalResult.project_id == pid,
                EvalResult.passed.is_(True),
                EvalResult.created_at >= since,
            )
        ).scalar_one()
        or 0
    )
    mean_score = db.execute(
        select(func.avg(EvalResult.score)).where(
            EvalResult.project_id == pid,
            EvalResult.score.is_not(None),
            EvalResult.created_at >= since,
        )
    ).scalar_one()
    grounding = db.execute(
        select(func.avg(EvalResult.score)).where(
            EvalResult.project_id == pid,
            EvalResult.score.is_not(None),
            EvalResult.evaluator_type.in_(["grounding", "faithfulness"]),
            EvalResult.created_at >= since,
        )
    ).scalar_one()
    gd_total = int(
        db.execute(
            select(func.count(GuardrailDecision.id)).where(
                GuardrailDecision.project_id == pid, GuardrailDecision.created_at >= since
            )
        ).scalar_one()
        or 0
    )
    gd_blocked = int(
        db.execute(
            select(func.count(GuardrailDecision.id)).where(
                GuardrailDecision.project_id == pid,
                GuardrailDecision.created_at >= since,
                GuardrailDecision.action_taken == "block",
            )
        ).scalar_one()
        or 0
    )
    t_total = int(
        db.execute(
            select(func.count(Trace.trace_id)).where(
                Trace.project_id == pid, Trace.created_at >= since
            )
        ).scalar_one()
        or 0
    )
    t_err = int(
        db.execute(
            select(func.count(Trace.trace_id)).where(
                Trace.project_id == pid, Trace.created_at >= since, Trace.status == "error"
            )
        ).scalar_one()
        or 0
    )
    failed_runs = int(
        db.execute(
            select(func.count(EvalRun.id)).where(
                EvalRun.project_id == pid, EvalRun.created_at >= since, EvalRun.status == "failed"
            )
        ).scalar_one()
        or 0
    )
    return {
        "eval_pass_rate": round(passed / decided, 6) if decided else None,
        "eval_mean_score": round(float(mean_score), 6) if mean_score is not None else None,
        "grounding_rate": round(float(grounding), 6) if grounding is not None else None,
        "guardrail_block_rate": round(gd_blocked / gd_total, 6) if gd_total else None,
        "guardrail_decisions": float(gd_total),
        "trace_error_rate": round(t_err / t_total, 6) if t_total else None,
        "failed_eval_runs": float(failed_runs),
    }


def _sync_evaluate_project_alerts(db: Session, project_id: str) -> dict[str, Any]:
    rules = list(
        db.execute(
            select(AlertRule).where(
                AlertRule.project_id == str(project_id), AlertRule.enabled.is_(True)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    fired = 0
    checked = []
    cache: dict[int, dict[str, float | None]] = {}
    for rule in rules:
        window = int(rule.window_minutes or 60)
        if window not in cache:
            cache[window] = _sync_compute_metrics(db, project_id, window)
        value = cache[window].get(rule.metric)
        open_exists = bool(
            db.execute(
                select(func.count(AlertIncident.id)).where(
                    AlertIncident.alert_rule_id == str(rule.id),
                    AlertIncident.status.in_(["firing", "acknowledged"]),
                )
            ).scalar_one()
        )
        last = db.execute(
            select(AlertIncident.fired_at)
            .where(AlertIncident.alert_rule_id == str(rule.id))
            .order_by(AlertIncident.fired_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        will_fire = should_fire(
            rule, value, open_incident_exists=open_exists, last_fired_at=last, now=now
        )
        breached = evaluate_condition(value, rule.operator, float(rule.threshold))
        checked.append(
            {
                "rule_id": str(rule.id),
                "metric": rule.metric,
                "value": value,
                "threshold": float(rule.threshold),
                "breached": breached,
                "fired": will_fire,
            }
        )
        if will_fire:
            inc = AlertIncident(
                id=str(uuid.uuid4()),
                alert_rule_id=str(rule.id),
                org_id=str(rule.org_id),
                project_id=str(project_id),
                status="firing",
                metric_value=float(value) if value is not None else None,
                threshold=float(rule.threshold),
                severity=rule.severity,
                payload={
                    "metric": rule.metric,
                    "operator": rule.operator,
                    "threshold": float(rule.threshold),
                    "value": value,
                    "channels": rule.channels,
                },
                fired_at=now,
            )
            try:
                import asyncio

                from app.services.notifications import (
                    NotificationPayload,
                    create_notification_service_from_settings,
                )

                notif_svc = create_notification_service_from_settings()
                notif_payload = NotificationPayload(
                    alert_id=inc.id,
                    alert_name=rule.name,
                    severity=rule.severity,
                    metric=rule.metric,
                    value=value,
                    threshold=float(rule.threshold),
                    operator=rule.operator,
                    project_id=str(project_id),
                    org_id=str(rule.org_id),
                    fired_at=now,
                    message=(
                        f"Alert '{rule.name}' fired: {rule.metric} "
                        f"{rule.operator} {rule.threshold} (current: {value})"
                    ),
                    details={"rule_id": str(rule.id), "window_minutes": window},
                )
                delivery = asyncio.run(
                    notif_svc.send_notification(
                        notif_payload, rule.channels or [{"type": "in_app"}]
                    )
                )
                inc.payload = {**dict(inc.payload or {}), "notification_delivery": delivery}
            except Exception as exc:
                inc.payload = {
                    **dict(inc.payload or {}),
                    "notification_delivery": {"all_succeeded": False, "error": str(exc)},
                }
            db.add(inc)
            fired += 1
    db.flush()
    return {"project_id": str(project_id), "checked": checked, "fired_count": fired}


def execute_alert_evaluation(db: Session, job: BackgroundJob) -> dict[str, Any]:
    return _sync_evaluate_project_alerts(db, str(job.project_id))


def execute_regression_compare(db: Session, job: BackgroundJob) -> dict[str, Any]:
    meta = job.job_metadata or {}
    baseline_id, candidate_id = meta.get("baseline_eval_run_id"), meta.get("candidate_eval_run_id")
    if not baseline_id or not candidate_id:
        raise PermanentJobError(
            "MISSING_COMPARISON_IDS", "regression.compare requires baseline/candidate eval run ids"
        )
    baseline = db.execute(
        select(EvalRun).where(EvalRun.id == str(baseline_id))
    ).scalar_one_or_none()
    candidate = db.execute(
        select(EvalRun).where(EvalRun.id == str(candidate_id))
    ).scalar_one_or_none()
    if baseline is None or candidate is None:
        raise PermanentJobError("EVAL_RUN_NOT_FOUND", "Baseline or candidate eval run not found")
    result = compare_aggregates(
        {"evaluators": baseline.aggregate_metrics or {}},
        {"evaluators": candidate.aggregate_metrics or {}},
        meta.get("thresholds"),
    )
    comp = RegressionComparison(
        id=str(uuid.uuid4()),
        org_id=str(job.org_id),
        project_id=str(job.project_id),
        baseline_eval_run_id=str(baseline_id),
        candidate_eval_run_id=str(candidate_id),
        baseline_experiment_run_id=meta.get("baseline_experiment_run_id"),
        candidate_experiment_run_id=meta.get("candidate_experiment_run_id"),
        verdict=result["verdict"],
        delta_metrics=result["delta_metrics"],
        regressions=result["regressions"],
        improvements=result["improvements"],
        thresholds=result["thresholds"],
    )
    db.add(comp)
    db.flush()
    return {
        "comparison_id": comp.id,
        "verdict": result["verdict"],
        "regressions": result["regressions"],
        "delta_metrics": result["delta_metrics"],
    }
