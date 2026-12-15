'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, ArrowRight, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  EmptyStatePanel,
  ErrorStatePanel,
  LoadingPanel,
  ProvenanceBadge,
  TraceStatusBadge,
} from '@/components/common/state-panels';
import { ModelDistributionChart, TraceVolumeChart } from '@/components/dashboard/charts';
import { apiRequest, proxyPath } from '@/lib/api-client';
import {
  formatCostByCurrency,
  formatDurationMs,
  formatPercent,
  formatTimestamp,
  formatTokens,
} from '@/lib/format';
import type {
  AlertIncident,
  EvalRunListResponse,
  GuardrailDecision,
  ProjectMetrics,
  ProjectOperationsStatus,
  TraceProvenance,
  VolumeResponse,
} from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

type DatePreset = '1h' | '24h' | '7d' | '30d' | 'custom';

function computeDateWindow(
  preset: DatePreset,
  customStart: string,
  customEnd: string,
): { startDate?: string; endDate?: string } {
  const now = new Date();
  if (preset === '1h') {
    return {
      startDate: new Date(now.getTime() - 3600_000).toISOString(),
      endDate: now.toISOString(),
    };
  }
  if (preset === '24h') {
    return {
      startDate: new Date(now.getTime() - 24 * 3600_000).toISOString(),
      endDate: now.toISOString(),
    };
  }
  if (preset === '7d') {
    return {
      startDate: new Date(now.getTime() - 7 * 86400_000).toISOString(),
      endDate: now.toISOString(),
    };
  }
  if (preset === '30d') {
    return {
      startDate: new Date(now.getTime() - 30 * 86400_000).toISOString(),
      endDate: now.toISOString(),
    };
  }
  return {
    startDate: customStart ? new Date(customStart).toISOString() : undefined,
    endDate: customEnd ? new Date(customEnd).toISOString() : undefined,
  };
}

