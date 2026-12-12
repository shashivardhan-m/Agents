# Developer Quick-Start Guide (Phase 1D)

Follow these exact steps to extract, configure, start, instrument, and inspect traces locally.

## 1. Extract or Clone & Configure Environment

```bash
cd agent-reliability-platform
cp .env.example .env
```

Review `.env`:
- Local Postgres/Redis defaults are safe for local Compose development (`APP_ENV=development`).
- For live LLM examples, set `LLM_PROVIDER`, `LLM_API_KEY` (not needed for local Ollama), `LLM_MODEL`, and `LLM_BASE_URL` (optional). Never commit `.env` or paste credentials into code or logs.

## 2. Start the Platform Stack

If host port `8000` is unused:
```bash
docker compose up -d --build --wait postgres redis migrate api dispatcher worker beat web
```

If port `8000` or `3000` is already bound on your host, remap cleanly:
```bash
API_PORT=18000 WEB_PORT=13000 NEXT_PUBLIC_API_URL=http://127.0.0.1:18000/api/v1 \
  docker compose up -d --build --wait postgres redis migrate api dispatcher worker beat web
```

Verify readiness:
```bash
curl -fsS http://127.0.0.1:18000/api/v1/system/ready
curl -fsS http://127.0.0.1:13000/api/health
```

*(Optional Prometheus + Grafana profile)*:
```bash
docker compose --profile monitoring up -d prometheus grafana
```

## 3. Register, Create Organization & Project, and Mint an API Key

1. Open `http://127.0.0.1:13000/register` (or `:3000`).
2. Create an account, then create an Organization and Project in **Settings** or via the onboarding flow (`/onboarding`).
3. Open **API Keys**, create a project key, and copy the one-time secret value (`ARP_API_KEY`).

## 4. Install the Python SDK

From PyPI-style local build or editable source:
```bash
pip install ./packages/python-sdk
# or install from built wheel under packages/python-sdk/dist/
pip install packages/python-sdk/dist/agent_reliability_sdk-*.whl
```

Verify installation:
```bash
python -c "import agent_reliability; print(agent_reliability.__version__)"
```

## 5. Run Example Applications

### Deterministic Verification (Zero External LLM Credentials Required)

```bash
export ARP_BASE_URL="http://127.0.0.1:18000"
export ARP_API_KEY="<your-project-api-key>"

python examples/rag-agent/main.py --local-fixture
python examples/tool-calling-agent/main.py --local-fixture
python examples/research-agent/main.py --local-fixture
python examples/failure-demo/main.py
```

### Live LLM Execution (When Authorized Credentials Are Available)

```bash
export LLM_PROVIDER="groq"          # groq | openai | anthropic | gemini | ollama
export LLM_API_KEY="<provider-key>" # omit only when LLM_PROVIDER=ollama
export LLM_MODEL="llama-3.3-70b-versatile"

python examples/rag-agent/main.py --question "What does transactional outbox guarantee?"
python examples/tool-calling-agent/main.py --question "Calculate 14 * (25 + 3) and summarize ARP-012"
```

## 6. Inspect Traces & Operations

- Open **Overview** (`/`) and filter by provenance (`live_provider`, `deterministic_fixture`, `failure_demo`).
- Open **Traces** (`/traces`) -> click any trace to inspect the hierarchical nested **Span Waterfall**, **Time to First Token (TTFT)**, **Streaming** indicator, **Usage Source**, and **Pricing Version**.
- Open **Operations -> Background Jobs** (`/operations/jobs`) and **Audit Logs** (`/operations/audit-logs`) to verify asynchronous worker completion and audit trails.

## Troubleshooting Common Failures

| Symptom | Cause | Fix |
|---|---|---|
| `bind: address already in use` on `:8000` | Another host service is listening on port 8000 | Pass `API_PORT=18000 WEB_PORT=13000 NEXT_PUBLIC_API_URL=http://127.0.0.1:18000/api/v1` |
| API exits on startup with production validation error | Running `APP_ENV=production` with default `SECRET_KEY` or `COOKIE_SECURE=false` | Supply a high-entropy `>=32`-char `SECRET_KEY`, non-default DB credentials, and `COOKIE_SECURE=true` |
| `alembic` fails with `value too long for type character varying(32)` | Alembic revision identifier exceeded 32 chars | Keep `revision = "..."` <= 32 characters in migration files |
| Browser proxy returns `403 Route not allowed` | Calling `/api/v1/auth/*` or `/api/v1/traces` ingestion through BFF proxy | Ingestion must target FastAPI directly with `X-API-Key`; BFF proxy is allowlisted strictly to management/read paths |
| `401 Invalid or expired API key` on ingestion | Key was revoked or wrong prefix/secret used | Issue a new key in **API Keys** and set `ARP_API_KEY` |
| `ollama` connection refused on `:11434` | Local Ollama daemon not installed/started | Start `ollama serve` or switch `LLM_PROVIDER` to a cloud provider with `LLM_API_KEY` |
