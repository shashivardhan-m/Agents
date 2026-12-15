import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(new URL('../apps/web/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const lhRequire = createRequire('/tmp/p5_audit_tools/package.json');
const lighthouse = lhRequire('lighthouse').default || lhRequire('lighthouse');

const WEB_URL = process.env.P5_WEB_URL || 'http://127.0.0.1:33000';
const API_URL = process.env.P5_API_URL || 'http://127.0.0.1:38000';
const OUT_PATH = path.resolve('docs/validation/phase5/5_13_lighthouse.json');

async function main() {
  // Register/login user so Lighthouse measures real authenticated dashboard SSR & hydration
  const suffix = Date.now().toString(36);
  const email = `p5-lh-${suffix}@example.com`;
  const password = 'LighthousePass!123';
  await fetch(`${API_URL}/api/v1/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password, name: 'Lighthouse Tester' }),
  });

  const port = 9222 + Math.floor(Math.random() * 500);
  const userDataDir = `/tmp/p5-lh-profile-${suffix}`;
  fs.mkdirSync(userDataDir, { recursive: true });
  const context = await chromium.launchPersistentContext(userDataDir, {
    headless: true,
    args: [`--remote-debugging-port=${port}`, '--no-sandbox'],
  });
  const page = context.pages()[0] || (await context.newPage());
  await page.goto(`${WEB_URL}/login`, { waitUntil: 'networkidle' });
  await page.locator('#email').fill(email);
  await page.locator('#password').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await page.waitForURL((u) => !u.pathname.includes('/login'), { timeout: 20000 });

  const results = {};
  const pages = [
    ['login', `${WEB_URL}/login`],
    ['overview', `${WEB_URL}/`],
    ['traces', `${WEB_URL}/traces`],
    ['evaluations', `${WEB_URL}/evaluations`],
    ['onboarding', `${WEB_URL}/onboarding`],
  ];

  for (const [label, url] of pages) {
    // Login check only unauthenticated on a separate page if login; otherwise browser retains session cookies
    const runnerResult = await lighthouse(url, {
      port,
      output: 'json',
      logLevel: 'error',
      onlyCategories: ['performance', 'accessibility', 'best-practices'],
      disableStorageReset: true,
      screenEmulation: {
        mobile: false,
        width: 1440,
        height: 900,
        deviceScaleFactor: 1,
        disabled: false,
      },
      formFactor: 'desktop',
    });
    const lhr = runnerResult.lhr;
    results[label] = {
      url: lhr.finalDisplayedUrl,
      performance: Math.round((lhr.categories.performance?.score ?? 0) * 100),
      accessibility: Math.round((lhr.categories.accessibility?.score ?? 0) * 100),
      best_practices: Math.round((lhr.categories['best-practices']?.score ?? 0) * 100),
      fcp_ms: Math.round(lhr.audits['first-contentful-paint']?.numericValue ?? 0),
      lcp_ms: Math.round(lhr.audits['largest-contentful-paint']?.numericValue ?? 0),
      tbt_ms: Math.round(lhr.audits['total-blocking-time']?.numericValue ?? 0),
      cls: Number((lhr.audits['cumulative-layout-shift']?.numericValue ?? 0).toFixed(4)),
    };
  }

  await context.close();
  fs.rmSync(userDataDir, { recursive: true, force: true });
  fs.mkdirSync(path.dirname(OUT_PATH), { recursive: true });
  fs.writeFileSync(OUT_PATH, JSON.stringify(results, null, 2));
  console.log(JSON.stringify(results, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
