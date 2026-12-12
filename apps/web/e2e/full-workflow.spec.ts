import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const SCREENSHOT_DIR = path.join(REPO_ROOT, 'docs', 'screenshots');
const API_BASE = process.env.E2E_API_URL || 'http://127.0.0.1:8000';

function runSdkScript(script: string, env: Record<string, string>): string {
  const sdkPath = path.join(REPO_ROOT, 'packages', 'python-sdk');
  const pythonBin = process.env.E2E_PYTHON_BIN || 'python3';
  return execFileSync(pythonBin, ['-c', script], {
    env: {
      ...process.env,
      PYTHONPATH: sdkPath,
      ...env,
    },
    encoding: 'utf8',
  }).trim();
}

async function assertNoHorizontalOverflow(page: import('@playwright/test').Page) {
  const overflow = await page.evaluate(() => {
    return document.documentElement.scrollWidth > document.documentElement.clientWidth + 2;
  });
  expect(overflow).toBe(false);
}

test('complete Phase 1B browser E2E workflow with real PostgreSQL, SDK, and visual screenshots', async ({
  page,
}) => {
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });

  const suffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const user1Email = `e2e-owner1-${suffix}@example.com`;
  const user2Email = `e2e-owner2-${suffix}@example.com`;
  const password = 'StrongPassword123!';
  const org1Slug = `acme-e2e-${suffix}`;
  const org2Slug = `rival-e2e-${suffix}`;

  // 1. Visit login page -> capture screenshot -> go to register
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '01-login.png'), fullPage: true });

  await page.getByRole('link', { name: 'Create an account' }).click();
  await expect(page.getByRole('heading', { name: 'Create account' })).toBeVisible();

  await page.getByLabel('Full name').fill('Alice Engineer');
  await page.getByLabel('Work email').fill(user1Email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();

  // 2. Lands on /onboarding -> create org, create project, generate API key
  await page.waitForURL('**/onboarding');
  await expect(page.getByRole('heading', { name: 'Developer Onboarding' })).toBeVisible();

  await page.getByLabel('Organization name').fill('Acme AI Lab');
  await page.getByLabel('Slug').fill(org1Slug);
  await page.getByRole('button', { name: 'Create Organization' }).click();
  await expect(page.getByText(`Active organization: Acme AI Lab (${org1Slug})`)).toBeVisible();

  await page.getByLabel('Project name').fill('Support Copilot');
  await page.getByLabel('Description').fill('Deterministic Phase 1B test project');
  await page.getByLabel('Environment').selectOption('production');
  await page.getByRole('button', { name: 'Create Project' }).click();
  await expect(page.getByText('Active project: Support Copilot (production)')).toBeVisible();
  const org1ProjectId = await page.getByLabel('Project switcher').inputValue();

  await page.getByLabel('API key label').fill('e2e-sdk-key');
  await page.getByRole('button', { name: 'Generate API Key' }).click();
  await expect(page.getByText(/One-time API Key Reveal/i)).toBeVisible();

  const fullKey = (
    await page.locator('code').first().innerText()
  ).trim();
  expect(fullKey.length).toBeGreaterThan(16);

  await assertNoHorizontalOverflow(page);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '02-onboarding.png'), fullPage: true });

  // 3. Submit deterministic nested trace + one failed trace using installed Python SDK
  const sdkOutput = runSdkScript(
    `
import os, time
from agent_reliability import Client

api_key = os.environ["ARP_TEST_KEY"]
base_url = os.environ["ARP_BASE_URL"]

with Client(api_key=api_key, base_url=base_url, capture_content=True) as client:
    with client.trace("customer-support-agent", environment="production", metadata={"source": "deterministic-e2e"}) as ok_trace:
        with client.span("orchestrator", span_type="agent") as root:
            time.sleep(0.02)
            with client.span("retrieve-docs", span_type="retrieval") as ret:
                time.sleep(0.02)
            with client.span("generate-answer", span_type="llm") as llm:
                llm.set_provider("openai", "gpt-4o")
                llm.set_cost(input_tokens=150, output_tokens=75, cost=0.009)
                time.sleep(0.03)
    try:
        with client.trace("failing-tool-agent", environment="production") as err_trace:
            with client.span("tool-call", span_type="tool"):
                time.sleep(0.01)
                raise RuntimeError("Upstream tool timeout")
    except RuntimeError:
        pass
    client.flush()
    stats = client.get_stats()
    assert stats.delivered_traces == 2, stats
    assert stats.rejected_traces == 0, stats
    print(ok_trace.trace_id)
`,
    { ARP_TEST_KEY: fullKey, ARP_BASE_URL: API_BASE },
  );
  const okTraceId = sdkOutput.split('\n').pop()!.trim();
  expect(okTraceId).toMatch(/^[0-9a-f-]{36}$/i);

  // Confirm onboarding detects first persisted trace
  await page.getByRole('button', { name: 'Check for Trace' }).click();
  await expect(page.getByText(/First persisted trace detected:/i)).toBeVisible();

  // 4. Overview dashboard reflects actual metrics
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await page.waitForURL('**/');
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(page.getByText('1 completed · 1 failed · 0 in progress')).toBeVisible();
  await expect(page.getByText('225')).toBeVisible();
  await expect(page.getByText('$0.009')).toBeVisible();
  await expect(page.getByText('failing-tool-agent')).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03-overview.png'), fullPage: true });

  // 5. Trace Explorer -> locate trace & verify filter
  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await page.waitForURL('**/traces*');
  await expect(page.getByText('customer-support-agent')).toBeVisible();
  await expect(page.getByText('failing-tool-agent')).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '04-trace-explorer.png'), fullPage: true });

  await page.getByLabel('Search traces by name or ID').fill('customer-support');
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByText('customer-support-agent')).toBeVisible();

  // 6. Trace Detail & Execution Waterfall
  await page.getByRole('link', { name: 'customer-support-agent' }).first().click();
  await page.waitForURL(`**/traces/${okTraceId}`);
  await expect(page.getByText('Execution Waterfall')).toBeVisible();
  const waterfallTree = page.getByRole('tree', { name: 'Span execution waterfall' });
  await expect(waterfallTree.getByText('orchestrator')).toBeVisible();
  await expect(waterfallTree.getByText('retrieve-docs')).toBeVisible();
  await expect(waterfallTree.getByText('generate-answer')).toBeVisible();

  // Click generate-answer row and inspect token usage + model/provider + timing bar styles
  await waterfallTree.getByText('generate-answer').click();
  await expect(page.getByText('225 (in 150 / out 75)')).toBeVisible();
  await expect(page.getByRole('main').getByText('gpt-4o', { exact: true })).toBeVisible();

  const bars = page.locator('[data-testid^="waterfall-bar-"]');
  expect(await bars.count()).toBe(3);
  const childBarStyle = await bars.nth(2).getAttribute('style');
  expect(childBarStyle).toContain('left:');
  expect(childBarStyle).toContain('width:');

  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '05-trace-detail-waterfall.png'),
    fullPage: true,
  });

  // Mobile viewport visual inspection of waterfall
  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '06-mobile-waterfall.png'),
    fullPage: true,
  });
  await page.setViewportSize({ width: 1440, height: 900 });

  // 6b. Phase 1D Real AI Example Apps (RAG, Tool-Calling, Streaming, Failure Demo) & Provenance UI
  const pythonBin = process.env.E2E_PYTHON_BIN || 'python3';
  const sdkPath = path.join(REPO_ROOT, 'packages', 'python-sdk');
  const ragStdout = execFileSync(
    pythonBin,
    [path.join(REPO_ROOT, 'examples', 'rag-agent', 'main.py'), '--local-fixture'],
    {
      env: { ...process.env, PYTHONPATH: sdkPath, ARP_API_KEY: fullKey, ARP_BASE_URL: API_BASE },
      encoding: 'utf8',
    },
  ).trim();
  const ragResult = JSON.parse(ragStdout) as { trace_id: string };
  expect(ragResult.trace_id).toMatch(/^[0-9a-f-]{36}$/i);

  execFileSync(
    pythonBin,
    [path.join(REPO_ROOT, 'examples', 'tool-calling-agent', 'main.py'), '--local-fixture'],
    {
      env: { ...process.env, PYTHONPATH: sdkPath, ARP_API_KEY: fullKey, ARP_BASE_URL: API_BASE },
      encoding: 'utf8',
    },
  );
  execFileSync(pythonBin, [path.join(REPO_ROOT, 'examples', 'failure-demo', 'main.py')], {
    env: { ...process.env, PYTHONPATH: sdkPath, ARP_API_KEY: fullKey, ARP_BASE_URL: API_BASE },
    encoding: 'utf8',
  });

  // Also submit one streaming trace with TTFT so streaming/TTFT telemetry shows clearly in Overview
  runSdkScript(
    `
import os, time
from agent_reliability import Client

with Client(api_key=os.environ["ARP_TEST_KEY"], base_url=os.environ["ARP_BASE_URL"], capture_content=False) as client:
    with client.trace("streaming-qa-demo", provenance="deterministic_fixture"):
        with client.span("stream-llm", span_type="llm") as sp:
            sp.set_provider("groq", "llama-3.3-70b-versatile")
            sp.set_cost(input_tokens=80, output_tokens=30, cost=0.00012, pricing_version="2026-12-09.v1")
            sp.set_llm_metadata(
                time_to_first_token_ms=42.0,
                is_streaming=True,
                finish_reason="stop",
                usage_source="provider_reported",
                pricing_version="2026-12-09.v1",
            )
            time.sleep(0.05)
    client.flush()
`,
    { ARP_TEST_KEY: fullKey, ARP_BASE_URL: API_BASE },
  );

  // Overview shows Phase 1D TTFT, streaming spans, provider errors, and provenance breakdown
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await page.waitForURL('**/');
  await expect(page.getByText(/p95 TTFT: 42 ms · 2 streaming span\(s\)/i)).toBeVisible();
  await expect(page.getByText(/5 provider · 3 tool/i)).toBeVisible();
  await expect(page.getByTestId('provenance-badge-failure_demo').first()).toBeVisible();
  await expect(page.getByTestId('provenance-badge-deterministic_fixture').first()).toBeVisible();
  await page.getByLabel('Filter overview by provenance').selectOption('deterministic_fixture');
  await expect(page.getByText(/Filtered: deterministic_fixture/i)).toBeVisible();
  await expect(page.getByText(/Avg 42 ms/i)).toBeVisible();
  await page.getByLabel('Filter overview by provenance').selectOption('');
  await expect(page.getByText(/5 provider · 3 tool/i)).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '13-phase1d-overview-telemetry.png'),
    fullPage: true,
  });

  // Trace Explorer provenance filter -> open rag-document-qa waterfall
  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await page.waitForURL('**/traces*');
  await page.getByLabel('Filter by provenance').selectOption('deterministic_fixture');
  await expect(page.getByText('rag-document-qa').first()).toBeVisible();
  await expect(page.getByText('failure-demo:provider-timeout')).toHaveCount(0);

  await page.getByRole('link', { name: 'rag-document-qa' }).first().click();
  await page.waitForURL(`**/traces/${ragResult.trace_id}`);
  const ragTree = page.getByRole('tree', { name: 'Span execution waterfall' });
  await expect(ragTree.getByText('rag-agent-workflow')).toBeVisible();
  await expect(ragTree.getByText('hybrid-evidence-retrieval')).toBeVisible();
  await expect(ragTree.getByText('rag-answer-generation')).toBeVisible();
  await ragTree.getByText('rag-answer-generation').click();
  await expect(page.getByText('2026-12-09.v1')).toBeVisible();
  await expect(page.getByText(/stop · provider_reported/i)).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '14-phase1d-rag-waterfall.png'),
    fullPage: true,
  });

  // 7. API Key Management & Revocation
  await page.getByRole('link', { name: 'API Keys', exact: true }).click();
  await page.waitForURL('**/api-keys');
  await expect(page.getByText('e2e-sdk-key')).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '07-api-keys.png'), fullPage: true });

  await page.getByRole('button', { name: 'Revoke' }).first().click();
  await page.getByRole('button', { name: 'Confirm Revoke' }).click();
  await expect(page.getByText('Revoked')).toBeVisible();

  // Verify revoked key is rejected by backend via SDK
  const revokedResult = runSdkScript(
    `
import os
from agent_reliability import Client

with Client(api_key=os.environ["ARP_TEST_KEY"], base_url=os.environ["ARP_BASE_URL"], max_retries=1) as client:
    with client.trace("after-revoke"):
        pass
    client.flush()
    stats = client.get_stats()
    assert stats.rejected_traces == 1, stats
    assert stats.delivered_traces == 0, stats
    print("REVOKED_REJECTED_OK")
`,
    { ARP_TEST_KEY: fullKey, ARP_BASE_URL: API_BASE },
  );
  expect(revokedResult).toBe('REVOKED_REJECTED_OK');

  // 8. Settings & Project Switching Cache Isolation + Dark Mode Screenshot
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.waitForURL('**/settings');
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
  await page.screenshot({ path: path.join(SCREENSHOT_DIR, '08-settings.png'), fullPage: true });

  // Create second project under Acme AI Lab and switch between projects
  await page.getByPlaceholder('Project name').fill('Empty Second Project');
  await page.getByRole('button', { name: 'Create Project' }).click();
  await expect(page.getByText(/Editing Empty Second Project/)).toBeVisible();

  await page.getByRole('link', { name: 'Traces', exact: true }).click();
  await expect(page.getByText('No traces match your filters')).toBeVisible();
  await expect(page.getByText('customer-support-agent')).toHaveCount(0);

  // Switch back to Support Copilot
  const projectSelect = page.getByLabel('Project switcher');
  const supportOptionValue = await projectSelect
    .locator('option', { hasText: 'Support Copilot' })
    .getAttribute('value');
  await projectSelect.selectOption(supportOptionValue!);
  await expect(page.getByText('customer-support-agent')).toBeVisible();

  // Dark mode capture on Overview
  await page.getByRole('button', { name: 'Toggle color theme' }).click();
  await page.getByRole('link', { name: 'Overview', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(page.getByText('6 completed · 6 failed · 0 in progress')).toBeVisible();
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '09-dark-mode-overview.png'),
    fullPage: true,
  });
  // Switch back to light mode
  await page.getByRole('button', { name: 'Toggle color theme' }).click();

  // 8b. Phase 1C Operational Pages (Status, Background Jobs, Audit Logs) + BFF Proxy Security
  await page.getByRole('link', { name: 'Project Status', exact: true }).click();
  await page.waitForURL('**/operations/status');
  await expect(page.getByRole('heading', { name: 'Project Operational Status' })).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '10-operations-status.png'),
    fullPage: true,
  });

  await page.getByRole('link', { name: 'Background Jobs', exact: true }).click();
  await page.waitForURL('**/operations/jobs');
  await expect(page.getByRole('heading', { name: 'Background Jobs' })).toBeVisible();
  await expect(page.getByText('trace.process').first()).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '11-operations-jobs.png'),
    fullPage: true,
  });

  await page.getByRole('link', { name: 'Audit Logs', exact: true }).click();
  await page.waitForURL('**/operations/audit-logs');
  await expect(page.getByRole('heading', { name: 'Security Audit Logs' })).toBeVisible();
  await expect(page.getByText('api_key.revoked').first()).toBeVisible();
  await assertNoHorizontalOverflow(page);
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, '12-operations-audit-logs.png'),
    fullPage: true,
  });

  // Verify BFF proxy explicitly blocks auth/ingestion routes from browser
  const blockedProxyStatuses = await page.evaluate(async () => {
    const authRes = await fetch('/api/proxy/v1/auth/me');
    const ingestRes = await fetch('/api/proxy/v1/traces', { method: 'POST' });
    return { authStatus: authRes.status, ingestStatus: ingestRes.status };
  });
  expect(blockedProxyStatuses.authStatus).toBe(403);
  expect(blockedProxyStatuses.ingestStatus).toBe(403);

  // 9. Sign out, register User 2 in Org 2, verify User 1 trace access is rejected
  await page.getByRole('button', { name: 'Sign out' }).click();
  await page.waitForURL('**/login');

  await page.getByRole('link', { name: 'Create an account' }).click();
  await page.getByLabel('Full name').fill('Bob Rival');
  await page.getByLabel('Work email').fill(user2Email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();

  await page.waitForURL('**/onboarding');
  await page.getByLabel('Organization name').fill('Rival AI');
  await page.getByLabel('Slug').fill(org2Slug);
  await page.getByRole('button', { name: 'Create Organization' }).click();
  await page.getByLabel('Project name').fill('Rival Project');
  await page.getByRole('button', { name: 'Create Project' }).click();
  await expect(page.getByText('Active project: Rival Project')).toBeVisible();

  // Attempt to open Org 1's trace ID under Org 2's session
  await page.goto(`/traces/${okTraceId}`);
  await expect(page.getByRole('heading', { name: 'Trace not found' })).toBeVisible();
  await expect(page.getByText('customer-support-agent')).toHaveCount(0);

  // Explicitly probe Org 1's project & trace API via BFF under User 2's session -> must be 403 Forbidden
  const crossOrgStatus = await page.evaluate(
    async ({ pid, tid }) => {
      const res = await fetch(`/api/proxy/v1/projects/${pid}/traces/${tid}`);
      return res.status;
    },
    { pid: org1ProjectId, tid: okTraceId },
  );
  expect(crossOrgStatus).toBe(403);
});
