import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { NextRequest } from 'next/server';
import { validateProxyRequest } from '@/lib/proxy-policy';
import { POST as proxyPost, GET as proxyGet } from '@/app/api/proxy/[...path]/route';
import { JobsView } from '@/components/operations/jobs-view';
import { AuditLogsView } from '@/components/operations/audit-logs-view';
import { ProjectStatusView } from '@/components/operations/status-view';
import { WorkspaceProvider } from '@/lib/workspace-context';

let currentRole = 'owner';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/operations/jobs',
}));

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceProvider
        initialUser={{
          id: 'u-1',
          email: 'owner@acme.dev',
          name: 'Owner',
          status: 'active',
          created_at: '2026-12-09T00:00:00Z',
          updated_at: '2026-12-09T00:00:00Z',
        }}
      >
        {ui}
      </WorkspaceProvider>
    </QueryClientProvider>,
  );
}

describe('ARP-017 BFF proxy allowlist and route security', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('allows valid management and operational routes while blocking auth, ingestion, traversal, and bad methods', () => {
    const orgId = '11111111-1111-1111-1111-111111111111';
    const projId = '22222222-2222-2222-2222-222222222222';
    const jobId = '33333333-3333-3333-3333-333333333333';

    expect(validateProxyRequest(['v1', 'organizations'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'organizations', orgId, 'audit-logs'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', projId, 'jobs'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', projId, 'jobs', jobId, 'replay'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', projId, 'operations', 'status'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', projId, 'operations', 'retention'], 'PATCH').allowed).toBe(true);

    // Explicitly blocked: auth, ingestion, internal metrics, arbitrary routes
    expect(validateProxyRequest(['v1', 'auth', 'login'], 'POST').allowed).toBe(false);
    expect(validateProxyRequest(['v1', 'auth', 'me'], 'GET').allowed).toBe(false);
    expect(validateProxyRequest(['v1', 'traces'], 'POST').allowed).toBe(false);
    expect(validateProxyRequest(['v1', 'traces', 'batch'], 'POST').allowed).toBe(false);
    expect(validateProxyRequest(['v1', 'system', 'metrics'], 'GET').allowed).toBe(false);

    // Path traversal / encoding tricks
    expect(validateProxyRequest(['v1', '..', 'auth', 'login'], 'POST').allowed).toBe(false);
    expect(
      validateProxyRequest(
        ['v1', 'projects', projId, 'traces'],
        'GET',
        `/api/proxy/v1/projects/${projId}/..%2ftraces`,
      ).allowed,
    ).toBe(false);

    // Disallowed method on a valid path -> 405
    const badMethod = validateProxyRequest(['v1', 'projects', projId, 'traces'], 'DELETE');
    expect(badMethod.allowed).toBe(false);
    if (!badMethod.allowed) {
      expect(badMethod.status).toBe(405);
    }
  });

  it('enforces CSRF, allowlist, body size limit, and upstream timeouts in route handler', async () => {
    const projId = '22222222-2222-2222-2222-222222222222';
    const headers = {
      cookie: 'arp_session=jwt-tok; arp_csrf=csrf123',
      'x-csrf-token': 'csrf123',
      'content-type': 'application/json',
    };

    // Blocked auth proxy path -> 403 with no-store
    const authAttempt = new NextRequest('http://localhost:3000/api/proxy/v1/auth/me', {
      method: 'GET',
      headers: { cookie: 'arp_session=jwt-tok; arp_csrf=csrf123' },
    });
    const authRes = await proxyGet(authAttempt, {
      params: Promise.resolve({ path: ['v1', 'auth', 'me'] }),
    });
    expect(authRes.status).toBe(403);
    expect(authRes.headers.get('cache-control')).toContain('no-store');

    // Oversized body (>1 MiB) -> 413
    const hugeBody = JSON.stringify({ name: 'a'.repeat(1_200_000) });
    const hugeReq = new NextRequest(
      `http://localhost:3000/api/proxy/v1/organizations/${projId}/projects`,
      {
        method: 'POST',
        headers,
        body: hugeBody,
      },
    );
    const hugeRes = await proxyPost(hugeReq, {
      params: Promise.resolve({ path: ['v1', 'organizations', projId, 'projects'] }),
    });
    expect(hugeRes.status).toBe(413);

    // Upstream timeout -> 504
    const timeoutErr = new Error('timed out');
    timeoutErr.name = 'TimeoutError';
    vi.spyOn(globalThis, 'fetch').mockRejectedValueOnce(timeoutErr);
    const validReq = new NextRequest(
      `http://localhost:3000/api/proxy/v1/projects/${projId}/jobs`,
      {
        method: 'GET',
        headers: { cookie: 'arp_session=jwt-tok; arp_csrf=csrf123' },
      },
    );
    const timeoutRes = await proxyGet(validReq, {
      params: Promise.resolve({ path: ['v1', 'projects', projId, 'jobs'] }),
    });
    expect(timeoutRes.status).toBe(504);
  });
});

