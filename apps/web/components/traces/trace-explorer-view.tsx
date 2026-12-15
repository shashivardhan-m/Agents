'use client';

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { Activity, ArrowUpDown, RefreshCw, Search } from 'lucide-react';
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
import {
  EmptyStatePanel,
  ErrorStatePanel,
  LoadingPanel,
  ProvenanceBadge,
  TraceStatusBadge,
} from '@/components/common/state-panels';
import { apiRequest, proxyPath } from '@/lib/api-client';
import {
  formatCostByCurrency,
  formatDurationMs,
  formatTimestamp,
  formatTokens,
} from '@/lib/format';
import type { ProjectMetrics, TraceListResponse, TraceProvenance } from '@/lib/types';
import { useWorkspace } from '@/lib/workspace-context';

const PAGE_SIZE = 20;

export function TraceExplorerView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { activeProject, organizations, projects, orgsLoading, projectsLoading } = useWorkspace();

  const [searchInput, setSearchInput] = useState(searchParams.get('search') ?? '');
  const [search, setSearch] = useState(searchParams.get('search') ?? '');
  const [statusFilter, setStatusFilter] = useState(searchParams.get('status') ?? '');
  const [modelFilter, setModelFilter] = useState(searchParams.get('model') ?? '');
  const [providerFilter, setProviderFilter] = useState(searchParams.get('provider') ?? '');
  const [provenanceFilter, setProvenanceFilter] = useState<'' | TraceProvenance>(
    (searchParams.get('provenance') as '' | TraceProvenance) ?? '',
  );
  const [startDate, setStartDate] = useState(searchParams.get('start_date') ?? '');
  const [endDate, setEndDate] = useState(searchParams.get('end_date') ?? '');
  const [minDurationMs, setMinDurationMs] = useState('');
  const [minCostUsd, setMinCostUsd] = useState('');
  const [sortBy, setSortBy] = useState<'start_time' | 'duration_ms'>(
    searchParams.get('sort_by') === 'duration_ms' ? 'duration_ms' : 'start_time',
  );
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>(
    searchParams.get('sort_order') === 'asc' ? 'asc' : 'desc',
  );
  const [pageState, setPageState] = useState<{ projectId: string | undefined; page: number }>(() => {
    const raw = Number(searchParams.get('page') ?? '1');
    return {
      projectId: activeProject?.id,
      page: Number.isFinite(raw) && raw >= 1 ? Math.floor(raw) : 1,
    };
  });
  const page = pageState.projectId === activeProject?.id ? pageState.page : 1;
  const setPage = (updater: number | ((current: number) => number)) => {
    setPageState((prev) => {
      const current = prev.projectId === activeProject?.id ? prev.page : 1;
      const next = typeof updater === 'function' ? updater(current) : updater;
      return { projectId: activeProject?.id, page: next };
    });
  };

  // Keep URL query parameters synchronized with explorer state
  useEffect(() => {
    const params = new URLSearchParams();
    if (search) params.set('search', search);
    if (statusFilter) params.set('status', statusFilter);
    if (modelFilter) params.set('model', modelFilter);
    if (providerFilter) params.set('provider', providerFilter);
    if (provenanceFilter) params.set('provenance', provenanceFilter);
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    if (sortBy !== 'start_time') params.set('sort_by', sortBy);
    if (sortOrder !== 'desc') params.set('sort_order', sortOrder);
    if (page > 1) params.set('page', String(page));

    const qs = params.toString();
    router.replace(qs ? `/traces?${qs}` : '/traces', { scroll: false });
  }, [
    search,
    statusFilter,
    modelFilter,
    providerFilter,
    provenanceFilter,
    startDate,
    endDate,
    sortBy,
    sortOrder,
    page,
    router,
  ]);

  const offset = (page - 1) * PAGE_SIZE;

  const queryString = useMemo(() => {
    const params = new URLSearchParams();
    params.set('limit', String(PAGE_SIZE));
    params.set('offset', String(offset));
    params.set('sort_by', sortBy);
    params.set('sort_order', sortOrder);
    if (search) params.set('search', search);
    if (statusFilter) params.set('status', statusFilter);
    if (modelFilter) params.set('model', modelFilter);
    if (providerFilter) params.set('provider', providerFilter);
    if (provenanceFilter) params.set('provenance', provenanceFilter);
    if (startDate) params.set('start_date', new Date(startDate).toISOString());
    if (endDate) params.set('end_date', new Date(endDate).toISOString());
    return params.toString();
  }, [
    offset,
    sortBy,
    sortOrder,
    search,
    statusFilter,
    modelFilter,
    providerFilter,
    provenanceFilter,
    startDate,
    endDate,
  ]);

  const tracesQuery = useQuery({
    queryKey: ['traces', activeProject?.id ?? null, queryString],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<TraceListResponse>(
        proxyPath(`projects/${activeProject!.id}/traces?${queryString}`),
      ),
  });

  const filterMetaQuery = useQuery({
    queryKey: ['analytics', activeProject?.id ?? null, 'filter-options'],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<ProjectMetrics>(proxyPath(`projects/${activeProject!.id}/analytics`)),
  });

  const minDurNum = minDurationMs.trim() ? Number(minDurationMs) : null;
  const minCostNum = minCostUsd.trim() ? Number(minCostUsd) : null;
  const traces = useMemo(() => {
    const rawTraces = tracesQuery.data?.data ?? [];
    return rawTraces.filter((t) => {
      if (minDurNum !== null && Number.isFinite(minDurNum) && (t.duration_ms ?? 0) < minDurNum) {
        return false;
      }
      if (minCostNum !== null && Number.isFinite(minCostNum)) {
        const usd = Number(t.cost_by_currency?.USD ?? 0);
        if (usd < minCostNum) return false;
      }
      return true;
    });
  }, [tracesQuery.data, minDurNum, minCostNum]);

  if (orgsLoading || projectsLoading) {
    return <LoadingPanel rows={6} />;
  }

  if (organizations.length === 0 || projects.length === 0 || !activeProject) {
    return (
      <EmptyStatePanel
        icon={<Activity className="h-8 w-8" />}
        title="No project selected"
        description="Create an organization and project first to inspect traces."
        action={
          <Button asChild size="sm">
            <Link href="/onboarding">Open Onboarding</Link>
          </Button>
        }
      />
    );
  }

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    setSearch(searchInput.trim());
  };

  const toggleDurationSort = () => {
    setPage(1);
    if (sortBy !== 'duration_ms') {
      setSortBy('duration_ms');
      setSortOrder('desc');
    } else if (sortOrder === 'desc') {
      setSortOrder('asc');
    } else {
      setSortBy('start_time');
      setSortOrder('desc');
    }
  };

  const availableModels = filterMetaQuery.data?.available_models ?? [];
  const availableProviders = filterMetaQuery.data?.available_providers ?? [];
  const meta = tracesQuery.data?.meta;
  const graphMode = searchParams.get('view') === 'graph';

  return (
    <div className="space-y-4">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Trace Explorer</h1>
          <p className="text-xs text-muted-foreground">
            Server-side filtered execution traces for <strong>{activeProject.name}</strong>
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void tracesQuery.refetch()}
          disabled={tracesQuery.isFetching}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${tracesQuery.isFetching ? 'animate-spin' : ''}`} />
          Refresh
        </Button>
      </div>

      {graphMode ? (
        <div className="rounded-md border bg-card px-3 py-2 text-xs text-muted-foreground">
          <strong>Execution Graph Mode:</strong> Select any trace below to open its interactive Execution DAG &amp; Waterfall visualizer.
        </div>
      ) : null}

      {/* Filters Toolbar */}
      <Card>
        <CardContent className="space-y-3 p-3">
          <form onSubmit={handleSearchSubmit} className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                aria-label="Search traces by name or ID"
                placeholder="Search trace name or trace ID…"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                className="h-8 pl-8 text-xs"
              />
            </div>
            <Button type="submit" size="sm" variant="secondary">
              Search
            </Button>

            <select
              aria-label="Filter by status"
              className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
              value={statusFilter}
              onChange={(e) => {
                setPage(1);
                setStatusFilter(e.target.value);
              }}
            >
              <option value="">All statuses</option>
              <option value="ended">Completed</option>
              <option value="error">Error</option>
              <option value="started">In Progress</option>
              <option value="created">Created</option>
            </select>

            <select
              aria-label="Filter by model"
              className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
              value={modelFilter}
              onChange={(e) => {
                setPage(1);
                setModelFilter(e.target.value);
              }}
            >
              <option value="">All models</option>
              {availableModels.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by provider"
              className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
              value={providerFilter}
              onChange={(e) => {
                setPage(1);
                setProviderFilter(e.target.value);
              }}
            >
              <option value="">All providers</option>
              {availableProviders.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by provenance"
              className="h-8 rounded-md border border-input bg-background px-2.5 text-xs"
              value={provenanceFilter}
              onChange={(e) => {
                setPage(1);
                setProvenanceFilter(e.target.value as '' | TraceProvenance);
              }}
            >
              <option value="">All provenances</option>
              <option value="live_provider">Live Provider</option>
              <option value="deterministic_fixture">Deterministic Fixture</option>
              <option value="failure_demo">Failure Demo</option>
              <option value="user_submitted">User Submitted</option>
            </select>
          </form>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-muted-foreground">From</span>
              <Input
                aria-label="Filter start date"
                type="datetime-local"
                value={startDate}
                onChange={(e) => {
                  setPage(1);
                  setStartDate(e.target.value);
                }}
                className="h-8 w-auto text-xs"
              />
              <span className="text-muted-foreground">To</span>
              <Input
                aria-label="Filter end date"
                type="datetime-local"
                value={endDate}
                onChange={(e) => {
                  setPage(1);
                  setEndDate(e.target.value);
                }}
                className="h-8 w-auto text-xs"
              />
              <Input
                aria-label="Minimum latency ms"
                type="number"
                min={0}
                placeholder="Min ms"
                value={minDurationMs}
                onChange={(e) => setMinDurationMs(e.target.value)}
                className="h-8 w-24 text-xs"
              />
              <Input
                aria-label="Minimum cost USD"
                type="number"
                min={0}
                step="0.0001"
                placeholder="Min $"
                value={minCostUsd}
                onChange={(e) => setMinCostUsd(e.target.value)}
                className="h-8 w-24 text-xs"
              />
            </div>

            <div className="flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={toggleDurationSort}
              >
                <ArrowUpDown className="h-3.5 w-3.5" />
                {sortBy === 'duration_ms'
                  ? `Duration (${sortOrder})`
                  : 'Sort: Start time (desc)'}
              </Button>
              {(search ||
              statusFilter ||
              modelFilter ||
              providerFilter ||
              provenanceFilter ||
              startDate ||
              endDate ||
              minDurationMs ||
              minCostUsd) ? (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setSearchInput('');
                    setSearch('');
                    setStatusFilter('');
                    setModelFilter('');
                    setProviderFilter('');
                    setProvenanceFilter('');
                    setStartDate('');
                    setEndDate('');
                    setMinDurationMs('');
                    setMinCostUsd('');
                    setSortBy('start_time');
                    setSortOrder('desc');
                    setPage(1);
                  }}
                >
                  Clear filters
                </Button>
              ) : null}
            </div>
          </div>
        </CardContent>
      </Card>

      {tracesQuery.error ? (
        <ErrorStatePanel
          message={(tracesQuery.error as Error).message}
          onRetry={() => void tracesQuery.refetch()}
        />
      ) : tracesQuery.isLoading ? (
        <LoadingPanel rows={6} />
      ) : traces.length === 0 ? (
        <EmptyStatePanel
          icon={<Activity className="h-7 w-7" />}
          title="No traces match your filters"
          description="Submit a trace via the Python SDK or broaden your search/date filters."
          action={
            <Button asChild variant="outline" size="sm">
              <Link href="/onboarding">SDK Onboarding Guide</Link>
            </Button>
          }
        />
      ) : (
        <Card>
          <CardContent className="p-0">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Trace Name</TableHead>
                  <TableHead>Trace ID</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Provenance</TableHead>
                  <TableHead>Start Time</TableHead>
                  <TableHead>Duration</TableHead>
                  <TableHead>Model / Provider</TableHead>
                  <TableHead className="text-right">Tokens</TableHead>
                  <TableHead className="text-right">Est. Cost</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {traces.map((t) => {
                  const summaryParts = [...t.providers, ...t.models];
                  return (
                    <TableRow key={t.trace_id}>
                      <TableCell className="font-medium">
                        <Link
                          href={`/traces/${t.trace_id}`}
                          className="text-primary hover:underline"
                        >
                          {t.name || 'Unnamed trace'}
                        </Link>
                      </TableCell>
                      <TableCell className="font-mono text-[11px] text-muted-foreground">
                        <Link href={`/traces/${t.trace_id}`} className="hover:underline">
                          {t.trace_id.slice(0, 13)}…
                        </Link>
                      </TableCell>
                      <TableCell>
                        <TraceStatusBadge status={t.status} />
                      </TableCell>
                      <TableCell>
                        <ProvenanceBadge provenance={t.provenance} />
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-muted-foreground">
                        {formatTimestamp(t.start_time)}
                      </TableCell>
                      <TableCell className="whitespace-nowrap tabular-nums">
                        {formatDurationMs(t.duration_ms)}
                      </TableCell>
                      <TableCell className="max-w-[200px] truncate text-muted-foreground">
                        {summaryParts.length > 0 ? summaryParts.join(' · ') : '—'}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatTokens(t.total_tokens)}
                      </TableCell>
                      <TableCell className="text-right whitespace-nowrap tabular-nums">
                        {Object.keys(t.cost_by_currency).length > 0
                          ? formatCostByCurrency(t.cost_by_currency)
                          : '—'}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>

            {meta ? (
              <div className="flex items-center justify-between border-t px-4 py-3 text-xs text-muted-foreground">
                <span>
                  Page {meta.page} · {meta.total} total trace{meta.total === 1 ? '' : 's'}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={!meta.has_prev}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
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
