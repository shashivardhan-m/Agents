"""Pydantic schemas for API request/response validation."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, EmailStr, Field, field_validator


class AccountStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DELETED = "deleted"


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    PENDING = "pending"
    INACTIVE = "inactive"


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    DEVELOPER = "developer"
    VIEWER = "viewer"


class TraceStatus(StrEnum):
    CREATED = "created"
    STARTED = "started"
    ENDED = "ended"
    ERROR = "error"


class SpanType(StrEnum):
    LLM = "llm"
    AGENT = "agent"
    TOOL = "tool"
    RETRIEVAL = "retrieval"
    EMBEDDING = "embedding"
    CHAIN = "chain"
    CUSTOM = "custom"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class TraceProvenance(StrEnum):
    LIVE_PROVIDER = "live_provider"
    DETERMINISTIC_FIXTURE = "deterministic_fixture"
    FAILURE_DEMO = "failure_demo"
    USER_SUBMITTED = "user_submitted"


# Authentication Schemas


class RegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=255)

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = Field(default="bearer")
    expires_in: int
    refresh_expires_in: int | None = None
    session_id: uuid.UUID | None = None


class RefreshTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str | None = Field(default=None, min_length=16, max_length=512)


class UserSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    is_current: bool = False


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str | None = None
    status: AccountStatus
    created_at: datetime
    updated_at: datetime


# Organization Schemas


class CreateOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=3, max_length=255, pattern=r"^[a-z0-9-]+$")


class UpdateOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=3, max_length=255, pattern=r"^[a-z0-9-]+$")


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime


class OrganizationMembershipResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    org_id: uuid.UUID
    role: Role
    status: MembershipStatus
    created_at: datetime


class AddMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Role = Role.DEVELOPER


class UpdateMemberRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class OrganizationMemberDetailResponse(BaseModel):
    user_id: uuid.UUID
    org_id: uuid.UUID
    email: str
    name: str | None = None
    role: Role
    status: MembershipStatus
    created_at: datetime

    user_id: uuid.UUID
    org_id: uuid.UUID
    role: Role
    status: MembershipStatus
    created_at: datetime


# Project Schemas


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    environment: Environment = Field(default=Environment.DEVELOPMENT)
    org_id: uuid.UUID | None = None


class UpdateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    environment: Environment | None = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    description: str | None = None
    environment: Environment
    created_at: datetime
    updated_at: datetime


# API Key Schemas


class CreateApiKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)


class ApiKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    key_prefix: str
    name: str
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None


class ApiKeyCreationResponse(BaseModel):
    """Response when creating a new API key - includes the full key only once."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    key_prefix: str
    full_key: str  # Only shown once at creation
    name: str
    created_at: datetime


class RevokeApiKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


# Span Schemas (for trace ingestion)


class SpanBase(BaseModel):
    span_name: str = Field(min_length=1, max_length=255)
    span_type: SpanType
    start_time: datetime
    attributes: dict[str, Any] | None = None


