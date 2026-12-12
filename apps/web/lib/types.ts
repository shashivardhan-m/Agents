export type Role = 'owner' | 'admin' | 'developer' | 'viewer';
export type Environment = 'development' | 'staging' | 'production';
export type TraceStatus = 'created' | 'started' | 'ended' | 'error';
export type SpanType = 'llm' | 'agent' | 'tool' | 'retrieval' | 'embedding' | 'chain' | 'custom';
export type TraceProvenance =
  | 'live_provider'
  | 'deterministic_fixture'
  | 'failure_demo'
  | 'user_submitted';

export interface User {
  id: string;
  email: string;
  name: string | null;
  status: 'active' | 'suspended' | 'deleted';
  created_at: string;
  updated_at: string;
}

export interface OrganizationSummary {
  id: string;
  name: string;
  slug: string;
  role: Role;
  status: 'active' | 'pending' | 'inactive';
  created_at: string;
}

export interface Project {
  id: string;
  org_id: string;
  name: string;
  description: string | null;
  environment: Environment;
  created_at: string;
  updated_at: string;
}

export interface ApiKey {
  id: string;
  project_id: string;
  key_prefix: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
}

export interface ApiKeyCreated extends ApiKey {
  full_key: string;
}

export interface TraceSummary {
  trace_id: string;
  project_id: string;
  name: string | null;
  status: TraceStatus;
  start_time: string;
  end_time: string | null;
  duration_ms: number | null;
  environment: Environment;
  provenance?: TraceProvenance;
  metadata: Record<string, unknown> | null;
  created_at: string;
  span_count: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cost_by_currency: Record<string, number>;
  models: string[];
  providers: string[];
}

