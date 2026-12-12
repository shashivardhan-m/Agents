'use client';

import { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ClipboardCheck, Play, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError } from '@/lib/api-client';
import { formatPercent, formatTimestamp } from '@/lib/format';
import { createEvalRun, getEvalRun, listEvaluators, listEvalRuns, previewEvaluation } from '@/lib/phase2-api';
import type { EvalResultPreview } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

function verdictVariant(passed: boolean | null, verdict: string) {
  if (passed === true || verdict === 'pass') return 'success' as const;
  if (passed === false || verdict === 'fail') return 'destructive' as const;
  return 'warning' as const;
}

function fmtScore(v: number | null | undefined): string {
  return v == null ? '—' : v.toFixed(3);
}

export function EvaluationsView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canWrite, orgsLoading, projectsLoading } = useWorkspace();
  const projectId = activeProject?.id ?? '';

  const [selected, setSelected] = useState<string[]>(['grounding', 'faithfulness', 'context_precision', 'task_completion']);
  const [inputText, setInputText] = useState('What is the capital of France?');
  const [outputText, setOutputText] = useState('The capital of France is Paris.');
  const [expectedOutput, setExpectedOutput] = useState('The capital of France is Paris.');
  const [contextText, setContextText] = useState('Paris is the capital of France. France is a country in Europe.');
  const [previewResults, setPreviewResults] = useState<EvalResultPreview[] | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);

  const [runDatasetVersionId, setRunDatasetVersionId] = useState('');
  const [runTraceId, setRunTraceId] = useState('');
  const [runMode, setRunMode] = useState<'inline' | 'queued'>('inline');
  const [runError, setRunError] = useState<string | null>(null);
  const [runNotice, setRunNotice] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const catalogQuery = useQuery({
    queryKey: ['evaluators', projectId],
    enabled: Boolean(projectId),
    queryFn: () => listEvaluators(projectId),
  });

  const runsQuery = useQuery({
    queryKey: ['eval-runs', projectId],
    enabled: Boolean(projectId),
    refetchInterval: (q) => {
      const data = q.state.data;
      const active = data?.data?.some((r) => r.status === 'queued' || r.status === 'running');
      return active ? 3000 : false;
    },
    queryFn: () => listEvalRuns(projectId),
  });

  const runDetailQuery = useQuery({
    queryKey: ['eval-run-detail', projectId, selectedRunId],
    enabled: Boolean(projectId && selectedRunId),
    queryFn: () => getEvalRun(projectId, selectedRunId!),
  });

  const runs = useMemo(() => runsQuery.data?.data ?? [], [runsQuery.data]);
  const catalog = catalogQuery.data ?? [];

  if (orgsLoading || projectsLoading) return <LoadingPanel rows={5} />;
  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        icon={<ClipboardCheck className="h-8 w-8" />}
        title="No active project"
        description="Select or create a project to run AI evaluations."
      />
    );
  }

  const toggleEvaluator = (name: string) =>
    setSelected((prev) => (prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name]));

  const handlePreview = async () => {
    setPreviewBusy(true);
    setPreviewError(null);
    try {
      const res = await previewEvaluation(projectId, {
        input_text: inputText || null,
        output_text: outputText || null,
        expected_output: expectedOutput || null,
        context_text: contextText || null,
        evaluator_types: selected,
      });
      setPreviewResults(res.results);
    } catch (err) {
      setPreviewError(err instanceof ApiError ? err.message : 'Preview failed');
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleCreateRun = async (e: React.FormEvent) => {
    e.preventDefault();
    setRunError(null);
    setRunNotice(null);
    try {
      const run = await createEvalRun(projectId, {
        dataset_version_id: runDatasetVersionId.trim() || null,
        trace_id: runTraceId.trim() || null,
        evaluator_types: selected,
        execution_mode: runMode,
      });
      setRunNotice(runMode === 'inline' ? `Run ${run.id.slice(0, 8)}… finished (${run.status}).` : `Run ${run.id.slice(0, 8)}… queued — poll for results.`);
      setSelectedRunId(run.id);
      await queryClient.invalidateQueries({ queryKey: ['eval-runs', projectId] });
    } catch (err) {
      setRunError(err instanceof ApiError ? err.message : 'Failed to create evaluation run');
    }
  };

  const detail = runDetailQuery.data;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">AI Evaluations</h1>
        <p className="text-sm text-muted-foreground">
          Claim-level grounding (NLI), faithfulness, RAG metrics and task completion over datasets or traces.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">Evaluator registry</CardTitle>
          <CardDescription>Select evaluators used by preview and persisted runs.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          {catalogQuery.isLoading ? <LoadingPanel rows={2} /> : null}
          {catalogQuery.isError ? <ErrorStatePanel message={(catalogQuery.error as Error).message} /> : null}
          <div className="flex flex-wrap gap-2">
            {catalog.map((ev) => (
              <label key={ev.name} className="flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs">
                <input type="checkbox" checked={selected.includes(ev.name)} onChange={() => toggleEvaluator(ev.name)} />
                <span className="font-medium">{ev.name}</span>
                <span className="text-muted-foreground">({ev.category})</span>
              </label>
            ))}
          </div>
          <p className="text-[11px] text-muted-foreground">
            {catalog.map((ev) => `${ev.name}: ${ev.description} Requires: ${ev.requires.join(', ')}`).join(' | ')}
          </p>
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Stateless preview</CardTitle>
            <CardDescription>Runs the selected evaluators immediately on the text below; nothing is persisted.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div><Label htmlFor="ev-input">Input / question</Label><textarea id="ev-input" className="mt-1 w-full rounded-md border bg-background p-2 text-sm" rows={2} value={inputText} onChange={(e) => setInputText(e.target.value)} /></div>
            <div><Label htmlFor="ev-output">Output / answer</Label><textarea id="ev-output" className="mt-1 w-full rounded-md border bg-background p-2 text-sm" rows={3} value={outputText} onChange={(e) => setOutputText(e.target.value)} /></div>
            <div><Label htmlFor="ev-expected">Expected output</Label><textarea id="ev-expected" className="mt-1 w-full rounded-md border bg-background p-2 text-sm" rows={2} value={expectedOutput} onChange={(e) => setExpectedOutput(e.target.value)} /></div>
            <div><Label htmlFor="ev-context">Evidence / retrieved context</Label><textarea id="ev-context" className="mt-1 w-full rounded-md border bg-background p-2 text-sm" rows={3} value={contextText} onChange={(e) => setContextText(e.target.value)} /></div>
            {previewError ? <p className="text-xs text-destructive">{previewError}</p> : null}
            <Button type="button" size="sm" onClick={handlePreview} disabled={previewBusy || selected.length === 0}>
              <Play className="mr-1 h-3.5 w-3.5" /> {previewBusy ? 'Running…' : 'Run preview'}
            </Button>
            {previewResults ? (
              <div className="space-y-2">
                {previewResults.map((r) => (
                  <div key={r.evaluator_type} className="rounded-md border p-2.5 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-medium">{r.evaluator_type}</span>
                      <span className="flex items-center gap-2">
                        <span>score {fmtScore(r.score)}</span>
                        <Badge variant={verdictVariant(r.passed, r.verdict)}>{r.verdict}</Badge>
                      </span>
                    </div>
                    <p className="mt-1 text-muted-foreground">{r.rationale}</p>
                    {r.claims.length > 0 ? (
                      <ul className="mt-1.5 space-y-1">
                        {r.claims.map((c) => (
                          <li key={`${c.claim_index}-${c.claim_text}`} className="flex items-start justify-between gap-2">
                            <span>“{c.claim_text}”</span>
                            <Badge variant={c.support_status === 'supported' ? 'success' : c.support_status === 'contradicted' ? 'destructive' : 'warning'}>{c.support_status}</Badge>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Persisted evaluation run</CardTitle>
            <CardDescription>Evaluate a dataset version or a stored trace. Inline runs finish now; queued runs go through the background worker.</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreateRun} className="space-y-3">
              <div><Label htmlFor="run-ds">Dataset version ID</Label><Input id="run-ds" value={runDatasetVersionId} onChange={(e) => setRunDatasetVersionId(e.target.value)} placeholder="xxxxxxxx-…" /></div>
              <div><Label htmlFor="run-trace">Trace ID (optional)</Label><Input id="run-trace" value={runTraceId} onChange={(e) => setRunTraceId(e.target.value)} placeholder="trace uuid" /></div>
              <div>
                <Label htmlFor="run-mode">Execution mode</Label>
                <select id="run-mode" className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={runMode} onChange={(e) => setRunMode(e.target.value as 'inline' | 'queued')}>
                  <option value="inline">Run now (inline)</option>
                  <option value="queued">Queue background job</option>
                </select>
              </div>
              {runError ? <p className="text-xs text-destructive">{runError}</p> : null}
              {runNotice ? <p className="text-xs text-emerald-600 dark:text-emerald-400">{runNotice}</p> : null}
              <Button type="submit" size="sm" disabled={!canWrite || selected.length === 0}><Play className="mr-1 h-3.5 w-3.5" /> Create run</Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle className="text-sm">Evaluation runs</CardTitle>
            <CardDescription>Select a run to inspect per-item results and claim assessments.</CardDescription>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={() => runsQuery.refetch()}><RefreshCw className="mr-1 h-3.5 w-3.5" /> Refresh</Button>
        </CardHeader>
        <CardContent className="space-y-4">
          {runsQuery.isLoading ? <LoadingPanel rows={3} /> : null}
          {runsQuery.isError ? <ErrorStatePanel message={(runsQuery.error as Error).message} /> : null}
          {!runsQuery.isLoading && runs.length === 0 ? <EmptyStatePanel title="No evaluation runs yet" description="Create a dataset with a version, then run an evaluation over it." /> : null}
          <div className="space-y-1.5">
            {runs.map((run) => (
              <button key={run.id} type="button" onClick={() => setSelectedRunId(run.id)} className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-xs ${selectedRunId === run.id ? 'border-primary bg-accent' : ''}`}>
                <span className="font-mono">{run.id.slice(0, 8)}… · {run.evaluator_types.join(', ')}</span>
                <span className="flex items-center gap-2">
                  <span className="text-muted-foreground">{formatTimestamp(run.created_at)}</span>
                  <Badge variant={run.status === 'succeeded' ? 'success' : run.status === 'failed' ? 'destructive' : 'warning'}>{run.status}</Badge>
                </span>
              </button>
            ))}
          </div>

          {selectedRunId ? (
            runDetailQuery.isLoading ? <LoadingPanel rows={3} /> : detail ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-3 text-xs md:grid-cols-4">
                  <div className="rounded-md border p-2.5"><p className="text-muted-foreground">Mean score</p><p className="text-base font-semibold">{detail.summary?.mean_score != null ? String(detail.summary.mean_score) : '—'}</p></div>
                  <div className="rounded-md border p-2.5"><p className="text-muted-foreground">Pass rate</p><p className="text-base font-semibold">{detail.summary?.pass_rate != null ? formatPercent(Number(detail.summary.pass_rate)) : '—'}</p></div>
                  <div className="rounded-md border p-2.5"><p className="text-muted-foreground">Grounding rate</p><p className="text-base font-semibold">{detail.summary?.grounding_rate != null ? formatPercent(Number(detail.summary.grounding_rate)) : '—'}</p></div>
                  <div className="rounded-md border p-2.5"><p className="text-muted-foreground">Claims</p><p className="text-base font-semibold">{String(detail.summary?.supported_claims ?? '—')} / {String(detail.summary?.claim_count ?? '—')} supported</p></div>
                </div>
                {detail.sanitized_error ? <p className="text-xs text-destructive">{detail.sanitized_error}</p> : null}
                <div className="space-y-1.5">
                  {detail.results.map((r) => (
                    <div key={r.id} className="flex items-center justify-between rounded-md border px-3 py-2 text-xs">
                      <span className="font-medium">{r.evaluator_type} <span className="font-normal text-muted-foreground">{r.dataset_item_id ? `item ${String(r.dataset_item_id).slice(0, 8)}…` : r.trace_id ?? ''}</span></span>
                      <span className="flex items-center gap-2"><span>score {fmtScore(r.score)}</span><Badge variant={verdictVariant(r.passed, r.verdict ?? '')}>{r.verdict}</Badge></span>
                    </div>
                  ))}
                </div>
                {detail.claims.length > 0 ? (
                  <div className="space-y-1.5">
                    <p className="text-xs font-semibold">Claim-level grounding</p>
                    {detail.claims.map((c, i) => (
                      <div key={i} className="flex items-start justify-between gap-2 rounded-md border px-3 py-2 text-xs">
                        <span>“{c.claim_text}” <span className="text-muted-foreground">({c.nli_label ?? '—'}, {fmtScore(c.support_score)})</span></span>
                        <Badge variant={c.support_status === 'supported' ? 'success' : c.support_status === 'contradicted' ? 'destructive' : 'warning'}>{c.support_status}</Badge>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
