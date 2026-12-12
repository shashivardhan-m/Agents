import { describe, expect, it } from 'vitest';
import type { SpanNode, TraceTree } from '@/lib/types';
import { computeTimelineBounds, flattenSpanTreeForWaterfall } from '@/lib/waterfall';

function makeSpan(overrides: Partial<SpanNode>): SpanNode {
  return {
    span_id: 's-1',
    parent_span_id: null,
    span_name: 'span',
    span_type: 'custom',
    status: 'ended',
    start_time: '2026-02-01T10:00:00.000Z',
    end_time: '2026-02-01T10:00:01.000Z',
    duration_ms: 1000,
    provider: null,
    model: null,
    input_tokens: null,
    output_tokens: null,
    total_tokens: null,
    estimated_cost: null,
    currency: 'USD',
    error_type: null,
    sanitized_error: null,
    attributes: null,
    children: [],
    ...overrides,
  };
}

function makeTrace(spans: SpanNode[], overrides: Partial<TraceTree> = {}): TraceTree {
  return {
    trace_id: 't-1',
    project_id: 'p-1',
    name: 'trace',
    status: 'ended',
    start_time: '2026-02-01T10:00:00.000Z',
    end_time: '2026-02-01T10:00:01.000Z',
    duration_ms: 1000,
    environment: 'development',
    metadata: null,
    created_at: '2026-02-01T10:00:00.000Z',
    span_count: spans.length,
    input_tokens: null,
    output_tokens: null,
    total_tokens: null,
    cost_by_currency: {},
    sanitized_error: null,
    spans,
    ...overrides,
  };
}

describe('waterfall timeline calculations', () => {
  it('computes accurate relative offsets and widths from timestamps', () => {
    const child = makeSpan({
      span_id: 'child',
      parent_span_id: 'root',
      span_name: 'llm-call',
      span_type: 'llm',
      start_time: '2026-02-01T10:00:00.250Z',
      end_time: '2026-02-01T10:00:00.750Z',
      duration_ms: 500,
    });
    const root = makeSpan({
      span_id: 'root',
      span_name: 'agent',
      span_type: 'agent',
      children: [child],
    });
    const trace = makeTrace([root]);

    const bounds = computeTimelineBounds(trace);
    expect(bounds.totalDurationMs).toBe(1000);

    const { rows } = flattenSpanTreeForWaterfall(trace, new Set());
    expect(rows).toHaveLength(2);
    expect(rows[0].depth).toBe(0);
    expect(rows[0].offsetPercent).toBe(0);
    expect(rows[0].widthPercent).toBe(100);

    expect(rows[1].depth).toBe(1);
    expect(rows[1].offsetMs).toBe(250);
    expect(rows[1].durationMs).toBe(500);
    expect(rows[1].offsetPercent).toBe(25);
    expect(rows[1].widthPercent).toBe(50);
  });

  it('handles empty traces, multiple roots, zero-duration, missing duration, and in-progress spans', () => {
    const empty = makeTrace([]);
    expect(flattenSpanTreeForWaterfall(empty, new Set()).rows).toEqual([]);

    const r1 = makeSpan({
      span_id: 'r1',
      span_name: 'instant',
      start_time: '2026-02-01T10:00:00.000Z',
      end_time: '2026-02-01T10:00:00.000Z',
      duration_ms: 0,
    });
    const r2 = makeSpan({
      span_id: 'r2',
      span_name: 'running',
      status: 'started',
      start_time: '2026-02-01T10:00:00.500Z',
      end_time: null,
      duration_ms: null,
    });

    const multiTrace = makeTrace([r1, r2], { status: 'started', end_time: null, duration_ms: null });
    const { rows } = flattenSpanTreeForWaterfall(multiTrace, new Set());
    expect(rows).toHaveLength(2);
    expect(rows[0].durationMs).toBe(0);
    expect(rows[0].widthPercent).toBeGreaterThan(0);
    expect(rows[1].durationMissing).toBe(true);
    expect(rows[1].isInProgress).toBe(true);
  });

  it('supports collapse/expand and span search filtering with ancestor retention', () => {
    const gc = makeSpan({
      span_id: 'gc',
      parent_span_id: 'child',
      span_name: 'openai-gpt4',
      model: 'gpt-4o',
    });
    const child = makeSpan({
      span_id: 'child',
      parent_span_id: 'root',
      span_name: 'retriever',
      children: [gc],
    });
    const sibling = makeSpan({
      span_id: 'sib',
      parent_span_id: 'root',
      span_name: 'unrelated-tool',
    });
    const root = makeSpan({
      span_id: 'root',
      span_name: 'agent-root',
      children: [child, sibling],
    });
    const trace = makeTrace([root]);

    // Collapsed root hides descendants
    const collapsed = flattenSpanTreeForWaterfall(trace, new Set(['root']));
    expect(collapsed.rows.map((r) => r.span.span_id)).toEqual(['root']);

    // Search for gpt-4o keeps root + child + gc and excludes sibling
    const searched = flattenSpanTreeForWaterfall(trace, new Set(['root']), 'gpt-4o');
    expect(searched.rows.map((r) => r.span.span_id)).toEqual(['root', 'child', 'gc']);
  });
});
