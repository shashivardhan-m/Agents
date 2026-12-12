import type { SpanNode, TraceTree } from './types';

export interface FlattenedSpanRow {
  span: SpanNode;
  depth: number;
  hasChildren: boolean;
  offsetPercent: number;
  widthPercent: number;
  offsetMs: number;
  durationMs: number;
  durationMissing: boolean;
  isInProgress: boolean;
}

export interface TimelineBounds {
  traceStartMs: number;
  traceEndMs: number;
  totalDurationMs: number;
}

function parseMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isNaN(parsed) ? null : parsed;
}

function collectAllSpansIterative(roots: SpanNode[]): SpanNode[] {
  const all: SpanNode[] = [];
  const stack: SpanNode[] = [...roots].reverse();
  const seen = new Set<string>();
  while (stack.length > 0) {
    const cur = stack.pop()!;
    if (seen.has(cur.span_id)) continue;
    seen.add(cur.span_id);
    all.push(cur);
    for (let i = cur.children.length - 1; i >= 0; i -= 1) {
      stack.push(cur.children[i]);
    }
  }
  return all;
}

export function computeTimelineBounds(trace: TraceTree): TimelineBounds {
  const allSpans = collectAllSpansIterative(trace.spans);
  const startCandidates: number[] = [];
  const endCandidates: number[] = [];

  const traceStart = parseMs(trace.start_time);
  if (traceStart !== null) startCandidates.push(traceStart);

  const traceEnd = parseMs(trace.end_time);
  if (traceEnd !== null) endCandidates.push(traceEnd);

  if (traceStart !== null && trace.duration_ms !== null && trace.duration_ms >= 0) {
    endCandidates.push(traceStart + trace.duration_ms);
  }

  for (const span of allSpans) {
    const sStart = parseMs(span.start_time);
    if (sStart !== null) {
      startCandidates.push(sStart);
      const sEnd = parseMs(span.end_time);
      if (sEnd !== null) {
        endCandidates.push(sEnd);
      } else if (span.duration_ms !== null && span.duration_ms >= 0) {
        endCandidates.push(sStart + span.duration_ms);
      } else {
        endCandidates.push(sStart);
      }
    }
  }

  const minStart = startCandidates.length > 0 ? Math.min(...startCandidates) : 0;
  const maxEnd = endCandidates.length > 0 ? Math.max(...endCandidates) : minStart;
  const totalDurationMs = Math.max(0, maxEnd - minStart);

  return {
    traceStartMs: minStart,
    traceEndMs: maxEnd,
    totalDurationMs,
  };
}

function matchesSearch(span: SpanNode, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    span.span_name.toLowerCase().includes(q) ||
    span.span_id.toLowerCase().includes(q) ||
    span.span_type.toLowerCase().includes(q) ||
    (span.model ?? '').toLowerCase().includes(q) ||
    (span.provider ?? '').toLowerCase().includes(q) ||
    (span.error_type ?? '').toLowerCase().includes(q)
  );
}

export function flattenSpanTreeForWaterfall(
  trace: TraceTree,
  collapsedSpanIds: Set<string>,
  searchQuery: string = '',
): { rows: FlattenedSpanRow[]; bounds: TimelineBounds } {
  const bounds = computeTimelineBounds(trace);
  const normalizedQuery = searchQuery.trim().toLowerCase();

  // Compute which nodes should remain visible when search is active (matches or has matching descendant)
  const visibleDuringSearch = new Set<string>();
  if (normalizedQuery) {
    const postOrder: { node: SpanNode; parentId: string | null }[] = [];
    const stack: { node: SpanNode; parentId: string | null }[] = [...trace.spans]
      .reverse()
      .map((node) => ({ node, parentId: null }));
    const parentLookup = new Map<string, string | null>();
    while (stack.length > 0) {
      const item = stack.pop()!;
      postOrder.push(item);
      parentLookup.set(item.node.span_id, item.parentId);
      for (let i = item.node.children.length - 1; i >= 0; i -= 1) {
        stack.push({ node: item.node.children[i], parentId: item.node.span_id });
      }
    }
    for (const { node } of postOrder) {
      if (matchesSearch(node, normalizedQuery)) {
        let cur: string | null = node.span_id;
        while (cur) {
          visibleDuringSearch.add(cur);
          cur = parentLookup.get(cur) ?? null;
        }
      }
    }
  }

  const rows: FlattenedSpanRow[] = [];
  const stack: { node: SpanNode; depth: number }[] = [...trace.spans]
    .reverse()
    .map((node) => ({ node, depth: 0 }));

  while (stack.length > 0) {
    const { node, depth } = stack.pop()!;
    if (normalizedQuery && !visibleDuringSearch.has(node.span_id)) {
      continue;
    }

    const startMs = parseMs(node.start_time) ?? bounds.traceStartMs;
    const endMs = parseMs(node.end_time);
    const hasExplicitDuration =
      node.duration_ms !== null && node.duration_ms !== undefined && node.duration_ms >= 0;

    const computedDurationMs =
      endMs !== null
        ? Math.max(0, endMs - startMs)
        : hasExplicitDuration
          ? node.duration_ms!
          : Math.max(0, bounds.traceEndMs - startMs);

    const durationMissing = endMs === null && !hasExplicitDuration;
    const isInProgress = node.status === 'created' || node.status === 'started';
    const offsetMs = Math.max(0, startMs - bounds.traceStartMs);

    let offsetPercent = 0;
    let widthPercent = 100;
    if (bounds.totalDurationMs > 0) {
      offsetPercent = Math.min(100, Math.max(0, (offsetMs / bounds.totalDurationMs) * 100));
      const rawWidth = (computedDurationMs / bounds.totalDurationMs) * 100;
      widthPercent = Math.min(100 - offsetPercent, Math.max(computedDurationMs === 0 ? 0.8 : 1.2, rawWidth));
    } else {
      offsetPercent = 0;
      widthPercent = computedDurationMs === 0 ? 1.5 : 100;
    }

    const hasChildren = node.children.length > 0;
    rows.push({
      span: node,
      depth,
      hasChildren,
      offsetPercent,
      widthPercent,
      offsetMs,
      durationMs: computedDurationMs,
      durationMissing,
      isInProgress,
    });

    const isCollapsed = !normalizedQuery && collapsedSpanIds.has(node.span_id);
    if (!isCollapsed && hasChildren) {
      for (let i = node.children.length - 1; i >= 0; i -= 1) {
        stack.push({ node: node.children[i], depth: depth + 1 });
      }
    }
  }

  return { rows, bounds };
}
