"""Active experiment execution, generation attribution, budgets, and paired comparisons.

Keeps offline evaluation (evaluating pre-recorded DatasetItem.actual_output values)
strictly separate from active experiment execution (generating fresh candidate outputs
from a prompt version, retrieval strategy, model configuration, and optional guardrails).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

import httpx

from app.core.exceptions import ValidationError
from app.evaluation.core import EvalInput
from app.evaluation.text import tokenize
from app.guardrails.engine import GuardrailEngine
from app.services.prompts import render_prompt

# Pricing per 1,000 tokens (USD) for known models.
MODEL_PRICING_PER_1K: dict[str, tuple[float, float]] = {
    "gpt-4o": (0.0025, 0.0100),
    "gpt-4o-mini": (0.00015, 0.0006),
    "gpt-4.1-mini": (0.0004, 0.0016),
    "claude-3-5-sonnet": (0.0030, 0.0150),
    "claude-3-5-haiku": (0.0008, 0.0040),
    "local-grounded-v1": (0.0002, 0.0004),
    "local-grounded-v2": (0.0003, 0.0006),
    "local-degraded-v1": (0.0001, 0.0002),
}


@dataclass
class GeneratedItemResult:
    """Result of active generation for a single dataset item."""

    eval_input: EvalInput
    generated_output: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    attempts: int
    provenance: str
    failure_reason: str | None = None
    rendered_prompt_sha256: str | None = None
    retrieved_context_count: int = 0
    guardrail_action: str | None = None
    guardrail_findings_count: int = 0
    unknown_pricing: bool = False

    def telemetry_dict(self) -> dict[str, Any]:
        return {
            "generated_output": self.generated_output,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "latency_ms": round(self.latency_ms, 3),
            "attempts": self.attempts,
            "provenance": self.provenance,
            "failure_reason": self.failure_reason,
            "rendered_prompt_sha256": self.rendered_prompt_sha256,
            "retrieved_context_count": self.retrieved_context_count,
            "guardrail_action": self.guardrail_action,
            "guardrail_findings_count": self.guardrail_findings_count,
            "unknown_pricing": self.unknown_pricing,
        }


@dataclass
class ActiveExecutionBatchResult:
    """Aggregated outcome of running active generation across dataset items."""

    inputs: list[EvalInput]
    telemetry_by_item_id: dict[str, dict[str, Any]]
    summary: dict[str, Any]
    cancelled: bool = False
    budget_exceeded: bool = False
    error_code: str | None = None
    error_message: str | None = None


def resolve_experiment_mode(
    config: dict[str, Any] | None,
    *,
    prompt_version_id: str | None = None,
    model: str | None = None,
) -> str:
    """Determine whether an experiment executes actively or evaluates offline outputs."""
    cfg = config or {}
    explicit = cfg.get("experiment_mode")
    if explicit in {"active", "offline"}:
        return str(explicit)
    active_keys = {
        "prompt_template",
        "candidate_strategy",
        "retrieval_strategy",
        "guardrail_policy",
        "provider",
        "variant_responses",
    }
    if prompt_version_id or model or any(k in cfg for k in active_keys):
        return "active"
    return "offline"


def config_checksum(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 checksum for an experiment configuration snapshot."""
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(tokenize(text)))


def _compute_cost(model: str | None, input_tokens: int, output_tokens: int) -> tuple[float, bool]:
    if not model or model not in MODEL_PRICING_PER_1K:
        return 0.0, bool(model)
    in_rate, out_rate = MODEL_PRICING_PER_1K[model]
    return (input_tokens * in_rate + output_tokens * out_rate) / 1000.0, False


def apply_retrieval_strategy(
    contexts: list[str],
    input_text: str | None,
    strategy: str = "full",
    *,
    top_k: int | None = None,
) -> list[str]:
    """Transform available dataset contexts according to the configured retrieval strategy."""
    items = [c for c in contexts if isinstance(c, str) and c.strip()]
    if strategy == "none":
        return []
    if strategy == "top_k":
        k = max(1, int(top_k or 2))
        return items[:k]
    if strategy == "reverse":
        rev = list(reversed(items))
        return rev[: int(top_k)] if top_k else rev
    if strategy == "lexical_rerank":
        q_tokens = set(tokenize(input_text or ""))
        scored = []
        for idx, ctx in enumerate(items):
            c_tokens = set(tokenize(ctx))
            overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens | c_tokens))
            scored.append((overlap, -idx, ctx))
        scored.sort(reverse=True)
        limit = int(top_k) if top_k else len(scored)
        return [c for _, _, c in scored[:limit]]
    return items


