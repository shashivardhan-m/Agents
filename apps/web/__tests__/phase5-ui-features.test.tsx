import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkspaceProvider } from '@/lib/workspace-context';
import { ThemeProvider } from '@/components/layout/theme-provider';
import { DashboardShell } from '@/components/layout/dashboard-shell';
import { ExecutionGraph } from '@/components/traces/execution-graph';
import type { SpanNode, User } from '@/lib/types';

const pushMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: vi.fn(), refresh: vi.fn(), push: pushMock }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/',
}));

const USER: User = {
  id: 'u-p5',
  email: 'p5@example.com',
  name: 'Phase 5 Reviewer',
  status: 'active',
  created_at: '2026-02-01T00:00:00Z',
  updated_at: '2026-02-01T00:00:00Z',
};

function jsonRes(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('Phase 5 UI navigation & execution graph', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    pushMock.mockReset();
  });

  it('renders 5-section developer navigation and supports collapse & global search', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/projects')) {
        return jsonRes({
          projects: [
            {
              id: 'p-demo',
              org_id: 'o-1',
              name: 'Demo Reliability Project',
              description: null,
              environment: 'development',
              created_at: '2026-02-01T00:00:00Z',
              updated_at: '2026-02-01T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      return jsonRes({
        organizations: [
          {
            id: 'o-1',
            name: 'Phase 5 Org',
            slug: 'phase5-org',
            role: 'owner',
            status: 'active',
            created_at: '2026-02-01T00:00:00Z',
          },
        ],
        total: 1,
      });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <ThemeProvider>
        <QueryClientProvider client={qc}>
          <WorkspaceProvider initialUser={USER}>
            <DashboardShell>
              <div>Body</div>
            </DashboardShell>
          </WorkspaceProvider>
        </QueryClientProvider>
      </ThemeProvider>,
    );

    expect(await screen.findByText('OBSERVABILITY')).toBeInTheDocument();
    expect(screen.getByText('EVALUATION')).toBeInTheDocument();
    expect(screen.getByText('SECURITY')).toBeInTheDocument();
    expect(screen.getByText('OPERATIONS')).toBeInTheDocument();
    expect(screen.getByText('SETTINGS')).toBeInTheDocument();
    expect(await screen.findByText(/Isolated Demonstration Project/i)).toBeInTheDocument();

    const search = screen.getByLabelText('Global search');
    await userEvent.type(search, 'langgraph{enter}');
    expect(pushMock).toHaveBeenCalledWith('/traces?search=langgraph');

    await userEvent.click(screen.getByLabelText('Collapse sidebar'));
    expect(screen.getByLabelText('Expand sidebar')).toBeInTheDocument();
  });

  it('renders interactive ExecutionGraph DAG with routing edge and service tag', async () => {
    const onSelect = vi.fn();
    const spans: SpanNode[] = [
      {
        span_id: 's-root',
        parent_span_id: null,
        span_name: 'gateway.invoke',
        span_type: 'agent',
        status: 'ended',
        start_time: '2026-12-10T00:00:00Z',
        end_time: '2026-12-10T00:00:01Z',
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
        attributes: { 'otel.resource': { 'service.name': 'gateway' } },
        children: [
          {
            span_id: 's-child',
            parent_span_id: 's-root',
            span_name: 'rag.answer',
            span_type: 'llm',
            status: 'ended',
            start_time: '2026-12-10T00:00:00.2Z',
            end_time: '2026-12-10T00:00:00.9Z',
            duration_ms: 700,
            provider: 'openai',
            model: 'gpt-4o-mini',
            input_tokens: 40,
            output_tokens: 20,
            total_tokens: 60,
            estimated_cost: 0.001,
            currency: 'USD',
            error_type: null,
            sanitized_error: null,
            attributes: { 'langgraph.route_decision': 'finish' },
            children: [],
          },
        ],
      },
    ];
    render(<ExecutionGraph spans={spans} selectedSpanId="s-root" onSelectSpan={onSelect} />);
    expect(screen.getByRole('img', { name: /execution graph/i })).toBeInTheDocument();
    expect(screen.getByText(/route → finish/)).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('button', { name: /rag\.answer/i })[0]);
    expect(onSelect).toHaveBeenCalledWith('s-child');
  });
});
