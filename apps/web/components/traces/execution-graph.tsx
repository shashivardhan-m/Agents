'use client';

import { useMemo } from 'react';
import { Badge } from '@/components/ui/badge';
import { formatCurrencyAmount, formatDurationMs, formatTokens } from '@/lib/format';
import type { SpanNode } from '@/lib/types';

interface PositionedNode {
  span: SpanNode;
  depth: number;
  row: number;
  x: number;
  y: number;
  parentX: number | null;
  parentY: number | null;
  routeDecision: string | null;
  serviceName: string | null;
}

const NODE_W = 210;
const NODE_H = 68;
const X_GAP = 64;
const Y_GAP = 22;

function extractServiceName(span: SpanNode): string | null {
  const res = span.attributes?.['otel.resource'];
  if (res && typeof res === 'object' && 'service.name' in res) {
    return String((res as Record<string, unknown>)['service.name']);
  }
  return null;
}

export function ExecutionGraph({
  spans,
  selectedSpanId,
  onSelectSpan,
}: {
  spans: SpanNode[];
  selectedSpanId: string | null;
  onSelectSpan: (spanId: string) => void;
}) {
  const layout = useMemo(() => {
    const nodes: PositionedNode[] = [];
    let currentRow = 0;

    function visit(
      node: SpanNode,
      depth: number,
      parentX: number | null,
      parentY: number | null,
    ): void {
      const row = currentRow++;
      const x = 16 + depth * (NODE_W + X_GAP);
      const y = 16 + row * (NODE_H + Y_GAP);
      const routeRaw = node.attributes?.['langgraph.route_decision'];
      nodes.push({
        span: node,
        depth,
        row,
        x,
        y,
        parentX,
        parentY,
        routeDecision: routeRaw !== undefined ? String(routeRaw) : null,
        serviceName: extractServiceName(node),
      });
      for (const child of node.children ?? []) {
        visit(child, depth + 1, x, y);
      }
    }

    for (const root of spans) {
      visit(root, 0, null, null);
    }

    const maxDepth = nodes.reduce((m, n) => Math.max(m, n.depth), 0);
    const width = Math.max(520, 32 + (maxDepth + 1) * NODE_W + maxDepth * X_GAP);
    const height = Math.max(220, 32 + nodes.length * (NODE_H + Y_GAP));
    return { nodes, width, height };
  }, [spans]);

  if (layout.nodes.length === 0) {
    return (
      <div className="p-8 text-center text-xs text-muted-foreground">
        No spans recorded to render an execution graph.
      </div>
    );
  }

  return (
    <div className="space-y-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          Execution flow DAG across {layout.nodes.length} span
          {layout.nodes.length === 1 ? '' : 's'} (click any node to inspect details)
        </span>
        <span className="sr-only">
          Interactive trace execution graph with keyboard-focusable node controls below.
        </span>
      </div>

      <div className="overflow-auto rounded-md border bg-muted/20 p-2">
        <svg
          width={layout.width}
          height={layout.height}
          role="img"
          aria-label="Trace execution graph showing parent-child span call hierarchy"
          className="block"
        >
          {layout.nodes.map((n) => {
            if (n.parentX === null || n.parentY === null) return null;
            const startX = n.parentX + NODE_W;
            const startY = n.parentY + NODE_H / 2;
            const endX = n.x;
            const endY = n.y + NODE_H / 2;
            const midX = (startX + endX) / 2;
            const stroke = n.span.status === 'error' ? 'hsl(var(--destructive))' : 'hsl(var(--border))';
            return (
              <g key={`edge-${n.span.span_id}`}>
                <path
                  d={`M ${startX} ${startY} C ${midX} ${startY}, ${midX} ${endY}, ${endX} ${endY}`}
                  fill="none"
                  stroke={stroke}
                  strokeWidth={1.75}
                />
                {n.routeDecision ? (
                  <text
                    x={midX}
                    y={Math.min(startY, endY) - 4}
                    fontSize={10}
                    fill="hsl(var(--primary))"
                    textAnchor="middle"
                  >
                    route → {n.routeDecision}
                  </text>
                ) : null}
              </g>
            );
          })}

          {layout.nodes.map((n) => {
            const isSelected = selectedSpanId === n.span.span_id;
            const isError = n.span.status === 'error';
            return (
              <g
                key={n.span.span_id}
                transform={`translate(${n.x}, ${n.y})`}
                role="button"
                tabIndex={0}
                aria-label={`Span ${n.span.span_name}, type ${n.span.span_type}, status ${n.span.status}`}
                onClick={() => onSelectSpan(n.span.span_id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectSpan(n.span.span_id);
                  }
                }}
                className="cursor-pointer focus:outline-none"
              >
                <rect
                  width={NODE_W}
                  height={NODE_H}
                  rx={6}
                  fill="hsl(var(--card))"
                  stroke={
                    isSelected
                      ? 'hsl(var(--primary))'
                      : isError
                        ? 'hsl(var(--destructive))'
                        : 'hsl(var(--border))'
                  }
                  strokeWidth={isSelected ? 2.25 : 1.25}
                />
                <text
                  x={10}
                  y={19}
                  fontSize={10}
                  fontWeight={600}
                  fill={isError ? 'hsl(var(--destructive))' : 'hsl(var(--primary))'}
                >
                  {n.span.span_type.toUpperCase()}
                  {n.serviceName ? ` · ${n.serviceName.slice(0, 18)}` : ''}
                </text>
                <text x={10} y={37} fontSize={12} fontWeight={600} fill="hsl(var(--foreground))">
                  {n.span.span_name.length > 24
                    ? `${n.span.span_name.slice(0, 23)}…`
                    : n.span.span_name}
                </text>
                <text x={10} y={55} fontSize={10} fill="hsl(var(--muted-foreground))">
                  {formatDurationMs(n.span.duration_ms)}
                  {n.span.total_tokens !== null ? ` · ${formatTokens(n.span.total_tokens)} tok` : ''}
                  {n.span.estimated_cost !== null
                    ? ` · ${formatCurrencyAmount(n.span.estimated_cost, n.span.currency)}`
                    : ''}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Screen-reader / keyboard accessible flat list alternative for the DAG */}
      <div className="flex flex-wrap gap-1.5" aria-label="Execution graph nodes quick jump">
        {layout.nodes.map((n) => (
          <button
            key={`btn-${n.span.span_id}`}
            type="button"
            onClick={() => onSelectSpan(n.span.span_id)}
            className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-[11px] transition-colors ${
              selectedSpanId === n.span.span_id
                ? 'border-primary bg-accent font-medium text-foreground'
                : 'bg-background text-muted-foreground hover:bg-muted'
            }`}
          >
            <Badge variant={n.span.status === 'error' ? 'destructive' : 'secondary'}>
              {n.span.span_type}
            </Badge>
            <span>{n.span.span_name}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
