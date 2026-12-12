"""Real LLM provider adapters (Groq, OpenAI, Anthropic, Gemini, Ollama) with streaming telemetry."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from agent_reliability._retry import (
    classify_failure,
    compute_backoff_delay,
)
from agent_reliability.client import Client
from agent_reliability.client_async import AsyncClient
from agent_reliability.pricing import DEFAULT_PRICING_VERSION, PricingRegistry

SUPPORTED_PROVIDERS = ("groq", "openai", "anthropic", "gemini", "ollama")

DEFAULT_BASE_URLS: dict[str, str] = {
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "ollama": "http://127.0.0.1:11434/v1",
}

DEFAULT_MODELS: dict[str, str] = {
    "groq": "llama-3.3-70b-versatile",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "gemini": "gemini-2.5-flash",
    "ollama": "llama3.2",
}

_REASONING_KEYS = frozenset({"thinking", "reasoning", "reasoning_content", "chain_of_thought"})
_SECRET_RE = re.compile(
    r"(Bearer\s+|api[_-]?key[:=]\s*|x-api-key[:=]\s*|x-goog-api-key[:=]\s*|gsk_|sk-|AIza)"
    r"[A-Za-z0-9._-]+",
    re.IGNORECASE,
)


def redact_provider_text(text: str) -> str:
    """Redact potential API credentials from error strings."""
    return _SECRET_RE.sub("[REDACTED]", text)


def _strip_hidden_reasoning(value: Any) -> Any:
    """Recursively remove hidden reasoning/thinking payloads before opt-in attribute capture."""
    if isinstance(value, dict):
        return {
            k: _strip_hidden_reasoning(v)
            for k, v in value.items()
            if str(k).lower() not in _REASONING_KEYS
        }
    if isinstance(value, list):
        return [_strip_hidden_reasoning(item) for item in value]
    return value


class ProviderConfigurationError(ValueError):
    """Raised when provider settings or credentials are invalid or missing."""


class ProviderExecutionError(RuntimeError):
    """Sanitized upstream LLM execution error preserving HTTP/error classification."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "ProviderError",
        status_code: int | None = None,
        retryable: bool = False,
        retry_count: int = 0,
    ):
        self.error_type = error_type
        self.status_code = status_code
        self.retryable = retryable
        self.retry_count = retry_count
        super().__init__(redact_provider_text(message))