export function OverviewView() {
  const {
    organizations,
    orgsLoading,
    orgsError,
    refetchOrgs,
    projects,
    projectsLoading,
    activeProject,
  } = useWorkspace();

  const [preset, setPreset] = useState<DatePreset>('7d');
  const [customStart, setCustomStart] = useState('');
  const [customEnd, setCustomEnd] = useState('');
  const [provenanceFilter, setProvenanceFilter] = useState<'' | TraceProvenance>('');

  const { startDate, endDate } = useMemo(
    () => computeDateWindow(preset, customStart, customEnd),
    [preset, customStart, customEnd],
  );

  const queryParams = useMemo(() => {
    const params = new URLSearchParams();
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    if (provenanceFilter) params.set('provenance', provenanceFilter);
    return params.toString();
  }, [startDate, endDate, provenanceFilter]);

  const metricsQuery = useQuery({
    queryKey: [
      'analytics',
      activeProject?.id ?? null,
      startDate ?? null,
      endDate ?? null,
      provenanceFilter,
    ],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<ProjectMetrics>(
        proxyPath(
          `projects/${activeProject!.id}/analytics${queryParams ? `?${queryParams}` : ''}`,
        ),
      ),
  });

  const volumeQuery = useQuery({
    queryKey: [
      'analytics-volume',
      activeProject?.id ?? null,
      startDate ?? null,
      endDate ?? null,
      provenanceFilter,
    ],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<VolumeResponse>(
        proxyPath(
          `projects/${activeProject!.id}/analytics/volume${queryParams ? `?${queryParams}` : ''}`,
        ),
      ),
  });

  const evalRunsQuery = useQuery({
    queryKey: ['overview-eval-runs', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<EvalRunListResponse>(
        proxyPath(`projects/${activeProject!.id}/evaluations/runs?limit=10&offset=0`),
      ).catch(() => null),
  });

  const decisionsQuery = useQuery({
    queryKey: ['overview-guardrail-decisions', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<GuardrailDecision[]>(
        proxyPath(`projects/${activeProject!.id}/guardrails/decisions?limit=25&offset=0`),
      ).catch(() => []),
  });

  const alertsQuery = useQuery({
    queryKey: ['overview-alert-incidents', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<AlertIncident[]>(
        proxyPath(`projects/${activeProject!.id}/alerts/incidents?limit=25&offset=0`),
      ).catch(() => []),
  });

  const opsStatusQuery = useQuery({
    queryKey: ['overview-ops-status', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<ProjectOperationsStatus>(
        proxyPath(`projects/${activeProject!.id}/operations/status`),
      ).catch(() => null),
  });

  if (orgsLoading || projectsLoading) {
    return <LoadingPanel rows={5} />;
  }

  if (orgsError) {
    return <ErrorStatePanel message={orgsError.message} onRetry={refetchOrgs} />;
  }

  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        icon={<Activity className="h-8 w-8" />}
        title="Complete workspace setup to view analytics"
        description="Create an organization and project to start ingesting traces and inspecting real-time execution metrics."
        action={
          <Button asChild size="sm">
            <Link href="/onboarding">Start Onboarding</Link>
          </Button>
        }
      />
    );
  }

  const metrics = metricsQuery.data;
  const evalRuns = evalRunsQuery.data?.data ?? [];
  const latestCompletedEval = evalRuns.find((r) => r.status === 'succeeded' && r.summary);
  const evalPassRateRaw = latestCompletedEval?.summary?.pass_rate;
  const groundingRateRaw = latestCompletedEval?.summary?.grounding_rate;
  const evalPassDisplay =
    typeof evalPassRateRaw === 'number' ? formatPercent(evalPassRateRaw) : 'Unknown';
  const groundingDisplay =
    typeof groundingRateRaw === 'number' ? formatPercent(groundingRateRaw) : 'Unknown';
  const decisions = Array.isArray(decisionsQuery.data) ? decisionsQuery.data : [];
  const blockedOrWarnedCount = decisions.filter(
    (d) =>
      d.action_taken === 'block' ||
      d.action_taken === 'redact' ||
      d.action_taken === 'warn',
  ).length;
  const alertIncidents = Array.isArray(alertsQuery.data) ? alertsQuery.data : [];
  const activeAlertsCount = alertIncidents.filter((i) => i.status === 'open').length;
  const opsStatus = opsStatusQuery.data;

  return (
    <div className="space-y-5">
      {/* Header & Date Range Filter */}
      <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
          <p className="text-xs text-muted-foreground">
            Persisted trace execution metrics for <strong>{activeProject.name}</strong>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {(['1h', '24h', '7d', '30d', 'custom'] as DatePreset[]).map((p) => (
            <Button
              key={p}
              type="button"
              size="sm"
              variant={preset === p ? 'default' : 'outline'}
              onClick={() => setPreset(p)}
            >
              {p === '1h'
                ? 'Last hour'
                : p === '24h'
                  ? 'Last 24h'
                  : p === '7d'
                    ? 'Last 7d'
                    : p === '30d'
                      ? 'Last 30d'
                      : 'Custom'}
            </Button>
          ))}
          <select
            aria-label="Filter overview by provenance"
            value={provenanceFilter}
            onChange={(e) => setProvenanceFilter(e.target.value as '' | TraceProvenance)}
            className="h-8 rounded-md border border-input bg-background px-2 text-xs"
          >
            <option value="">All provenances</option>
            <option value="live_provider">Live Provider</option>
            <option value="deterministic_fixture">Deterministic Fixture</option>
            <option value="failure_demo">Failure Demo</option>
            <option value="user_submitted">User Submitted</option>
          </select>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              void metricsQuery.refetch();
              void volumeQuery.refetch();
            }}
            aria-label="Refresh overview"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${metricsQuery.isFetching ? 'animate-spin' : ''}`} />
          </Button>
        </div>
      </div>

      {preset === 'custom' ? (
        <Card>
          <CardContent className="flex flex-wrap items-center gap-3 p-3">
            <div className="flex items-center gap-2 text-xs">
              <span className="text-muted-foreground">From</span>
              <Input
                type="datetime-local"
                value={customStart}
                onChange={(e) => setCustomStart(e.target.value)}
                className="h-8 w-auto text-xs"
              />
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-muted-foreground">To</span>
              <Input
                type="datetime-local"
                value={customEnd}
                onChange={(e) => setCustomEnd(e.target.value)}
                className="h-8 w-auto text-xs"
              />
            </div>
          </CardContent>
        </Card>
      ) : null}

      {metricsQuery.error ? (
        <ErrorStatePanel
          message={(metricsQuery.error as Error).message}
          onRetry={() => void metricsQuery.refetch()}
        />
      ) : metricsQuery.isLoading || !metrics ? (
        <LoadingPanel rows={4} />
      ) : (
        <>
          {/* Compact KPI grid */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Executions</CardDescription>
                <CardTitle className="text-2xl font-semibold tabular-nums">
                  {metrics.total_traces}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                <span>{metrics.successful_executions} completed</span> ·{' '}
                <span>{metrics.failed_executions} failed</span> ·{' '}
                <span>{metrics.in_progress_executions} in progress</span>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Execution Completion / Failure Rate</CardDescription>
                <CardTitle className="text-2xl font-semibold tabular-nums">
                  {formatPercent(metrics.success_rate)}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                Failure rate: {formatPercent(metrics.failure_rate)} (execution status only)
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Latency (Avg / p50 / p95)</CardDescription>
                <CardTitle className="text-2xl font-semibold tabular-nums">
                  {formatDurationMs(metrics.avg_duration_ms)}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                p50: {formatDurationMs(metrics.p50_duration_ms)} · p95:{' '}
                {formatDurationMs(metrics.p95_duration_ms)}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Tokens & Estimated Cost</CardDescription>
                <CardTitle className="text-2xl font-semibold tabular-nums">
                  {formatTokens(metrics.total_tokens)}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-0.5 text-[11px] text-muted-foreground">
                <div>
                  In: {formatTokens(metrics.total_input_tokens)} · Out:{' '}
                  {formatTokens(metrics.total_output_tokens)}
                </div>
                <div>
                  Est. cost:{' '}
                  <span className="font-medium text-foreground">
                    {formatCostByCurrency(metrics.cost_by_currency, metrics.known_cost_spans)}
                  </span>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* LLM Streaming, Errors, Providers & Data Provenance */}
          <div className="grid gap-3 md:grid-cols-3">
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Streaming &amp; Time to First Token</CardDescription>
                <CardTitle className="text-base font-semibold tabular-nums">
                  {metrics.avg_ttft_ms !== null && metrics.avg_ttft_ms !== undefined
                    ? `Avg ${formatDurationMs(metrics.avg_ttft_ms)}`
                    : 'No TTFT reported'}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                p95 TTFT:{' '}
                {metrics.p95_ttft_ms !== null && metrics.p95_ttft_ms !== undefined
                  ? formatDurationMs(metrics.p95_ttft_ms)
                  : '—'}{' '}
                · {metrics.streaming_spans ?? 0} streaming span(s)
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Provider &amp; Tool Error Spans</CardDescription>
                <CardTitle className="text-base font-semibold tabular-nums">
                  {metrics.provider_error_spans ?? 0} provider · {metrics.tool_error_spans ?? 0}{' '}
                  tool
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-wrap gap-1.5 text-[11px] text-muted-foreground">
                {Object.keys(metrics.provider_distribution ?? {}).length === 0 ? (
                  <span>No provider-tagged spans</span>
                ) : (
                  Object.entries(metrics.provider_distribution ?? {}).map(([prov, count]) => (
                    <span
                      key={prov}
                      className="rounded border bg-muted/40 px-1.5 py-0.5 font-mono text-foreground"
                    >
                      {prov}: {count}
                    </span>
                  ))
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Execution Data Provenance</CardDescription>
                <CardTitle className="text-base font-semibold">
                  {provenanceFilter ? `Filtered: ${provenanceFilter}` : 'All execution sources'}
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-wrap gap-1.5 text-[11px]">
                {Object.keys(metrics.provenance_breakdown ?? {}).length === 0 ? (
                  <span className="text-muted-foreground">No provenance counts yet</span>
                ) : (
                  Object.entries(metrics.provenance_breakdown ?? {}).map(([prov, count]) => (
                    <button
                      key={prov}
                      type="button"
                      onClick={() =>
                        setProvenanceFilter((cur) =>
                          cur === prov ? '' : (prov as TraceProvenance),
                        )
                      }
                      className="inline-flex items-center gap-1 rounded border bg-background px-1.5 py-0.5 hover:bg-muted"
                    >
                      <ProvenanceBadge provenance={prov} />
                      <span className="font-mono tabular-nums">{count}</span>
                    </button>
                  ))
                )}
              </CardContent>
            </Card>
          </div>

          {/* Charts */}
          <div id="analytics" className="grid gap-4 lg:grid-cols-2">
            <div className="min-w-0">
              <TraceVolumeChart
                data={volumeQuery.data?.data ?? []}
                bucket={volumeQuery.data?.bucket ?? 'day'}
              />
            </div>
            <div className="min-w-0">
              <ModelDistributionChart distribution={metrics.model_distribution} />
            </div>
          </div>

          {/* Quality, Safety & Background Operations Summary (no fabricated zeros) */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Evaluation Pass Rate</CardDescription>
                <CardTitle className="text-xl font-semibold tabular-nums">
                  {evalPassDisplay}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                {evalRuns.length > 0
                  ? `${evalRuns.length} recent evaluation run(s)`
                  : 'Unknown — run an evaluation'}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Grounding Score</CardDescription>
                <CardTitle className="text-xl font-semibold tabular-nums">
                  {groundingDisplay}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                {groundingDisplay !== 'Unknown'
                  ? 'Latest claim grounding ratio'
                  : 'Unknown — no claim run recorded'}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Security &amp; Active Alerts</CardDescription>
                <CardTitle className="text-xl font-semibold tabular-nums">
                  {decisions.length > 0 || alertIncidents.length > 0
                    ? `${activeAlertsCount} alert · ${blockedOrWarnedCount} policy`
                    : 'No events yet'}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                {decisions.length} guardrail decision(s) recorded
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-1.5">
                <CardDescription>Background Job Health</CardDescription>
                <CardTitle className="text-xl font-semibold tabular-nums">
                  {opsStatus
                    ? `${opsStatus.dead_letter_count} dead-letter / ${opsStatus.pending_outbox_count} outbox`
                    : 'Unknown'}
                </CardTitle>
              </CardHeader>
              <CardContent className="text-[11px] text-muted-foreground">
                <Link href="/operations/jobs" className="text-primary hover:underline">
                  Inspect job queue →
                </Link>
              </CardContent>
            </Card>
          </div>

          {/* Recent Failed Executions */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-destructive" />
                  Recent Failed Executions
                </CardTitle>
                <CardDescription>
                  Latest traces with execution status error in the selected date window
                </CardDescription>
              </div>
              <Button asChild variant="outline" size="sm">
                <Link href="/traces?status=error">
                  View all traces <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </Button>
            </CardHeader>
            <CardContent className="p-0">
              {metrics.recent_failed_executions.length === 0 ? (
                <div className="px-4 py-8 text-center text-xs text-muted-foreground">
                  No failed executions recorded in this time window.
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Trace</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Provenance</TableHead>
                      <TableHead>Start Time</TableHead>
                      <TableHead>Duration</TableHead>
                      <TableHead>Models</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {metrics.recent_failed_executions.map((t) => (
                      <TableRow key={t.trace_id}>
                        <TableCell>
                          <Link
                            href={`/traces/${t.trace_id}`}
                            className="font-medium text-primary hover:underline"
                          >
                            {t.name || t.trace_id}
                          </Link>
                        </TableCell>
                        <TableCell>
                          <TraceStatusBadge status={t.status} />
                        </TableCell>
                        <TableCell>
                          <ProvenanceBadge provenance={t.provenance} />
                        </TableCell>
                        <TableCell className="text-muted-foreground">
                          {formatTimestamp(t.start_time)}
                        </TableCell>
                        <TableCell>{formatDurationMs(t.duration_ms)}</TableCell>
                        <TableCell className="text-muted-foreground">
                          {t.models.length > 0 ? t.models.join(', ') : '—'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