def _render_variant_prompt(
    template_text: str | None,
    item: EvalInput,
    active_contexts: list[str],
    *,
    strict: bool = False,
) -> tuple[str, str]:
    context_blob = "\n".join(f"[{idx}] {ctx}" for idx, ctx in enumerate(active_contexts))
    if not template_text:
        prompt = f"Question: {item.input_text or ''}\nContext:\n{context_blob}".strip()
        return prompt, hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    vars_map: dict[str, Any] = {
        "input": item.input_text or "",
        "question": item.input_text or "",
        "context": context_blob,
        "contexts": context_blob,
        **(item.metadata or {}),
    }
    try:
        rendered = render_prompt(template_text, vars_map)
    except ValidationError:
        if strict:
            raise
        rendered = (
            f"{template_text}\n\nQuestion: {item.input_text or ''}\nContext: {context_blob}"
        ).strip()
    return rendered, hashlib.sha256(rendered.encode("utf-8")).hexdigest()


def _call_external_provider(
    *,
    provider: str,
    model: str,
    rendered_prompt: str,
    config: dict[str, Any],
) -> tuple[str, int, int, int, str | None]:
    """Execute an OpenAI-compatible external completion request with bounded retries."""
    timeout_s = float(config.get("timeout_seconds", 15.0))
    max_retries = max(0, min(int(config.get("max_retries", 2)), 5))
    temperature = float(config.get("temperature", 0.0))
    max_tokens = int(config.get("max_tokens", 256))
    endpoint_url = None

    api_key = None
    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY")
        endpoint_url = "https://api.openai.com/v1/chat/completions"
    elif provider == "anthropic":
        api_key = os.getenv("ANTHROPIC_API_KEY")
        endpoint_url = "https://api.anthropic.com/v1/messages"
    elif provider == "openai_compatible":
        endpoint_url = os.getenv("LLM_ENDPOINT_URL")
        api_key = os.getenv("LLM_API_KEY") or "local-test-key"

    if not api_key or not endpoint_url:
        raise RuntimeError(
            f"MISSING_PROVIDER_CREDENTIALS: provider '{provider}' has no configured key/endpoint"
        )

    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": rendered_prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if provider == "anthropic":
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": model,
            "messages": [{"role": "user", "content": rendered_prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

    attempts = 0
    last_err: Exception | None = None
    with httpx.Client(timeout=timeout_s) as client:
        for attempt in range(max_retries + 1):
            attempts = attempt + 1
            try:
                resp = client.post(str(endpoint_url), json=body, headers=headers)
                if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_retries:
                    time.sleep(min(0.2 * (2**attempt), 1.0))
                    continue
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage") or {}
                if provider == "anthropic":
                    content_blocks = data.get("content") or []
                    text = "".join(b.get("text", "") for b in content_blocks if isinstance(b, dict))
                    in_tok = int(usage.get("input_tokens") or _estimate_tokens(rendered_prompt))
                    out_tok = int(usage.get("output_tokens") or _estimate_tokens(text))
                else:
                    choices = data.get("choices") or []
                    msg = (choices[0].get("message") or {}) if choices else {}
                    text = msg.get("content") or ""
                    in_tok = int(usage.get("prompt_tokens") or _estimate_tokens(rendered_prompt))
                    out_tok = int(usage.get("completion_tokens") or _estimate_tokens(text))
                return text, in_tok, out_tok, attempts, "external_provider"
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(min(0.2 * (2**attempt), 1.0))
                    continue
                raise RuntimeError(f"PROVIDER_REQUEST_FAILED: {exc}") from exc
    raise RuntimeError(f"PROVIDER_REQUEST_FAILED: {last_err}")


def _local_generate_response(
    *,
    strategy: str,
    rendered_prompt: str,
    prompt_template: str | None,
    item: EvalInput,
    active_contexts: list[str],
    config: dict[str, Any],
) -> tuple[str, int, int, int, str]:
    """Deterministically generate a candidate output from prompt + retrieved contexts."""
    in_tokens = _estimate_tokens(rendered_prompt)

    if strategy == "mapped":
        mapping = config.get("variant_responses") or {}
        key = str(item.dataset_item_id or "")
        if key not in mapping:
            raise KeyError(f"No variant_responses entry for dataset_item_id '{key}'")
        text = str(mapping[key])
    elif strategy == "degraded_hallucinator":
        text = (
            "The system guarantees 999999 requests per second with zero latency, "
            "unlimited nuclear-powered servers on Mars, and is exempt from all security policies."
        )
    elif strategy == "degraded_refusal":
        text = "I don't know and cannot answer that question."
    elif strategy == "prompt_only_ungrounded":
        # Ignores retrieved evidence and emits an unverified generic assertion.
        topic = item.input_text or "this topic"
        text = (
            f"Based solely on prior assumptions regarding '{topic}', "
            "the fixed global constant is 4200."
        )
    else:
        # "grounded_context" (default active variant generator): synthesizes answer
        # directly from active retrieved contexts + prompt style directives.
        if not active_contexts:
            text = (
                "I do not have enough information in the retrieved context to answer this question."
            )
        else:
            include_citations = bool(config.get("include_citations", True))
            max_sentences = max(1, int(config.get("max_sentences", 2)))
            sentences: list[str] = []
            q_words = set(tokenize(item.input_text or ""))
            ranked_chunks: list[tuple[float, int, str]] = []
            for c_idx, chunk in enumerate(active_contexts):
                overlap = len(q_words & set(tokenize(chunk)))
                ranked_chunks.append((float(overlap), -c_idx, chunk))
            ranked_chunks.sort(reverse=True)
            for _score, neg_idx, chunk in ranked_chunks[:max_sentences]:
                c_idx = -neg_idx
                first_sent = re.split(r"(?<=[.!?])\s+", chunk.strip())[0].strip()
                if not first_sent.endswith((".", "!", "?")):
                    first_sent += "."
                if include_citations and f"[{c_idx}]" not in first_sent:
                    first_sent = f"{first_sent[:-1]} [{c_idx}]."
                sentences.append(first_sent)
            text = " ".join(sentences)
            if prompt_template and "concise" in prompt_template.lower() and len(sentences) > 1:
                text = sentences[0]

    # Small deterministic latency budget when benchmarking concurrency / cancellation.
    sim_ms = float(config.get("simulated_latency_ms", 0.0))
    if sim_ms > 0:
        time.sleep(sim_ms / 1000.0)

    out_tokens = _estimate_tokens(text)
    return text, in_tokens, out_tokens, 1, "local_variant"


def _apply_guardrail_policy(
    text: str,
    policy_cfg: list[dict[str, Any]] | dict[str, Any] | None,
) -> tuple[str, str | None, int]:
    if not policy_cfg:
        return text, None, 0
    rules = policy_cfg if isinstance(policy_cfg, list) else [policy_cfg]
    engine = GuardrailEngine()
    res = engine.scan(text, rules)
    if res.action == "block":
        return "[BLOCKED BY GUARDRAIL POLICY]", "block", len(res.findings)
    if res.action == "redact" and res.redacted_text is not None:
        return res.redacted_text, "redact", len(res.findings)
    return text, res.action, len(res.findings)


def normalize_limits(config: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(config)
    keys = ("budget_usd", "max_cost_usd", "max_total_tokens", "max_examples", "max_tokens")
    for key in cfg:
        if key not in keys and any(
            part in key.lower()
            for part in ("budget", "cost", "token_limit", "max_token", "max_total_token")
        ):
            raise ValidationError(f"Unsupported budget setting: {key}")
    for key in keys:
        value = cfg.get(key)
        if value is None:
            cfg.pop(key, None)
            continue
        if type(value) not in (int, float) or value < 0 or value > 1e18 or not math.isfinite(value):
            raise ValidationError(f"Invalid {key}")
        if not key.endswith("_usd") and (
            type(value) is not int or (key != "max_total_tokens" and not value)
        ):
            raise ValidationError(f"Invalid {key}")
    if "budget_usd" in cfg:
        budget = cfg.pop("budget_usd")
        if cfg.setdefault("max_cost_usd", budget) != budget:
            raise ValidationError("Conflicting cost limits")
    return cfg


def execute_active_experiment_inputs(
    items: list[EvalInput],
    *,
    model: str | None,
    prompt_template: str | None,
    config: dict[str, Any] | None,
    is_cancelled_cb: Callable[[], bool] | None = None,
) -> ActiveExecutionBatchResult:
    """Execute active candidate generation across dataset items without mutating DB items."""
    cfg = normalize_limits(config or {})
    items = items[: cfg.get("max_examples")]
    provider = str(cfg.get("provider") or "local_variant")
    external = provider in {"openai", "anthropic", "openai_compatible"}
    if external:
        model = model or "gpt-4o-mini"
    strategy = str(cfg.get("candidate_strategy") or "grounded_context")
    retrieval_strategy = str(cfg.get("retrieval_strategy") or "full")
    top_k = cfg.get("retrieval_top_k")
    max_concurrency = max(1, min(int(cfg.get("max_concurrency", 4)), 16))
    max_cost_usd = cfg.get("max_cost_usd")
    max_total_tokens = cfg.get("max_total_tokens")
    guardrail_policy = cfg.get("guardrail_policy")
    strict_vars = bool(cfg.get("strict_prompt_vars", False))

    capped = max_cost_usd is not None or max_total_tokens is not None
    if capped:
        max_concurrency = 1
        cfg["max_retries"] = 0

    def _prepare(item: EvalInput) -> tuple[list[str], str, str]:
        active_contexts = apply_retrieval_strategy(
            list(item.contexts or []),
            item.input_text,
            retrieval_strategy,
            top_k=int(top_k) if top_k is not None else None,
        )
        rendered, prompt_sha = _render_variant_prompt(
            prompt_template,
            item,
            active_contexts,
            strict=strict_vars,
        )

        return active_contexts, rendered, prompt_sha

    def _run_one(item: EvalInput) -> GeneratedItemResult:
        t0 = time.monotonic()
        active_contexts, rendered, prompt_sha = _prepare(item)
        failure_reason: str | None = None
        guardrail_action: str | None = None
        guardrail_findings = 0
        try:
            if provider in {"openai", "anthropic", "openai_compatible"}:
                text, in_tok, out_tok, attempts, provenance = _call_external_provider(
                    provider=provider,
                    model=model or "gpt-4o-mini",
                    rendered_prompt=rendered,
                    config=cfg,
                )
            else:
                text, in_tok, out_tok, attempts, provenance = _local_generate_response(
                    strategy=strategy,
                    rendered_prompt=rendered,
                    prompt_template=prompt_template,
                    item=item,
                    active_contexts=active_contexts,
                    config=cfg,
                )
            text, guardrail_action, guardrail_findings = _apply_guardrail_policy(
                text, guardrail_policy
            )
        except Exception as exc:
            text = ""
            in_tok = _estimate_tokens(rendered)
            out_tok = 0
            attempts = int(cfg.get("max_retries", 0)) + 1
            provenance = (
                "external_provider"
                if provider in {"openai", "anthropic", "openai_compatible"}
                else "local_variant"
            )
            failure_reason = str(exc)

        elapsed_ms = (time.monotonic() - t0) * 1000.0
        cost_usd, unknown_pricing = _compute_cost(model, in_tok, out_tok)
        new_meta = dict(item.metadata or {})
        gen_telemetry = {
            "generated_output": text,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": cost_usd,
            "latency_ms": round(elapsed_ms, 3),
            "attempts": attempts,
            "provenance": provenance,
            "failure_reason": failure_reason,
            "rendered_prompt_sha256": prompt_sha,
            "retrieved_context_count": len(active_contexts),
            "guardrail_action": guardrail_action,
            "guardrail_findings_count": guardrail_findings,
            "unknown_pricing": unknown_pricing,
        }
        new_meta["_generation"] = gen_telemetry
        cloned = replace(
            item,
            output_text=text,
            context_text="\n".join(active_contexts) if active_contexts else item.context_text,
            contexts=active_contexts,
            metadata=new_meta,
        )
        return GeneratedItemResult(
            eval_input=cloned,
            generated_output=text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost_usd,
            latency_ms=elapsed_ms,
            attempts=attempts,
            provenance=provenance,
            failure_reason=failure_reason,
            rendered_prompt_sha256=prompt_sha,
            retrieved_context_count=len(active_contexts),
            guardrail_action=guardrail_action,
            guardrail_findings_count=guardrail_findings,
            unknown_pricing=unknown_pricing,
        )

    out_inputs: list[EvalInput] = []
    telemetry_by_id: dict[str, dict[str, Any]] = {}
    latencies: list[float] = []
    total_cost = 0.0
    total_in_tok = 0
    total_out_tok = 0
    failed_count = 0
    cancelled = False
    budget_exceeded = False
    err_code: str | None = None
    err_msg: str | None = None

    # Execute in bounded concurrent chunks so cancellation & budgets take effect cleanly.
    chunk_size = max_concurrency
    for start in range(0, len(items), chunk_size):
        if is_cancelled_cb is not None and is_cancelled_cb():
            cancelled = True
            break
        batch = items[start : start + chunk_size]
        if capped:
            # Reserve a conservative byte estimate plus message framing and all output.
            # Provider billing can still differ. Reconcile actual usage before continuing.
            reserved_tokens = 0
            reserved_cost = 0.0
            if external:
                _, rendered, _ = _prepare(batch[0])
                incoming = len(rendered.encode("utf-8")) + 32
                outgoing = cfg.get("max_tokens", 256)
                reserved_tokens = incoming + outgoing
                if max_cost_usd is not None:
                    if model not in MODEL_PRICING_PER_1K:
                        raise ValidationError("Cost limit requires a priced model")
                    rin, rout = MODEL_PRICING_PER_1K[model]
                    reserved_cost = (incoming * rin + outgoing * rout) / 1000
            if (
                max_cost_usd is not None
                and (total_cost >= max_cost_usd or total_cost + reserved_cost > max_cost_usd)
            ) or (
                max_total_tokens is not None
                and (
                    total_in_tok + total_out_tok >= max_total_tokens
                    or total_in_tok + total_out_tok + reserved_tokens > max_total_tokens
                )
            ):
                budget_exceeded = True
                err_code = "BUDGET_EXCEEDED"
                err_msg = "Insufficient remaining budget for next generation"
                break
        with ThreadPoolExecutor(max_workers=min(max_concurrency, len(batch) or 1)) as pool:
            batch_results = list(pool.map(_run_one, batch))

        for res in batch_results:
            item_key = str(res.eval_input.dataset_item_id or len(out_inputs))
            total_cost += res.cost_usd
            total_in_tok += res.input_tokens
            total_out_tok += res.output_tokens
            latencies.append(res.latency_ms)
            if res.failure_reason:
                failed_count += 1
            out_inputs.append(res.eval_input)
            telemetry_by_id[item_key] = res.telemetry_dict()

            if max_cost_usd is not None and total_cost > float(max_cost_usd):
                budget_exceeded = True
                err_code = "BUDGET_EXCEEDED"
                err_msg = (
                    f"Experiment cost {total_cost:.6f} USD exceeded "
                    f"max_cost_usd={float(max_cost_usd):.6f}"
                )
                break
            if max_total_tokens is not None and (total_in_tok + total_out_tok) > int(
                max_total_tokens
            ):
                budget_exceeded = True
                err_code = "BUDGET_EXCEEDED"
                err_msg = (
                    f"Experiment tokens {total_in_tok + total_out_tok} exceeded "
                    f"max_total_tokens={int(max_total_tokens)}"
                )
                break
        if budget_exceeded or (external and capped and failed_count):
            # A failed request may still have incurred charges.
            break

    lat_sorted = sorted(latencies)
    p95_idx = min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted))) if lat_sorted else 0
    p95_lat = lat_sorted[p95_idx] if lat_sorted else 0.0
    summary = {
        "experiment_mode": "active",
        "provider": provider,
        "model": model,
        "candidate_strategy": strategy,
        "retrieval_strategy": retrieval_strategy,
        "max_concurrency": max_concurrency,
        "total_examples": len(items),
        "completed_examples": len(out_inputs),
        "failed_examples": failed_count,
        "total_input_tokens": total_in_tok,
        "total_output_tokens": total_out_tok,
        "total_cost_usd": round(total_cost, 6),
        "mean_cost_usd": round(total_cost / len(out_inputs), 6) if out_inputs else 0.0,
        "mean_latency_ms": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
        "p95_latency_ms": round(p95_lat, 3),
        "cancelled": cancelled,
        "budget_exceeded": budget_exceeded,
    }
    return ActiveExecutionBatchResult(
        inputs=out_inputs,
        telemetry_by_item_id=telemetry_by_id,
        summary=summary,
        cancelled=cancelled,
        budget_exceeded=budget_exceeded,
        error_code=err_code,
        error_message=err_msg,
    )


