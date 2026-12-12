"""Safe allowlisted tool-calling agent with argument redaction, error handling, and ARP spans."""

from __future__ import annotations

import argparse
import ast
import json
import operator
import os
import uuid
from typing import Any

import httpx

from agent_reliability import Client, ProviderClient, ProviderConfig

ALLOWED_TOOLS = frozenset({"calculator", "doc_lookup", "structured_query", "kb_search"})
_SENSITIVE_ARG_KEYS = frozenset({"password", "secret", "token", "api_key", "authorization"})

_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_SERVICE_SLA_ROWS = [
    {"service": "ingestion-api", "target_p95_ms": 200.0, "rate_limit_rpm": 600},
    {"service": "outbox-dispatcher", "target_poll_s": 1.0, "lease_s": 60},
    {"service": "trace-worker", "max_attempts": 5, "dlq_replay": "admin-only"},
]


def _safe_eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _safe_eval_ast(node.left)
        right = _safe_eval_ast(node.right)
        return float(_BINARY_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_safe_eval_ast(node.operand)))
    raise ValueError("Unsupported mathematical expression")


def safe_calculate(expression: str) -> float:
    """Safely evaluate basic arithmetic without eval() or shell execution."""
    tree = ast.parse(expression.strip(), mode="eval")
    return _safe_eval_ast(tree)


def redact_tool_args(args: dict[str, Any]) -> dict[str, Any]:
    """Redact credential-like keys before storing tool arguments in telemetry."""
    sanitized: dict[str, Any] = {}
    for k, v in args.items():
        if str(k).lower() in _SENSITIVE_ARG_KEYS:
            sanitized[k] = "[REDACTED]"
        else:
            sanitized[k] = v
    return sanitized


def execute_allowlisted_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one explicitly allowlisted read-only/local tool."""
    if name not in ALLOWED_TOOLS:
        raise PermissionError(f"Tool '{name}' is not in ALLOWED_TOOLS")
    if name == "calculator":
        expr = args.get("expression")
        if not isinstance(expr, str) or not expr.strip():
            raise ValueError("calculator requires non-empty string 'expression'")
        return {"result": round(safe_calculate(expr), 6)}
    if name == "structured_query":
        svc = str(args.get("service", "")).strip().lower()
        matches = [r for r in _SERVICE_SLA_ROWS if not svc or svc in r["service"]]
        return {"rows": matches}
    if name == "doc_lookup":
        topic = str(args.get("topic", "")).lower()
        kb = {
            "fencing": "Fencing checks job.version and per-attempt locked_by before durable writes.",
            "outbox": "Outbox uses PostgreSQL FOR UPDATE SKIP LOCKED for safe concurrent dispatch.",
        }
        if topic not in kb:
            raise LookupError(f"Unknown documentation topic '{topic}'")
        return {"summary": kb[topic]}
    # kb_search
    q = str(args.get("query", "")).lower()
    hits = [r for r in _SERVICE_SLA_ROWS if q in json.dumps(r).lower()]
    return {"matches": hits}


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "Evaluate arithmetic expression safely.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "structured_query",
            "description": "Query read-only platform SLA targets.",
            "parameters": {
                "type": "object",
                "properties": {"service": {"type": "string"}},
            },
        },
    },
]


def run_tool_calling_agent(
    prompt: str,
    *,
    arp_client: Client,
    provider_config: ProviderConfig,
    llm_transport: httpx.BaseTransport | None = None,
    provenance: str = "live_provider",
    max_turns: int = 4,
) -> dict[str, Any]:
    """Run bounded tool-calling loop handling tool retries and strict allowlisting."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Use allowlisted tools when computation or SLA lookup helps."},
        {"role": "user", "content": prompt},
    ]
    tool_events: list[dict[str, Any]] = []
    final_answer = ""

    with arp_client.trace(
        "tool-calling-agent",
        provenance=provenance,
        metadata={"app": "examples/tool-calling-agent"},
    ) as trace:
        with arp_client.span("tool-agent-loop", span_type="agent") as agent_span:
            agent_span.set_attribute("max_turns", max_turns)
            with ProviderClient(
                provider_config, arp_client=arp_client, transport=llm_transport
            ) as llm:
                for turn in range(1, max_turns + 1):
                    resp = llm.complete(
                        messages,
                        span_name=f"llm-turn-{turn}",
                        tools=TOOL_DEFINITIONS,
                    )
                    if not resp.tool_calls:
                        final_answer = resp.content
                        break

                    for tc in resp.tool_calls:
                        with arp_client.span(f"tool:{tc.name}", span_type="tool") as tspan:
                            tspan.set_attribute("tool_name", tc.name)
                            try:
                                parsed_args = json.loads(tc.arguments_json or "{}")
                                if not isinstance(parsed_args, dict):
                                    raise ValueError("Tool arguments must decode to a JSON object")
                                tspan.set_attribute("arguments", redact_tool_args(parsed_args))
                                out = execute_allowlisted_tool(tc.name, parsed_args)
                                tspan.set_attribute("tool_status", "ok")
                                tool_events.append({"tool": tc.name, "status": "ok", "output": out})
                                messages.append(
                                    {"role": "user", "content": f"Tool {tc.name} result: {json.dumps(out)}"}
                                )
                            except Exception as exc:
                                tspan.set_error(exc)
                                tspan.set_attribute("tool_status", "error")
                                tool_events.append(
                                    {"tool": tc.name, "status": "error", "error": str(exc)}
                                )
                                messages.append(
                                    {
                                        "role": "user",
                                        "content": (
                                            f"Tool {tc.name} failed ({type(exc).__name__}: {exc}). "
                                            "Retry with valid arguments or answer cleanly."
                                        ),
                                    }
                                )
                else:
                    raise RuntimeError(f"Tool loop exceeded max_turns={max_turns}")

        return {
            "trace_id": trace.trace_id,
            "provenance": provenance,
            "answer": final_answer,
            "tool_events": tool_events,
        }


