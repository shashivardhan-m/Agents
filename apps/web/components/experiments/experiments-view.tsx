'use client';

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FlaskConical, GitCompareArrows, Play, Plus } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError } from '@/lib/api-client';
import { formatTimestamp } from '@/lib/format';
import { compareRegression, createExperiment, createExperimentRun, listEvaluators, listExperimentRuns, listExperiments, listRegressions } from '@/lib/phase2-api';
import { useWorkspace } from '@/lib/workspace-context';

export function ExperimentsView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, orgsLoading, projectsLoading } = useWorkspace();
  const projectId = activeProject?.id ?? '';

  const [expName, setExpName] = useState('');
  const [datasetVersionId, setDatasetVersionId] = useState('');
  const [selectedExperimentId, setSelectedExperimentId] = useState<string | null>(null);
  const [variantName, setVariantName] = useState('candidate-v2');
  const [baselineRunId, setBaselineRunId] = useState('');
  const [evaluators, setEvaluators] = useState<string[]>(['grounding', 'task_completion', 'context_precision']);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [cmpBaseline, setCmpBaseline] = useState('');
  const [cmpCandidate, setCmpCandidate] = useState('');

  const experimentsQuery = useQuery({ queryKey: ['experiments', projectId], enabled: Boolean(projectId), queryFn: () => listExperiments(projectId) });
  const catalogQuery = useQuery({ queryKey: ['evaluators-x', projectId], enabled: Boolean(projectId), queryFn: () => listEvaluators(projectId) });
  const runsQuery = useQuery({
    queryKey: ['experiment-runs', projectId, selectedExperimentId],
    enabled: Boolean(projectId && selectedExperimentId),
    queryFn: () => listExperimentRuns(projectId, selectedExperimentId!),
  });
  const regressionsQuery = useQuery({ queryKey: ['regressions', projectId], enabled: Boolean(projectId), queryFn: () => listRegressions(projectId) });

  if (orgsLoading || projectsLoading) return <LoadingPanel rows={4} />;
  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return <EmptyStatePanel icon={<FlaskConical className="h-8 w-8" />} title="No active project" description="Select or create a project to run experiments and regression tests." />;
  }

  const experiments = experimentsQuery.data ?? [];
  const runs = runsQuery.data ?? [];
  const regressions = regressionsQuery.data ?? [];
  const catalog = catalogQuery.data ?? [];

  const toggle = (name: string) => setEvaluators((p) => (p.includes(name) ? p.filter((n) => n !== name) : [...p, name]));

  const handleCreateExp = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    try {
      const exp = await createExperiment(projectId, { name: expName.trim(), dataset_version_id: datasetVersionId.trim() || null });
      setExpName(''); setSelectedExperimentId(exp.id);
      setNotice(`Experiment “${exp.name}” created.`);
      await queryClient.invalidateQueries({ queryKey: ['experiments', projectId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to create experiment'); }
  };

  const handleCreateRun = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    if (!selectedExperimentId) { setError('Select an experiment first'); return; }
    try {
      const run = await createExperimentRun(projectId, selectedExperimentId, {
        variant_name: variantName.trim(),
        dataset_version_id: datasetVersionId.trim() || null,
        baseline_experiment_run_id: baselineRunId.trim() || null,
        evaluator_types: evaluators,
        execution_mode: 'inline',
      });
      setNotice(`Variant “${run.variant_name}” finished (${run.status}).${run.comparison ? ` Regression verdict: ${String((run.comparison as Record<string, unknown>).verdict ?? '')}` : ''}`);
      await queryClient.invalidateQueries({ queryKey: ['experiment-runs', projectId, selectedExperimentId] });
      await queryClient.invalidateQueries({ queryKey: ['regressions', projectId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Failed to create experiment run'); }
  };

  const handleCompare = async (e: React.FormEvent) => {
    e.preventDefault(); setError(null); setNotice(null);
    try {
      const comp = await compareRegression(projectId, { baseline_eval_run_id: cmpBaseline.trim(), candidate_eval_run_id: cmpCandidate.trim() });
      setNotice(`Comparison verdict: ${comp.verdict} (${(comp.regressions ?? []).length} regressions).`);
      await queryClient.invalidateQueries({ queryKey: ['regressions', projectId] });
    } catch (err) { setError(err instanceof ApiError ? err.message : 'Comparison failed'); }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Experiments &amp; Regression</h1>
        <p className="text-sm text-muted-foreground">Run prompt/model variants over a dataset version and compare each candidate against a baseline. A mean-score drop beyond threshold is a regression.</p>
      </div>
      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {notice ? <p className="text-xs text-emerald-600 dark:text-emerald-400">{notice}</p> : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle className="text-sm">Create experiment</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleCreateExp} className="space-y-3">
              <div><Label htmlFor="exp-name">Name</Label><Input id="exp-name" required value={expName} onChange={(e) => setExpName(e.target.value)} placeholder="rag-prompt-v2" /></div>
              <div><Label htmlFor="exp-ds">Default dataset version ID (optional)</Label><Input id="exp-ds" value={datasetVersionId} onChange={(e) => setDatasetVersionId(e.target.value)} placeholder="from Datasets page" /></div>
              <Button type="submit" size="sm" disabled={!canWrite}><Plus className="mr-1 h-3.5 w-3.5" /> Create experiment</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader><CardTitle className="text-sm">Run variant (inline)</CardTitle><CardDescription>Evaluators for this run:</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap gap-2">
              {catalog.map((ev) => (
                <label key={ev.name} className="flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
                  <input type="checkbox" checked={evaluators.includes(ev.name)} onChange={() => toggle(ev.name)} /> {ev.name}
                </label>
              ))}
            </div>
            <form onSubmit={handleCreateRun} className="space-y-3">
              <div><Label htmlFor="run-variant">Variant name</Label><Input id="run-variant" required value={variantName} onChange={(e) => setVariantName(e.target.value)} /></div>
              <div><Label htmlFor="run-baseline">Baseline experiment-run ID (optional, for regression)</Label><Input id="run-baseline" value={baselineRunId} onChange={(e) => setBaselineRunId(e.target.value)} /></div>
              <Button type="submit" size="sm" disabled={!canWrite || !selectedExperimentId || evaluators.length === 0}><Play className="mr-1 h-3.5 w-3.5" /> Run variant</Button>
              {!selectedExperimentId ? <span className="ml-2 text-xs text-muted-foreground">Select an experiment below first.</span> : null}
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-sm">Experiments &amp; runs</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {experimentsQuery.isLoading ? <LoadingPanel rows={3} /> : null}
          {experimentsQuery.isError ? <ErrorStatePanel message={(experimentsQuery.error as Error).message} /> : null}
          {!experimentsQuery.isLoading && experiments.length === 0 ? <EmptyStatePanel title="No experiments yet" description="Create an experiment, then run variants against a dataset version." /> : null}
          <div className="space-y-1.5">
            {experiments.map((exp) => (
              <button key={exp.id} type="button" onClick={() => setSelectedExperimentId(exp.id)} className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-xs ${selectedExperimentId === exp.id ? 'border-primary bg-accent' : ''}`}>
                <span className="font-medium">{exp.name} <Badge variant="secondary">{exp.experiment_type}</Badge></span>
                <span className="flex items-center gap-2"><span className="text-muted-foreground">{formatTimestamp(exp.created_at)}</span><Badge variant={exp.status === 'completed' ? 'success' : 'secondary'}>{exp.status}</Badge></span>
              </button>
            ))}
          </div>
          {selectedExperimentId ? (
            <div className="space-y-1.5">
              <p className="text-xs font-semibold">Runs (experiment-run ID is used as regression baseline)</p>
              {runsQuery.isLoading ? <LoadingPanel rows={2} /> : runs.length === 0 ? <p className="text-xs text-muted-foreground">No runs yet.</p> : null}
              {runs.map((run) => (
                <div key={run.id} className="rounded-md border px-3 py-2 text-xs">
                  <div className="flex items-center justify-between">
                    <span><span className="font-medium">{run.variant_name}</span> <span className="font-mono text-muted-foreground">{run.id}</span></span>
                    <Badge variant={run.status === 'succeeded' ? 'success' : run.status === 'failed' ? 'destructive' : 'warning'}>{run.status}</Badge>
                  </div>
                  {run.comparison ? <p className="mt-1 text-muted-foreground">Regression vs baseline: {String((run.comparison as Record<string, unknown>).verdict ?? '—')}</p> : null}
                  {run.metrics ? <p className="mt-0.5 text-muted-foreground">Metrics: {JSON.stringify(run.metrics).slice(0, 220)}</p> : null}
                </div>
              ))}
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-sm">Manual regression comparison</CardTitle><CardDescription>Compare any two completed eval runs (IDs from the Evaluations page).</CardDescription></CardHeader>
        <CardContent className="space-y-4">
          <form onSubmit={handleCompare} className="grid gap-3 md:grid-cols-3">
            <div><Label htmlFor="cmp-base">Baseline eval-run ID</Label><Input id="cmp-base" required value={cmpBaseline} onChange={(e) => setCmpBaseline(e.target.value)} /></div>
            <div><Label htmlFor="cmp-cand">Candidate eval-run ID</Label><Input id="cmp-cand" required value={cmpCandidate} onChange={(e) => setCmpCandidate(e.target.value)} /></div>
            <div className="flex items-end"><Button type="submit" size="sm" disabled={!canWrite}><GitCompareArrows className="mr-1 h-3.5 w-3.5" /> Compare</Button></div>
          </form>
          <div className="space-y-1.5">
            <p className="text-xs font-semibold">Recent comparisons</p>
            {regressionsQuery.isLoading ? <LoadingPanel rows={2} /> : regressions.length === 0 ? <p className="text-xs text-muted-foreground">No comparisons yet.</p> : null}
            {regressions.map((c) => (
              <div key={c.id} className="flex items-center justify-between rounded-md border px-3 py-2 text-xs">
                <span>{c.baseline_eval_run_id.slice(0, 8)}… → {c.candidate_eval_run_id.slice(0, 8)}… · {formatTimestamp(c.created_at)}</span>
                <Badge variant={c.verdict === 'pass' ? 'success' : c.verdict === 'regression' ? 'destructive' : 'warning'}>{c.verdict}</Badge>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