describe('Phase 1C operational frontend views', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    currentRole = 'owner';
    Object.defineProperty(document, 'cookie', {
      writable: true,
      value: 'arp_csrf=csrf-token',
    });
  });

  function mockWorkspaceAndOps() {
    let replayed = false;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      const jsonRes = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), {
          status,
          headers: { 'Content-Type': 'application/json' },
        });

      if (url.endsWith('organizations/')) {
        return jsonRes({
          organizations: [
            {
              id: 'o-1',
              name: 'Ops Org',
              slug: 'ops-org',
              role: currentRole,
              status: 'active',
              created_at: '2026-12-09T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('organizations/o-1/projects')) {
        return jsonRes({
          projects: [
            {
              id: 'p-1',
              org_id: 'o-1',
              name: 'Ops Proj',
              description: null,
              environment: 'production',
              created_at: '2026-12-09T00:00:00Z',
              updated_at: '2026-12-09T00:00:00Z',
            },
          ],
          total: 1,
        });
      }
      if (url.includes('/jobs/j-1/replay') && method === 'POST') {
        replayed = true;
        return jsonRes({ job_id: 'j-1', status: 'pending', message: 'Queued' });
      }
      if (url.includes('/jobs')) {
        return jsonRes({
          data: [
            {
              id: 'j-1',
              org_id: 'o-1',
              project_id: 'p-1',
              trace_id: 'trace-123',
              job_type: 'trace.process',
              status: replayed ? 'pending' : 'dead_lettered',
              attempt_count: 5,
              max_attempts: 5,
              created_at: '2026-12-09T00:00:00Z',
              available_at: '2026-12-09T00:00:00Z',
              started_at: '2026-12-09T00:00:01Z',
              completed_at: null,
              lease_expires_at: null,
              last_error_code: 'TRANSIENT_FAILURE',
              sanitized_error: 'Simulated error',
              correlation_id: 'req-123',
              version: 2,
              result_summary: null,
            },
          ],
          meta: { total: 1, page: 1, page_size: 20, has_next: false, has_prev: false },
          status_counts: {
            pending: replayed ? 1 : 0,
            dispatched: 0,
            running: 0,
            retry_scheduled: 0,
            succeeded: 0,
            failed: 0,
            dead_lettered: replayed ? 0 : 1,
            cancelled: 0,
          },
        });
      }
      if (url.includes('/operations/status')) {
        return jsonRes({
          project_id: 'p-1',
          ingestion_health: 'healthy',
          backlog_counts: { pending: 0, dispatched: 0, running: 0, retry_scheduled: 0 },
          pending_outbox_count: 0,
          processed_trace_count: 42,
          failed_trace_count: 2,
          dead_letter_count: 1,
          last_processed_at: '2026-12-09T01:00:00Z',
          trace_retention_days: 90,
          audit_retention_days: 365,
          recent_failures: [],
          rate_limit_enabled: true,
          rate_limiter_backend: 'redis',
        });
      }
      if (url.includes('/audit-logs')) {
        return jsonRes({
          data: [
            {
              id: 'a-1',
              org_id: 'o-1',
              project_id: 'p-1',
              actor_type: 'user',
              actor_id: 'u-1',
              action: 'job.replayed',
              resource_type: 'background_job',
              resource_id: 'j-1',
              outcome: 'success',
              request_id: 'req-123',
              timestamp: '2026-12-09T01:05:00Z',
              sanitized_metadata: { trace_id: 'trace-123' },
            },
          ],
          meta: { total: 1, page: 1, page_size: 25, has_next: false, has_prev: false },
        });
      }
      return jsonRes({});
    });
  }

  it('renders Background Jobs view and performs authorized replay confirmation', async () => {
    mockWorkspaceAndOps();
    const user = userEvent.setup();
    renderWithQuery(<JobsView />);

    expect(await screen.findByText('trace.process')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /replay job j-1/i }));
    await user.click(await screen.findByRole('button', { name: /confirm replay/i }));

    await waitFor(() => {
      expect(screen.getByText(/queued cleanly for replay/i)).toBeInTheDocument();
    });
  });

  it('renders Project Operational Status view and Audit Logs RBAC enforcement', async () => {
    mockWorkspaceAndOps();
    renderWithQuery(<ProjectStatusView />);
    expect(await screen.findByText('42')).toBeInTheDocument();
    expect(screen.getByText(/rate limiter: redis/i)).toBeInTheDocument();

    currentRole = 'developer';
    renderWithQuery(<AuditLogsView />);
    expect(await screen.findByText(/owner or admin role required/i)).toBeInTheDocument();
  });
});
