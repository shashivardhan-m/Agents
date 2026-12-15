import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../apps/web/package.json', import.meta.url));
const { chromium } = require('@playwright/test');

const WEB_URL = process.env.P4_WEB_URL || 'http://127.0.0.1:23000';
const EMAIL = process.env.P4_EMAIL;
const PASSWORD = process.env.P4_PASSWORD;
const TRACE_ID = process.env.P4_TRACE_ID;
const SCREENSHOT_DIR = process.env.P4_SCREENSHOT_DIR || 'docs/validation/phase4/screenshots';

if (!EMAIL || !PASSWORD) {
  throw new Error('P4_EMAIL and P4_PASSWORD env vars are required');
}

const pageErrors = [];
const failedApiResponses = [];

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

page.on('pageerror', (err) => pageErrors.push(err.message));
page.on('response', (resp) => {
  if (resp.status() >= 500 && resp.url().includes('/api/')) {
    failedApiResponses.push(`${resp.status()} ${resp.url()}`);
  }
});

// 1. Login via real Web UI form
await page.goto(`${WEB_URL}/login`, { waitUntil: 'networkidle' });
await page.locator('#email').fill(EMAIL);
await page.locator('#password').fill(PASSWORD);
await page.getByRole('button', { name: 'Sign in' }).click();
await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 20000 });
await page.waitForLoadState('networkidle');

// Visit pages and capture screenshots
const screenshots = {};
const pageChecks = {};

const routes = [
  ['overview', '/', null],
  ['traces', '/traces', 'p4_e2e_rag_workflow'],
  ['trace_detail', `/traces/${TRACE_ID}`, 'agent_plan'],
  ['datasets', '/datasets', 'Phase4 Dataset'],
  ['evaluations', '/evaluations', 'grounding, faithfulness'],
  ['experiments', '/experiments', 'Phase4 Docker Exp'],
  ['prompts', '/prompts', 'Prompts'],
  ['guardrails', '/guardrails', 'Block Injection'],
  ['alerts', '/alerts', 'Block Rate Spike'],
  ['api_keys', '/api-keys', 'API Keys'],
];

for (const [key, route, expectedText] of routes) {
  await page.goto(`${WEB_URL}${route}`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(800);
  if (key === 'evaluations') {
    const firstRunBtn = page.locator('button', { hasText: 'grounding, faithfulness' }).first();
    if (await firstRunBtn.count()) {
      await firstRunBtn.click();
      await page.waitForTimeout(800);
    }
  }
  const bodyText = await page.locator('body').innerText();
  const matched = expectedText ? bodyText.includes(expectedText) : bodyText.trim().length > 0;
  const shotPath = path.join(SCREENSHOT_DIR, `${key}.png`);
  await page.screenshot({ path: shotPath, fullPage: true });
  screenshots[key] = shotPath;
  pageChecks[key] = { route, matched, expectedText };
  if (!matched) {
    throw new Error(`Expected text "${expectedText}" missing on ${route}. Body excerpt:\n${bodyText.slice(0, 600)}`);
  }
}

await browser.close();

if (pageErrors.length > 0) {
  throw new Error(`Uncaught frontend page errors: ${pageErrors.join(' | ')}`);
}
if (failedApiResponses.length > 0) {
  throw new Error(`HTTP 5xx API responses observed in browser: ${failedApiResponses.join(' | ')}`);
}

console.log(
  JSON.stringify({
    traces_page: {
      traces_list_matched: pageChecks.traces.matched,
      trace_detail_matched: pageChecks.trace_detail.matched,
      trace_id: TRACE_ID,
    },
    pages: pageChecks,
    screenshots,
    page_errors: pageErrors,
    server_5xx: failedApiResponses,
  })
);
