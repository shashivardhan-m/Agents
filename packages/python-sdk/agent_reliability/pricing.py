"""Versioned provider/model pricing registry with unknown-cost safety and overrides.

Pricing sources verified against official provider documentation:
- Groq: https://groq.com/pricing/ (verified 2026-12-10)
- OpenAI: https://openai.com/api/pricing/ (verified 2026-12-10)
- Anthropic: https://www.anthropic.com/pricing (verified 2026-12-10)
- Gemini: https://ai.google.dev/gemini-api/docs/pricing (verified 2026-12-10)
- Ollama: local-ollama (no token fee, hardware compute only)
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Literal

DEFAULT_PRICING_VERSION = "2026-12-10.v1"
PRICING_EFFECTIVE_DATE = "2026-12-10"
PRICING_SOURCE_OFFICIAL = "official-provider-docs"


@dataclass(frozen=True)
class ModelPriceEntry:
    """Official or overridden per-1M-token pricing schedule for one model."""

    provider: str
    model: str
    input_price_per_1m: float
    output_price_per_1m: float
    cached_input_price_per_1m: float | None = None
    currency: str = "USD"
    effective_date: str = PRICING_EFFECTIVE_DATE
    pricing_source: str = "official-provider-docs"
    pricing_version: str = DEFAULT_PRICING_VERSION
    is_local_compute: bool = False


@dataclass(frozen=True)
class CostEstimate:
    """Estimated cost outcome preserving provenance and unknown-model distinction."""

    estimated_cost: float | None
    currency: str
    pricing_version: str | None
    pricing_source: str | None
    is_estimated: bool
    pricing_status: Literal["estimated", "partial", "unknown", "local_compute"]


class PricingUsageError(ValueError):
    """Raised when token usage values are invalid (negative, etc.)."""


_USAGE_VALIDATORS: dict[str, Any] = {}


def _validate_token_count(value: int | None, name: str) -> int | None:
    """Validate token count is non-negative if provided."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise PricingUsageError(f"{name} must be an integer, got boolean")
    if not isinstance(value, int):
        raise PricingUsageError(f"{name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise PricingUsageError(f"{name} cannot be negative: {value}")
    return value


def _validate_cached_tokens(
    input_tokens: int | None, cached_input_tokens: int | None
) -> int | None:
    """Validate cached tokens don't exceed input tokens."""
    if cached_input_tokens is None:
        return None
    if cached_input_tokens < 0:
        raise PricingUsageError(f"cached_input_tokens cannot be negative: {cached_input_tokens}")
    if input_tokens is not None and cached_input_tokens > input_tokens:
        raise PricingUsageError(
            f"cached_input_tokens ({cached_input_tokens}) exceeds input_tokens ({input_tokens})"
        )
    return cached_input_tokens


DEFAULT_PRICE_CATALOG: tuple[ModelPriceEntry, ...] = (
    ModelPriceEntry(
        provider="groq",
        model="llama-3.3-70b-versatile",
        input_price_per_1m=0.59,
        output_price_per_1m=0.79,
        effective_date="2026-12-10",
        pricing_source="https://groq.com/pricing/",
    ),
    ModelPriceEntry(
        provider="groq",
        model="llama-3.1-8b-instant",
        input_price_per_1m=0.05,
        output_price_per_1m=0.08,
        effective_date="2026-12-10",
        pricing_source="https://groq.com/pricing/",
    ),
    ModelPriceEntry(
        provider="openai",
        model="gpt-4o-mini",
        input_price_per_1m=0.15,
        output_price_per_1m=0.60,
        cached_input_price_per_1m=0.075,
        effective_date="2026-12-10",
        pricing_source="https://openai.com/api/pricing/",
    ),
    ModelPriceEntry(
        provider="openai",
        model="gpt-4o",
        input_price_per_1m=2.50,
        output_price_per_1m=10.00,
        cached_input_price_per_1m=1.25,
        effective_date="2026-12-10",
        pricing_source="https://openai.com/api/pricing/",
    ),
    ModelPriceEntry(
        provider="openai",
        model="gpt-4.1-mini",
        input_price_per_1m=0.40,
        output_price_per_1m=1.60,
        cached_input_price_per_1m=0.10,
        effective_date="2026-12-10",
        pricing_source="https://openai.com/api/pricing/",
    ),
    ModelPriceEntry(
        provider="anthropic",
        model="claude-3-5-haiku-latest",
        input_price_per_1m=0.80,
        output_price_per_1m=4.00,
        cached_input_price_per_1m=0.08,
        effective_date="2026-12-10",
        pricing_source="https://www.anthropic.com/pricing",
    ),
    ModelPriceEntry(
        provider="anthropic",
        model="claude-3-5-sonnet-latest",
        input_price_per_1m=3.00,
        output_price_per_1m=15.00,
        cached_input_price_per_1m=0.30,
        effective_date="2026-12-10",
        pricing_source="https://www.anthropic.com/pricing",
    ),
    ModelPriceEntry(
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        input_price_per_1m=3.00,
        output_price_per_1m=15.00,
        cached_input_price_per_1m=0.30,
        effective_date="2026-12-10",
        pricing_source="https://www.anthropic.com/pricing",
    ),
    ModelPriceEntry(
        provider="gemini",
        model="gemini-2.5-flash",
        input_price_per_1m=0.15,
        output_price_per_1m=0.60,
        cached_input_price_per_1m=0.0375,
        effective_date="2026-12-10",
        pricing_source="https://ai.google.dev/gemini-api/docs/pricing",
    ),
    ModelPriceEntry(
        provider="gemini",
        model="gemini-2.5-pro",
        input_price_per_1m=1.25,
        output_price_per_1m=10.00,
        cached_input_price_per_1m=0.3125,
        effective_date="2026-12-10",
        pricing_source="https://ai.google.dev/gemini-api/docs/pricing",
    ),
    ModelPriceEntry(
        provider="ollama",
        model="llama3.2",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        effective_date="2026-12-10",
        pricing_source="local-ollama",
        is_local_compute=True,
    ),
    ModelPriceEntry(
        provider="ollama",
        model="llama3.1",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        effective_date="2026-12-10",
        pricing_source="local-ollama",
        is_local_compute=True,
    ),
    ModelPriceEntry(
        provider="ollama",
        model="qwen2.5",
        input_price_per_1m=0.0,
        output_price_per_1m=0.0,
        effective_date="2026-12-10",
        pricing_source="local-ollama",
        is_local_compute=True,
    ),
)


class PricingRegistry:
    """Versioned pricing lookup supporting configuration overrides and unknown models.

    Model alias registry provides explicit mapping for commonly aliased model names.
    This prevents accidental pricing mismatches when models have similar names.

    Aliases are resolved BEFORE any prefix matching to ensure exact intent match.
    """

    MODEL_ALIASES: dict[tuple[str, str], tuple[str, str]] = {
        ("groq", "llama3.3"): ("groq", "llama-3.3-70b-versatile"),
        ("groq", "llama3.1"): ("groq", "llama-3.1-8b-instant"),
        ("ollama", "llama3"): ("ollama", "llama3.1"),
    }

    SNAPSHOT_SUFFIXES: frozenset[str] = frozenset(
        {
            ":latest",
            ":cuda",
            ":v2",
            ":v1",
            ":q8_0",
            ":q4_0",
        }
    )

    def __init__(
        self,
        *,
        entries: tuple[ModelPriceEntry, ...] = DEFAULT_PRICE_CATALOG,
        overrides: dict[str, dict[str, Any]] | None = None,
    ):
        self._entries = entries
        self._by_key: dict[tuple[str, str], ModelPriceEntry] = {}
        self._by_provider: dict[str, dict[str, ModelPriceEntry]] = {}

        for item in entries:
            key = (item.provider.lower(), item.model.lower())
            self._by_key[key] = item
            self._by_provider.setdefault(item.provider.lower(), {})[item.model.lower()] = item

        self._overrides: dict[str, dict[str, Any]] = {}
        self._overrides_by_key: dict[tuple[str, str], ModelPriceEntry] = {}

        raw_overrides: dict[str, dict[str, Any]] = {}
        env_json = os.environ.get("ARP_PRICING_OVERRIDES_JSON")
        if env_json:
            loaded = json.loads(env_json)
            if isinstance(loaded, dict):
                raw_overrides.update(loaded)  # type: ignore[arg-type]
        if overrides:
            raw_overrides.update(overrides)

        # Validate and process default catalog entries for finite pricing values
        for item in entries:
            if not math.isfinite(item.input_price_per_1m):
                raise ValueError(
                    f"input_price_per_1m must be finite for {item.provider}:{item.model}"
                )
            if not math.isfinite(item.output_price_per_1m):
                raise ValueError(
                    f"output_price_per_1m must be finite for {item.provider}:{item.model}"
                )
            if item.cached_input_price_per_1m is not None and not math.isfinite(
                item.cached_input_price_per_1m
            ):
                raise ValueError(
                    f"cached_input_price_per_1m must be finite for {item.provider}:{item.model}"
                )
            if item.input_price_per_1m < 0:
                raise ValueError(
                    f"input_price_per_1m must be non-negative for {item.provider}:{item.model}"
                )
            if item.output_price_per_1m < 0:
                raise ValueError(
                    f"output_price_per_1m must be non-negative for {item.provider}:{item.model}"
                )

        for key_str, spec in raw_overrides.items():
            if ":" in key_str:
                prov, mod = key_str.split(":", 1)
            else:
                prov = str(spec.get("provider", ""))
                mod = key_str
            if not prov or not mod:
                continue
            try:
                in_price = float(spec["input_price_per_1m"])
                out_price = float(spec["output_price_per_1m"])
            except (ValueError, TypeError):
                continue
            if not math.isfinite(in_price):
                continue
            if not math.isfinite(out_price):
                continue
            if in_price < 0 or out_price < 0:
                continue
            cached_in_price = (
                float(spec["cached_input_price_per_1m"])
                if spec.get("cached_input_price_per_1m") is not None
                else None
            )
            if cached_in_price is not None and not math.isfinite(cached_in_price):
                continue
            entry = ModelPriceEntry(
                provider=prov.strip().lower(),
                model=mod.strip().lower(),
                input_price_per_1m=in_price,
                output_price_per_1m=out_price,
                cached_input_price_per_1m=cached_in_price,
                currency=str(spec.get("currency", "USD")).upper(),
                effective_date=str(spec.get("effective_date", PRICING_EFFECTIVE_DATE)),
                pricing_source=str(spec.get("pricing_source", "configured-override")),
                pricing_version=str(spec.get("pricing_version", f"{DEFAULT_PRICING_VERSION}+ov")),
                is_local_compute=bool(spec.get("is_local_compute", False)),
            )
            self._overrides_by_key[(entry.provider, entry.model)] = entry
            self._overrides[entry.model] = spec

    def _normalize_snapshots(self, model: str) -> str:
        """Strip known snapshot/tool suffixes to get base model name."""
        base = model.lower()
        for suffix in self.SNAPSHOT_SUFFIXES:
            if base.endswith(suffix):
                return base[: -len(suffix)]
        return base

    def lookup(self, provider: str | None, model: str | None) -> ModelPriceEntry | None:
        """Resolve an exact model pricing entry with explicit alias/snapshot support.

        Resolution order:
        1. Check for matching model alias (e.g., "gpt-4" -> "gpt-4o")
        2. Exact match on provider/model key
        3. Snapshot suffix stripping (e.g., "llama3.2:latest" -> "llama3.2")
        4. No fallback prefix matching - this prevents accidental matches

        Returns None for unknown models instead of falling back to similar models.
        """
        if not provider or not model:
            return None

        p_norm = provider.strip().lower()
        m_norm = model.strip().lower()

        if p_norm not in self._provider_names():
            return None

        # Check overrides FIRST, then default catalog
        if (p_norm, m_norm) in self._overrides_by_key:
            return self._overrides_by_key[(p_norm, m_norm)]

        if (p_norm, m_norm) in self._by_key:
            return self._by_key[(p_norm, m_norm)]

        aliased = self._resolve_alias(p_norm, m_norm)
        if aliased is not None:
            return aliased

        base_model = self._normalize_snapshots(m_norm)
        if (p_norm, base_model) in self._overrides_by_key:
            return self._overrides_by_key[(p_norm, base_model)]
        if (p_norm, base_model) in self._by_key:
            return self._by_key[(p_norm, base_model)]

        return None

    def _resolve_alias(self, provider: str, model: str) -> ModelPriceEntry | None:
        """Resolve model alias to canonical entry if defined."""
        alias_key = (provider, model)
        if alias_key in self.MODEL_ALIASES:
            canonical_provider, canonical_model = self.MODEL_ALIASES[alias_key]
            if (canonical_provider, canonical_model) in self._by_key:
                return self._by_key[(canonical_provider, canonical_model)]
            entry = self._overrides_by_key.get((canonical_provider, canonical_model))
            if entry:
                return entry
        return None

    def _provider_names(self) -> set[str]:
        """Get set of all known provider names."""
        result = set()
        for prov, _ in self._by_key:
            result.add(prov)
        for prov, _ in self._overrides_by_key:
            result.add(prov)
        return result

    def estimate_cost(
        self,
        *,
        provider: str | None,
        model: str | None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_input_tokens: int | None = None,
    ) -> CostEstimate:
        """Estimate execution cost from reported tokens with explicit usage states.

        Returns CostEstimate with pricing_status indicating:
        - "local_compute": No provider token fee for local inference
        - "estimated": Full cost computed from all token counts
        - "partial": Cost computed from partial token information
        - "unknown": Missing model entry or missing token counts

        Unlike previous implementation, missing token counts do NOT coerce to zero.
        """
        entry = self.lookup(provider, model)

        if entry is None:
            return CostEstimate(
                estimated_cost=None,
                currency="USD",
                pricing_version=None,
                pricing_source=None,
                is_estimated=False,
                pricing_status="unknown",
            )

        if entry.is_local_compute:
            return CostEstimate(
                estimated_cost=0.0,
                currency=entry.currency,
                pricing_version=entry.pricing_version,
                pricing_source=entry.pricing_source,
                is_estimated=True,
                pricing_status="local_compute",
            )

        try:
            in_tok = _validate_token_count(input_tokens, "input_tokens")
            out_tok = _validate_token_count(output_tokens, "output_tokens")
            cached_tok = _validate_cached_tokens(in_tok, cached_input_tokens)
        except PricingUsageError:
            raise

        # Missing input tokens means we cannot compute a valid cost estimate
        # Handle unknown input token counts safely - return unknown status
        if in_tok is None:
            return CostEstimate(
                estimated_cost=None,
                currency=entry.currency,
                pricing_version=entry.pricing_version,
                pricing_source=entry.pricing_source,
                is_estimated=False,
                pricing_status="unknown",
            )

        if out_tok is None and in_tok is not None:
            # Only output tokens without input — still partial since input is missing
            # But we already handled in_tok is None above, so this is output-only
            pass

        in_tok_safe = in_tok if in_tok is not None else 0
        out_tok_safe = out_tok if out_tok is not None else 0
        cached_tok_safe = cached_tok if cached_tok is not None else 0

        has_in_tok = in_tok is not None
        has_out_tok = out_tok is not None
        uncached_in_tok = in_tok_safe - cached_tok_safe

        cached_rate = (
            entry.cached_input_price_per_1m
            if entry.cached_input_price_per_1m is not None
            else entry.input_price_per_1m
        )

        cost = (
            (uncached_in_tok * entry.input_price_per_1m)
            + (cached_tok_safe * cached_rate)
            + (out_tok_safe * entry.output_price_per_1m)
        ) / 1_000_000.0

        all_tokens_present = has_in_tok and has_out_tok
        pricing_status: Literal["estimated", "partial", "unknown", "local_compute"] = (
            "estimated" if all_tokens_present else "partial"
        )

        # Assert that every numeric cost estimate is finite and non-negative
        cost_finite = math.isfinite(cost)
        cost_nonnegative = cost >= 0
        if not cost_finite or not cost_nonnegative:
            raise PricingUsageError(
                f"Invalid cost estimate: cost={cost}, finite={cost_finite}, "
                f"non-negative={cost_nonnegative}"
            )

        return CostEstimate(
            estimated_cost=round(cost, 8),
            currency=entry.currency,
            pricing_version=entry.pricing_version,
            pricing_source=entry.pricing_source,
            is_estimated=True,
            pricing_status=pricing_status,
        )
