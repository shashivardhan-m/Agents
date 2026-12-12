import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkspaceProvider, useWorkspace } from '@/lib/workspace-context';
import { OverviewView } from '@/components/dashboard/overview-view';
import { TraceExplorerView } from '@/components/traces/trace-explorer-view';
import { ApiKeysView } from '@/components/api-keys/api-keys-view';
import { TraceWaterfallView } from '@/components/traces/trace-waterfall-view';
import { OnboardingView } from '@/components/onboarding/onboarding-view';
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
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderWithWorkspace(ui: React.ReactNode, queryClient?: QueryClient) {
  const qc =
    queryClient ??
    new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  return {
    qc,
    ...render(
      <QueryClientProvider client={qc}>
        <WorkspaceProvider initialUser={USER}>{ui}</WorkspaceProvider>
      </QueryClientProvider>,
    ),
  };
}

describe('workspace isolation and views', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    replaceMock.mockReset();
    mockSearchParams = new URLSearchParams();
  });

  it('clears cached tenant queries when switching organizations or projects', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(['analytics', 'p-1'], { total_traces: 99 });
    qc.setQueryData(['traces', 'p-1'], { data: [] });

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('organizations/')) {
        if (url.includes('/projects')) {
          return jsonRes({
            projects: [
              { id: 'p-1', org_id: 'o-1', name: 'Proj 1', description: null, environment: 'development', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
              { id: 'p-2', org_id: 'o-1', name: 'Proj 2', description: null, environment: 'production', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
            ],
            total: 2,
          });
        }
        return jsonRes({
          organizations: [
            { id: 'o-1', name: 'Org 1', slug: 'org-1', role: 'owner', status: 'active', created_at: '2026-02-01T00:00:00Z' },
            { id: 'o-2', name: 'Org 2', slug: 'org-2', role: 'viewer', status: 'active', created_at: '2026-02-01T00:00:00Z' },
          ],
          total: 2,
        });
      }
      return jsonRes({});
    });

    function SwitcherProbe() {
      const { activeOrg, activeProject, selectOrg, selectProject } = useWorkspace();
      return (
        <div>
          <span data-testid="org">{activeOrg?.id ?? 'none'}</span>
          <span data-testid="proj">{activeProject?.id ?? 'none'}</span>
          <button onClick={() => selectProject('p-2')}>Switch Proj</button>
          <button onClick={() => selectOrg('o-2')}>Switch Org</button>
        </div>
      );
    }

    renderWithWorkspace(<SwitcherProbe />, qc);
    await waitFor(() => expect(screen.getByTestId('proj')).toHaveTextContent('p-1'));

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Switch Proj' }));
    expect(qc.getQueryData(['analytics', 'p-1'])).toBeUndefined();
    expect(qc.getQueryData(['traces', 'p-1'])).toBeUndefined();
    expect(screen.getByTestId('proj')).toHaveTextContent('p-2');

    await user.click(screen.getByRole('button', { name: 'Switch Org' }));
    expect(screen.getByTestId('org')).toHaveTextContent('o-2');
  });

  it('renders overview dashboard error retry, empty state, and real metrics with unknown cost distinction', async () => {
    let failAnalytics = true;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('organizations/')) {
        return jsonRes({
          organizations: [
            { id: 'o-1', name: 'Org 1', slug: 'org-1', role: 'owner', status: 'active', created_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            { id: 'p-1', org_id: 'o-1', name: 'Proj 1', description: null, environment: 'development', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('/analytics/volume')) {
        return jsonRes({ bucket: 'day', data: [{ date: '2026-02-01', count: 3, errors: 1 }] });
      }
      if (url.includes('/analytics')) {
        if (failAnalytics) {
          return jsonRes({ detail: 'Temporary backend error' }, 503);
        }
        return jsonRes({
          total_traces: 3,
          successful_executions: 2,
          failed_executions: 1,
          in_progress_executions: 0,
          success_rate: 2 / 3,
          failure_rate: 1 / 3,
          avg_duration_ms: 120,
          p50_duration_ms: 100,
          p95_duration_ms: 200,
          total_input_tokens: 300,
          total_output_tokens: 150,
          total_tokens: 450,
          estimated_cost_usd: 0,
          cost_by_currency: {},
          known_cost_spans: 0,
          unknown_cost_spans: 3,
          model_distribution: { 'gpt-4o': 2 },
          available_models: ['gpt-4o'],
          available_providers: ['openai'],
          recent_failed_executions: [],
        });
      }
      return jsonRes({});
    });

    renderWithWorkspace(<OverviewView />);
    expect(await screen.findByText(/Temporary backend error/i)).toBeInTheDocument();

    failAnalytics = false;
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /retry/i }));

    expect(await screen.findByText('Unknown (not reported)')).toBeInTheDocument();
    expect(screen.getByText('66.7%')).toBeInTheDocument();
  });

  it('supports API key creation one-time reveal and revocation confirmation', async () => {
    let keys: Array<{
      id: string;
      project_id: string;
      key_prefix: string;
      name: string;
      created_at: string;
      last_used_at: string | null;
      expires_at: string | null;
      revoked_at: string | null;
    }> = [
      {
        id: 'k-1',
        project_id: 'p-1',
        key_prefix: 'arp_old1',
        name: 'existing-key',
        created_at: '2026-02-01T00:00:00Z',
        last_used_at: null,
        expires_at: null,
        revoked_at: null,
      },
    ];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url.endsWith('organizations/')) {
        return jsonRes({
          organizations: [
            { id: 'o-1', name: 'Org 1', slug: 'org-1', role: 'owner', status: 'active', created_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            { id: 'p-1', org_id: 'o-1', name: 'Proj 1', description: null, environment: 'development', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('/api-keys/k-1') && method === 'DELETE') {
        keys = [{ ...keys[0], revoked_at: '2026-02-01T01:00:00Z' }];
        return jsonRes(null, 204);
      }
      if (url.includes('/api-keys') && method === 'POST') {
        const created = {
          id: 'k-2',
          project_id: 'p-1',
          key_prefix: 'arp_new2',
          full_key: 'arp_new2_secret_full_value',
          name: 'ci-key',
          created_at: '2026-02-01T00:10:00Z',
        };
        keys = [...keys, { ...created, last_used_at: null, expires_at: null, revoked_at: null }];
        return jsonRes(created, 201);
      }
      if (url.includes('/api-keys')) {
        return jsonRes({ data: keys, total: keys.length });
      }
      return jsonRes({});
    });

    const user = userEvent.setup();
    renderWithWorkspace(<ApiKeysView />);

    expect(await screen.findByText('existing-key')).toBeInTheDocument();
    await user.type(screen.getByLabelText(/key name/i), 'ci-key');
    await user.click(screen.getByRole('button', { name: /create api key/i }));

    expect(await screen.findByText('arp_new2_secret_full_value')).toBeInTheDocument();

    // Revoke first key via confirmation dialog
    const revokeBtns = screen.getAllByRole('button', { name: /revoke/i });
    await user.click(revokeBtns[0]);
    await user.click(await screen.findByRole('button', { name: /confirm revoke/i }));

    await waitFor(() => expect(screen.getByText('Revoked')).toBeInTheDocument());
  });

  it('renders trace explorer pagination/filters and trace waterfall interaction', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('organizations/')) {
        return jsonRes({
          organizations: [
            { id: 'o-1', name: 'Org 1', slug: 'org-1', role: 'owner', status: 'active', created_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            { id: 'p-1', org_id: 'o-1', name: 'Proj 1', description: null, environment: 'development', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('/analytics')) {
        return jsonRes({
          available_models: ['gpt-4o'],
          available_providers: ['openai'],
        });
      }
      if (url.includes('/traces/t-1')) {
        return jsonRes({
          trace_id: 't-1',
          project_id: 'p-1',
          name: 'support-flow',
          status: 'ended',
          start_time: '2026-02-01T10:00:00Z',
          end_time: '2026-02-01T10:00:01Z',
          duration_ms: 1000,
          environment: 'development',
          metadata: { env: 'dev' },
          created_at: '2026-02-01T10:00:00Z',
          span_count: 2,
          input_tokens: 100,
          output_tokens: 50,
          total_tokens: 150,
          cost_by_currency: { USD: 0.01 },
          sanitized_error: null,
          spans: [
            {
              span_id: 's-root',
              parent_span_id: null,
              span_name: 'agent-root',
              span_type: 'agent',
              status: 'ended',
              start_time: '2026-02-01T10:00:00Z',
              end_time: '2026-02-01T10:00:01Z',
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
              children: [
                {
                  span_id: 's-child',
                  parent_span_id: 's-root',
                  span_name: 'openai-step',
                  span_type: 'llm',
                  status: 'ended',
                  start_time: '2026-02-01T10:00:00.200Z',
                  end_time: '2026-02-01T10:00:00.800Z',
                  duration_ms: 600,
                  provider: 'openai',
                  model: 'gpt-4o',
                  input_tokens: 100,
                  output_tokens: 50,
                  total_tokens: 150,
                  estimated_cost: 0.01,
                  currency: 'USD',
                  error_type: null,
                  sanitized_error: null,
                  attributes: null,
                  children: [],
                },
              ],
            },
          ],
        });
      }
      if (url.includes('/traces')) {
        return jsonRes({
          data: [
            {
              trace_id: 't-1',
              project_id: 'p-1',
              name: 'support-flow',
              status: 'ended',
              start_time: '2026-02-01T10:00:00Z',
              end_time: '2026-02-01T10:00:01Z',
              duration_ms: 1000,
              environment: 'development',
              metadata: null,
              created_at: '2026-02-01T10:00:00Z',
              span_count: 2,
              input_tokens: 100,
              output_tokens: 50,
              total_tokens: 150,
              cost_by_currency: { USD: 0.01 },
              models: ['gpt-4o'],
              providers: ['openai'],
            },
          ],
          meta: { total: 1, page: 1, page_size: 20, has_next: false, has_prev: false },
        });
      }
      return jsonRes({});
    });

    const explorer = renderWithWorkspace(<TraceExplorerView />);
    expect(await screen.findByText('support-flow')).toBeInTheDocument();
    expect(screen.getByText('openai · gpt-4o')).toBeInTheDocument();
    explorer.unmount();

    const user = userEvent.setup();
    renderWithWorkspace(<TraceWaterfallView traceId="t-1" />);
    expect(await screen.findByTestId('waterfall-row-s-child')).toBeInTheDocument();

    await user.click(screen.getByTestId('waterfall-row-s-child'));
    expect(screen.getByText('gpt-4o')).toBeInTheDocument();
    expect(screen.getByText('openai')).toBeInTheDocument();
  });

  it('detects persisted trace in onboarding checklist', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('organizations/')) {
        return jsonRes({
          organizations: [
            { id: 'o-1', name: 'Org 1', slug: 'org-1', role: 'owner', status: 'active', created_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            { id: 'p-1', org_id: 'o-1', name: 'Proj 1', description: null, environment: 'development', created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z' },
          ],
          total: 1,
        });
      }
      if (url.includes('/api-keys')) {
        return jsonRes({ data: [{ id: 'k1', key_prefix: 'arp_1234', name: 'k', revoked_at: null }], total: 1 });
      }
      if (url.includes('/traces')) {
        return jsonRes({
          data: [{ trace_id: 't-first', name: 'first-trace', status: 'ended' }],
          meta: { total: 1, page: 1, page_size: 1, has_next: false, has_prev: false },
        });
      }
      return jsonRes({});
    });

    renderWithWorkspace(<OnboardingView />);
    expect(await screen.findByText(/First persisted trace detected: first-trace/i)).toBeInTheDocument();
    expect(screen.getByText('6 / 6 complete')).toBeInTheDocument();
  });
});
