# LLM Provider Integration & Versioned Pricing Registry

## Supported Providers (`agent_reliability.providers`)

| Provider | Adapter Transport | Auth Header | Streaming SSE | Live Verification Status |
|---|---|---|---|---|
| `groq` | OpenAI-compatible (`/openai/v1/chat/completions`) | `Authorization: Bearer $LLM_API_KEY` | Yes (TTFT + `stream_options.include_usage`) | `MOCK_TESTED` (`BLOCKED` live — no `LLM_API_KEY` in environment) |
| `openai` | OpenAI Chat Completions (`/v1/chat/completions`) | `Authorization: Bearer $LLM_API_KEY` | Yes | `MOCK_TESTED` (`BLOCKED` live — no `LLM_API_KEY` in environment) |
| `anthropic` | Anthropic Messages (`/v1/messages`) | `x-api-key: $LLM_API_KEY` + `anthropic-version` | Yes (`message_start` / `content_block_delta` / `message_delta`) | `MOCK_TESTED` (`BLOCKED` live — no `LLM_API_KEY` in environment) |
| `gemini` | Gemini `generateContent` / `streamGenerateContent?alt=sse` | `x-goog-api-key: $LLM_API_KEY` | Yes | `MOCK_TESTED` (`BLOCKED` live — no `LLM_API_KEY` in environment) |
| `ollama` | Local OpenAI-compatible (`/v1/chat/completions`) | Optional / None | Yes | `IMPLEMENTED` (`BLOCKED` live — no local `ollama` daemon running) |

All external calls use `packages/python-sdk/agent_reliability/_retry.py` for retry classification (`429`, `500/502/503/504`, connect/timeout only; never retries `400/401/403/404/422`), bounded exponential backoff with jitter, and `Retry-After` handling.

## Privacy & Redaction Rules

- Authorization headers (`Authorization`, `x-api-key`, `x-goog-api-key`) and query secrets (`?key=...`) are never attached to spans or logged.
- Hidden reasoning fields (`reasoning`, `thinking`, `reasoning_content`, `<think>...</think>`) are stripped (`_strip_hidden_reasoning`) before span capture.
- Prompt and response content capture is strictly opt-in (`capture_content=False` by default); when enabled, sensitive secret patterns are redacted prior to persistence.

## Versioned Pricing Registry (`agent_reliability.pricing`)

- Current default registry version: `2026-12-09.v1`
- Every cost calculation records:
  - `pricing_version`
  - `usage_source` (`provider_reported`, `estimated`, or `unknown`)
  - `estimated_cost` (`None` when provider did not report usage or model price is unknown — **never coerced to `0.0`**)
  - `currency` (`USD`)
- Overrides can be supplied via `PricingRegistry(overrides=...)` or `ARP_PRICING_OVERRIDES_JSON`.
- Estimated costs represent pre-discount API list approximations, not reconciled monthly invoices.
