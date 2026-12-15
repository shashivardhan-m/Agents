"""Evaluation service: run creation, execution over datasets/traces, persistence."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.evaluation import aggregate_outcomes
from app.evaluation.core import EvalInput
from app.evaluation.registry import registry
from app.middleware import request_id_var
from app.models import (
    BackgroundJob,
    ClaimAssessment,
    DatasetItem,
    EvalResult,
    EvalRun,
    EvalRunStatus,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    Span,
    Trace,
)


def _str_contexts(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            txt = item.get("text") or item.get("content") or item.get("chunk")
            if txt:
                out.append(str(txt))
        elif item:
            out.append(str(item))
    return out


def _normalize_context_fields(
    raw_context_text: Any,
    raw_contexts: Any,
) -> tuple[str | None, list[str]]:
    """Coerce list-valued context attributes into contexts rather than context_text."""
    contexts_list = _str_contexts(raw_contexts)
    if isinstance(raw_context_text, (list, tuple)):
        contexts_list = contexts_list or _str_contexts(raw_context_text)
        return None, contexts_list
    if isinstance(raw_context_text, dict):
        txt = raw_context_text.get("text") or raw_context_text.get("content")
        return (str(txt) if txt is not None else str(raw_context_text)), contexts_list
    return (str(raw_context_text) if raw_context_text is not None else None), contexts_list


def input_from_dataset_item(item: DatasetItem) -> EvalInput:
    meta = dict(item.item_metadata or {})
    ctx_text, ctx_list = _normalize_context_fields(
        item.context_text or meta.get("context"),
        item.contexts or meta.get("contexts"),
    )
    return EvalInput(
        input_text=item.input_text or meta.get("input") or meta.get("question"),
        output_text=item.actual_output
        or meta.get("actual_output")
        or meta.get("output")
        or meta.get("answer"),
        expected_output=item.expected_output or meta.get("expected_output") or meta.get("expected"),
        context_text=ctx_text,
        contexts=ctx_list,
        dataset_item_id=str(item.id),
        metadata=meta,
    )


def input_from_payload(payload: dict[str, Any]) -> EvalInput:
    meta = dict(payload.get("metadata") or {})
    # allow completion criteria / tool calls at top level too
    for key in (
        "completion_criteria",
        "criteria",
        "tool_calls",
        "actual_tool_calls",
        "expected_tool_calls",
    ):
        if payload.get(key) is not None:
            meta[key] = payload.get(key)
    ctx_text, ctx_list = _normalize_context_fields(
        payload.get("context_text") or payload.get("context"),
        payload.get("contexts"),
    )
    return EvalInput(
        input_text=payload.get("input_text") or payload.get("input") or payload.get("question"),
        output_text=payload.get("output_text")
        or payload.get("output")
        or payload.get("actual_output")
        or payload.get("answer"),
        expected_output=payload.get("expected_output") or payload.get("expected"),
        context_text=ctx_text,
        contexts=ctx_list,
        trace_id=payload.get("trace_id"),
        span_id=payload.get("span_id"),
        metadata=meta,
    )


def _pick(attrs: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if attrs.get(k):
            return attrs.get(k)
    return None


def input_from_trace(trace: Trace, spans: list[Span]) -> EvalInput:
    meta_all: dict[str, Any] = dict(trace.trace_metadata or {})
    merged: dict[str, Any] = {}
    for span in spans:
        if isinstance(span.attributes, dict):
            merged.update(span.attributes)
    llm_spans = [
        s
        for s in spans
        if (s.span_type.value if hasattr(s.span_type, "value") else str(s.span_type)) == "llm"
    ]
    pooled = {**meta_all, **merged}
    output = _pick(
        pooled, ("output", "response", "completion", "actual_output", "answer", "output_text")
    )
    if output is None and llm_spans and isinstance(llm_spans[-1].attributes, dict):
        output = _pick(llm_spans[-1].attributes, ("output", "response", "completion", "answer"))
    contexts_raw = (
        pooled.get("contexts")
        or pooled.get("retrieved_contexts")
        or pooled.get("retrieval_contexts")
    )
    raw_in = _pick(pooled, ("input", "prompt", "question", "input_text"))
    raw_exp = _pick(pooled, ("expected_output", "expected", "reference"))
    ctx_text, ctx_list = _normalize_context_fields(
        _pick(pooled, ("context", "context_text", "evidence")),
        contexts_raw,
    )
    return EvalInput(
        input_text=str(raw_in) if raw_in is not None else None,
        output_text=str(output) if output is not None else None,
        expected_output=str(raw_exp) if raw_exp is not None else None,
        context_text=ctx_text,
        contexts=ctx_list,
        trace_id=trace.trace_id,
        metadata={
            k: pooled[k]
            for k in pooled
            if k
            in (
                "completion_criteria",
                "criteria",
                "tool_calls",
                "actual_tool_calls",
                "expected_tool_calls",
            )
        },
    )


def run_evaluators_on_inputs(
    inputs: list[EvalInput],
    evaluator_types: list[str],
    config: dict[str, Any] | None = None,
):
    """Pure execution shared by the async API service and the sync worker."""
    all_outcomes = []
    per_input = []
    for inp in inputs:
        outcomes = registry.run_many(evaluator_types, inp, config)
        per_input.append((inp, outcomes))
        all_outcomes.extend(outcomes)
    aggregate = aggregate_outcomes(all_outcomes)
    return per_input, aggregate


def canonical_item_hash(items: list[dict[str, Any]]) -> str:
    import json

    encoded = json.dumps(
        items, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class EvaluationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _dataset_inputs(self, dataset_version_id: str | None) -> list[EvalInput]:
        if not dataset_version_id:
            return []
        rows = (
            (
                await self.db.execute(
                    select(DatasetItem)
                    .where(DatasetItem.version_id == dataset_version_id)
                    .order_by(DatasetItem.created_at, DatasetItem.id)
                )
            )
            .scalars()
            .all()
        )
        return [input_from_dataset_item(i) for i in rows]

    async def _trace_input(self, project_id: str, trace_id: str | None) -> list[EvalInput]:
        if not trace_id:
            return []
        trace = (
            await self.db.execute(
                select(Trace).where(Trace.trace_id == trace_id, Trace.project_id == project_id)
            )
        ).scalar_one_or_none()
        if trace is None:
            raise NotFoundError("Trace not found in project")
        spans = (
            (
                await self.db.execute(
                    select(Span).where(Span.trace_id == trace_id).order_by(Span.start_time)
                )
            )
            .scalars()
            .all()
        )
        return [input_from_trace(trace, list(spans))]

    async def collect_inputs(
        self,
        *,
        project_id: str,
        dataset_version_id: str | None,
        trace_id: str | None,
        inline_inputs: list[EvalInput] | None = None,
    ) -> list[EvalInput]:
        if inline_inputs:
            return inline_inputs
        inputs: list[EvalInput] = []
        inputs.extend(await self._dataset_inputs(dataset_version_id))
        inputs.extend(await self._trace_input(project_id, trace_id))
        return inputs

    async def create_eval_run(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str | None,
        dataset_version_id: str | None,
        trace_id: str | None,
        evaluator_types: list[str],
        config: dict[str, Any] | None,
        experiment_id: str | None = None,
        inline_inputs: list[EvalInput] | None = None,
        execution_mode: str = "queued",
        queue_job: bool = True,
    ) -> EvalRun:
        # validate evaluator names up-front
        for name_ in evaluator_types:
            registry.get(name_)
        run = EvalRun(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            dataset_version_id=dataset_version_id,
            trace_id=trace_id,
            experiment_id=experiment_id,
            evaluator_types=list(evaluator_types),
            config=config or {},
            status=EvalRunStatus.QUEUED.value,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(run)
        await self.db.flush()

        if execution_mode == "inline":
            inputs = await self.collect_inputs(
                project_id=str(project_id),
                dataset_version_id=dataset_version_id,
                trace_id=trace_id,
                inline_inputs=inline_inputs,
            )
            run.started_at = datetime.now(UTC)
            if inline_inputs and not (dataset_version_id or trace_id):
                # stateless preview inputs are not persisted as a dataset; still persist results
                pass
            await self._persist_execution(run, inputs)
            run.status = EvalRunStatus.SUCCEEDED.value
            run.completed_at = datetime.now(UTC)
            await self.db.flush()
            return run

        if not queue_job:
            return run

        # queued: durable BackgroundJob + OutboxEvent in the same transaction
        job_id = str(uuid.uuid4())
        req_id = request_id_var.get()
        self.db.add(
            BackgroundJob(
                id=job_id,
                org_id=str(org_id),
                project_id=str(project_id),
                trace_id=trace_id,
                job_type="eval.run",
                status=JobStatus.PENDING,
                idempotency_key=f"eval.run:{run.id}",
                correlation_id=req_id,
                job_metadata={
                    "eval_run_id": str(run.id),
                    "project_id": str(project_id),
                    "dataset_version_id": dataset_version_id,
                    "trace_id": trace_id,
                    "evaluator_types": list(evaluator_types),
                },
            )
        )
        self.db.add(
            OutboxEvent(
                id=str(uuid.uuid4()),
                job_id=job_id,
                task_name="app.workers.tasks.eval_run_job",
                payload={
                    "job_id": job_id,
                    "eval_run_id": str(run.id),
                    "trace_id": trace_id,
                    "project_id": str(project_id),
                    "org_id": str(org_id),
                    "correlation_id": req_id,
                },
                status=OutboxStatus.PENDING,
            )
        )
        run.job_id = job_id
        await self.db.flush()
        return run

    async def _persist_execution(self, run: EvalRun, inputs: list[EvalInput]) -> dict[str, Any]:
        per_input, aggregate = run_evaluators_on_inputs(
            inputs, list(run.evaluator_types or []), run.config or {}
        )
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
                self.db.add(result)
                await self.db.flush()
                for claim in outcome.claims:
                    self.db.add(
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
        run.summary = aggregate.get("overall")
        if not inputs:
            run.error_code = "NO_INPUTS"
            run.sanitized_error = (
                "No dataset items or trace inputs were available for this evaluation run."
            )
        return aggregate