@dataclass(frozen=True)
class ProviderConfig:
    """Resolved runtime LLM provider configuration from environment or overrides."""

    provider: str
    model: str
    base_url: str
    api_key: str | None = field(repr=False, default=None)
    timeout_seconds: float = 30.0
    max_retries: int = 2
    pricing_version: str = DEFAULT_PRICING_VERSION

    @classmethod
    def from_env(
        cls,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> ProviderConfig:
        raw_provider = (provider or os.environ.get("LLM_PROVIDER") or "groq").strip().lower()
        if raw_provider not in SUPPORTED_PROVIDERS:
            raise ProviderConfigurationError(
                f"Unsupported LLM_PROVIDER '{raw_provider}'. "
                f"Supported: {', '.join(SUPPORTED_PROVIDERS)}"
            )
        resolved_key = api_key if api_key is not None else os.environ.get("LLM_API_KEY")
        if raw_provider != "ollama" and not (resolved_key and resolved_key.strip()):
            raise ProviderConfigurationError(
                f"LLM_API_KEY is required for provider '{raw_provider}'"
            )
        resolved_base = (
            base_url or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URLS[raw_provider]
        ).rstrip("/")
        resolved_model = (
            model or os.environ.get("LLM_MODEL") or DEFAULT_MODELS[raw_provider]
        ).strip()
        return cls(
            provider=raw_provider,
            model=resolved_model,
            base_url=resolved_base,
            api_key=resolved_key.strip() if resolved_key else None,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )


@dataclass
class LLMToolCall:
    id: str
    name: str
    arguments_json: str


@dataclass
class LLMResponse:
    """Normalized execution result from any supported provider."""

    provider: str
    model: str
    content: str
    finish_reason: str | None = None
    provider_request_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_input_tokens: int | None = None
    usage_source: str = "unknown"
    estimated_cost: float | None = None
    currency: str = "USD"
    pricing_version: str | None = None
    pricing_status: str = "unknown"
    is_streaming: bool = False
    time_to_first_token_ms: float | None = None
    duration_ms: float = 0.0
    retry_count: int = 0
    tool_calls: list[LLMToolCall] = field(default_factory=list)


@dataclass
class LLMStreamChunk:
    delta_text: str
    finish_reason: str | None = None
    provider_request_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


def _build_request_spec(
    cfg: ProviderConfig,
    *,
    messages: list[dict[str, Any]],
    stream: bool,
    temperature: float | None,
    max_tokens: int | None,
    tools: list[dict[str, Any]] | None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build URL, headers, and payload without ever logging secret headers."""
    if cfg.provider in ("groq", "openai", "ollama"):
        headers = {"Content-Type": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        body: dict[str, Any] = {
            "model": cfg.model,
            "messages": messages,
            "stream": stream,
        }
        if stream and cfg.provider in ("groq", "openai"):
            body["stream_options"] = {"include_usage": True}
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        return f"{cfg.base_url}/chat/completions", headers, body

    if cfg.provider == "anthropic":
        headers = {
            "Content-Type": "application/json",
            "x-api-key": cfg.api_key or "",
            "anthropic-version": "2023-06-01",
        }
        system_parts = [m["content"] for m in messages if m.get("role") == "system"]
        conv_msgs = [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("role") != "system"
        ]
        body = {
            "model": cfg.model,
            "messages": conv_msgs,
            "max_tokens": max_tokens or 1024,
            "stream": stream,
        }
        if system_parts:
            body["system"] = "\n\n".join(str(p) for p in system_parts)
        if temperature is not None:
            body["temperature"] = temperature
        if tools:
            body["tools"] = tools
        return f"{cfg.base_url}/messages", headers, body

    # Google Gemini
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": cfg.api_key or "",
    }
    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    contents = [
        {
            "role": "model" if m.get("role") == "assistant" else "user",
            "parts": [{"text": str(m.get("content", ""))}],
        }
        for m in messages
        if m.get("role") != "system"
    ]
    body = {"contents": contents}
    if system_parts:
        body["systemInstruction"] = {"parts": [{"text": "\n\n".join(str(p) for p in system_parts)}]}
    gen_cfg: dict[str, Any] = {}
    if temperature is not None:
        gen_cfg["temperature"] = temperature
    if max_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_tokens
    if gen_cfg:
        body["generationConfig"] = gen_cfg
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return f"{cfg.base_url}/models/{cfg.model}:{action}", headers, body


def _parse_non_stream_response(
    cfg: ProviderConfig,
    data: dict[str, Any],
    resp_headers: httpx.Headers,
    *,
    duration_ms: float,
    retry_count: int,
    pricing: PricingRegistry,
) -> LLMResponse:
    req_id = (
        resp_headers.get("x-request-id") or resp_headers.get("request-id") or data.get("id") or None
    )
    in_tok: int | None = None
    out_tok: int | None = None
    tot_tok: int | None = None
    cached_tok: int | None = None
    finish_reason: str | None = None
    content = ""
    tool_calls: list[LLMToolCall] = []

    if cfg.provider in ("groq", "openai", "ollama"):
        choices = data.get("choices") or []
        if not choices or not isinstance(choices, list):
            raise ProviderExecutionError(
                "Invalid provider response: missing choices list",
                error_type="InvalidProviderResponse",
            )
        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "")
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            tool_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or ""),
                    name=str(fn.get("name") or ""),
                    arguments_json=str(fn.get("arguments") or "{}"),
                )
            )
        usage = data.get("usage")
        if isinstance(usage, dict):
            in_tok = usage.get("prompt_tokens")
            out_tok = usage.get("completion_tokens")
            tot_tok = usage.get("total_tokens")
            details = usage.get("prompt_tokens_details") or {}
            cached_tok = details.get("cached_tokens")

    elif cfg.provider == "anthropic":
        blocks = data.get("content")
        if not isinstance(blocks, list):
            raise ProviderExecutionError(
                "Invalid Anthropic response: missing content blocks",
                error_type="InvalidProviderResponse",
            )
        text_parts: list[str] = []
        for blk in blocks:
            btype = blk.get("type")
            if btype == "text":
                text_parts.append(str(blk.get("text") or ""))
            elif btype == "tool_use":
                tool_calls.append(
                    LLMToolCall(
                        id=str(blk.get("id") or ""),
                        name=str(blk.get("name") or ""),
                        arguments_json=json.dumps(blk.get("input") or {}),
                    )
                )
        content = "".join(text_parts)
        finish_reason = data.get("stop_reason")
        usage = data.get("usage")
        if isinstance(usage, dict):
            in_tok = usage.get("input_tokens")
            out_tok = usage.get("output_tokens")
            if in_tok is not None or out_tok is not None:
                tot_tok = int(in_tok or 0) + int(out_tok or 0)
            cached_tok = usage.get("cache_read_input_tokens")

    else:
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates, list):
            raise ProviderExecutionError(
                "Invalid Gemini response: missing candidates",
                error_type="InvalidProviderResponse",
            )
        cand = candidates[0]
        finish_reason = cand.get("finishReason")
        parts = (cand.get("content") or {}).get("parts") or []
        content = "".join(str(p.get("text") or "") for p in parts if "text" in p)
        usage = data.get("usageMetadata")
        if isinstance(usage, dict):
            in_tok = usage.get("promptTokenCount")
            out_tok = usage.get("candidatesTokenCount")
            tot_tok = usage.get("totalTokenCount")
            cached_tok = usage.get("cachedContentTokenCount")

    usage_source = (
        "provider_reported"
        if (in_tok is not None or out_tok is not None or tot_tok is not None)
        else "unknown"
    )
    est = pricing.estimate_cost(
        provider=cfg.provider,
        model=cfg.model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cached_input_tokens=cached_tok,
    )
    return LLMResponse(
        provider=cfg.provider,
        model=cfg.model,
        content=content,
        finish_reason=finish_reason,
        provider_request_id=str(req_id) if req_id else None,
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=tot_tok,
        cached_input_tokens=cached_tok,
        usage_source=usage_source,
        estimated_cost=est.estimated_cost,
        currency=est.currency,
        pricing_version=est.pricing_version,
        pricing_status=est.pricing_status,
        is_streaming=False,
        duration_ms=duration_ms,
        retry_count=retry_count,
        tool_calls=tool_calls,
    )


def _parse_sse_json_event(cfg: ProviderConfig, payload_str: str) -> LLMStreamChunk | None:
    if not payload_str or payload_str.strip() == "[DONE]":
        return None
    data = json.loads(payload_str)
    if not isinstance(data, dict):
        raise ProviderExecutionError(
            "Malformed SSE JSON event payload", error_type="InvalidProviderResponse"
        )

    if cfg.provider in ("groq", "openai", "ollama"):
        choices = data.get("choices") or []
        delta = ""
        finish = None
        if choices:
            c0 = choices[0]
            finish = c0.get("finish_reason")
            delta = str((c0.get("delta") or {}).get("content") or "")
        usage = data.get("usage") or {}
        return LLMStreamChunk(
            delta_text=delta,
            finish_reason=finish,
            provider_request_id=data.get("id"),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            total_tokens=usage.get("total_tokens"),
        )

    if cfg.provider == "anthropic":
        etype = data.get("type")
        if etype == "content_block_delta":
            delta = str((data.get("delta") or {}).get("text") or "")
            return LLMStreamChunk(delta_text=delta)
        if etype == "message_delta":
            usage = data.get("usage") or {}
            return LLMStreamChunk(
                delta_text="",
                finish_reason=(data.get("delta") or {}).get("stop_reason"),
                output_tokens=usage.get("output_tokens"),
            )
        if etype == "message_start":
            msg = data.get("message") or {}
            usage = msg.get("usage") or {}
            return LLMStreamChunk(
                delta_text="",
                provider_request_id=msg.get("id"),
                input_tokens=usage.get("input_tokens"),
            )
        return None

    # Gemini SSE
    candidates = data.get("candidates") or []
    delta = ""
    finish = None
    if candidates:
        c0 = candidates[0]
        finish = c0.get("finishReason")
        parts = (c0.get("content") or {}).get("parts") or []
        delta = "".join(str(p.get("text") or "") for p in parts if "text" in p)
    usage = data.get("usageMetadata") or {}
    return LLMStreamChunk(
        delta_text=delta,
        finish_reason=finish,
        input_tokens=usage.get("promptTokenCount"),
        output_tokens=usage.get("candidatesTokenCount"),
        total_tokens=usage.get("totalTokenCount"),
    )


def _apply_span_telemetry(
    span: Any,
    result: LLMResponse,
    *,
    capture_content: bool,
    messages: list[dict[str, Any]],
) -> None:
    span.set_llm_metadata(
        provider=result.provider,
        model=result.model,
        time_to_first_token_ms=result.time_to_first_token_ms,
        is_streaming=result.is_streaming,
        finish_reason=result.finish_reason,
        provider_request_id=result.provider_request_id,
        usage_source=result.usage_source,
        pricing_version=result.pricing_version,
    )
    span.set_cost(
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        total_tokens=result.total_tokens,
        cost=result.estimated_cost,
        currency=result.currency,
        usage_source=result.usage_source,
        pricing_version=result.pricing_version,
    )
    span.set_attribute("retry_count", result.retry_count)
    span.set_attribute("pricing_status", result.pricing_status)
    if result.tool_calls:
        span.set_attribute(
            "tool_calls",
            [
                {"id": t.id, "name": t.name, "arguments": t.arguments_json}
                for t in result.tool_calls
            ],
        )
    if capture_content:
        span.set_attribute("input_messages", _strip_hidden_reasoning(messages))
        span.set_attribute("output_text", result.content)


class ProviderClient:
    """Synchronous LLM provider client with full ARP span & streaming instrumentation."""

    def __init__(
        self,
        config: ProviderConfig | None = None,
        *,
        arp_client: Client | None = None,
        pricing_registry: PricingRegistry | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.config = config or ProviderConfig.from_env()
        self.arp_client = arp_client
        self.pricing = pricing_registry or PricingRegistry()
        self._http = httpx.Client(
            timeout=self.config.timeout_seconds,
            transport=transport if transport is not None else httpx.HTTPTransport(retries=0),
        )
        self.last_stream_result: LLMResponse | None = None

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ProviderClient:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _capture_content_enabled(self) -> bool:
        return bool(self.arp_client and getattr(self.arp_client, "_capture_content", False))

    def _execute_with_retry(self, url: str, headers: dict[str, str], body: dict[str, Any]):
        last_exc: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                resp = self._http.post(url, headers=headers, json=body)
                resp.raise_for_status()
                return resp, attempt
            except Exception as exc:
                retryable, reason, retry_after = classify_failure(exc)
                status_code = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                err = ProviderExecutionError(
                    f"Provider {self.config.provider} request failed: {reason}",
                    error_type=reason,
                    status_code=status_code,
                    retryable=retryable,
                    retry_count=attempt,
                )
                if retryable and attempt < self.config.max_retries:
                    time.sleep(compute_backoff_delay(attempt, retry_after=retry_after))
                    last_exc = err
                    continue
                raise err from exc
        assert last_exc is not None
        raise last_exc

    def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        span_name: str | None = None,
        temperature: float | None = 0.2,
        max_tokens: int | None = 1024,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """Execute a synchronous chat completion inside an active ARP span if present."""
        url, headers, body = _build_request_spec(
            self.config,
            messages=messages,
            stream=False,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        t0 = time.monotonic()
        active_trace = self.arp_client._trace_ctx_var.get() if self.arp_client is not None else None
        span_ctx = (
            self.arp_client.span(span_name or f"{self.config.provider}.chat", span_type="llm")
            if active_trace is not None and self.arp_client is not None
            else None
        )
        if span_ctx is not None:
            span_ctx.__enter__()
            span_ctx.set_provider(self.config.provider, self.config.model)

        try:
            resp, retries = self._execute_with_retry(url, headers, body)
            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderExecutionError(
                    "Invalid JSON from provider",
                    error_type="InvalidProviderResponse",
                    retry_count=retries,
                ) from exc
            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            result = _parse_non_stream_response(
                self.config,
                data,
                resp.headers,
                duration_ms=duration_ms,
                retry_count=retries,
                pricing=self.pricing,
            )
            if span_ctx is not None:
                _apply_span_telemetry(
                    span_ctx,
                    result,
                    capture_content=self._capture_content_enabled(),
                    messages=messages,
                )
                span_ctx.__exit__(None, None, None)
            return result
        except Exception as exc:
            if span_ctx is not None:
                span_ctx.set_attribute("retry_count", getattr(exc, "retry_count", 0))
                span_ctx.__exit__(type(exc), exc, exc.__traceback__)
            raise

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        span_name: str | None = None,
        temperature: float | None = 0.2,
        max_tokens: int | None = 1024,
        tools: list[dict[str, Any]] | None = None,
    ) -> Iterator[LLMStreamChunk]:
        """Stream SSE chunks while recording TTFT, stream interruptions, and reported usage."""
        url, headers, body = _build_request_spec(
            self.config,
            messages=messages,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        t0 = time.monotonic()
        active_trace = self.arp_client._trace_ctx_var.get() if self.arp_client is not None else None
        span_ctx = (
            self.arp_client.span(span_name or f"{self.config.provider}.stream", span_type="llm")
            if active_trace is not None and self.arp_client is not None
            else None
        )
        if span_ctx is not None:
            span_ctx.__enter__()
            span_ctx.set_llm_metadata(
                provider=self.config.provider,
                model=self.config.model,
                is_streaming=True,
            )
            span_ctx.record_streaming_event("stream_start", offset_ms=0.0)

        completed_cleanly = False
        errored_exc: BaseException | None = None
        text_parts: list[str] = []
        ttft_ms: float | None = None
        finish_reason: str | None = None
        req_id: str | None = None
        in_tok: int | None = None
        out_tok: int | None = None
        tot_tok: int | None = None
        chunk_count = 0

        try:
            with self._http.stream("POST", url, headers=headers, json=body) as resp:
                req_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
                if resp.status_code >= 400:
                    resp.read()
                    err_http = httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}", request=resp.request, response=resp
                    )
                    retryable, reason, _ = classify_failure(err_http)
                    raise ProviderExecutionError(
                        f"Provider {self.config.provider} stream failed HTTP {resp.status_code}",
                        error_type=reason,
                        status_code=resp.status_code,
                        retryable=retryable,
                    )

                saw_done_marker = False
                for raw_line in resp.iter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if line.startswith("data:"):
                        payload_str = line[5:].strip()
                        if payload_str == "[DONE]":
                            saw_done_marker = True
                            break
                        chunk = _parse_sse_json_event(self.config, payload_str)
                        if chunk is None:
                            continue
                        chunk_count += 1
                        if chunk.provider_request_id and not req_id:
                            req_id = chunk.provider_request_id
                        if chunk.finish_reason:
                            finish_reason = chunk.finish_reason
                        if chunk.input_tokens is not None:
                            in_tok = chunk.input_tokens
                        if chunk.output_tokens is not None:
                            out_tok = chunk.output_tokens
                        if chunk.total_tokens is not None:
                            tot_tok = chunk.total_tokens
                        if chunk.delta_text:
                            if ttft_ms is None:
                                ttft_ms = round((time.monotonic() - t0) * 1000.0, 2)
                                if span_ctx is not None:
                                    span_ctx.record_streaming_event(
                                        "first_token", offset_ms=ttft_ms
                                    )
                            text_parts.append(chunk.delta_text)
                        yield chunk

                if not saw_done_marker and finish_reason is None:
                    raise ProviderExecutionError(
                        "Stream ended prematurely before terminal finish/DONE event",
                        error_type="StreamInterrupted",
                    )
                completed_cleanly = True
        except GeneratorExit as exc:
            errored_exc = ProviderExecutionError(
                "Stream cancelled by consumer before completion",
                error_type="StreamCancelled",
            )
            raise exc
        except BaseException as exc:
            errored_exc = exc
            raise
        finally:
            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            usage_source = (
                "provider_reported"
                if (in_tok is not None or out_tok is not None or tot_tok is not None)
                else "unknown"
            )
            est = self.pricing.estimate_cost(
                provider=self.config.provider,
                model=self.config.model,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )
            res = LLMResponse(
                provider=self.config.provider,
                model=self.config.model,
                content="".join(text_parts),
                finish_reason=finish_reason,
                provider_request_id=req_id,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                usage_source=usage_source,
                estimated_cost=est.estimated_cost,
                currency=est.currency,
                pricing_version=est.pricing_version,
                pricing_status=est.pricing_status,
                is_streaming=True,
                time_to_first_token_ms=ttft_ms,
                duration_ms=duration_ms,
            )
            self.last_stream_result = res
            if span_ctx is not None:
                _apply_span_telemetry(
                    span_ctx,
                    res,
                    capture_content=self._capture_content_enabled(),
                    messages=messages,
                )
                span_ctx.record_streaming_event(
                    "stream_complete" if completed_cleanly else "stream_interrupted",
                    offset_ms=duration_ms,
                    chunk_count=chunk_count,
                )
                if not completed_cleanly:
                    err_obj = errored_exc or ProviderExecutionError(
                        "Stream did not complete", error_type="StreamInterrupted"
                    )
                    span_ctx.__exit__(type(err_obj), err_obj, err_obj.__traceback__)
                else:
                    span_ctx.__exit__(None, None, None)


class AsyncProviderClient:
    """Asynchronous LLM provider client with full ARP span & streaming instrumentation."""

    def __init__(
        self,
        config: ProviderConfig | None = None,
        *,
        arp_client: AsyncClient | None = None,
        pricing_registry: PricingRegistry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.config = config or ProviderConfig.from_env()
        self.arp_client = arp_client
        self.pricing = pricing_registry or PricingRegistry()
        self._http = httpx.AsyncClient(
            timeout=self.config.timeout_seconds,
            transport=transport if transport is not None else httpx.AsyncHTTPTransport(retries=0),
        )
        self.last_stream_result: LLMResponse | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> AsyncProviderClient:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.aclose()

    def _capture_content_enabled(self) -> bool:
        return bool(self.arp_client and getattr(self.arp_client, "_capture_content", False))

    async def _execute_with_retry(self, url: str, headers: dict[str, str], body: dict[str, Any]):
        last_exc: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                resp = await self._http.post(url, headers=headers, json=body)
                resp.raise_for_status()
                return resp, attempt
            except Exception as exc:
                retryable, reason, retry_after = classify_failure(exc)
                status_code = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                err = ProviderExecutionError(
                    f"Provider {self.config.provider} request failed: {reason}",
                    error_type=reason,
                    status_code=status_code,
                    retryable=retryable,
                    retry_count=attempt,
                )
                if retryable and attempt < self.config.max_retries:
                    await asyncio.sleep(compute_backoff_delay(attempt, retry_after=retry_after))
                    last_exc = err
                    continue
                raise err from exc
        assert last_exc is not None
        raise last_exc

    async def acomplete(
        self,
        messages: list[dict[str, Any]],
        *,
        span_name: str | None = None,
        temperature: float | None = 0.2,
        max_tokens: int | None = 1024,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        """Execute an asynchronous chat completion inside an active ARP span if present."""
        url, headers, body = _build_request_spec(
            self.config,
            messages=messages,
            stream=False,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        t0 = time.monotonic()
        active_trace = self.arp_client._trace_ctx_var.get() if self.arp_client is not None else None
        span_ctx = (
            self.arp_client.span(span_name or f"{self.config.provider}.chat", span_type="llm")
            if active_trace is not None and self.arp_client is not None
            else None
        )
        if span_ctx is not None:
            await span_ctx.__aenter__()
            span_ctx.set_provider(self.config.provider, self.config.model)

        try:
            resp, retries = await self._execute_with_retry(url, headers, body)
            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderExecutionError(
                    "Invalid JSON from provider",
                    error_type="InvalidProviderResponse",
                    retry_count=retries,
                ) from exc
            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            result = _parse_non_stream_response(
                self.config,
                data,
                resp.headers,
                duration_ms=duration_ms,
                retry_count=retries,
                pricing=self.pricing,
            )
            if span_ctx is not None:
                _apply_span_telemetry(
                    span_ctx,
                    result,
                    capture_content=self._capture_content_enabled(),
                    messages=messages,
                )
                await span_ctx.__aexit__(None, None, None)
            return result
        except Exception as exc:
            if span_ctx is not None:
                span_ctx.set_attribute("retry_count", getattr(exc, "retry_count", 0))
                await span_ctx.__aexit__(type(exc), exc, exc.__traceback__)
            raise

    async def astream(
        self,
        messages: list[dict[str, Any]],
        *,
        span_name: str | None = None,
        temperature: float | None = 0.2,
        max_tokens: int | None = 1024,
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[LLMStreamChunk]:
        """Async SSE stream with TTFT, interruption tracking, and reported token usage."""
        url, headers, body = _build_request_spec(
            self.config,
            messages=messages,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
            tools=tools,
        )
        t0 = time.monotonic()
        active_trace = self.arp_client._trace_ctx_var.get() if self.arp_client is not None else None
        span_ctx = (
            self.arp_client.span(span_name or f"{self.config.provider}.stream", span_type="llm")
            if active_trace is not None and self.arp_client is not None
            else None
        )
        if span_ctx is not None:
            await span_ctx.__aenter__()
            span_ctx.set_llm_metadata(
                provider=self.config.provider,
                model=self.config.model,
                is_streaming=True,
            )
            span_ctx.record_streaming_event("stream_start", offset_ms=0.0)

        completed_cleanly = False
        errored_exc: BaseException | None = None
        text_parts: list[str] = []
        ttft_ms: float | None = None
        finish_reason: str | None = None
        req_id: str | None = None
        in_tok: int | None = None
        out_tok: int | None = None
        tot_tok: int | None = None
        chunk_count = 0

        try:
            async with self._http.stream("POST", url, headers=headers, json=body) as resp:
                req_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
                if resp.status_code >= 400:
                    await resp.aread()
                    err_http = httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}", request=resp.request, response=resp
                    )
                    retryable, reason, _ = classify_failure(err_http)
                    raise ProviderExecutionError(
                        f"Provider {self.config.provider} stream failed HTTP {resp.status_code}",
                        error_type=reason,
                        status_code=resp.status_code,
                        retryable=retryable,
                    )

                saw_done_marker = False
                async for raw_line in resp.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if line.startswith("data:"):
                        payload_str = line[5:].strip()
                        if payload_str == "[DONE]":
                            saw_done_marker = True
                            break
                        chunk = _parse_sse_json_event(self.config, payload_str)
                        if chunk is None:
                            continue
                        chunk_count += 1
                        if chunk.provider_request_id and not req_id:
                            req_id = chunk.provider_request_id
                        if chunk.finish_reason:
                            finish_reason = chunk.finish_reason
                        if chunk.input_tokens is not None:
                            in_tok = chunk.input_tokens
                        if chunk.output_tokens is not None:
                            out_tok = chunk.output_tokens
                        if chunk.total_tokens is not None:
                            tot_tok = chunk.total_tokens
                        if chunk.delta_text:
                            if ttft_ms is None:
                                ttft_ms = round((time.monotonic() - t0) * 1000.0, 2)
                                if span_ctx is not None:
                                    span_ctx.record_streaming_event(
                                        "first_token", offset_ms=ttft_ms
                                    )
                            text_parts.append(chunk.delta_text)
                        yield chunk

                if not saw_done_marker and finish_reason is None:
                    raise ProviderExecutionError(
                        "Stream ended prematurely before terminal finish/DONE event",
                        error_type="StreamInterrupted",
                    )
                completed_cleanly = True
        except (GeneratorExit, asyncio.CancelledError) as exc:
            errored_exc = ProviderExecutionError(
                "Async stream cancelled before completion",
                error_type="StreamCancelled",
            )
            raise exc
        except BaseException as exc:
            errored_exc = exc
            raise
        finally:
            duration_ms = round((time.monotonic() - t0) * 1000.0, 2)
            usage_source = (
                "provider_reported"
                if (in_tok is not None or out_tok is not None or tot_tok is not None)
                else "unknown"
            )
            est = self.pricing.estimate_cost(
                provider=self.config.provider,
                model=self.config.model,
                input_tokens=in_tok,
                output_tokens=out_tok,
            )
            res = LLMResponse(
                provider=self.config.provider,
                model=self.config.model,
                content="".join(text_parts),
                finish_reason=finish_reason,
                provider_request_id=req_id,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                usage_source=usage_source,
                estimated_cost=est.estimated_cost,
                currency=est.currency,
                pricing_version=est.pricing_version,
                pricing_status=est.pricing_status,
                is_streaming=True,
                time_to_first_token_ms=ttft_ms,
                duration_ms=duration_ms,
            )
            self.last_stream_result = res
            if span_ctx is not None:
                _apply_span_telemetry(
                    span_ctx,
                    res,
                    capture_content=self._capture_content_enabled(),
                    messages=messages,
                )
                span_ctx.record_streaming_event(
                    "stream_complete" if completed_cleanly else "stream_interrupted",
                    offset_ms=duration_ms,
                    chunk_count=chunk_count,
                )
                if not completed_cleanly:
                    err_obj = errored_exc or ProviderExecutionError(
                        "Async stream did not complete", error_type="StreamInterrupted"
                    )
                    await span_ctx.__aexit__(type(err_obj), err_obj, err_obj.__traceback__)
                else:
                    await span_ctx.__aexit__(None, None, None)
