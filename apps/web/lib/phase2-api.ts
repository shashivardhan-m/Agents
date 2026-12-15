import { apiRequest, proxyPath } from '@/lib/api-client';
import type {
  AlertEvaluateResponse,
  AlertIncident,
  AlertRule,
  Dataset,
  DatasetVersion,
  DatasetVersionDetail,
  EvalPreviewResponse,
  EvalRun,
  EvalRunDetail,
  EvalRunListResponse,
  EvaluatorCatalogItem,
  Experiment,
  ExperimentRun,
  GuardrailDecision,
  GuardrailRule,
  GuardrailScanResult,
  PromptTemplate,
  PromptVersion,
  RegressionComparison,
} from '@/lib/types';

function p(projectId: string, suffix: string): string {
  return proxyPath(`projects/${projectId}/${suffix}`);
}

function post<T>(projectId: string, suffix: string, body: unknown): Promise<T> {
  return apiRequest<T>(p(projectId, suffix), { method: 'POST', body: JSON.stringify(body) });
}

// Evaluations
export const listEvaluators = (projectId: string) =>
  apiRequest<EvaluatorCatalogItem[]>(p(projectId, 'evaluations/evaluators'));

export interface EvalPreviewPayload {
  input_text?: string | null;
  output_text?: string | null;
  expected_output?: string | null;
  context_text?: string | null;
  contexts?: string[];
  trace_id?: string | null;
  evaluator_types: string[];
  config?: Record<string, unknown> | null;
  metadata?: Record<string, unknown> | null;
}

export const previewEvaluation = (projectId: string, body: EvalPreviewPayload) =>
  post<EvalPreviewResponse>(projectId, 'evaluations/preview', body);

export interface CreateEvalRunPayload {
  name?: string | null;
  dataset_version_id?: string | null;
  trace_id?: string | null;
  evaluator_types: string[];
  config?: Record<string, unknown> | null;
  execution_mode?: 'queued' | 'inline';
}

export const createEvalRun = (projectId: string, body: CreateEvalRunPayload) =>
  post<EvalRun>(projectId, 'evaluations/runs', body);

export const listEvalRuns = (projectId: string) =>
  apiRequest<EvalRunListResponse>(p(projectId, 'evaluations/runs?limit=50&offset=0'));

export const getEvalRun = (projectId: string, runId: string) =>
  apiRequest<EvalRunDetail>(p(projectId, `evaluations/runs/${runId}`));

// Datasets
export const listDatasets = (projectId: string) =>
  apiRequest<{ data: Dataset[]; meta: unknown }>(p(projectId, 'datasets?limit=100&offset=0'));

export const createDataset = (projectId: string, body: { name: string; description?: string | null; kind?: string }) =>
  post<Dataset>(projectId, 'datasets', { kind: 'evaluation', ...body });

export const deleteDataset = (projectId: string, datasetId: string) =>
  apiRequest<void>(p(projectId, `datasets/${datasetId}`), { method: 'DELETE' });

export const listDatasetVersions = (projectId: string, datasetId: string) =>
  apiRequest<DatasetVersion[]>(p(projectId, `datasets/${datasetId}/versions`));

export const createDatasetVersion = (
  projectId: string,
  datasetId: string,
  body: { items: Record<string, unknown>[]; status?: string },
) => post<DatasetVersion>(projectId, `datasets/${datasetId}/versions`, body);

export const getDatasetVersion = (projectId: string, datasetId: string, versionId: string) =>
  apiRequest<DatasetVersionDetail>(p(projectId, `datasets/${datasetId}/versions/${versionId}?limit=100&offset=0`));

// Experiments & regression
export const listExperiments = (projectId: string) =>
  apiRequest<Experiment[]>(p(projectId, 'experiments'));

export const createExperiment = (
  projectId: string,
  body: { name: string; description?: string | null; experiment_type?: string; dataset_version_id?: string | null; prompt_version_id?: string | null; config?: Record<string, unknown> | null },
) => post<Experiment>(projectId, 'experiments', { experiment_type: 'prompt', ...body });

export const listExperimentRuns = (projectId: string, experimentId: string) =>
  apiRequest<ExperimentRun[]>(p(projectId, `experiments/${experimentId}/runs`));

export interface CreateExperimentRunPayload {
  variant_name: string;
  model?: string | null;
  prompt_version_id?: string | null;
  dataset_version_id?: string | null;
  evaluator_types: string[];
  config?: Record<string, unknown> | null;
  baseline_experiment_run_id?: string | null;
  execution_mode?: 'queued' | 'inline';
}

export const createExperimentRun = (projectId: string, experimentId: string, body: CreateExperimentRunPayload) =>
  post<ExperimentRun>(projectId, `experiments/${experimentId}/runs`, body);

