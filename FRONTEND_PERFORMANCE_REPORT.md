# Frontend Performance Report (Phase 5 — Section 5.13)

**Test Environment**: macOS `27.2.1`, Apple M3 (8 CPUs, 16 GiB RAM), Next.js `16.5.1` (Turbopack production build in `arp_p5_web` container) backed by live FastAPI + PostgreSQL 16 + Redis
**Lighthouse Runner**: [`scripts/phase5_lighthouse.mjs`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/scripts/phase5_lighthouse.mjs) (Headless Chrome, desktop preset against authenticated session)
**Machine-Readable Evidence**: [`docs/validation/phase5/5_13_lighthouse.json`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/docs/validation/phase5/5_13_lighthouse.json)

---

## 1. Google Lighthouse Scores (Production Container)

| Page | Performance | Accessibility | Best Practices | FCP (ms) | LCP (ms) | TBT (ms) | CLS | Target (`>= 90` Perf & A11y) |
|---|---:|---:|---:|---:|---:|---:|---:| :---: |
| `/login` | **100** | **98** | **100** | 616 | 616 | 0 | 0 | **MET** |
| `/` (Overview) | **98** | **100** | **100** | 667 | 1,053 | 0 | 0 | **MET** |
| `/traces` | **98** | **100** | **100** | 638 | 1,017 | 0 | 0 | **MET** |
| `/evaluations` | **98** | **100** | **100** | 642 | 1,078 | 14 | 0 | **MET** |
| `/onboarding` | **100** | **98** | **100** | 678 | 678 | 19 | 0 | **MET** |

---

## 2. Production Build & Client Optimization Summary

- **Next.js `16.5.1` (Turbopack) Compilation**:
  - `Compiled successfully in 972ms`
  - `Finished TypeScript in 2.9s`
  - Static prerendering: `11/11` pages in `98ms`
  - Static routes: `/_not-found`, `/login`, `/register`
  - Dynamic SSR/BFF routes: `/`, `/alerts`, `/api-keys`, `/datasets`, `/docs`, `/evaluations`, `/experiments`, `/guardrails`, `/onboarding`, `/operations/audit-logs`, `/operations/jobs`, `/operations/status`, `/prompts`, `/settings`, `/traces`, `/traces/[traceId]`
- **Large-Trace & Query Optimizations**:
  - **Windowed Span Waterfall**: `trace-waterfall-view.tsx` defaults to rendering a bounded window (`150` visible spans with expand-all toggle), preventing DOM lockups on deep/wide agent traces.
  - **TanStack Query Caching & Server Pagination**: Overview, Traces, Evaluations, Datasets, Experiments, Guardrails, and Alerts paginate server responses and deduplicate concurrent BFF requests.
  - **Redaction by Default**: Large attribute/input/output payloads render collapsed and redacted by default until inspected per span.

---

## 3. Container Footprint (`arp_p5_web`)

Captured under active stack operation (`docs/validation/phase5/5_14_load_and_otlp_pg.json`):
- **Frontend container (`arp_p5_web`)**: `54.7 MiB` RAM, `0.00%` idle CPU.
