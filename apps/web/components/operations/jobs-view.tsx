'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Cpu, Eye, RefreshCw, RotateCcw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { EmptyStatePanel, ErrorStatePanel, LoadingPanel } from '@/components/common/state-panels';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import { formatDurationMs, formatTimestamp } from '@/lib/format';
import type {
  BackgroundJob,
  BackgroundJobDetail,
  BackgroundJobListResponse,
  JobStatus,
} from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

const JOB_STATUS_OPTIONS: JobStatus[] = [
  'pending',
  'dispatched',
  'running',
  'retry_scheduled',
  'succeeded',
  'failed',
  'dead_lettered',
  'cancelled',
];

function jobBadgeVariant(
  status: JobStatus,
): 'success' | 'destructive' | 'warning' | 'secondary' {
  if (status === 'succeeded') return 'success';
  if (status === 'dead_lettered' || status === 'failed') return 'destructive';
  if (status === 'retry_scheduled' || status === 'running' || status === 'dispatched') {
    return 'warning';
  }
  return 'secondary';
}

export function JobsView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canAdmin, orgsLoading, projectsLoading } =
    useWorkspace();

  const [statusFilter, setStatusFilter] = useState('');
  const [jobTypeFilter, setJobTypeFilter] = useState('');
  const [traceIdFilter, setTraceIdFilter] = useState('');
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [replayTarget, setReplayTarget] = useState<BackgroundJob | null>(null);
  const [replaying, setReplaying] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const queryParams = new URLSearchParams({
    limit: String(pageSize),
    offset: String((page - 1) * pageSize),
  });
  if (statusFilter) queryParams.set('status', statusFilter);
  if (jobTypeFilter.trim()) queryParams.set('job_type', jobTypeFilter.trim());
  if (traceIdFilter.trim()) queryParams.set('trace_id', traceIdFilter.trim());

  const jobsQuery = useQuery({
    queryKey: [
      'jobs',
      activeProject?.id ?? null,
      statusFilter,
      jobTypeFilter,
      traceIdFilter,
      page,
    ],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<BackgroundJobListResponse>(
        proxyPath(`projects/${activeProject!.id}/jobs?${queryParams.toString()}`),
      ),
  });

  const detailQuery = useQuery({
    queryKey: ['job-detail', activeProject?.id ?? null, selectedJobId],
    enabled: Boolean(activeProject?.id && selectedJobId),
    queryFn: () =>
      apiRequest<BackgroundJobDetail>(
        proxyPath(`projects/${activeProject!.id}/jobs/${selectedJobId!}`),
      ),
  });

  if (orgsLoading || projectsLoading) {
    return <LoadingPanel rows={5} />;
  }

  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        title="No active project selected"
        description="Select or create a project to inspect durable background jobs."
      />
    );
  }

  const handleReplay = async () => {
    if (!replayTarget) return;
    setActionError(null);
    setActionNotice(null);
    setReplaying(true);
    try {
      await apiRequest(proxyPath(`projects/${activeProject.id}/jobs/${replayTarget.id}/replay`), {
        method: 'POST',
      });
      setActionNotice(`Job ${replayTarget.id.slice(0, 8)}… queued cleanly for replay.`);
      setReplayTarget(null);
      await queryClient.invalidateQueries({ queryKey: ['jobs', activeProject.id] });
      await queryClient.invalidateQueries({ queryKey: ['operations-status', activeProject.id] });
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : 'Unable to replay job.');
    } finally {
      setReplaying(false);
    }
  };

  const counts = jobsQuery.data?.status_counts ?? {};
  const jobs = jobsQuery.data?.data ?? [];
  const meta = jobsQuery.data?.meta;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Background Jobs</h1>
          <p className="text-xs text-muted-foreground">
            Durable PostgreSQL + transactional outbox execution status for{' '}
            <strong>{activeProject.name}</strong>
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => jobsQuery.refetch()}
          disabled={jobsQuery.isFetching}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${jobsQuery.isFetching ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Pending</CardDescription>
            <CardTitle className="text-lg">{counts.pending ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Dispatched</CardDescription>
            <CardTitle className="text-lg">{counts.dispatched ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Running</CardDescription>
            <CardTitle className="text-lg">{counts.running ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Retry Scheduled</CardDescription>
            <CardTitle className="text-lg">{counts.retry_scheduled ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Succeeded</CardDescription>
            <CardTitle className="text-lg">{counts.succeeded ?? 0}</CardTitle>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-1 pt-3">
            <CardDescription className="text-[11px]">Dead-Lettered</CardDescription>
            <CardTitle className="text-lg text-destructive">
              {(counts.dead_lettered ?? 0) + (counts.failed ?? 0)}
            </CardTitle>
          </CardHeader>
        </Card>
      </div>

      {actionError ? <ErrorStatePanel message={actionError} /> : null}
      {actionNotice ? (
        <div className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300">
          {actionNotice}
        </div>
      ) : null}

      <Card>
        <CardContent className="grid gap-3 pt-4 sm:grid-cols-4">
          <div>
            <label htmlFor="job-status-filter" className="mb-1 block text-[11px] font-medium text-muted-foreground">
              Status
            </label>
            <select
              id="job-status-filter"
              className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-xs"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All statuses</option>
              {JOB_STATUS_OPTIONS.map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="job-type-filter" className="mb-1 block text-[11px] font-medium text-muted-foreground">
              Job Type
            </label>
            <Input
              id="job-type-filter"
              placeholder="e.g. trace.process"
              value={jobTypeFilter}
              onChange={(e) => {
                setJobTypeFilter(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div>
            <label htmlFor="job-trace-filter" className="mb-1 block text-[11px] font-medium text-muted-foreground">
              Trace ID
            </label>
            <Input
              id="job-trace-filter"
              placeholder="Exact trace UUID"
              value={traceIdFilter}
              onChange={(e) => {
                setTraceIdFilter(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="flex items-end">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setStatusFilter('');
                setJobTypeFilter('');
                setTraceIdFilter('');
                setPage(1);
              }}
            >
              Reset filters
            </Button>
          </div>
        </CardContent>
      </Card>

      {jobsQuery.isLoading ? (
        <LoadingPanel rows={5} />
      ) : jobsQuery.isError ? (
        <ErrorStatePanel
          message={jobsQuery.error instanceof Error ? jobsQuery.error.message : 'Failed to load jobs'}
          onRetry={() => jobsQuery.refetch()}
        />
      ) : jobs.length === 0 ? (
        <EmptyStatePanel
          icon={<Cpu className="h-6 w-6" />}
          title="No background jobs match these filters"
          description="Ingesting traces creates trace.process background jobs automatically."
        />
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Job Type</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Trace</TableHead>
                  <TableHead>Attempts</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Error / Summary</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {jobs.map((job) => {
                  const canReplay =
                    canAdmin && (job.status === 'dead_lettered' || job.status === 'failed');
                  return (
                    <TableRow key={job.id}>
                      <TableCell className="font-mono text-xs">{job.job_type}</TableCell>
                      <TableCell>
                        <Badge variant={jobBadgeVariant(job.status)}>{job.status}</Badge>
                      </TableCell>
                      <TableCell className="font-mono text-xs">
                        {job.trace_id ? (
                          <Link
                            href={`/traces/${encodeURIComponent(job.trace_id)}`}
                            className="text-primary hover:underline"
                          >
                            {job.trace_id.slice(0, 12)}…
                          </Link>
                        ) : (
                          '—'
                        )}
                      </TableCell>
                      <TableCell className="text-xs">
                        {job.attempt_count} / {job.max_attempts}
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {formatTimestamp(job.created_at)}
                      </TableCell>
                      <TableCell className="max-w-[260px] truncate text-xs text-muted-foreground">
                        {job.sanitized_error
                          ? `${job.last_error_code ? `[${job.last_error_code}] ` : ''}${job.sanitized_error}`
                          : job.result_summary
                            ? `spans=${String(job.result_summary.span_count ?? '-')}, tokens=${String(job.result_summary.total_tokens ?? '-')}`
                            : '—'}
                      </TableCell>
                      <TableCell className="text-right space-x-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setSelectedJobId(job.id)}
                          aria-label={`Inspect job ${job.id}`}
                        >
                          <Eye className="h-3.5 w-3.5" />
                          Inspect
                        </Button>
                        {canReplay ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => setReplayTarget(job)}
                            aria-label={`Replay job ${job.id}`}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                            Replay
                          </Button>
                        ) : null}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>

            {meta ? (
              <div className="flex items-center justify-between border-t px-4 py-3 text-xs text-muted-foreground">
                <span>
                  Page {meta.page} · {meta.total} total job(s)
                </span>
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!meta.has_prev}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    Previous
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!meta.has_next}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </CardContent>
        </Card>
      )}

      <Dialog open={Boolean(selectedJobId)} onOpenChange={(open) => !open && setSelectedJobId(null)}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>Background Job Detail</DialogTitle>
            <DialogDescription>
              Job {selectedJobId} · Correlation and execution attempt history
            </DialogDescription>
          </DialogHeader>
          {detailQuery.isLoading ? (
            <LoadingPanel rows={3} />
          ) : detailQuery.isError ? (
            <ErrorStatePanel message="Failed to load job details" onRetry={() => detailQuery.refetch()} />
          ) : detailQuery.data ? (
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-2 gap-2 rounded-md border p-3">
                <div>
                  <span className="text-muted-foreground">Type:</span>{' '}
                  <span className="font-mono">{detailQuery.data.job_type}</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Status:</span>{' '}
                  <Badge variant={jobBadgeVariant(detailQuery.data.status)}>
                    {detailQuery.data.status}
                  </Badge>
                </div>
                <div>
                  <span className="text-muted-foreground">Correlation ID:</span>{' '}
                  <span className="font-mono">{detailQuery.data.correlation_id ?? '—'}</span>
                </div>
                <div>
                  <span className="text-muted-foreground">Attempts:</span>{' '}
                  {detailQuery.data.attempt_count} / {detailQuery.data.max_attempts}
                </div>
              </div>

              {detailQuery.data.sanitized_error ? (
                <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3">
                  <p className="font-semibold text-destructive">
                    Sanitized Error ({detailQuery.data.last_error_code ?? 'UNKNOWN'})
                  </p>
                  <p className="mt-1 font-mono">{detailQuery.data.sanitized_error}</p>
                </div>
              ) : null}

              <div>
                <h4 className="mb-2 font-semibold">Attempt History</h4>
                {detailQuery.data.attempts.length === 0 ? (
                  <p className="text-muted-foreground">No execution attempts recorded yet.</p>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>#</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Duration</TableHead>
                        <TableHead>Worker</TableHead>
                        <TableHead>Error</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {detailQuery.data.attempts.map((a) => (
                        <TableRow key={a.id}>
                          <TableCell>{a.attempt_number}</TableCell>
                          <TableCell>{a.status}</TableCell>
                          <TableCell>{formatDurationMs(a.duration_ms)}</TableCell>
                          <TableCell className="font-mono text-[11px]">{a.worker_id ?? '—'}</TableCell>
                          <TableCell className="max-w-[200px] truncate">
                            {a.sanitized_error ?? '—'}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )}
              </div>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(replayTarget)} onOpenChange={(open) => !open && setReplayTarget(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Confirm Authorized Job Replay</DialogTitle>
            <DialogDescription>
              Replaying <strong>{replayTarget?.job_type}</strong> ({replayTarget?.id}) re-queues it
              via the transactional outbox and records an audit event.
            </DialogDescription>
          </DialogHeader>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setReplayTarget(null)} disabled={replaying}>
              Cancel
            </Button>
            <Button onClick={handleReplay} disabled={replaying}>
              {replaying ? 'Replaying…' : 'Confirm Replay'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
