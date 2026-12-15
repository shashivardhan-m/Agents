import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkspaceProvider } from '@/lib/workspace-context';
import { EvaluationsView } from '@/components/evaluations/evaluations-view';
import { GuardrailsView } from '@/components/guardrails/guardrails-view';
import { DatasetsView } from '@/components/datasets/datasets-view';
import { validateProxyRequest } from '@/lib/proxy-policy';
import type { User } from '@/lib/types';

const replaceMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: replaceMock, refresh: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/',
}));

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

function mockBackend() {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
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
    if (url.includes('evaluations/evaluators')) {
      return jsonRes([
        { name: 'grounding', description: 'Claim grounding', requires: ['output', 'context'], category: 'grounding' },
        { name: 'task_completion', description: 'Task completion', requires: ['output'], category: 'task' },
        { name: 'context_precision', description: 'Context precision', requires: ['contexts'], category: 'rag' },
        { name: 'faithfulness', description: 'Faithfulness', requires: ['output', 'context'], category: 'rag' },
      ]);
    }
    if (url.includes('evaluations/preview') && method === 'POST') {
      return jsonRes({
        results: [
          {
            evaluator_type: 'grounding',
            score: 1,
            passed: true,
            verdict: 'pass',
            rationale: '1/1 claims supported',
            evidence: {},
            metrics: { claim_count: 1 },
            claims: [
              {
                claim_text: 'The capital of France is Paris.',
                claim_index: 0,
                support_status: 'supported',
                support_score: 0.95,
                nli_label: 'entailment',
                rationale: 'Entailed by evidence',
              },
            ],
          },
        ],
        aggregate: { overall: { mean_score: 1 } },
      });
    }
    if (url.includes('evaluations/runs')) {
      if (method === 'POST') {
        return jsonRes(
          {
            id: 'run-1',
            org_id: 'o-1',
            project_id: 'p-1',
            dataset_version_id: null,
            trace_id: 'trace-1',
            evaluator_types: ['grounding'],
            status: 'succeeded',
            created_at: '2026-02-01T00:00:00Z',
          },
          201,
        );
      }
      return jsonRes({
        data: [
          {
            id: 'run-1',
            org_id: 'o-1',
            project_id: 'p-1',
            dataset_version_id: 'dsver-1',
            trace_id: null,
            evaluator_types: ['grounding', 'task_completion'],
            status: 'succeeded',
            summary: { mean_score: 0.9, pass_rate: 0.5, grounding_rate: 1, claim_count: 2, supported_claims: 2 },
            created_at: '2026-02-01T00:00:00Z',
          },
        ],
        meta: { total: 1, page: 1, page_size: 50, has_next: false, has_prev: false },
      });
    }
    if (url.includes('guardrails/scan')) {
      return jsonRes({
        action: 'block',
        score: 0.7,
        blocked: true,
        allowed: false,
        findings: [
          {
            rule_id: 'rule-1',
            rule_name: 'block-injection',
            kind: 'prompt_injection',
            pattern: 'ignore_instructions',
            severity: 'high',
            action: 'block',
          },
        ],
        redacted_text: '[REDACTED:injection]',
        input_hash: 'a'.repeat(64),
        decision_id: 'decision-1',
      });
    }
    if (url.includes('guardrails/rules')) {
      return jsonRes([
        {
          id: 'rule-1',
          org_id: 'o-1',
          project_id: 'p-1',
          name: 'block-injection',
          kind: 'prompt_injection',
          action: 'block',
          severity: 'high',
          config: {},
          enabled: true,
          created_at: '2026-02-01T00:00:00Z',
          updated_at: '2026-02-01T00:00:00Z',
        },
      ]);
    }
    if (url.includes('guardrails/decisions')) return jsonRes([]);
    if (url.includes('/datasets')) {
      return jsonRes({ data: [], meta: { total: 0, page: 1, page_size: 100, has_next: false, has_prev: false } });
    }
    return jsonRes([]);
  });
}

function renderWithWorkspace(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WorkspaceProvider initialUser={USER}>{ui}</WorkspaceProvider>
    </QueryClientProvider>,
  );
}

describe('Phase 2 evaluation platform UI', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
    replaceMock.mockReset();
    mockBackend();
  });

  it('evaluations view lists evaluators and runs, and preview shows claim grounding', async () => {
    const user = userEvent.setup();
    renderWithWorkspace(<EvaluationsView />);

    expect(await screen.findByText('AI Evaluations')).toBeTruthy();
    expect(await screen.findByText(/grounding/)).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /run preview/i }));
    await waitFor(() => {
      expect(screen.getByText(/1\/1 claims supported/)).toBeTruthy();
    });
    expect(screen.getAllByText(/The capital of France is Paris/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('supported').length).toBeGreaterThan(0);
    // persisted run from the list endpoint is visible
    await waitFor(() => {
      expect(screen.getByText(/succeeded/)).toBeTruthy();
    });
  });

  it('guardrails view shows rules and scan decisions', async () => {
    const user = userEvent.setup();
    renderWithWorkspace(<GuardrailsView />);

    expect(await screen.findByText('Security Guardrails')).toBeTruthy();
    expect(await screen.findByText('block-injection')).toBeTruthy();

    await user.click(screen.getByRole('button', { name: /scan text/i }));
    await waitFor(() => {
      expect(screen.getByText(/ignore_instructions/)).toBeTruthy();
    });
    expect(screen.getAllByText('block').length).toBeGreaterThan(0);
  });

  it('datasets view renders empty state when no datasets exist', async () => {
    renderWithWorkspace(<DatasetsView />);
    expect(await screen.findByText('Datasets')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText('No datasets yet')).toBeTruthy();
    });
  });

  it('ARP-P4-012 BFF proxy allowlist permits Phase 2 quality & safety routes while rejecting bad methods or non-UUIDs', () => {
    const pid = '11111111-1111-1111-1111-111111111111';
    const itemId = '22222222-2222-2222-2222-222222222222';
    const verId = '33333333-3333-3333-3333-333333333333';

    expect(validateProxyRequest(['v1', 'projects', pid, 'evaluations', 'evaluators'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'evaluations', 'preview'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'evaluations', 'runs'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'evaluations', 'runs'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'evaluations', 'runs', itemId], 'GET').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets', itemId], 'DELETE').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets', itemId, 'versions'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets', itemId, 'versions', verId], 'GET').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'experiments'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'experiments', itemId, 'runs'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'experiments', itemId, 'runs', verId, 'cancel'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'experiments', 'regressions'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'experiments', 'regressions', 'compare'], 'POST').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'prompts'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'prompts', itemId, 'versions', verId, 'activate'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'prompts', itemId, 'versions', verId, 'render'], 'POST').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'guardrails', 'rules'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'guardrails', 'rules', itemId], 'PATCH').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'guardrails', 'scan'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'guardrails', 'decisions'], 'GET').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'rules'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'rules', itemId], 'DELETE').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'evaluate'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'incidents'], 'GET').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'incidents', itemId, 'acknowledge'], 'POST').allowed).toBe(true);
    expect(validateProxyRequest(['v1', 'projects', pid, 'alerts', 'incidents', itemId, 'resolve'], 'POST').allowed).toBe(true);

    expect(validateProxyRequest(['v1', 'projects', pid, 'datasets'], 'DELETE').allowed).toBe(false);
    expect(validateProxyRequest(['v1', 'projects', 'not-a-uuid', 'datasets'], 'GET').allowed).toBe(false);
  });
});
