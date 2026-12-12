'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Gauge, RefreshCw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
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
import { formatTimestamp } from '@/lib/format';
import type { ProjectOperationsStatus } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

export function ProjectStatusView() {
  const queryClient = useQueryClient();
  const { activeProject, organizations, projects, canAdmin, orgsLoading, projectsLoading } =
    useWorkspace();

  const [traceDaysDraft, setTraceDaysDraft] = useState<string | null>(null);
  const [auditDaysDraft, setAuditDaysDraft] = useState<string | null>(null);
  const [savingRetention, setSavingRetention] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const statusQuery = useQuery({
    queryKey: ['operations-status', activeProject?.id ?? null],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<ProjectOperationsStatus>(
        proxyPath(`projects/${activeProject!.id}/operations/status`),
      ),
  });

  if (orgsLoading || projectsLoading) {
    return <LoadingPanel rows={4} />;
  }

  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        title="No active project selected"
        description="Select or create a project to inspect operational status."
      />
    );
  }

  if (statusQuery.isLoading) {
    return <LoadingPanel rows={4} />;
  }

  if (statusQuery.isError || !statusQuery.data) {
    return (
      <ErrorStatePanel
        message={
          statusQuery.error instanceof Error
            ? statusQuery.error.message
            : 'Unable to load project operational status'
        }
        onRetry={() => statusQuery.refetch()}
      />
    );
  }

  const data = statusQuery.data;
  const traceDays = traceDaysDraft ?? String(data.trace_retention_days);
  const auditDays = auditDaysDraft ?? String(data.audit_retention_days);

  const handleSaveRetention = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaveMessage(null);
    setSaveError(null);
    const traceNum = Number(traceDays);
    const auditNum = Number(auditDays);
    if (!Number.isInteger(traceNum) || traceNum < 1 || !Number.isInteger(auditNum) || auditNum < 30) {
      setSaveError('Trace retention must be >= 1 day and audit retention >= 30 days.');
      return;
    }
    setSavingRetention(true);
    try {
      await apiRequest(proxyPath(`projects/${activeProject.id}/operations/retention`), {
        method: 'PATCH',
        body: JSON.stringify({
          trace_retention_days: traceNum,
          audit_retention_days: auditNum,
        }),
      });
      setSaveMessage('Retention configuration updated and recorded in audit logs.');
      setTraceDaysDraft(null);
      setAuditDaysDraft(null);
      await queryClient.invalidateQueries({ queryKey: ['operations-status', activeProject.id] });
    } catch (err) {
      setSaveError(err instanceof ApiError ? err.message : 'Failed to update retention policy');
    } finally {
      setSavingRetention(false);
    }
  };

  const pendingTotal =
    (data.backlog_counts.pending ?? 0) +
    (data.backlog_counts.dispatched ?? 0) +
    (data.backlog_counts.running ?? 0) +
    (data.backlog_counts.retry_scheduled ?? 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Project Operational Status</h1>
          <p className="text-xs text-muted-foreground">
            Tenant-scoped ingestion health, background processing backlog, and retention policy for{' '}
            <strong>{activeProject.name}</strong>
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => statusQuery.refetch()}
          disabled={statusQuery.isFetching}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${statusQuery.isFetching ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription className="text-xs">Ingestion Health</CardDescription>
            <CardTitle className="flex items-center gap-2 text-lg">
              <Gauge className="h-4 w-4 text-primary" />
              <Badge variant={data.ingestion_health === 'healthy' ? 'success' : 'warning'}>
                {data.ingestion_health}
              </Badge>
            </CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Rate limiter: {data.rate_limit_enabled ? data.rate_limiter_backend : 'disabled'}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription className="text-xs">Processing Backlog</CardDescription>
            <CardTitle className="text-2xl">{pendingTotal}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Pending outbox events: {data.pending_outbox_count}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription className="text-xs">Processed Traces</CardDescription>
            <CardTitle className="text-2xl">{data.processed_trace_count}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Last processed: {data.last_processed_at ? formatTimestamp(data.last_processed_at) : '—'}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardDescription className="text-xs">Dead-Lettered Jobs</CardDescription>
            <CardTitle className="text-2xl text-destructive">{data.dead_letter_count}</CardTitle>
          </CardHeader>
          <CardContent className="text-xs text-muted-foreground">
            Failed trace runs: {data.failed_trace_count}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Retention Policy</CardTitle>
          <CardDescription>
            Documented project retention thresholds applied during maintenance windows
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {canAdmin ? (
            <form onSubmit={handleSaveRetention} className="grid gap-3 sm:grid-cols-3">
              <div className="space-y-1">
                <Label htmlFor="trace-retention-days">Trace Retention (days)</Label>
                <Input
                  id="trace-retention-days"
                  type="number"
                  min={1}
                  max={3650}
                  value={traceDays}
                  onChange={(e) => setTraceDaysDraft(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="audit-retention-days">Audit Log Retention (days)</Label>
                <Input
                  id="audit-retention-days"
                  type="number"
                  min={30}
                  max={3650}
                  value={auditDays}
                  onChange={(e) => setAuditDaysDraft(e.target.value)}
                />
              </div>
              <div className="flex items-end">
                <Button type="submit" disabled={savingRetention}>
                  {savingRetention ? 'Saving…' : 'Update Policy'}
                </Button>
              </div>
            </form>
          ) : (
            <p className="text-xs text-muted-foreground">
              Traces retained for <strong>{data.trace_retention_days} days</strong>; audit logs
              retained for <strong>{data.audit_retention_days} days</strong> (Owner/Admin can edit).
            </p>
          )}
          {saveMessage ? <p className="text-xs text-emerald-600">{saveMessage}</p> : null}
          {saveError ? <p className="text-xs text-destructive">{saveError}</p> : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle>Recent Background Job Failures</CardTitle>
            <CardDescription>Latest retry-scheduled or dead-lettered project jobs</CardDescription>
          </div>
          <Link href="/operations/jobs">
            <Button variant="outline" size="sm">
              Open Background Jobs
            </Button>
          </Link>
        </CardHeader>
        <CardContent className="p-0">
          {data.recent_failures.length === 0 ? (
            <div className="p-6 text-center text-xs text-muted-foreground">
              No background job failures recorded for this project.
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Job Type</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Attempts</TableHead>
                  <TableHead>Error Code</TableHead>
                  <TableHead>Sanitized Detail</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.recent_failures.map((job) => (
                  <TableRow key={job.id}>
                    <TableCell className="font-mono text-xs">{job.job_type}</TableCell>
                    <TableCell>
                      <Badge variant={job.status === 'dead_lettered' ? 'destructive' : 'warning'}>
                        {job.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs">
                      {job.attempt_count} / {job.max_attempts}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{job.last_error_code ?? '—'}</TableCell>
                    <TableCell className="max-w-[300px] truncate text-xs text-muted-foreground">
                      {job.sanitized_error ?? '—'}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