export const cancelExperimentRun = (projectId: string, experimentId: string, runId: string) =>
  post<ExperimentRun>(projectId, `experiments/${experimentId}/runs/${runId}/cancel`, {});

export const listRegressions = (projectId: string) =>
  apiRequest<RegressionComparison[]>(p(projectId, 'experiments/regressions'));

export const compareRegression = (
  projectId: string,
  body: { baseline_eval_run_id: string; candidate_eval_run_id: string; thresholds?: Record<string, unknown> | null },
) => post<RegressionComparison>(projectId, 'experiments/regressions/compare', body);

// Prompts
export const listPrompts = (projectId: string) =>
  apiRequest<PromptTemplate[]>(p(projectId, 'prompts'));

export const createPrompt = (
  projectId: string,
  body: { name: string; description?: string | null; template_text: string; changelog?: string | null },
) => post<PromptTemplate>(projectId, 'prompts', body);

export const listPromptVersions = (projectId: string, promptId: string) =>
  apiRequest<PromptVersion[]>(p(projectId, `prompts/${promptId}/versions`));

export const addPromptVersion = (
  projectId: string,
  promptId: string,
  body: { template_text: string; changelog?: string | null; activate?: boolean },
) => post<PromptVersion>(projectId, `prompts/${promptId}/versions`, body);

export const activatePromptVersion = (projectId: string, promptId: string, versionId: string) =>
  post<PromptVersion>(projectId, `prompts/${promptId}/versions/${versionId}/activate`, {});

export const renderPromptVersion = (projectId: string, promptId: string, versionId: string, variables: Record<string, unknown>) =>
  post<{ rendered: string; variables_used: string[] }>(
    projectId,
    `prompts/${promptId}/versions/${versionId}/render`,
    { variables },
  );

// Guardrails
export const listGuardrailRules = (projectId: string) =>
  apiRequest<GuardrailRule[]>(p(projectId, 'guardrails/rules'));

export const createGuardrailRule = (
  projectId: string,
  body: { name: string; kind: string; action: string; severity?: string; config?: Record<string, unknown> | null; enabled?: boolean },
) => post<GuardrailRule>(projectId, 'guardrails/rules', { severity: 'high', enabled: true, ...body });

export const updateGuardrailRule = (projectId: string, ruleId: string, body: Record<string, unknown>) =>
  apiRequest<GuardrailRule>(p(projectId, `guardrails/rules/${ruleId}`), {
    method: 'PATCH',
    body: JSON.stringify(body),
  });

export const deleteGuardrailRule = (projectId: string, ruleId: string) =>
  apiRequest<void>(p(projectId, `guardrails/rules/${ruleId}`), { method: 'DELETE' });

export const scanGuardrail = (projectId: string, body: { text: string; trace_id?: string | null; record?: boolean }) =>
  post<GuardrailScanResult>(projectId, 'guardrails/scan', body);

export const listGuardrailDecisions = (projectId: string) =>
  apiRequest<GuardrailDecision[]>(p(projectId, 'guardrails/decisions?limit=50&offset=0'));

// Alerts
export const listAlertRules = (projectId: string) =>
  apiRequest<AlertRule[]>(p(projectId, 'alerts/rules'));

export interface CreateAlertRulePayload {
  name: string;
  metric: string;
  operator?: string;
  threshold: number;
  window_minutes?: number;
  severity?: string;
  cooldown_minutes?: number;
  enabled?: boolean;
}

export const createAlertRule = (projectId: string, body: CreateAlertRulePayload) =>
  post<AlertRule>(projectId, 'alerts/rules', { operator: 'lt', window_minutes: 60, severity: 'high', cooldown_minutes: 60, enabled: true, ...body });

export const updateAlertRule = (projectId: string, ruleId: string, body: Record<string, unknown>) =>
  apiRequest<AlertRule>(p(projectId, `alerts/rules/${ruleId}`), {
    method: 'PATCH',
    body: JSON.stringify(body),
  });

export const deleteAlertRule = (projectId: string, ruleId: string) =>
  apiRequest<void>(p(projectId, `alerts/rules/${ruleId}`), { method: 'DELETE' });

export const evaluateAlerts = (projectId: string) =>
  post<AlertEvaluateResponse>(projectId, 'alerts/evaluate', {});

export const listAlertIncidents = (projectId: string) =>
  apiRequest<AlertIncident[]>(p(projectId, 'alerts/incidents?limit=100&offset=0'));

export const acknowledgeIncident = (projectId: string, incidentId: string) =>
  post<AlertIncident>(projectId, `alerts/incidents/${incidentId}/acknowledge`, {});

export const resolveIncident = (projectId: string, incidentId: string) =>
  post<AlertIncident>(projectId, `alerts/incidents/${incidentId}/resolve`, {});