class SpanCreate(BaseModel):
    span_id: str
    trace_id: str | None = None
    span_name: str = Field(min_length=1, max_length=255)
    span_type: SpanType
    status: TraceStatus = Field(default=TraceStatus.CREATED)
    parent_span_id: str | None = None
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = Field(default=None, ge=0)
    provider: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=100)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    estimated_cost: float | None = Field(default=None, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    time_to_first_token_ms: float | None = Field(default=None, ge=0)
    is_streaming: bool | None = None
    finish_reason: str | None = Field(default=None, max_length=64)
    provider_request_id: str | None = Field(default=None, max_length=128)
    usage_source: str | None = Field(default=None, max_length=32)
    pricing_version: str | None = Field(default=None, max_length=64)
    error_type: str | None = Field(default=None, max_length=255)
    sanitized_error: str | None = Field(default=None)
    attributes: dict[str, Any] | None = None


class SpanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    span_id: str
    trace_id: str
    parent_span_id: str | None = None
    span_name: str
    span_type: SpanType
    status: TraceStatus
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost: float | None = None
    currency: str = "USD"
    time_to_first_token_ms: float | None = None
    is_streaming: bool | None = None
    finish_reason: str | None = None
    provider_request_id: str | None = None
    usage_source: str | None = None
    pricing_version: str | None = None
    error_type: str | None = None
    sanitized_error: str | None = None
    attributes: dict[str, Any] | None = None


# Trace Schemas


class TraceBase(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    start_time: datetime
    metadata: dict[str, Any] | None = None


class TraceCreate(BaseModel):
    trace_id: str
    name: str | None = Field(default=None, max_length=255)
    status: TraceStatus = Field(default=TraceStatus.CREATED)
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = Field(default=None, ge=0)
    environment: Environment = Field(default=Environment.DEVELOPMENT)
    provenance: TraceProvenance = Field(default=TraceProvenance.USER_SUBMITTED)
    metadata: dict[str, Any] | None = None
    created_at: datetime | None = None
    spans: list[SpanCreate] = Field(default_factory=list)


class TraceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    trace_id: str
    project_id: uuid.UUID
    name: str | None = None
    status: TraceStatus
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = None
    environment: Environment
    provenance: TraceProvenance = TraceProvenance.USER_SUBMITTED
    metadata: dict[str, Any] | None = None
    created_at: datetime
    span_count: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_by_currency: dict[str, float] = Field(default_factory=dict)
    models: list[str] = Field(default_factory=list)
    providers: list[str] = Field(default_factory=list)


class TraceTreeResponse(BaseModel):
    """Response with nested span hierarchy."""

    model_config = ConfigDict(from_attributes=True)

    trace_id: str
    project_id: uuid.UUID
    name: str | None = None
    status: TraceStatus
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = None
    environment: Environment
    provenance: TraceProvenance = TraceProvenance.USER_SUBMITTED
    metadata: dict[str, Any] | None = None
    created_at: datetime
    span_count: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_by_currency: dict[str, float] = Field(default_factory=dict)
    sanitized_error: str | None = None
    spans: list["SpanTreeResponse"]


class SpanTreeResponse(BaseModel):
    """Response for nested span in trace tree."""

    span_id: str
    parent_span_id: str | None = None
    span_name: str
    span_type: SpanType
    status: TraceStatus
    start_time: datetime
    end_time: datetime | None = None
    duration_ms: float | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost: float | None = None
    currency: str = "USD"
    time_to_first_token_ms: float | None = None
    is_streaming: bool | None = None
    finish_reason: str | None = None
    provider_request_id: str | None = None
    usage_source: str | None = None
    pricing_version: str | None = None
    error_type: str | None = None
    sanitized_error: str | None = None
    attributes: dict[str, Any] | None = None
    children: list["SpanTreeResponse"] = []


TraceTreeResponse.model_rebuild()


# Pagination Schemas


class PaginationMeta(BaseModel):
    total: int
    page: int
    page_size: int
    has_next: bool
    has_prev: bool


class TraceListResponse(BaseModel):
    data: list[TraceResponse]
    meta: PaginationMeta


# Analytics Schemas


class TraceMetricsResponse(BaseModel):
    total_traces: int
    successful_executions: int
    failed_executions: int
    in_progress_executions: int
    success_rate: float = 0.0
    failure_rate: float = 0.0
    avg_duration_ms: float
    p50_duration_ms: float
    p95_duration_ms: float
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    cost_by_currency: dict[str, float] = Field(default_factory=dict)
    known_cost_spans: int = 0
    unknown_cost_spans: int = 0
    model_distribution: dict[str, int]
    provider_distribution: dict[str, int] = Field(default_factory=dict)
    available_models: list[str] = Field(default_factory=list)
    available_providers: list[str] = Field(default_factory=list)
    avg_ttft_ms: float | None = None
    p95_ttft_ms: float | None = None
    streaming_spans: int = 0
    tool_error_spans: int = 0
    provider_error_spans: int = 0
    provenance_breakdown: dict[str, int] = Field(default_factory=dict)
    recent_failed_executions: list[TraceResponse] = Field(default_factory=list)


# Error Schemas


class ErrorResponse(BaseModel):
    detail: str
    request_id: str | None = None


class ValidationErrorResponse(BaseModel):
    detail: list[dict[str, Any]]


# Batch Ingestion Schema


class BatchTraceOutcomeStatus(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"
    RETRYABLE = "retryable"


class BatchTraceItemResult(BaseModel):
    """Per-trace outcome for batch trace ingestion."""

    index: int
    trace_id: str | None = None
    status: BatchTraceOutcomeStatus
    http_status: int
    detail: str | None = None


class BatchTraceIngestionResponse(BaseModel):
    """Response body for batch trace ingestion with explicit per-trace outcomes."""

    accepted: int
    duplicates: int
    rejected: int
    retryable: int
    results: list[BatchTraceItemResult]


class BatchTraceIngestionRequest(BaseModel):
    """Request body for batch trace ingestion."""

    model_config = ConfigDict(extra="forbid")

    traces: list[dict[str, Any]] = Field(min_length=1, max_length=500)


# Phase 1C Operational Jobs, Replay, Retention, and Audit Log Schemas


class JobStatusEnum(StrEnum):
    PENDING = "pending"
    DISPATCHED = "dispatched"
    RUNNING = "running"
    RETRY_SCHEDULED = "retry_scheduled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD_LETTERED = "dead_lettered"
    CANCELLED = "cancelled"


class JobAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    attempt_number: int
    status: str
    worker_id: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: float | None = None
    error_code: str | None = None
    sanitized_error: str | None = None


class BackgroundJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    trace_id: str | None = None
    job_type: str
    status: JobStatusEnum
    attempt_count: int
    max_attempts: int
    created_at: datetime
    available_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    lease_expires_at: datetime | None = None
    last_error_code: str | None = None
    sanitized_error: str | None = None
    correlation_id: str | None = None
    version: int
    result_summary: dict[str, Any] | None = None


class BackgroundJobDetailResponse(BackgroundJobResponse):
    attempts: list[JobAttemptResponse] = Field(default_factory=list)


class BackgroundJobListResponse(BaseModel):
    data: list[BackgroundJobResponse]
    meta: PaginationMeta
    status_counts: dict[str, int] = Field(default_factory=dict)


class JobReplayResponse(BaseModel):
    job_id: uuid.UUID
    status: JobStatusEnum
    message: str


class RetentionConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_retention_days: int = Field(ge=1, le=3650)
    audit_retention_days: int = Field(ge=30, le=3650)


class ProjectOperationsStatusResponse(BaseModel):
    project_id: uuid.UUID
    ingestion_health: str
    backlog_counts: dict[str, int]
    pending_outbox_count: int
    processed_trace_count: int
    failed_trace_count: int
    dead_letter_count: int
    last_processed_at: datetime | None = None
    trace_retention_days: int
    audit_retention_days: int
    recent_failures: list[BackgroundJobResponse] = Field(default_factory=list)
    rate_limit_enabled: bool
    rate_limiter_backend: str


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    actor_type: str
    actor_id: uuid.UUID | None = None
    action: str
    resource_type: str
    resource_id: uuid.UUID | None = None
    outcome: str
    request_id: str | None = None
    timestamp: datetime
    sanitized_metadata: dict[str, Any] | None = None


class AuditLogListResponse(BaseModel):
    data: list[AuditLogResponse]
    meta: PaginationMeta


# ---------------------------------------------------------------------------
# Phase 2: evaluation engine, datasets, experiments, prompts, guardrails, alerts
# ---------------------------------------------------------------------------


class EvaluatorCatalogItem(BaseModel):
    name: str
    description: str
    requires: list[str] = Field(default_factory=list)
    category: str


class ClaimAssessmentResponse(BaseModel):
    claim_text: str
    claim_index: int
    support_status: str
    support_score: float | None = None
    nli_label: str | None = None
    nli_scores: dict[str, Any] | None = None
    evidence_texts: list[str] | None = None
    rationale: str | None = None


class EvalResultPreview(BaseModel):
    evaluator_type: str
    score: float | None = None
    passed: bool | None = None
    verdict: str
    rationale: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    claims: list[ClaimAssessmentResponse] = Field(default_factory=list)


class EvalPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_text: str | None = Field(default=None, max_length=20000)
    output_text: str | None = Field(default=None, max_length=20000)
    expected_output: str | None = Field(default=None, max_length=20000)
    context_text: str | None = Field(default=None, max_length=50000)
    contexts: list[str] = Field(default_factory=list, max_length=100)
    trace_id: str | None = None
    evaluator_types: list[str] = Field(min_length=1, max_length=20)
    config: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None


class EvalPreviewResponse(BaseModel):
    results: list[EvalResultPreview]
    aggregate: dict[str, Any] = Field(default_factory=dict)


class CreateEvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    dataset_version_id: uuid.UUID | None = None
    trace_id: str | None = Field(default=None, max_length=36)
    evaluator_types: list[str] = Field(min_length=1, max_length=20)
    config: dict[str, Any] | None = None
    execution_mode: str = Field(default="queued", pattern=r"^(queued|inline)$")


class EvalRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str | None = None
    dataset_version_id: uuid.UUID | None = None
    trace_id: str | None = None
    experiment_id: uuid.UUID | None = None
    evaluator_types: list[str] = Field(default_factory=list)
    config: dict[str, Any] | None = None
    status: str
    job_id: uuid.UUID | str | None = None
    aggregate_metrics: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    error_code: str | None = None
    sanitized_error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    created_by: uuid.UUID | str | None = None


class EvalResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    eval_run_id: uuid.UUID
    project_id: uuid.UUID
    dataset_item_id: uuid.UUID | str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    evaluator_type: str
    score: float | None = None
    passed: bool | None = None
    verdict: str | None = None
    rationale: str | None = None
    evidence: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None
    created_at: datetime


class EvalRunDetailResponse(EvalRunResponse):
    results: list[EvalResultResponse] = Field(default_factory=list)
    claims: list[ClaimAssessmentResponse] = Field(default_factory=list)


class EvalRunListResponse(BaseModel):
    data: list[EvalRunResponse]
    meta: PaginationMeta


# Datasets


class DatasetItemInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    external_id: str | None = Field(default=None, max_length=255)
    input_text: str | None = None
    expected_output: str | None = None
    actual_output: str | None = None
    context_text: str | None = None
    contexts: list[Any] | None = None
    tags: list[str] | None = None
    metadata: dict[str, Any] | None = None


class CreateDatasetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    kind: str = Field(default="evaluation", max_length=32)


class CreateDatasetVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DatasetItemInput] = Field(min_length=1, max_length=5000)
    status: str = Field(default="ready", pattern=r"^(draft|ready|archived)$")


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    kind: str
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    updated_at: datetime


class DatasetVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    dataset_id: uuid.UUID
    version: int
    status: str
    item_count: int
    content_hash: str | None = None
    created_by: uuid.UUID | str | None = None
    created_at: datetime


class DatasetItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    dataset_id: uuid.UUID
    version_id: uuid.UUID
    external_id: str | None = None
    input_text: str | None = None
    expected_output: str | None = None
    actual_output: str | None = None
    context_text: str | None = None
    contexts: list[Any] | None = None
    tags: list[Any] | None = None
    metadata: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("item_metadata", "metadata"),
    )
    created_at: datetime


class DatasetVersionDetailResponse(DatasetVersionResponse):
    items: list[DatasetItemResponse] = Field(default_factory=list)


class DatasetListResponse(BaseModel):
    data: list[DatasetResponse]
    meta: PaginationMeta


# Prompts


class CreatePromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    template_text: str = Field(min_length=1, max_length=50000)
    model_params: dict[str, Any] | None = None
    changelog: str | None = None


class AddPromptVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_text: str = Field(min_length=1, max_length=50000)
    model_params: dict[str, Any] | None = None
    changelog: str | None = None
    activate: bool = False


class PromptTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    updated_at: datetime


class PromptVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    prompt_id: uuid.UUID
    version: int
    template_text: str
    variables: list[Any] | None = None
    model_params: dict[str, Any] | None = None
    changelog: str | None = None
    content_hash: str | None = None
    is_active: bool = False
    created_by: uuid.UUID | str | None = None
    created_at: datetime


class RenderPromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variables: dict[str, Any] = Field(default_factory=dict)


class RenderPromptResponse(BaseModel):
    rendered: str
    variables_used: list[str] = Field(default_factory=list)


# Experiments & regression


class CreateExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    experiment_type: str = Field(default="prompt", max_length=64)
    prompt_version_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    baseline_experiment_run_id: uuid.UUID | None = None
    config: dict[str, Any] | None = None


class ExperimentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    experiment_type: str
    prompt_version_id: uuid.UUID | str | None = None
    dataset_version_id: uuid.UUID | str | None = None
    baseline_experiment_run_id: uuid.UUID | str | None = None
    config: dict[str, Any] | None = None
    status: str
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    updated_at: datetime


class CreateExperimentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant_name: str = Field(min_length=1, max_length=255)
    model: str | None = Field(default=None, max_length=128)
    prompt_version_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    evaluator_types: list[str] = Field(min_length=1, max_length=20)
    config: dict[str, Any] | None = None
    baseline_experiment_run_id: uuid.UUID | None = None
    execution_mode: str = Field(default="queued", pattern=r"^(queued|inline)$")


class ExperimentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    experiment_id: uuid.UUID
    project_id: uuid.UUID
    eval_run_id: uuid.UUID | str | None = None
    dataset_version_id: uuid.UUID | str | None = None
    variant_name: str
    model: str | None = None
    prompt_version_id: uuid.UUID | str | None = None
    status: str
    metrics: dict[str, Any] | None = None
    comparison: dict[str, Any] | None = None
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    completed_at: datetime | None = None


class RegressionCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_eval_run_id: uuid.UUID
    candidate_eval_run_id: uuid.UUID
    baseline_experiment_run_id: uuid.UUID | None = None
    candidate_experiment_run_id: uuid.UUID | None = None
    thresholds: dict[str, Any] | None = None


class RegressionComparisonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    baseline_eval_run_id: uuid.UUID
    candidate_eval_run_id: uuid.UUID
    baseline_experiment_run_id: uuid.UUID | str | None = None
    candidate_experiment_run_id: uuid.UUID | str | None = None
    verdict: str
    delta_metrics: dict[str, Any] | None = None
    regressions: list[Any] | None = None
    improvements: list[Any] | None = None
    thresholds: dict[str, Any] | None = None
    created_by: uuid.UUID | str | None = None
    created_at: datetime


# Guardrails


class CreateGuardrailRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    kind: str = Field(max_length=64)
    action: str = Field(default="block", max_length=32)
    severity: str = Field(default="high", pattern=r"^(low|medium|high|critical)$")
    config: dict[str, Any] | None = None
    enabled: bool = True


class UpdateGuardrailRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    kind: str | None = Field(default=None, max_length=64)
    action: str | None = Field(default=None, max_length=32)
    severity: str | None = Field(default=None, pattern=r"^(low|medium|high|critical)$")
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class GuardrailRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: str
    action: str
    severity: str
    config: dict[str, Any] | None = None
    enabled: bool
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    updated_at: datetime


class GuardrailScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=100000)
    trace_id: str | None = Field(default=None, max_length=36)
    record: bool = True