def _build_local_tool_double() -> httpx.MockTransport:
    step = {"n": 0}

    def handler(_req: httpx.Request) -> httpx.Response:
        step["n"] += 1
        if step["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "id": f"tc-1-{uuid.uuid4().hex[:6]}",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {"name": "calculator", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 12, "total_tokens": 52},
                },
            )
        if step["n"] == 2:
            return httpx.Response(
                200,
                json={
                    "id": f"tc-2-{uuid.uuid4().hex[:6]}",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_2",
                                        "type": "function",
                                        "function": {
                                            "name": "calculator",
                                            "arguments": '{"expression":"120 * 0.15"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 55, "completion_tokens": 14, "total_tokens": 69},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": f"tc-3-{uuid.uuid4().hex[:6]}",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": "15% of 120 equals 18.0."},
                    }
                ],
                "usage": {"prompt_tokens": 70, "completion_tokens": 10, "total_tokens": 80},
            },
        )

    return httpx.MockTransport(handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run safe allowlisted tool-calling agent.")
    parser.add_argument("--prompt", default="Compute 15% of 120.")
    parser.add_argument("--local-fixture", action="store_true")
    args = parser.parse_args()

    arp_key = os.environ.get("ARP_API_KEY", "").strip()
    arp_url = os.environ.get("ARP_BASE_URL", "http://127.0.0.1:8000").strip()
    if not arp_key:
        print("ARP_API_KEY must be set.")
        return 2

    if args.local_fixture:
        cfg = ProviderConfig(
            provider="openai",
            model="gpt-4o-mini",
            base_url="https://api.fixture.local/v1",
            api_key="fixture-non-secret",
        )
        transport = _build_local_tool_double()
        provenance = "deterministic_fixture"
    else:
        cfg = ProviderConfig.from_env()
        transport = None
        provenance = "live_provider"

    with Client(api_key=arp_key, base_url=arp_url, capture_content=True) as client:
        out = run_tool_calling_agent(
            args.prompt,
            arp_client=client,
            provider_config=cfg,
            llm_transport=transport,
            provenance=provenance,
        )
        client.flush()
        print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
