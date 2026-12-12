import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkspaceProvider } from '@/lib/workspace-context';
import { OverviewView } from '@/components/dashboard/overview-view';
import { TraceExplorerView } from '@/components/traces/trace-explorer-view';
import { TraceWaterfallView } from '@/components/traces/trace-waterfall-view';
import type { User } from '@/lib/types';

const replaceMock = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: replaceMock, refresh: vi.fn(), push: vi.fn() }),
  useSearchParams: () => mockSearchParams,
  usePathname: () => '/',
}));

vi.mock('recharts', async () => {
  const actual = await vi.importActual<typeof import('recharts')>('recharts');
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
      <div data-testid="chart-container">{children}</div>
    ),
  };
});

const USER: User = {
  id: 'u-1',
  email: 'dev@example.com',
  name: 'Dev User',
  status: 'active',
  created_at: '2026-02-01T00:00:00Z',
  updated_at: '2026-02-01T00:00:00Z',
};

function jsonRes(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderWithWorkspace(ui: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceProvider initialUser={USER}>{ui}</WorkspaceProvider>
    </QueryClientProvider>,
  );
}

describe('Phase 1D provenance, TTFT, streaming & provider telemetry UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    replaceMock.mockReset();
    mockSearchParams = new URLSearchParams();
  });

  it('displays TTFT, streaming count, provider errors, provenance breakdown and updates query on filter change', async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.includes('/organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            {
              id: 'p-1',
              org_id: 'o-1',
              name: 'Demo RAG',
              description: null,
              environment: 'development',
              created_at: '2026-02-01T00:00:00Z',
              updated_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/organizations')) {
        return jsonRes({
          organizations: [
            {
              id: 'o-1',
              name: 'Org 1',
              slug: 'org-1',
              role: 'owner',
              status: 'active',
              created_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/analytics/volume')) {
        return jsonRes({ bucket: 'day', data: [] });
      }
      if (url.includes('/analytics')) {
        return jsonRes({
          total_traces: 4,
          successful_executions: 3,
          failed_executions: 1,
          in_progress_executions: 0,
          success_rate: 0.75,
          failure_rate: 0.25,
          avg_duration_ms: 420,
          p50_duration_ms: 390,
          p95_duration_ms: 810,
          total_input_tokens: 500,
          total_output_tokens: 200,
          total_tokens: 700,
          estimated_cost_usd: 0.012,
          cost_by_currency: { USD: 0.012 },
          known_cost_spans: 3,
          unknown_cost_spans: 1,
          model_distribution: { 'llama-3.3-70b-versatile': 3 },
          provider_distribution: { groq: 3 },
          avg_ttft_ms: 84.5,
          p95_ttft_ms: 142.0,
          streaming_spans: 2,
          tool_error_spans: 1,
          provider_error_spans: 2,
          provenance_breakdown: {
            deterministic_fixture: 3,
            failure_demo: 1,
          },
          available_models: ['llama-3.3-70b-versatile'],
          available_providers: ['groq'],
          recent_failed_executions: [
            {
              trace_id: 'tr_fail_1',
              project_id: 'p-1',
              name: 'failure_demo_timeout',
              status: 'error',
              start_time: '2026-12-09T00:00:00Z',
              end_time: '2026-12-09T00:00:01Z',
              duration_ms: 1000,
              environment: 'development',
              provenance: 'failure_demo',
              metadata: null,
              created_at: '2026-12-09T00:00:00Z',
              span_count: 1,
              input_tokens: 0,
              output_tokens: 0,
              total_tokens: 0,
              cost_by_currency: {},
              models: ['llama-3.3-70b-versatile'],
              providers: ['groq'],
            },
          ],
        });
      }
      return jsonRes({});
    });

    renderWithWorkspace(<OverviewView />);

    await waitFor(() => {
      expect(screen.getByText(/Avg 85 ms/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/p95 TTFT: 142 ms · 2 streaming span\(s\)/i)).toBeInTheDocument();
    expect(screen.getByText(/2 provider · 1 tool/i)).toBeInTheDocument();
    expect(screen.getByText('groq: 3')).toBeInTheDocument();

    const user = userEvent.setup();
    const select = screen.getByLabelText('Filter overview by provenance');
    await user.selectOptions(select, 'failure_demo');

    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('provenance=failure_demo'))).toBe(true);
    });
  });

  it('filters traces by provenance in TraceExplorerView and renders ProvenanceBadge', async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.includes('/organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            {
              id: 'p-1',
              org_id: 'o-1',
              name: 'Demo RAG',
              description: null,
              environment: 'development',
              created_at: '2026-02-01T00:00:00Z',
              updated_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/organizations')) {
        return jsonRes({
          organizations: [
            {
              id: 'o-1',
              name: 'Org 1',
              slug: 'org-1',
              role: 'owner',
              status: 'active',
              created_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/analytics')) {
        return jsonRes({
          available_models: ['llama-3.3-70b-versatile'],
          available_providers: ['groq'],
          model_distribution: {},
          cost_by_currency: {},
          recent_failed_executions: [],
        });
      }
      if (url.includes('/traces')) {
        return jsonRes({
          data: [
            {
              trace_id: 'tr_rag_1',
              project_id: 'p-1',
              name: 'rag_agent_qa',
              status: 'ended',
              start_time: '2026-12-09T00:00:00Z',
              end_time: '2026-12-09T00:00:01Z',
              duration_ms: 450,
              environment: 'development',
              provenance: 'deterministic_fixture',
              metadata: null,
              created_at: '2026-12-09T00:00:00Z',
              span_count: 3,
              input_tokens: 120,
              output_tokens: 40,
              total_tokens: 160,
              cost_by_currency: { USD: 0.0001 },
              models: ['llama-3.3-70b-versatile'],
              providers: ['groq'],
            },
          ],
          meta: { total: 1, page: 1, page_size: 20, has_next: false, has_prev: false },
        });
      }
      return jsonRes({});
    });

    renderWithWorkspace(<TraceExplorerView />);

    await waitFor(() => {
      expect(screen.getByText('rag_agent_qa')).toBeInTheDocument();
    });
    expect(screen.getByTestId('provenance-badge-deterministic_fixture')).toBeInTheDocument();

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText('Filter by provenance'), 'live_provider');

    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('provenance=live_provider'))).toBe(true);
    });
  });

  it('shows TTFT, streaming status, finish reason, pricing version and provider request ID in TraceWaterfallView', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            {
              id: 'p-1',
              org_id: 'o-1',
              name: 'Demo RAG',
              description: null,
              environment: 'development',
              created_at: '2026-02-01T00:00:00Z',
              updated_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/organizations')) {
        return jsonRes({
          organizations: [
            {
              id: 'o-1',
              name: 'Org 1',
              slug: 'org-1',
              role: 'owner',
              status: 'active',
              created_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/traces/tr_stream_1')) {
        return jsonRes({
          trace_id: 'tr_stream_1',
          project_id: 'p-1',
          name: 'streaming_rag_trace',
          status: 'ended',
          start_time: '2026-12-09T00:00:00.000Z',
          end_time: '2026-12-09T00:00:01.000Z',
          duration_ms: 1000,
          environment: 'development',
          provenance: 'live_provider',
          metadata: null,
          created_at: '2026-12-09T00:00:00.000Z',
          span_count: 1,
          input_tokens: 100,
          output_tokens: 50,
          total_tokens: 150,
          cost_by_currency: { USD: 0.0001 },
          sanitized_error: null,
          spans: [
            {
              span_id: 'sp_llm_1',
              parent_span_id: null,
              span_name: 'groq_stream_answer',
              span_type: 'llm',
              status: 'ended',
              start_time: '2026-12-09T00:00:00.100Z',
              end_time: '2026-12-09T00:00:00.900Z',
              duration_ms: 800,
              provider: 'groq',
              model: 'llama-3.3-70b-versatile',
              input_tokens: 100,
              output_tokens: 50,
              total_tokens: 150,
              estimated_cost: 0.0001,
              currency: 'USD',
              time_to_first_token_ms: 72,
              is_streaming: true,
              finish_reason: 'stop',
              provider_request_id: 'req_groq_abc123',
              usage_source: 'provider_reported',
              pricing_version: '2026-12-09.v1',
              error_type: null,
              sanitized_error: null,
              attributes: null,
              children: [],
            },
          ],
        });
      }
      return jsonRes({});
    });

    renderWithWorkspace(<TraceWaterfallView traceId="tr_stream_1" />);

    await waitFor(() => {
      expect(screen.getByTestId('provenance-badge-live_provider')).toBeInTheDocument();
    });
    expect(screen.getByText(/72 ms \(streaming\)/i)).toBeInTheDocument();
    expect(screen.getByText(/stop · provider_reported/i)).toBeInTheDocument();
    expect(screen.getByText('2026-12-09.v1')).toBeInTheDocument();
    expect(screen.getByText('req_groq_abc123')).toBeInTheDocument();
  });
});
