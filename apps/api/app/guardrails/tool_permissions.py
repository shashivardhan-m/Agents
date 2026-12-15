"""Tool permission policies and runtime enforcement for guardrails."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.guardrails.engine import GuardrailEngine, GuardrailScanResult


class ToolPermission(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


@dataclass
class ToolPolicy:
    tool_name: str
    permission: ToolPermission = ToolPermission.ALLOW
    allowed_params: dict[str, Any] = field(default_factory=dict)
    denied_params: dict[str, Any] = field(default_factory=dict)
    rate_limit: int | None = None  # calls per minute
    requires_approval_for: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None


@dataclass
class ToolCallRequest:
    tool_name: str
    parameters: dict[str, Any]
    context: dict[str, Any] = field(default_factory=dict)
    trace_id: str | None = None
    span_id: str | None = None


@dataclass
class ToolCallDecision:
    allowed: bool
    reason: str
    modified_params: dict[str, Any] | None = None
    approval_required: bool = False
    approval_id: str | None = None


class ToolPermissionEngine:
    """Runtime enforcement of tool permissions."""

    def __init__(self, policies: list[ToolPolicy] | None = None):
        self.policies = {p.tool_name: p for p in (policies or [])}
        self.call_counts: dict[str, list[datetime]] = {}

    def add_policy(self, policy: ToolPolicy) -> None:
        self.policies[policy.tool_name] = policy

    def remove_policy(self, tool_name: str) -> None:
        self.policies.pop(tool_name, None)

    def check_permission(self, request: ToolCallRequest) -> ToolCallDecision:
        policy = self.policies.get(request.tool_name)

        if policy is None:
            # Default allow if no policy exists
            return ToolCallDecision(allowed=True, reason="No policy defined, default allow")

        # Check rate limit
        if policy.rate_limit:
            now = datetime.now(UTC)
            minute_ago = now.timestamp() - 60
            calls = self.call_counts.get(request.tool_name, [])
            recent_calls = [c for c in calls if c.timestamp() > minute_ago]

            if len(recent_calls) >= policy.rate_limit:
                return ToolCallDecision(
                    allowed=False,
                    reason=f"Rate limit exceeded: {policy.rate_limit} calls/minute",
                )

            recent_calls.append(now)
            self.call_counts[request.tool_name] = recent_calls

        # Check permission
        if policy.permission == ToolPermission.DENY:
            return ToolCallDecision(
                allowed=False,
                reason=policy.reason or f"Tool {request.tool_name} is denied by policy",
            )

        if policy.permission == ToolPermission.REQUIRE_APPROVAL:
            # Check if specific params require approval
            requires_approval = False
            for param in policy.requires_approval_for:
                if param in request.parameters:
                    requires_approval = True
                    break

            if requires_approval:
                return ToolCallDecision(
                    allowed=False,
                    reason=(
                        f"Tool {request.tool_name} requires approval for params: "
                        f"{policy.requires_approval_for}"
                    ),
                    approval_required=True,
                )

        # Check denied params first: deny call rather than stripping and allowing
        for denied_key, denied_values in policy.denied_params.items():
            if denied_key not in request.parameters:
                continue
            param_value = request.parameters[denied_key]
            denied_list = denied_values if isinstance(denied_values, list) else [denied_values]
            if self._value_matches_denied(denied_key, param_value, denied_list):
                return ToolCallDecision(
                    allowed=False,
                    reason=(
                        f"Parameter '{denied_key}' denied by policy for tool {request.tool_name}"
                    ),
                )

        # Validate allowed params (if specified, every key/value must satisfy allowlist)
        if policy.allowed_params:
            for key, value in request.parameters.items():
                if key not in policy.allowed_params:
                    return ToolCallDecision(
                        allowed=False,
                        reason=f"Parameter '{key}' not permitted for tool {request.tool_name}",
                    )
                allowed_vals = policy.allowed_params[key]
                allowed_list = allowed_vals if isinstance(allowed_vals, list) else [allowed_vals]
                if value not in allowed_list:
                    return ToolCallDecision(
                        allowed=False,
                        reason=(
                            f"Value for parameter '{key}' not permitted "
                            f"for tool {request.tool_name}"
                        ),
                    )

        return ToolCallDecision(
            allowed=True,
            reason="Permission granted",
        )

    @staticmethod
    def _value_matches_denied(key: str, value: Any, denied_rules: list[Any]) -> bool:
        if value in denied_rules:
            return True
        if not isinstance(value, str):
            return False
        raw = value.strip()
        raw_lower = raw.lower()
        norm_path = posixpath.normpath(raw.replace("\\", "/")) if key == "path" else raw
        for rule in denied_rules:
            if not isinstance(rule, str):
                continue
            r_str = rule.strip()
            r_lower = r_str.lower()
            if raw == r_str or raw_lower == r_lower or norm_path == r_str:
                return True
            if r_str.endswith(("/", ".")) and (
                raw_lower.startswith(r_lower) or norm_path.startswith(r_str)
            ):
                return True
            if (r_lower.startswith("http://") or r_lower.startswith("https://")) and (
                raw_lower.startswith(r_lower)
            ):
                return True
            if key == "path" and norm_path.startswith(r_str.rstrip("/") + "/"):
                return True
        return False


class GuardrailRuntime:
    """Combined guardrail + tool permission runtime enforcement."""

    def __init__(
        self,
        guardrail_engine: GuardrailEngine | None = None,
        tool_engine: ToolPermissionEngine | None = None,
    ):
        self.guardrail_engine = guardrail_engine or GuardrailEngine()
        self.tool_engine = tool_engine or ToolPermissionEngine()

    def scan_text(
        self,
        text: str,
        rules: list[dict[str, Any]] | None = None,
    ) -> GuardrailScanResult:
        """Scan text for security issues."""
        return self.guardrail_engine.scan(text, rules or [])

    def check_tool_call(self, request: ToolCallRequest) -> ToolCallDecision:
        """Check if a tool call is allowed."""
        return self.tool_engine.check_permission(request)

    def enforce(
        self,
        text: str | None = None,
        tool_call: ToolCallRequest | None = None,
        rules: list[dict[str, Any]] | None = None,
    ) -> tuple[GuardrailScanResult | None, ToolCallDecision | None]:
        """Run all enforcement checks."""
        guardrail_result = None
        tool_decision = None

        if text:
            guardrail_result = self.scan_text(text, rules)
            if guardrail_result.blocked:
                return guardrail_result, ToolCallDecision(
                    allowed=False,
                    reason="Blocked by guardrail",
                )

        if tool_call:
            tool_decision = self.check_tool_call(tool_call)

        return guardrail_result, tool_decision


def create_default_tool_policies() -> list[ToolPolicy]:
    """Create sensible default tool policies."""
    return [
        ToolPolicy(
            tool_name="web_search",
            permission=ToolPermission.ALLOW,
            rate_limit=60,
        ),
        ToolPolicy(
            tool_name="code_execution",
            permission=ToolPermission.REQUIRE_APPROVAL,
            requires_approval_for=["code", "command"],
            rate_limit=10,
        ),
        ToolPolicy(
            tool_name="file_write",
            permission=ToolPermission.REQUIRE_APPROVAL,
            requires_approval_for=["path", "content"],
            denied_params={"path": ["/etc/", "/root/", "/home/", "C:\\Windows\\"]},
            rate_limit=30,
        ),
        ToolPolicy(
            tool_name="file_read",
            permission=ToolPermission.ALLOW,
            denied_params={"path": ["/etc/shadow", "/etc/passwd", "/root/.ssh/"]},
            rate_limit=60,
        ),
        ToolPolicy(
            tool_name="api_call",
            permission=ToolPermission.REQUIRE_APPROVAL,
            requires_approval_for=["url", "headers", "body"],
            denied_params={
                "url": ["http://localhost", "http://127.0.0.1", "http://169.254.", "http://[::1]"]
            },
            rate_limit=30,
        ),
        ToolPolicy(
            tool_name="database_query",
            permission=ToolPermission.DENY,
            reason="Direct database access not allowed",
        ),
        ToolPolicy(
            tool_name="shell_command",
            permission=ToolPermission.DENY,
            reason="Shell command execution not allowed",
        ),
        ToolPolicy(
            tool_name="send_email",
            permission=ToolPermission.REQUIRE_APPROVAL,
            requires_approval_for=["to", "subject", "body"],
            rate_limit=10,
        ),
        ToolPolicy(
            tool_name="http_request",
            permission=ToolPermission.REQUIRE_APPROVAL,
            requires_approval_for=["url", "method", "headers", "body"],
            denied_params={
                "url": [
                    "http://localhost",
                    "http://127.0.0.1",
                    "http://169.254.",
                    "http://[::1]",
                    "http://metadata.google.internal",
                    "http://169.254.169.254",
                ]
            },
            rate_limit=30,
        ),
    ]
