"""Job state machine rules, error classifications, and Phase 2+ extension registry."""

from __future__ import annotations

from dataclasses import dataclass

from app.models import JobStatus

VALID_JOB_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING: frozenset({JobStatus.DISPATCHED, JobStatus.RUNNING, JobStatus.CANCELLED}),
    JobStatus.DISPATCHED: frozenset(
        {JobStatus.RUNNING, JobStatus.RETRY_SCHEDULED, JobStatus.DEAD_LETTERED, JobStatus.CANCELLED}
    ),
    JobStatus.RUNNING: frozenset(
        {JobStatus.SUCCEEDED, JobStatus.RETRY_SCHEDULED, JobStatus.FAILED, JobStatus.DEAD_LETTERED}
    ),
    JobStatus.RETRY_SCHEDULED: frozenset(
        {
            JobStatus.PENDING,
            JobStatus.DISPATCHED,
            JobStatus.RUNNING,
            JobStatus.DEAD_LETTERED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.DEAD_LETTERED: frozenset({JobStatus.PENDING, JobStatus.CANCELLED}),
    JobStatus.FAILED: frozenset({JobStatus.PENDING, JobStatus.CANCELLED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}

REPLAYABLE_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.DEAD_LETTERED, JobStatus.FAILED}
)


def assert_valid_transition(current: JobStatus, target: JobStatus) -> None:
    """Ensure job state transition adheres to the documented state machine."""
    allowed = VALID_JOB_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise ValueError(f"Invalid job transition from {current.value} to {target.value}")


class PermanentJobError(Exception):
    """Non-retryable job failure that moves directly to DEAD_LETTERED."""

    def __init__(self, error_code: str, message: str):
        self.error_code = error_code[:64]
        self.message = message
        super().__init__(message)


class TransientJobError(Exception):
    """Retryable failure scheduled with bounded exponential backoff + jitter."""

    def __init__(self, error_code: str, message: str):
        self.error_code = error_code[:64]
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class JobTypeSpec:
    job_type: str
    task_name: str
    phase: str
    implemented: bool
    description: str


JOB_TYPE_REGISTRY: dict[str, JobTypeSpec] = {
    "trace.process": JobTypeSpec(
        job_type="trace.process",
        task_name="app.workers.tasks.process_trace_job",
        phase="1C",
        implemented=True,
        description=(
            "Validate spans/tokens and update TraceProcessingSummary & ProjectOperationalSummary"
        ),
    ),
    "project.aggregate": JobTypeSpec(
        job_type="project.aggregate",
        task_name="app.workers.tasks.aggregate_project_summary_job",
        phase="1C",
        implemented=True,
        description=(
            "Recompute authoritative ProjectOperationalSummary rollup from persisted records"
        ),
    ),
    "maintenance.recover": JobTypeSpec(
        job_type="maintenance.recover",
        task_name="app.workers.tasks.recover_abandoned_jobs",
        phase="1C",
        implemented=True,
        description="Recover expired worker leases and due retry_scheduled jobs",
    ),
    "maintenance.retention": JobTypeSpec(
        job_type="maintenance.retention",
        task_name="app.workers.tasks.run_retention_maintenance",
        phase="1C",
        implemented=True,
        description="Enforce documented retention window cleanup in bounded batches",
    ),
    # Phase 2: AI evaluation engine, experiments, guardrails, alerting (implemented)
    "eval.run": JobTypeSpec(
        job_type="eval.run",
        task_name="app.workers.tasks.eval_run_job",
        phase="2",
        implemented=True,
        description="Run registered evaluators over a dataset version or trace",
    ),
    "eval.hallucination": JobTypeSpec(
        job_type="eval.hallucination",
        task_name="app.workers.tasks.eval_run_job",
        phase="2",
        implemented=True,
        description="Claim-level grounding / faithfulness / NLI evaluation for a trace or eval run",
    ),
    "eval.retrieval": JobTypeSpec(
        job_type="eval.retrieval",
        task_name="app.workers.tasks.eval_run_job",
        phase="2",
        implemented=True,
        description="RAG retrieval metrics: context precision/recall and answer relevance",
    ),
    "eval.task_completion": JobTypeSpec(
        job_type="eval.task_completion",
        task_name="app.workers.tasks.eval_run_job",
        phase="2",
        implemented=True,
        description="Task completion, exact-match and tool-call evaluation",
    ),
    "security.analysis": JobTypeSpec(
        job_type="security.analysis",
        task_name="app.workers.tasks.security_analysis_job",
        phase="2",
        implemented=True,
        description="Guardrail scan of trace text / supplied text with durable decisions",
    ),
    "experiment.run": JobTypeSpec(
        job_type="experiment.run",
        task_name="app.workers.tasks.experiment_run_job",
        phase="2",
        implemented=True,
        description="Execute the linked evaluation run for an experiment variant + regression sync",
    ),
    "alert.evaluate": JobTypeSpec(
        job_type="alert.evaluate",
        task_name="app.workers.tasks.alert_evaluate_job",
        phase="2",
        implemented=True,
        description="Evaluate enabled alert rules for a project and fire deduped incidents",
    ),
    "regression.compare": JobTypeSpec(
        job_type="regression.compare",
        task_name="app.workers.tasks.regression_compare_job",
        phase="2",
        implemented=True,
        description="Compare baseline vs candidate eval aggregates; persist verdict",
    ),
}


def resolve_task_name(job_type: str) -> str:
    spec = JOB_TYPE_REGISTRY.get(job_type)
    if spec is not None:
        return spec.task_name
    return "app.workers.tasks.future_extension_job"


def compute_backoff_seconds(attempt_number: int, *, base: float = 2.0, cap: float = 300.0) -> float:
    """Compute bounded exponential backoff with deterministic jitter window."""
    import random

    exponent = min(cap, base * (2 ** max(0, attempt_number - 1)))
    jitter = random.uniform(0.0, min(5.0, exponent * 0.25))
    return min(cap, exponent + jitter)