def compute_paired_comparison(
    baseline_results: list[Any],
    candidate_results: list[Any],
) -> dict[str, Any]:
    """Compute item-level paired comparison statistics between baseline and candidate runs."""
    base_map: dict[tuple[str, str], float] = {}
    cand_map: dict[tuple[str, str], float] = {}

    base_costs: list[float] = []
    cand_costs: list[float] = []
    base_lats: list[float] = []
    cand_lats: list[float] = []

    def _collect_telemetry(rows: list[Any], costs: list[float], lats: list[float]) -> None:
        seen_items: set[str] = set()
        for r in rows:
            item_id = str(getattr(r, "dataset_item_id", "") or "")
            if item_id and item_id in seen_items:
                continue
            if item_id:
                seen_items.add(item_id)
            m = getattr(r, "metrics", None) or {}
            gen = m.get("generation") if isinstance(m, dict) else None
            if isinstance(gen, dict):
                if gen.get("cost_usd") is not None:
                    costs.append(float(gen["cost_usd"]))
                if gen.get("latency_ms") is not None:
                    lats.append(float(gen["latency_ms"]))

    for r in baseline_results:
        item_id = getattr(r, "dataset_item_id", None)
        score = getattr(r, "score", None)
        ev = getattr(r, "evaluator_type", None)
        if item_id and score is not None and ev:
            base_map[(str(item_id), str(ev))] = float(score)
    for r in candidate_results:
        item_id = getattr(r, "dataset_item_id", None)
        score = getattr(r, "score", None)
        ev = getattr(r, "evaluator_type", None)
        if item_id and score is not None and ev:
            cand_map[(str(item_id), str(ev))] = float(score)

    _collect_telemetry(baseline_results, base_costs, base_lats)
    _collect_telemetry(candidate_results, cand_costs, cand_lats)

    evaluators = sorted({ev for _, ev in (set(base_map.keys()) & set(cand_map.keys()))})
    per_evaluator: dict[str, Any] = {}
    for ev in evaluators:
        pairs = [
            (base_map[(iid, ev)], cand_map[(iid, ev)])
            for (iid, e) in base_map
            if e == ev and (iid, ev) in cand_map
        ]
        if not pairs:
            continue
        deltas = [c - b for b, c in pairs]
        n = len(deltas)
        mean_d = sum(deltas) / n
        if n >= 2:
            var = sum((d - mean_d) ** 2 for d in deltas) / (n - 1)
            se = math.sqrt(var / n)
            ci_low = mean_d - 1.96 * se
            ci_high = mean_d + 1.96 * se
        else:
            ci_low = mean_d
            ci_high = mean_d
        per_evaluator[ev] = {
            "n_paired": n,
            "mean_baseline": round(sum(b for b, _ in pairs) / n, 6),
            "mean_candidate": round(sum(c for _, c in pairs) / n, 6),
            "mean_delta": round(mean_d, 6),
            "delta_ci_95": [round(ci_low, 6), round(ci_high, 6)],
            "wins": sum(1 for d in deltas if d > 1e-6),
            "losses": sum(1 for d in deltas if d < -1e-6),
            "ties": sum(1 for d in deltas if abs(d) <= 1e-6),
        }

    return {
        "evaluators": per_evaluator,
        "cost_comparison": {
            "baseline_total_cost_usd": round(sum(base_costs), 6),
            "candidate_total_cost_usd": round(sum(cand_costs), 6),
            "cost_delta_usd": round(sum(cand_costs) - sum(base_costs), 6),
        },
        "latency_comparison": {
            "baseline_mean_latency_ms": (
                round(sum(base_lats) / len(base_lats), 3) if base_lats else None
            ),
            "candidate_mean_latency_ms": (
                round(sum(cand_lats) / len(cand_lats), 3) if cand_lats else None
            ),
            "latency_delta_ms": (
                round((sum(cand_lats) / len(cand_lats)) - (sum(base_lats) / len(base_lats)), 3)
                if base_lats and cand_lats
                else None
            ),
        },
    }
