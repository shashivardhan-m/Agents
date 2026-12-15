'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Clock,
  Database,
  Eye,
  EyeOff,
  GitBranch,
  ListTree,
  Search,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
  CopyButton,
  EmptyStatePanel,
  EnvironmentBadge,
  ErrorStatePanel,
  LoadingPanel,
  ProvenanceBadge,
  TraceStatusBadge,
} from '@/components/common/state-panels';
import { ExecutionGraph } from '@/components/traces/execution-graph';
import { ApiError, apiRequest, proxyPath } from '@/lib/api-client';
import {
  formatCostByCurrency,
  formatCurrencyAmount,
  formatDurationMs,
  formatTimestamp,
  formatTokens,
} from '@/lib/format';
import type { SpanNode, SpanType, TraceTree } from '@/lib/types';
import { flattenSpanTreeForWaterfall } from '@/lib/waterfall';
import { useWorkspace } from '@/lib/workspace-context';

function spanTypeBadgeVariant(spanType: SpanType) {
  switch (spanType) {
    case 'llm':
      return 'default';
    case 'agent':
    case 'retrieval':
    case 'embedding':
      return 'success';
    case 'tool':
    case 'chain':
      return 'warning';
    default:
      return 'secondary';
  }
}

export function TraceWaterfallView({ traceId }: { traceId: string }) {
  const { activeProject, orgsLoading, projectsLoading } = useWorkspace();
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(() => new Set());
  const [spanSearch, setSpanSearch] = useState('');
  const [selectedSpanId, setSelectedSpanId] = useState<string | null>(null);
  const [revealAttributes, setRevealAttributes] = useState(false);
  const [showAllSpans, setShowAllSpans] = useState(false);

  const traceQuery = useQuery({
    queryKey: ['trace-detail', activeProject?.id ?? null, traceId],
    enabled: Boolean(activeProject?.id),
    queryFn: () =>
      apiRequest<TraceTree>(
        proxyPath(`projects/${activeProject!.id}/traces/${encodeURIComponent(traceId)}`),
      ),
  });

  const trace = traceQuery.data;

  const { rows, bounds } = useMemo(() => {
    if (!trace) {
      return {
        rows: [],
        bounds: { traceStartMs: 0, traceEndMs: 0, totalDurationMs: 0 },
      };
    }
    return flattenSpanTreeForWaterfall(trace, collapsedIds, spanSearch);
  }, [trace, collapsedIds, spanSearch]);

  const selectedSpan: SpanNode | null = useMemo(() => {
    if (!trace) return null;
    const targetId = selectedSpanId ?? rows[0]?.span.span_id ?? null;
    if (!targetId) return null;
    const match = rows.find((r) => r.span.span_id === targetId);
    if (match) return match.span;
    // Iterative lookup if collapsed
    const stack = [...trace.spans];
    while (stack.length > 0) {
      const cur = stack.pop()!;
      if (cur.span_id === targetId) return cur;
      stack.push(...cur.children);
    }
    return rows[0]?.span ?? null;
  }, [trace, rows, selectedSpanId]);

  const toggleCollapse = (spanId: string) => {
    setCollapsedIds((prev) => {
      const next = new Set(prev);
      if (next.has(spanId)) {
        next.delete(spanId);
      } else {
        next.add(spanId);
      }
      return next;
    });
  };

  const expandAll = () => setCollapsedIds(new Set());

  const collapseAll = () => {
    if (!trace) return;
    const next = new Set<string>();
    const stack = [...trace.spans];
    while (stack.length > 0) {
      const cur = stack.pop()!;
      if (cur.children.length > 0) {
        next.add(cur.span_id);
        stack.push(...cur.children);
      }
    }
    setCollapsedIds(next);
  };

  if (orgsLoading || projectsLoading || traceQuery.isLoading) {
    return <LoadingPanel rows={8} />;
  }

  if (!activeProject) {
    return (
      <EmptyStatePanel
        title="No active project"
        description="Select a project to inspect trace details."
      />
    );
  }

  if (traceQuery.error) {
    const err = traceQuery.error as ApiError;
    if (err.status === 404 || err.status === 403) {
      return (
        <EmptyStatePanel
          title={err.status === 403 ? 'Access denied' : 'Trace not found'}
          description={err.message}
          action={
            <Button asChild size="sm" variant="outline">
              <Link href="/traces">Back to Trace Explorer</Link>
            </Button>
          }
        />
      );
    }
    return (
      <ErrorStatePanel
        message={err.message}
        onRetry={() => void traceQuery.refetch()}
      />
    );
  }

  if (!trace) {
    return null;
  }

  return (
    <div className="space-y-4">
      {/* Top breadcrumb & actions */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Button asChild variant="outline" size="sm">
            <Link href="/traces">
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </Link>
          </Button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg font-semibold tracking-tight">
                {trace.name || 'Unnamed trace'}
              </h1>
              <TraceStatusBadge status={trace.status} />
              <EnvironmentBadge environment={trace.environment} />
              <ProvenanceBadge provenance={trace.provenance} />
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
              <span className="break-all font-mono">{trace.trace_id}</span>
              <span>·</span>
              <span>Project: {activeProject.name}</span>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button asChild size="sm" variant="outline">
            <Link href={`/evaluations?trace_id=${encodeURIComponent(trace.trace_id)}`}>
              <ClipboardCheck className="h-3.5 w-3.5" />
              Evaluate Trace
            </Link>
          </Button>
          <Button asChild size="sm" variant="outline">
            <Link href={`/datasets?from_trace=${encodeURIComponent(trace.trace_id)}`}>
              <Database className="h-3.5 w-3.5" />
              Capture to Dataset
            </Link>
          </Button>
          <CopyButton value={trace.trace_id} label="Copy Trace ID" />
        </div>
      </div>

      {/* Trace Metadata Summary Strip */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Card>
          <CardHeader className="p-3 pb-1">
            <CardDescription>Start / End</CardDescription>
          </CardHeader>
          <CardContent className="p-3 pt-0 text-xs">
            <div>{formatTimestamp(trace.start_time)}</div>
            <div className="text-muted-foreground">{formatTimestamp(trace.end_time)}</div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="p-3 pb-1">
            <CardDescription>Total Duration</CardDescription>
          </CardHeader>
          <CardContent className="p-3 pt-0 text-sm font-semibold tabular-nums">
            {formatDurationMs(trace.duration_ms)}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="p-3 pb-1">
            <CardDescription>Spans</CardDescription>
          </CardHeader>
          <CardContent className="p-3 pt-0 text-sm font-semibold tabular-nums">
            {trace.span_count}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="p-3 pb-1">
            <CardDescription>Token Usage</CardDescription>
          </CardHeader>
          <CardContent className="p-3 pt-0 text-xs">
            <div className="text-sm font-semibold tabular-nums">
              {formatTokens(trace.total_tokens)}
            </div>
            <div className="text-muted-foreground">
              In: {formatTokens(trace.input_tokens)} · Out: {formatTokens(trace.output_tokens)}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="p-3 pb-1">
            <CardDescription>Estimated Cost</CardDescription>
          </CardHeader>
          <CardContent className="p-3 pt-0 text-sm font-semibold tabular-nums">
            {formatCostByCurrency(trace.cost_by_currency)}
          </CardContent>
        </Card>
      </div>

      {trace.sanitized_error ? (
        <Card className="border-destructive/30 bg-destructive/5">
          <CardContent className="flex items-start gap-2.5 p-3 text-xs text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <span className="font-semibold">Sanitized Execution Error: </span>
              <span>{trace.sanitized_error}</span>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {/* Waterfall / Execution Graph + Span Inspector Split */}
      <div className="grid gap-4 lg:grid-cols-12">
        {/* Waterfall + Execution Graph Panel */}
        <Card className="min-w-0 lg:col-span-8">
          <Tabs defaultValue="waterfall">
            <CardHeader className="flex flex-col gap-3 border-b p-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <CardTitle>Execution Waterfall</CardTitle>
                  <TabsList className="h-7">
                    <TabsTrigger value="waterfall" className="h-5 px-2 text-[11px]">
                      <ListTree className="mr-1 h-3 w-3" /> Waterfall
                    </TabsTrigger>
                    <TabsTrigger value="graph" className="h-5 px-2 text-[11px]">
                      <GitBranch className="mr-1 h-3 w-3" /> Execution Graph
                    </TabsTrigger>
                  </TabsList>
                </div>
                <CardDescription>
                  Span hierarchy and timing bars computed from actual timestamps (span total:{' '}
                  {formatDurationMs(bounds.totalDurationMs)})
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-muted-foreground" />
                  <Input
                    aria-label="Search within spans"
                    placeholder="Search spans…"
                    value={spanSearch}
                    onChange={(e) => setSpanSearch(e.target.value)}
                    className="h-7 w-44 pl-7 text-xs"
                  />
                </div>
                <Button type="button" variant="outline" size="sm" onClick={expandAll}>
                  Expand all
                </Button>
                <Button type="button" variant="outline" size="sm" onClick={collapseAll}>
                  Collapse all
                </Button>
              </div>
            </CardHeader>

            <CardContent className="p-0">
              <TabsContent value="waterfall" className="m-0">
                {trace.spans.length === 0 ? (
                  <div className="p-8 text-center text-xs text-muted-foreground">
                    This trace has no recorded spans.
                  </div>
                ) : rows.length === 0 ? (
                  <div className="p-8 text-center text-xs text-muted-foreground">
                    No spans match &ldquo;{spanSearch}&rdquo;.
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <div className="min-w-[620px]">
                      {/* Timeline Header */}
                      <div className="grid grid-cols-12 border-b bg-muted/40 px-3 py-2 text-[11px] font-medium text-muted-foreground">
                        <div className="col-span-5">Span Hierarchy</div>
                        <div className="col-span-2 text-right pr-3">Duration</div>
                        <div className="col-span-5 flex items-center justify-between">
                          <span>0 ms</span>
                          <span>{formatDurationMs(bounds.totalDurationMs / 2)}</span>
                          <span>{formatDurationMs(bounds.totalDurationMs)}</span>
                        </div>
                      </div>

                      {/* Waterfall Rows (windowed safely for very large traces) */}
                      <div role="tree" aria-label="Span execution waterfall" className="divide-y">
                        {(showAllSpans ? rows : rows.slice(0, 150)).map((row) => {
                          const { span } = row;
                          const isSelected = selectedSpan?.span_id === span.span_id;
                          const isCollapsed = collapsedIds.has(span.span_id);
                          const isError = span.status === 'error';

                          return (
                            <div
                              key={span.span_id}
                              role="treeitem"
                              aria-selected={isSelected}
                              tabIndex={0}
                              onClick={() => setSelectedSpanId(span.span_id)}
                              onKeyDown={(e) => {
                                if (e.key === 'Enter' || e.key === ' ') {
                                  e.preventDefault();
                                  setSelectedSpanId(span.span_id);
                                }
                              }}
                              data-testid={`waterfall-row-${span.span_id}`}
                              className={`grid cursor-pointer grid-cols-12 items-center px-3 py-2 text-xs transition-colors focus:outline-none focus:ring-2 focus:ring-inset focus:ring-ring ${
                                isSelected ? 'bg-accent/70' : 'hover:bg-muted/40'
                              }`}
                            >
                              {/* Span Tree Cell */}
                              <div
                                className="col-span-5 flex min-w-0 items-center gap-1.5 pr-2"
                                style={{ paddingLeft: `${row.depth * 16}px` }}
                              >
                                {row.hasChildren ? (
                                  <button
                                    type="button"
                                    aria-label={isCollapsed ? 'Expand span' : 'Collapse span'}
                                    className="rounded p-0.5 hover:bg-muted"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleCollapse(span.span_id);
                                    }}
                                  >
                                    {isCollapsed ? (
                                      <ChevronRight className="h-3.5 w-3.5" />
                                    ) : (
                                      <ChevronDown className="h-3.5 w-3.5" />
                                    )}
                                  </button>
                                ) : (
                                  <span className="inline-block w-4 shrink-0" />
                                )}

                                <Badge
                                  variant={spanTypeBadgeVariant(span.span_type)}
                                  className="shrink-0 uppercase text-[10px]"
                                >
                                  {span.span_type}
                                </Badge>
                                <span className="truncate font-medium">{span.span_name}</span>
                                {isError ? (
                                  <AlertCircle
                                    className="h-3.5 w-3.5 shrink-0 text-destructive"
                                    aria-label="Span error"
                                  />
                                ) : null}
                              </div>

                              {/* Duration Cell */}
                              <div className="col-span-2 pr-3 text-right font-mono text-[11px] tabular-nums text-muted-foreground">
                                {row.durationMissing ? (
                                  <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400">
                                    <Clock className="h-3 w-3" />
                                    {row.isInProgress ? 'running' : 'n/a'}
                                  </span>
                                ) : (
                                  formatDurationMs(row.durationMs)
                                )}
                              </div>

                              {/* Timing Bar Cell */}
                              <div className="col-span-5 relative h-5 rounded bg-muted/50">
                                <div
                                  data-testid={`waterfall-bar-${span.span_id}`}
                                  title={`${span.span_name}: +${Math.round(row.offsetMs)}ms, dur ${Math.round(row.durationMs)}ms`}
                                  style={{
                                    left: `${row.offsetPercent}%`,
                                    width: `${row.widthPercent}%`,
                                  }}
                                  className={`absolute top-1 h-3 rounded-sm ${
                                    isError
                                      ? 'bg-destructive'
                                      : row.isInProgress
                                        ? 'bg-amber-500'
                                        : span.span_type === 'llm'
                                          ? 'bg-primary'
                                          : 'bg-emerald-500'
                                  }`}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                      {!showAllSpans && rows.length > 150 ? (
                        <div className="flex items-center justify-between border-t bg-muted/20 px-3 py-2 text-xs">
                          <span className="text-muted-foreground">
                            Showing first 150 of {rows.length} spans for fast rendering.
                          </span>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => setShowAllSpans(true)}
                          >
                            Show all {rows.length} spans
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                )}
              </TabsContent>

              <TabsContent value="graph" className="m-0">
                <ExecutionGraph
                  spans={trace.spans}
                  selectedSpanId={selectedSpan?.span_id ?? null}
                  onSelectSpan={(id) => setSelectedSpanId(id)}
                />
              </TabsContent>
            </CardContent>
          </Tabs>
        </Card>

        {/* Inspector Drawer / Card */}
        <Card className="min-w-0 lg:col-span-4">
          <CardHeader className="border-b p-3">
            <CardTitle>Span Inspector</CardTitle>
            <CardDescription>
              {selectedSpan ? selectedSpan.span_name : 'Select a span from the waterfall'}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 p-3 text-xs">
            {selectedSpan ? (
              <>
                <div className="flex flex-wrap items-center gap-1.5">
                  <TraceStatusBadge status={selectedSpan.status} />
                  <Badge variant={spanTypeBadgeVariant(selectedSpan.span_type)}>
                    {selectedSpan.span_type}
                  </Badge>
                </div>

                <dl className="grid grid-cols-3 gap-y-2 border-t pt-2.5">
                  <dt className="text-muted-foreground">Span ID</dt>
                  <dd className="col-span-2 truncate font-mono">{selectedSpan.span_id}</dd>

                  <dt className="text-muted-foreground">Parent ID</dt>
                  <dd className="col-span-2 truncate font-mono">
                    {selectedSpan.parent_span_id ?? 'root'}
                  </dd>

                  <dt className="text-muted-foreground">Start</dt>
                  <dd className="col-span-2">{formatTimestamp(selectedSpan.start_time)}</dd>

                  <dt className="text-muted-foreground">End</dt>
                  <dd className="col-span-2">{formatTimestamp(selectedSpan.end_time)}</dd>

                  <dt className="text-muted-foreground">Duration</dt>
                  <dd className="col-span-2 font-mono">
                    {formatDurationMs(selectedSpan.duration_ms)}
                  </dd>

                  <dt className="text-muted-foreground">Provider</dt>
                  <dd className="col-span-2">{selectedSpan.provider ?? '—'}</dd>

                  <dt className="text-muted-foreground">Model</dt>
                  <dd className="col-span-2">{selectedSpan.model ?? '—'}</dd>

                  <dt className="text-muted-foreground">Tokens</dt>
                  <dd className="col-span-2 font-mono">
                    {selectedSpan.total_tokens !== null
                      ? `${formatTokens(selectedSpan.total_tokens)} (in ${formatTokens(selectedSpan.input_tokens)} / out ${formatTokens(selectedSpan.output_tokens)})`
                      : '—'}
                  </dd>

                  <dt className="text-muted-foreground">Est. Cost</dt>
                  <dd className="col-span-2 font-mono">
                    {selectedSpan.estimated_cost !== null
                      ? formatCurrencyAmount(selectedSpan.estimated_cost, selectedSpan.currency)
                      : 'Unknown'}
                  </dd>

                  <dt className="text-muted-foreground">TTFT / Streaming</dt>
                  <dd className="col-span-2 font-mono">
                    {selectedSpan.time_to_first_token_ms !== null &&
                    selectedSpan.time_to_first_token_ms !== undefined
                      ? formatDurationMs(selectedSpan.time_to_first_token_ms)
                      : '—'}
                    {selectedSpan.is_streaming ? ' (streaming)' : ''}
                  </dd>

                  <dt className="text-muted-foreground">Finish / Usage</dt>
                  <dd className="col-span-2 font-mono">
                    {selectedSpan.finish_reason ?? '—'} · {selectedSpan.usage_source ?? '—'}
                  </dd>

                  {selectedSpan.pricing_version ? (
                    <>
                      <dt className="text-muted-foreground">Pricing Version</dt>
                      <dd className="col-span-2 font-mono">{selectedSpan.pricing_version}</dd>
                    </>
                  ) : null}

                  {selectedSpan.provider_request_id ? (
                    <>
                      <dt className="text-muted-foreground">Provider Req ID</dt>
                      <dd className="col-span-2 truncate font-mono">
                        {selectedSpan.provider_request_id}
                      </dd>
                    </>
                  ) : null}
                </dl>

                {selectedSpan.error_type || selectedSpan.sanitized_error ? (
                  <div className="rounded-md border border-destructive/30 bg-destructive/10 p-2.5 text-destructive">
                    <div className="font-semibold">{selectedSpan.error_type ?? 'Error'}</div>
                    <div className="mt-1 break-words">{selectedSpan.sanitized_error}</div>
                  </div>
                ) : null}

                <div className="border-t pt-2.5">
                  <div className="mb-1.5 flex items-center justify-between">
                    <p className="font-medium">Span Attributes (Redacted by Default)</p>
                    {selectedSpan.attributes ? (
                      <button
                        type="button"
                        onClick={() => setRevealAttributes((v) => !v)}
                        className="inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] hover:bg-accent"
                      >
                        {revealAttributes ? (
                          <>
                            <EyeOff className="h-3 w-3" /> Hide raw
                          </>
                        ) : (
                          <>
                            <Eye className="h-3 w-3" /> Reveal raw
                          </>
                        )}
                      </button>
                    ) : null}
                  </div>
                  {selectedSpan.attributes?.traceparent ? (
                    <div className="mb-1.5 rounded border bg-muted/30 px-2 py-1 font-mono text-[10px] text-muted-foreground">
                      W3C traceparent: {String(selectedSpan.attributes.traceparent)}
                    </div>
                  ) : null}
                  <pre className="max-h-44 overflow-auto rounded border bg-muted/40 p-2 font-mono text-[11px]">
                    {!selectedSpan.attributes
                      ? 'No attributes captured (capture_content=False)'
                      : revealAttributes
                        ? JSON.stringify(selectedSpan.attributes, null, 2)
                        : JSON.stringify(
                            Object.fromEntries(
                              Object.entries(selectedSpan.attributes).map(([k, v]) => [
                                k,
                                /input|output|prompt|messages|secret|token|key/i.test(k) &&
                                !k.endsWith('_tokens') &&
                                typeof v === 'string'
                                  ? `[REDACTED ${v.length} chars — click Reveal]`
                                  : v,
                              ]),
                            ),
                            null,
                            2,
                          )}
                  </pre>
                </div>
              </>
            ) : (
              <p className="text-muted-foreground">No span selected.</p>
            )}

            <div className="border-t pt-2.5">
              <p className="mb-1.5 font-medium">Trace Metadata</p>
              <pre className="max-h-40 overflow-auto rounded border bg-muted/40 p-2 font-mono text-[11px]">
                {trace.metadata ? JSON.stringify(trace.metadata, null, 2) : 'No metadata'}
              </pre>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
