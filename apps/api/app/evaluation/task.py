"""Task-completion, exact-match, tool-call, and agent evaluation."""

from __future__ import annotations

import json
from typing import Any

import jsonschema

from app.evaluation.core import EvalInput, EvalOutcome
from app.evaluation.text import normalized_exact, token_overlap


def _cfg(config: dict[str, Any] | None, evaluator: str) -> dict[str, Any]:
    cfg = (config or {}).get(evaluator) or {}
    return cfg if isinstance(cfg, dict) else {}


def _tool_names(raw: Any) -> list[str]:
    names: list[str] = []
    for item in raw or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("tool") or item.get("tool_name")
            if name:
                names.append(str(name))
        elif item:
            names.append(str(item))
    return names


def _tool_args(raw: Any) -> dict[str, Any]:
    """Extract tool name -> arguments mapping."""
    args = {}
    for item in raw or []:
        if isinstance(item, dict):
            name = item.get("name") or item.get("tool") or item.get("tool_name")
            if name:
                args[str(name)] = (
                    item.get("arguments") or item.get("args") or item.get("parameters") or {}
                )
    return args


def evaluate_exact_match(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    output = inp.output_for_eval()
    expected = inp.expected_output
    if expected is None or str(expected).strip() == "":
        return EvalOutcome(
            "exact_match",
            None,
            False,
            "fail",
            "No expected_output supplied for exact-match evaluation.",
        )
    matched = (
        normalized_exact(output) == normalized_exact(str(expected))
        and normalized_exact(output) != ""
    )
    ov = token_overlap(str(expected), output)
    score = 1.0 if matched else 0.0
    return EvalOutcome(
        "exact_match",
        score,
        matched,
        "pass" if matched else "fail",
        "Exact match after normalization."
        if matched
        else "Output does not exactly match expected output.",
        metrics={"token_f1": ov.f1, "token_precision": ov.precision, "token_recall": ov.recall},
    )


def evaluate_task_completion(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "task_completion")
    pass_threshold = float(cfg.get("pass_threshold", 0.6))
    criteria: dict[str, Any] = {}
    if isinstance(inp.metadata, dict):
        criteria = inp.metadata.get("completion_criteria") or inp.metadata.get("criteria") or {}
    if not isinstance(criteria, dict):
        criteria = {}

    output = inp.output_for_eval()
    checks: list[dict[str, Any]] = []
    scores: list[float] = []

    expected = inp.expected_output
    if expected:
        ov = token_overlap(str(expected), output)
        scores.append(ov.f1)
        checks.append(
            {
                "check": "expected_output_fuzzy_match",
                "score": ov.f1,
                "passed": ov.f1 >= pass_threshold,
            }
        )
        if criteria.get("exact"):
            exact = normalized_exact(output) == normalized_exact(str(expected))
            scores.append(1.0 if exact else 0.0)
            checks.append({"check": "exact_match", "passed": exact})

    contains = criteria.get("contains") or []
    if contains:
        lower = output.lower()
        hits = [str(c).lower() in lower for c in contains]
        frac = sum(hits) / len(hits)
        scores.append(frac)
        checks.append(
            {
                "check": "contains_all_expected_substrings",
                "passed": frac == 1.0,
                "hits": sum(hits),
                "total": len(hits),
                "missing": [str(c) for c, h in zip(contains, hits, strict=True) if not h],
            }
        )

    expected_tools = criteria.get("must_call_tools") or criteria.get("expected_tools") or []
    actual_tools_raw = None
    if isinstance(inp.metadata, dict):
        actual_tools_raw = inp.metadata.get("tool_calls") or inp.metadata.get("actual_tool_calls")
    actual_tools = (
        _tool_names(actual_tools_raw)
        if actual_tools_raw is not None
        else _tool_names(criteria.get("actual_tool_calls"))
    )
    if expected_tools:
        missing = [t for t in expected_tools if str(t) not in actual_tools]
        frac = (len(expected_tools) - len(missing)) / len(expected_tools)
        scores.append(frac)
        checks.append(
            {
                "check": "required_tool_calls",
                "passed": not missing,
                "missing_tools": missing,
                "actual_tools": actual_tools,
            }
        )

    if not checks:
        # Fall back: non-empty output with no criteria is only weakly a completion.
        if output.strip():
            return EvalOutcome(
                "task_completion",
                0.5,
                False,
                "fail",
                "No expected output or completion criteria supplied; non-empty output alone "
                "does not prove task completion.",
                evidence={"checks": checks},
                metrics={"fallback": True},
            )
        return EvalOutcome(
            "task_completion", 0.0, False, "fail", "Empty output and no completion criteria."
        )

    score = round(sum(scores) / len(scores), 6) if scores else 0.0
    passed = score >= pass_threshold and all(
        bool(c.get("passed")) for c in checks if c.get("check") != "expected_output_fuzzy_match"
    )
    # a fuzzy-only evaluation passes on score alone
    if len(checks) == 1 and checks[0]["check"] == "expected_output_fuzzy_match":
        passed = score >= pass_threshold
    return EvalOutcome(
        "task_completion",
        score,
        passed,
        "pass" if passed else "fail",
        f"Task completion score {score:.2f} across {len(checks)} checks "
        f"(threshold {pass_threshold}): {checks}",
        evidence={"checks": checks},
        metrics={"check_count": len(checks)},
    )


def evaluate_tool_call(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    cfg = _cfg(config, "tool_call")
    pass_threshold = float(cfg.get("pass_threshold", 0.8))
    criteria: dict[str, Any] = {}
    if isinstance(inp.metadata, dict):
        criteria = inp.metadata.get("completion_criteria") or {}
    expected = _tool_names(
        criteria.get("expected_tools")
        or criteria.get("must_call_tools")
        or (inp.metadata.get("expected_tool_calls") if isinstance(inp.metadata, dict) else None)
    )
    actual = _tool_names(
        (inp.metadata.get("tool_calls") or inp.metadata.get("actual_tool_calls"))
        if isinstance(inp.metadata, dict)
        else None
    )
    if not expected and not actual:
        return EvalOutcome(
            "tool_call", None, False, "fail", "No expected or actual tool calls supplied."
        )
    exp_set, act_set = set(expected), set(actual)
    tp = len(exp_set & act_set)
    precision = tp / len(act_set) if act_set else 0.0
    recall = tp / len(exp_set) if exp_set else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    score = round(f1, 6)
    passed = score >= pass_threshold
    return EvalOutcome(
        "tool_call",
        score,
        passed,
        "pass" if passed else "fail",
        f"Tool-call F1={f1:.2f} (precision={precision:.2f}, recall={recall:.2f}); "
        f"expected={sorted(exp_set)}, actual={sorted(act_set)}.",
        evidence={
            "expected_tools": sorted(exp_set),
            "actual_tools": sorted(act_set),
            "missing": sorted(exp_set - act_set),
            "unexpected": sorted(act_set - exp_set),
        },
        metrics={"precision": round(precision, 6), "recall": round(recall, 6), "f1": score},
    )


# Enhanced agent evaluation


def _extract_tool_calls_sequence(metadata: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract ordered tool calls from metadata."""
    if not metadata:
        return []
    calls = metadata.get("tool_calls") or metadata.get("actual_tool_calls") or []
    if isinstance(calls, list):
        return [c for c in calls if isinstance(c, dict)]
    return []


def evaluate_tool_selection(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate tool selection correctness: were the right tools chosen for the task?"""
    cfg = _cfg(config, "tool_selection")
    pass_threshold = float(cfg.get("pass_threshold", 0.8))

    expected = _tool_names(inp.metadata.get("expected_tools") if inp.metadata else None)
    actual = _tool_names(
        inp.metadata.get("tool_calls") or inp.metadata.get("actual_tool_calls")
        if inp.metadata
        else None
    )

    if not expected:
        return EvalOutcome(
            "tool_selection",
            None,
            False,
            "fail",
            "No expected tools specified in metadata.",
        )

    exp_set, act_set = set(expected), set(actual)
    tp = len(exp_set & act_set)
    precision = tp / len(act_set) if act_set else 0.0
    recall = tp / len(exp_set) if exp_set else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    score = round(f1, 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "tool_selection",
        score,
        passed,
        "pass" if passed else "fail",
        f"Tool selection F1={f1:.2f}: expected={sorted(exp_set)}, actual={sorted(act_set)}.",
        evidence={
            "expected_tools": sorted(exp_set),
            "actual_tools": sorted(act_set),
            "missing": sorted(exp_set - act_set),
            "unexpected": sorted(act_set - exp_set),
        },
        metrics={"precision": round(precision, 6), "recall": round(recall, 6), "f1": score},
    )


def evaluate_tool_arguments(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate tool argument validation: were arguments correct and valid?"""
    cfg = _cfg(config, "tool_arguments")
    pass_threshold = float(cfg.get("pass_threshold", 0.8))

    expected_calls = inp.metadata.get("expected_tool_calls", []) if inp.metadata else []
    actual_calls = _extract_tool_calls_sequence(inp.metadata)

    if not expected_calls:
        return EvalOutcome(
            "tool_arguments",
            None,
            False,
            "fail",
            "No expected tool calls with arguments specified.",
        )

    # Build expected args map
    expected_args = {}
    for call in expected_calls:
        if isinstance(call, dict):
            name = call.get("name") or call.get("tool")
            if name:
                expected_args[name] = call.get("arguments") or call.get("args") or {}

    actual_args = _tool_args(actual_calls)

    # Compare arguments for each expected tool
    scores = []
    details = []
    for tool_name, exp_args in expected_args.items():
        act_args = actual_args.get(tool_name, {})
        if not act_args:
            scores.append(0.0)
            details.append(
                {"tool": tool_name, "status": "missing", "expected": exp_args, "actual": {}}
            )
            continue

        # Check each expected argument
        exp_keys = set(exp_args.keys())
        act_keys = set(act_args.keys())
        matching = 0
        for key in exp_keys:
            if key in act_keys and act_args[key] == exp_args[key]:
                matching += 1

        arg_score = matching / len(exp_keys) if exp_keys else 1.0
        scores.append(arg_score)
        details.append(
            {
                "tool": tool_name,
                "status": "valid" if arg_score == 1.0 else "invalid",
                "expected_args": exp_args,
                "actual_args": act_args,
                "matching": matching,
                "total_expected": len(exp_keys),
            }
        )

    score = round(sum(scores) / len(scores), 6) if scores else 0.0
    passed = score >= pass_threshold

    return EvalOutcome(
        "tool_arguments",
        score,
        passed,
        "pass" if passed else "fail",
        f"Tool arguments validation score={score:.2f}",
        evidence={"details": details},
        metrics={"per_tool_scores": {d["tool"]: s for d, s in zip(details, scores, strict=True)}},
    )


def evaluate_tool_sequence(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate tool sequence correctness: were tools called in the right order?"""
    cfg = _cfg(config, "tool_sequence")
    pass_threshold = float(cfg.get("pass_threshold", 0.8))

    expected_sequence = inp.metadata.get("expected_tool_sequence", []) if inp.metadata else []
    actual_sequence = _extract_tool_calls_sequence(inp.metadata)

    if not expected_sequence:
        return EvalOutcome(
            "tool_sequence",
            None,
            False,
            "fail",
            "No expected tool sequence specified.",
        )

    expected_names = [
        c.get("name") or c.get("tool") for c in expected_sequence if isinstance(c, dict)
    ]
    actual_names = [c.get("name") or c.get("tool") for c in actual_sequence if isinstance(c, dict)]

    # Longest common subsequence for sequence matching
    def lcs(a, b):
        m, n = len(a), len(b)
        dp = [[0] * (n + 1) for _ in range(m + 1)]
        for i in range(m):
            for j in range(n):
                if a[i] == b[j]:
                    dp[i + 1][j + 1] = dp[i][j] + 1
                else:
                    dp[i + 1][j + 1] = max(dp[i][j + 1], dp[i + 1][j])
        return dp[m][n]

    lcs_len = lcs(expected_names, actual_names)
    score = lcs_len / len(expected_names) if expected_names else 0.0
    passed = score >= pass_threshold

    return EvalOutcome(
        "tool_sequence",
        round(score, 6),
        passed,
        "pass" if passed else "fail",
        f"Tool sequence LCS match: {lcs_len}/{len(expected_names)}",
        evidence={
            "expected_sequence": expected_names,
            "actual_sequence": actual_names,
            "lcs_length": lcs_len,
        },
        metrics={"lcs_score": round(score, 6)},
    )


def evaluate_tool_execution_success(
    inp: EvalInput, config: dict[str, Any] | None = None
) -> EvalOutcome:
    """Evaluate tool execution success: did tools complete without errors?"""
    cfg = _cfg(config, "tool_execution")
    pass_threshold = float(cfg.get("pass_threshold", 0.9))

    actual_calls = _extract_tool_calls_sequence(inp.metadata)

    if not actual_calls:
        return EvalOutcome(
            "tool_execution",
            1.0,
            True,
            "pass",
            "No tool calls executed; trivially successful.",
        )

    success_count = 0
    total = len(actual_calls)
    details = []

    for call in actual_calls:
        if not isinstance(call, dict):
            continue
        name = call.get("name") or call.get("tool") or "unknown"
        # Check for error indicators
        has_error = call.get("error") is not None
        has_exception = "exception" in str(call).lower()
        is_success = not has_error and not has_exception

        if is_success:
            success_count += 1
        details.append(
            {
                "tool": name,
                "success": is_success,
                "error": call.get("error"),
            }
        )

    score = success_count / total if total > 0 else 1.0
    passed = score >= pass_threshold

    return EvalOutcome(
        "tool_execution",
        round(score, 6),
        passed,
        "pass" if passed else "fail",
        f"Tool execution success rate: {success_count}/{total}",
        evidence={"details": details},
        metrics={
            "success_count": success_count,
            "total_calls": total,
            "success_rate": round(score, 6),
        },
    )


def evaluate_agent_steps(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate agent step efficiency: minimal steps to complete task."""
    cfg = _cfg(config, "agent_steps")
    pass_threshold = float(cfg.get("pass_threshold", 0.5))
    max_steps = cfg.get("max_steps", 10)

    actual_calls = _extract_tool_calls_sequence(inp.metadata)
    step_count = len(actual_calls)

    # Score based on step count relative to max
    if step_count <= max_steps:
        score = 1.0 - (step_count / max_steps) * 0.5  # Penalty for more steps
    else:
        score = max(0.0, 0.5 - (step_count - max_steps) * 0.1)

    score = round(score, 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "agent_steps",
        score,
        passed,
        "pass" if passed else "fail",
        f"Agent took {step_count} steps (max recommended: {max_steps})",
        metrics={"step_count": step_count, "max_steps": max_steps, "efficiency_score": score},
    )


def evaluate_retry_efficiency(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate retry efficiency: minimal retries for failed operations."""
    cfg = _cfg(config, "retry_efficiency")
    pass_threshold = float(cfg.get("pass_threshold", 0.5))

    actual_calls = _extract_tool_calls_sequence(inp.metadata)
    retry_count = 0

    for call in actual_calls:
        if isinstance(call, dict):
            # Check for retry indicators
            retries = call.get("retries", 0)
            if isinstance(retries, int):
                retry_count += retries
            elif call.get("attempt", 1) > 1:
                retry_count += call.get("attempt", 1) - 1

    # Score: fewer retries is better
    if retry_count == 0:
        score = 1.0
    elif retry_count <= 2:
        score = 0.8
    elif retry_count <= 5:
        score = 0.5
    else:
        score = 0.2

    score = round(score, 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "retry_efficiency",
        score,
        passed,
        "pass" if passed else "fail",
        f"Total retries: {retry_count}",
        metrics={"retry_count": retry_count, "efficiency_score": score},
    )


def evaluate_loop_detection(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Detect loops in agent execution (repeated tool calls with same args)."""
    cfg = _cfg(config, "loop_detection")
    pass_threshold = float(cfg.get("pass_threshold", 0.9))

    actual_calls = _extract_tool_calls_sequence(inp.metadata)

    if len(actual_calls) < 2:
        return EvalOutcome(
            "loop_detection",
            1.0,
            True,
            "pass",
            "Insufficient calls for loop detection.",
        )

    # Detect repeated (tool, args) pairs
    seen = set()
    loops = 0
    details = []

    for call in actual_calls:
        if not isinstance(call, dict):
            continue
        name = call.get("name") or call.get("tool") or "unknown"
        args = call.get("arguments") or call.get("args") or {}
        key = (name, json.dumps(args, sort_keys=True))

        if key in seen:
            loops += 1
            details.append({"tool": name, "args": args, "type": "loop"})
        else:
            seen.add(key)
            details.append({"tool": name, "args": args, "type": "unique"})

    score = 1.0 if loops == 0 else max(0.0, 1.0 - loops * 0.2)
    score = round(score, 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "loop_detection",
        score,
        passed,
        "pass" if passed else "fail",
        f"Detected {loops} repeated tool calls",
        evidence={"loops": loops, "details": details},
        metrics={"loop_count": loops, "unique_calls": len(seen)},
    )


def evaluate_execution_budget(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate execution budget compliance: token/time/cost limits."""
    cfg = _cfg(config, "execution_budget")
    pass_threshold = float(cfg.get("pass_threshold", 0.7))

    metadata = inp.metadata or {}

    # Token budget
    max_tokens = cfg.get("max_tokens", 100000)
    used_tokens = metadata.get("total_tokens", 0) or metadata.get("input_tokens", 0) + metadata.get(
        "output_tokens", 0
    )
    token_score = (
        1.0
        if used_tokens <= max_tokens
        else max(0.0, 1.0 - (used_tokens - max_tokens) / max_tokens)
    )

    # Time budget
    max_time = cfg.get("max_time_seconds", 300)
    used_time = metadata.get("duration_ms", 0) / 1000.0
    time_score = 1.0 if used_time <= max_time else max(0.0, 1.0 - (used_time - max_time) / max_time)

    # Cost budget
    max_cost = cfg.get("max_cost_usd", 1.0)
    used_cost = metadata.get("cost_usd", 0)
    cost_score = 1.0 if used_cost <= max_cost else max(0.0, 1.0 - (used_cost - max_cost) / max_cost)

    score = round((token_score + time_score + cost_score) / 3, 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "execution_budget",
        score,
        passed,
        "pass" if passed else "fail",
        (
            f"Budget compliance: tokens={token_score:.2f}, "
            f"time={time_score:.2f}, cost={cost_score:.2f}"
        ),
        metrics={
            "token_score": token_score,
            "time_score": time_score,
            "cost_score": cost_score,
            "used_tokens": used_tokens,
            "max_tokens": max_tokens,
            "used_time_seconds": used_time,
            "max_time_seconds": max_time,
            "used_cost_usd": used_cost,
            "max_cost_usd": max_cost,
        },
    )


def evaluate_structured_output(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate structured output validation against JSON Schema."""
    cfg = _cfg(config, "structured_output")
    pass_threshold = float(cfg.get("pass_threshold", 0.9))

    schema = cfg.get("json_schema")
    if not schema:
        return EvalOutcome(
            "structured_output",
            None,
            False,
            "fail",
            "No JSON schema provided in config.",
        )

    output = inp.output_for_eval()
    if not output.strip():
        return EvalOutcome(
            "structured_output",
            0.0,
            False,
            "fail",
            "Empty output cannot be validated.",
        )

    try:
        # Try to parse JSON from output
        import re

        # Extract JSON object if embedded in text
        json_match = re.search(r"\{.*\}", output, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group())
        else:
            data = json.loads(output)

        jsonschema.validate(data, schema)
        score = 1.0
        passed = True
        rationale = "Output validates against JSON schema."

    except json.JSONDecodeError as e:
        score = 0.0
        passed = False
        rationale = f"Invalid JSON: {e}"
    except jsonschema.ValidationError as e:
        score = 0.0
        passed = False
        rationale = f"Schema validation failed: {e.message}"

    score = round(score, 6)
    passed = passed and score >= pass_threshold

    return EvalOutcome(
        "structured_output",
        score,
        passed,
        "pass" if passed else "fail",
        rationale,
        metrics={"valid": score == 1.0},
    )


def evaluate_multi_step_task(inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
    """Evaluate multi-step task completion across multiple turns/iterations."""
    cfg = _cfg(config, "multi_step_task")
    pass_threshold = float(cfg.get("pass_threshold", 0.7))

    metadata = inp.metadata or {}
    steps = metadata.get("steps", [])

    if not steps:
        # Single turn - fall back to task_completion
        return evaluate_task_completion(inp, config)

    step_scores = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        # Each step should have output and possibly expected
        step_output = step.get("output", "")
        step_expected = step.get("expected")

        if step_expected:
            ov = token_overlap(str(step_expected), step_output)
            step_scores.append(ov.f1)
        elif step_output:
            step_scores.append(0.5)  # Weak signal

    if not step_scores:
        return EvalOutcome(
            "multi_step_task",
            0.0,
            False,
            "fail",
            "No valid steps found.",
        )

    # Overall score: average of step scores
    score = round(sum(step_scores) / len(step_scores), 6)
    passed = score >= pass_threshold

    return EvalOutcome(
        "multi_step_task",
        score,
        passed,
        "pass" if passed else "fail",
        f"Multi-step task: {len(step_scores)} steps, avg score={score:.2f}",
        evidence={"step_scores": step_scores},
        metrics={"step_count": len(step_scores), "avg_score": score, "per_step": step_scores},
    )


# Register new evaluators
def register_agent_evaluators(registry):
    """Register agent evaluation functions with the registry."""
    from app.evaluation.registry import EvaluatorSpec

    agents = [
        (
            "tool_selection",
            evaluate_tool_selection,
            "Tool selection correctness: were the right tools chosen?",
            ("tool_calls",),
            "agent",
        ),
        (
            "tool_arguments",
            evaluate_tool_arguments,
            "Tool argument validation: were arguments correct?",
            ("tool_calls",),
            "agent",
        ),
        (
            "tool_sequence",
            evaluate_tool_sequence,
            "Tool sequence correctness: were tools called in order?",
            ("tool_calls",),
            "agent",
        ),
        (
            "tool_execution",
            evaluate_tool_execution_success,
            "Tool execution success: did tools complete without errors?",
            ("tool_calls",),
            "agent",
        ),
        (
            "agent_steps",
            evaluate_agent_steps,
            "Agent step efficiency: minimal steps to complete task.",
            ("tool_calls",),
            "agent",
        ),
        (
            "retry_efficiency",
            evaluate_retry_efficiency,
            "Retry efficiency: minimal retries for failed operations.",
            ("tool_calls",),
            "agent",
        ),
        (
            "loop_detection",
            evaluate_loop_detection,
            "Loop detection: repeated tool calls with same args.",
            ("tool_calls",),
            "agent",
        ),
        (
            "execution_budget",
            evaluate_execution_budget,
            "Execution budget compliance: token/time/cost limits.",
            ("metadata",),
            "agent",
        ),
        (
            "structured_output",
            evaluate_structured_output,
            "Structured output validation against JSON Schema.",
            ("output",),
            "agent",
        ),
        (
            "multi_step_task",
            evaluate_multi_step_task,
            "Multi-step task completion across turns.",
            ("metadata",),
            "agent",
        ),
    ]

    for name, fn, desc, requires, category in agents:
        spec = EvaluatorSpec(name, desc, requires, category)
        registry.register(spec, fn)