class GuardrailFindingResponse(BaseModel):
    rule_id: str | None = None
    rule_name: str | None = None
    kind: str
    pattern: str
    severity: str
    action: str
    excerpt_redacted: str | None = None


class GuardrailScanResponse(BaseModel):
    action: str
    score: float
    blocked: bool
    allowed: bool
    findings: list[GuardrailFindingResponse] = Field(default_factory=list)
    redacted_text: str | None = None
    input_hash: str
    decision_id: uuid.UUID | str | None = None


class GuardrailDecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    rule_id: uuid.UUID | str | None = None
    trace_id: str | None = None
    action_taken: str
    score: float | None = None
    input_hash: str | None = None
    matched_patterns: list[Any] | None = None
    redacted_text: str | None = None
    details: dict[str, Any] | None = None
    created_at: datetime


# Alerts


class CreateAlertRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    metric: str = Field(max_length=64)
    operator: str = Field(default="lt", pattern=r"^(lt|lte|gt|gte|eq|ne)$")
    threshold: float
    window_minutes: int = Field(default=60, ge=1, le=10080)
    severity: str = Field(default="high", pattern=r"^(low|medium|high|critical)$")
    channels: list[Any] | None = None
    cooldown_minutes: int = Field(default=60, ge=0, le=10080)
    enabled: bool = True


class UpdateAlertRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    metric: str | None = Field(default=None, max_length=64)
    operator: str | None = Field(default=None, pattern=r"^(lt|lte|gt|gte|eq|ne)$")
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=10080)
    severity: str | None = Field(default=None, pattern=r"^(low|medium|high|critical)$")
    channels: list[Any] | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=10080)
    enabled: bool | None = None


class AlertRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    metric: str
    operator: str
    threshold: float
    window_minutes: int
    severity: str
    channels: list[Any] | None = None
    cooldown_minutes: int
    enabled: bool
    created_by: uuid.UUID | str | None = None
    created_at: datetime
    updated_at: datetime


class AlertIncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    alert_rule_id: uuid.UUID
    org_id: uuid.UUID
    project_id: uuid.UUID
    status: str
    metric_value: float | None = None
    threshold: float | None = None
    severity: str
    payload: dict[str, Any] | None = None
    fired_at: datetime
    acked_at: datetime | None = None
    acked_by: uuid.UUID | str | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class AlertRuleCheckResponse(BaseModel):
    rule_id: str
    name: str
    metric: str
    operator: str
    threshold: float
    value: float | None = None
    breached: bool
    fired: bool
    window_minutes: int


class AlertEvaluateResponse(BaseModel):
    checked: list[AlertRuleCheckResponse] = Field(default_factory=list)
    fired_count: int
    fired: list[AlertIncidentResponse] = Field(default_factory=list)
    metrics_by_window: dict[str, Any] = Field(default_factory=dict)
