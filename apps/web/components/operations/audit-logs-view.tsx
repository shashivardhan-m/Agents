'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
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
import { formatTimestamp } from '@/lib/format';
import type { AuditLogListResponse } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

export function AuditLogsView() {
  const { activeOrg, activeProject, canAdmin, orgsLoading } = useWorkspace();

  const [scopeProjectOnly, setScopeProjectOnly] = useState(false);
  const [actionFilter, setActionFilter] = useState('');
  const [outcomeFilter, setOutcomeFilter] = useState('');
  const [page, setPage] = useState(1);
  const pageSize = 25;

  const params = new URLSearchParams({
    limit: String(pageSize),
    offset: String((page - 1) * pageSize),
  });
  if (scopeProjectOnly && activeProject?.id) {
    params.set('project_id', activeProject.id);
  }
  if (actionFilter.trim()) {
    params.set('action', actionFilter.trim());
  }
  if (outcomeFilter) {
    params.set('outcome', outcomeFilter);
  }

  const auditQuery = useQuery({
    queryKey: [
      'audit-logs',
      activeOrg?.id ?? null,
      scopeProjectOnly ? activeProject?.id ?? null : null,
      actionFilter,
      outcomeFilter,
      page,
    ],
    enabled: Boolean(activeOrg?.id && canAdmin),
    queryFn: () =>
      apiRequest<AuditLogListResponse>(
        proxyPath(`organizations/${activeOrg!.id}/audit-logs?${params.toString()}`),
      ),
  });

  if (orgsLoading) {
    return <LoadingPanel rows={5} />;
  }

  if (!activeOrg) {
    return (
      <EmptyStatePanel
        title="No organization selected"
        description="Create or select an organization to view security audit logs."
      />
    );
  }

  if (!canAdmin) {
    return (
      <EmptyStatePanel
        icon={<ShieldAlert className="h-6 w-6 text-amber-500" />}
        title="Owner or Admin role required"
        description="Security audit logs are restricted to organization Owners and Administrators."
      />
    );
  }

  const entries = auditQuery.data?.data ?? [];
  const meta = auditQuery.data?.meta;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Security Audit Logs</h1>
          <p className="text-xs text-muted-foreground">
            Append-only administrative and security events for <strong>{activeOrg.name}</strong>
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => auditQuery.refetch()}
          disabled={auditQuery.isFetching}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${auditQuery.isFetching ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      <Card>
        <CardContent className="grid gap-3 pt-4 sm:grid-cols-4">
          <div>
            <label htmlFor="audit-action-filter" className="mb-1 block text-[11px] font-medium text-muted-foreground">
              Action
            </label>
            <Input
              id="audit-action-filter"
              placeholder="e.g. api_key.created, job.replayed"
              value={actionFilter}
              onChange={(e) => {
                setActionFilter(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div>
            <label htmlFor="audit-outcome-filter" className="mb-1 block text-[11px] font-medium text-muted-foreground">
              Outcome
            </label>
            <select
              id="audit-outcome-filter"
              className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-xs"
              value={outcomeFilter}
              onChange={(e) => {
                setOutcomeFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All outcomes</option>
              <option value="success">success</option>
              <option value="failure">failure</option>
              <option value="denied">denied</option>
            </select>
          </div>
          <div className="flex items-end">
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={scopeProjectOnly}
                disabled={!activeProject}
                onChange={(e) => {
                  setScopeProjectOnly(e.target.checked);
                  setPage(1);
                }}
              />
              Active project only
            </label>
          </div>
          <div className="flex items-end">
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setActionFilter('');
                setOutcomeFilter('');
                setScopeProjectOnly(false);
                setPage(1);
              }}
            >
              Reset
            </Button>
          </div>
        </CardContent>
      </Card>

      {auditQuery.isLoading ? (
        <LoadingPanel rows={5} />
      ) : auditQuery.isError ? (
        <ErrorStatePanel
          message={
            auditQuery.error instanceof ApiError
              ? auditQuery.error.message
              : 'Failed to load audit logs'
          }
          onRetry={() => auditQuery.refetch()}
        />
      ) : entries.length === 0 ? (
        <EmptyStatePanel
          icon={<ShieldCheck className="h-6 w-6" />}
          title="No audit events match these filters"
          description="Organization, project, API key, membership, replay, and authorization events appear here."
        />
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Timestamp</TableHead>
                  <TableHead>Action</TableHead>
                  <TableHead>Outcome</TableHead>
                  <TableHead>Actor</TableHead>
                  <TableHead>Resource</TableHead>
                  <TableHead>Request ID</TableHead>
                  <TableHead>Metadata</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {entries.map((entry) => (
                  <TableRow key={entry.id}>
                    <TableCell className="text-xs text-muted-foreground whitespace-nowrap">
                      {formatTimestamp(entry.timestamp)}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{entry.action}</TableCell>
                    <TableCell>
                      <Badge
                        variant={
                          entry.outcome === 'success'
                            ? 'success'
                            : entry.outcome === 'denied'
                              ? 'destructive'
                              : 'warning'
                        }
                      >
                        {entry.outcome}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {entry.actor_type}
                      {entry.actor_id ? `:${entry.actor_id.slice(0, 8)}` : ''}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {entry.resource_type}
                      {entry.resource_id ? `:${entry.resource_id.slice(0, 8)}` : ''}
                    </TableCell>
                    <TableCell className="font-mono text-[11px] text-muted-foreground">
                      {entry.request_id ? `${entry.request_id.slice(0, 12)}…` : '—'}
                    </TableCell>
                    <TableCell className="max-w-[260px] truncate font-mono text-[11px] text-muted-foreground">
                      {entry.sanitized_metadata ? JSON.stringify(entry.sanitized_metadata) : '—'}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            {meta ? (
              <div className="flex items-center justify-between border-t px-4 py-3 text-xs text-muted-foreground">
                <span>
                  Page {meta.page} · {meta.total} event(s)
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
    </div>
  );
}