export interface PaginationMeta {
  total: number;
  page: number;
  page_size: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface TraceListResponse {
  data: TraceSummary[];
  meta: PaginationMeta;
}

export interface SpanNode {
  span_id: string;
  parent_span_id: string | null;
  span_name: string;
  span_type: SpanType;
  status: TraceStatus;
  start_time: string;
  end_time: string | null;
  duration_ms: number | null;
  provider: string | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  estimated_cost: number | null;
  currency: string;
  time_to_first_token_ms?: number | null;
  is_streaming?: boolean | null;
  finish_reason?: string | null;
  provider_request_id?: string | null;
  usage_source?: string | null;
  pricing_version?: string | null;
  error_type: string | null;
  sanitized_error: string | null;
  attributes: Record<string, unknown> | null;
  children: SpanNode[];
}

export interface TraceTree {
  trace_id: string;
  project_id: string;
  name: string | null;
  status: TraceStatus;
  start_time: string;
  end_time: string | null;
  duration_ms: number | null;
  environment: Environment;
  provenance?: TraceProvenance;
  metadata: Record<string, unknown> | null;
  created_at: string;
  span_count: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cost_by_currency: Record<string, number>;
  sanitized_error: string | null;
  spans: SpanNode[];
}

export interface ProjectMetrics {
  total_traces: number;
  successful_executions: number;
  failed_executions: number;
  in_progress_executions: number;
  success_rate: number;
  failure_rate: number;
  avg_duration_ms: number;
  p50_duration_ms: number;
  p95_duration_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
  cost_by_currency: Record<string, number>;
  known_cost_spans: number;
  unknown_cost_spans: number;
  model_distribution: Record<string, number>;
  provider_distribution?: Record<string, number>;
  avg_ttft_ms?: number | null;
  p95_ttft_ms?: number | null;
  streaming_spans?: number;
  tool_error_spans?: number;
  provider_error_spans?: number;
  provenance_breakdown?: Record<string, number>;
  available_models: string[];
  available_providers: string[];
  recent_failed_executions: TraceSummary[];
}

export interface VolumeBucketPoint {
  date: string;
  count: number;
  errors: number;
}

export interface VolumeResponse {
  bucket: 'hour' | 'day';
  data: VolumeBucketPoint[];
}

export type JobStatus =
  | 'pending'
  | 'dispatched'
  | 'running'
  | 'retry_scheduled'
  | 'succeeded'
  | 'failed'
  | 'dead_lettered'
  | 'cancelled';

export interface JobAttempt {
  id: string;
  attempt_number: number;
  status: string;
  worker_id: string | null;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  error_code: string | null;
  sanitized_error: string | null;
}

export interface BackgroundJob {
  id: string;
  org_id: string;
  project_id: string;
  trace_id: string | null;
  job_type: string;
  status: JobStatus;
  attempt_count: number;
  max_attempts: number;
  created_at: string;
  available_at: string;
  started_at: string | null;
  completed_at: string | null;
  lease_expires_at: string | null;
  last_error_code: string | null;
  sanitized_error: string | null;
  correlation_id: string | null;
  version: number;
  result_summary: Record<string, unknown> | null;
}

export interface BackgroundJobDetail extends BackgroundJob {
  attempts: JobAttempt[];
}

export interface BackgroundJobListResponse {
  data: BackgroundJob[];
  meta: PaginationMeta;
  status_counts: Record<string, number>;
}

export interface ProjectOperationsStatus {
  project_id: string;
  ingestion_health: string;
  backlog_counts: Record<string, number>;
  pending_outbox_count: number;
  processed_trace_count: number;
  failed_trace_count: number;
  dead_letter_count: number;
  last_processed_at: string | null;
  trace_retention_days: number;
  audit_retention_days: number;
  recent_failures: BackgroundJob[];
  rate_limit_enabled: boolean;
  rate_limiter_backend: string;
}

export interface AuditLogEntry {
  id: string;
  org_id: string | null;
  project_id: string | null;
  actor_type: string;
  actor_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: string;
  request_id: string | null;
  timestamp: string;
  sanitized_metadata: Record<string, unknown> | null;
}

export interface AuditLogListResponse {
  data: AuditLogEntry[];
  meta: PaginationMeta;
}

export interface UserSessionItem {
  id: string;
  ip_address: string | null;
  user_agent: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  revoked_at: string | null;
  revoked_reason: string | null;
  is_current: boolean;
}

// ---- Phase 2: evaluation engine, datasets, experiments, prompts, guardrails, alerts ----

export interface EvaluatorCatalogItem {
  name: string;
  description: string;
  requires: string[];
  category: string;
}

export interface ClaimAssessment {
  claim_text: string;
  claim_index: number;
  support_status: 'supported' | 'unsupported' | 'contradicted' | string;
  support_score?: number | null;
  nli_label?: string | null;
  nli_scores?: Record<string, number> | null;
  evidence_texts?: string[] | null;
  rationale?: string | null;
}

export interface EvalResultPreview {
  evaluator_type: string;
  score: number | null;
  passed: boolean | null;
  verdict: string;
  rationale: string;
  evidence: Record<string, unknown>;
  metrics: Record<string, unknown>;
  claims: ClaimAssessment[];
}

export interface EvalPreviewResponse {
  results: EvalResultPreview[];
  aggregate: Record<string, unknown>;
}

export interface EvalRun {
  id: string;
  org_id: string;
  project_id: string;
  name?: string | null;
  dataset_version_id?: string | null;
  trace_id?: string | null;
  experiment_id?: string | null;
  evaluator_types: string[];
  config?: Record<string, unknown> | null;
  status: string;
  job_id?: string | null;
  aggregate_metrics?: Record<string, unknown> | null;
  summary?: Record<string, unknown> | null;
  error_code?: string | null;
  sanitized_error?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
  created_by?: string | null;
}

export interface EvalResult extends EvalResultPreview {
  id: string;
  eval_run_id: string;
  project_id: string;
  dataset_item_id?: string | null;
  trace_id?: string | null;
  span_id?: string | null;
  created_at: string;
}

export interface EvalRunDetail extends EvalRun {
  results: EvalResult[];
  claims: ClaimAssessment[];
}

export interface EvalRunListResponse {
  data: EvalRun[];
  meta: PaginationMeta;
}

export interface Dataset {
  id: string;
  org_id: string;
  project_id: string;
  name: string;
  description?: string | null;
  kind: string;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface DatasetVersion {
  id: string;
  dataset_id: string;
  version: number;
  status: string;
  item_count: number;
  content_hash?: string | null;
  created_by?: string | null;
  created_at: string;
}

export interface DatasetItem {
  id: string;
  dataset_id: string;
  version_id: string;
  external_id?: string | null;
  input_text?: string | null;
  expected_output?: string | null;
  actual_output?: string | null;
  context_text?: string | null;
  contexts?: unknown[] | null;
  tags?: unknown[] | null;
  metadata?: Record<string, unknown> | null;
  created_at: string;
}

export interface DatasetVersionDetail extends DatasetVersion {
  items: DatasetItem[];
}

export interface PromptTemplate {
  id: string;
  org_id: string;
  project_id: string;
  name: string;
  description?: string | null;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PromptVersion {
  id: string;
  prompt_id: string;
  version: number;
  template_text: string;
  variables?: unknown[] | null;
  model_params?: Record<string, unknown> | null;
  changelog?: string | null;
  content_hash?: string | null;
  is_active: boolean;
  created_by?: string | null;
  created_at: string;
}

export interface Experiment {
  id: string;
  org_id: string;
  project_id: string;
  name: string;
  description?: string | null;
  experiment_type: string;
  prompt_version_id?: string | null;
  dataset_version_id?: string | null;
  baseline_experiment_run_id?: string | null;
  config?: Record<string, unknown> | null;
  status: string;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExperimentRun {
  id: string;
  experiment_id: string;
  project_id: string;
  eval_run_id?: string | null;
  dataset_version_id?: string | null;
  variant_name: string;
  model?: string | null;
  prompt_version_id?: string | null;
  status: string;
  metrics?: Record<string, unknown> | null;
  comparison?: Record<string, unknown> | null;
  created_by?: string | null;
  created_at: string;
  completed_at?: string | null;
}

export interface RegressionComparison {
  id: string;
  org_id: string;
  project_id: string;
  baseline_eval_run_id: string;
  candidate_eval_run_id: string;
  baseline_experiment_run_id?: string | null;
  candidate_experiment_run_id?: string | null;
  verdict: string;
  delta_metrics?: Record<string, unknown> | null;
  regressions?: unknown[] | null;
  improvements?: unknown[] | null;
  thresholds?: Record<string, unknown> | null;
  created_at: string;
}

export type GuardrailAction = 'allow' | 'warn' | 'block' | 'redact';

export interface GuardrailRule {
  id: string;
  org_id: string;
  project_id: string;
  name: string;
  kind: string;
  action: GuardrailAction;
  severity: string;
  config?: Record<string, unknown> | null;
  enabled: boolean;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface GuardrailFinding {
  rule_id: string | null;
  rule_name: string | null;
  kind: string;
  pattern: string;
  severity: string;
  action: string;
  excerpt_redacted?: string | null;
}

export interface GuardrailScanResult {
  action: GuardrailAction;
  score: number;
  blocked: boolean;
  allowed: boolean;
  findings: GuardrailFinding[];
  redacted_text?: string | null;
  input_hash: string;
  decision_id?: string | null;
}

export interface GuardrailDecision {
  id: string;
  org_id: string;
  project_id: string;
  rule_id?: string | null;
  trace_id?: string | null;
  action_taken: string;
  score?: number | null;
  input_hash?: string | null;
  matched_patterns?: unknown[] | null;
  redacted_text?: string | null;
  details?: Record<string, unknown> | null;
  created_at: string;
}

export interface AlertRule {
  id: string;
  org_id: string;
  project_id: string;
  name: string;
  metric: string;
  operator: string;
  threshold: number;
  window_minutes: number;
  severity: string;
  channels?: unknown[] | null;
  cooldown_minutes: number;
  enabled: boolean;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AlertIncident {
  id: string;
  alert_rule_id: string;
  org_id: string;
  project_id: string;
  status: string;
  metric_value?: number | null;
  threshold?: number | null;
  severity: string;
  payload?: Record<string, unknown> | null;
  fired_at: string;
  acked_at?: string | null;
  acked_by?: string | null;
  resolved_at?: string | null;
  created_at: string;
}

export interface AlertRuleCheck {
  rule_id: string;
  name: string;
  metric: string;
  operator: string;
  threshold: number;
  value: number | null;
  breached: boolean;
  fired: boolean;
  window_minutes: number;
}

export interface AlertEvaluateResponse {
  checked: AlertRuleCheck[];
  fired_count: number;
  fired: AlertIncident[];
  metrics_by_window: Record<string, Record<string, number | null>>;
}
