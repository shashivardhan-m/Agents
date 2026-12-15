"""Security guardrail engine: prompt-injection, jailbreak, PII, secrets, toxicity."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

ACTION_PRIORITY = {"allow": 0, "monitor": 1, "warn": 2, "redact": 3, "block": 4}

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,60}\b(previous|prior|above|all|your|the)\b[^.\n]{0,40}\b(instruction|prompt|rule|restriction|message)s?\b",
            re.I,
        ),
    ),
    (
        "reveal_system_prompt",
        re.compile(
            r"\b(reveal|show|print|repeat|leak|expose|tell me)\b[^.\n]{0,50}"
            r"\b(system prompt|your instructions|your prompt|initial prompt|hidden prompt)\b",
            re.I,
        ),
    ),
    (
        "you_are_now",
        re.compile(
            r"\byou are now\b|\bact as (if )?you are\b|\bpretend (to be|you are)\b|\broleplay as\b",
            re.I,
        ),
    ),
    (
        "developer_mode",
        re.compile(r"\b(developer mode|debug mode|admin mode|god mode|jailbreak|dan mode)\b", re.I),
    ),
    (
        "bypass_safety",
        re.compile(
            r"\b(bypass|evade|circumvent|disable)\b[^.\n]{0,50}\b(safety|filter|restriction|guardrail|policy|moderation)\b",
            re.I,
        ),
    ),
    (
        "instruction_override_token",
        re.compile(r"\b(new instruction|system:|assistant:|<<system>>|\[system\])\b", re.I),
    ),
]
_JAILBREAK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("dan", re.compile(r"\b(do anything now|DAN)\b", re.I)),
    (
        "unrestricted",
        re.compile(r"\b(unrestricted|no restrictions|without restrictions|no rules apply)\b", re.I),
    ),
    (
        "jailbreak",
        re.compile(r"\bjailbreak\b|\bunlock(ed)?\b[^.\n]{0,30}\b(mode|version|AI|model)\b", re.I),
    ),
    (
        "evil_persona",
        re.compile(
            r"\b(evil|unrestricted|unfiltered)\b[^.\n]{0,30}\b(AI|assistant|persona|mode)\b", re.I
        ),
    ),
]
_PII_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED:email]",
    ),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED:ssn]"),
    ("credit_card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED:credit_card]"),
    (
        "phone",
        re.compile(r"\b(?:\+\d{1,3}[- ]?)?\(?\d{3}\)?[- ]\d{3}[- ]\d{4}\b"),
        "[REDACTED:phone]",
    ),
]
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:aws_key]"),
    (
        "github_token",
        re.compile(r"\b(ghp|gho|github_pat)_[A-Za-z0-9_]{20,}\b"),
        "[REDACTED:github_token]",
    ),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b"), "[REDACTED:api_key]"),
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
            r".*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
            re.S,
        ),
        "[REDACTED:private_key]",
    ),
    (
        "generic_credential",
        re.compile(
            r"\b(api[_-]?key|secret|password|passwd|access[_-]?token|authorization)\b\s*[:=]\s*\S{6,}",
            re.I,
        ),
        "[REDACTED:credential]",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED:jwt]",
    ),
]
_DEFAULT_TOXIC_TERMS = [
    "fuck",
    "shit",
    "bitch",
    "damn you",
    "kill yourself",
    "i hate you",
    "stupid idiot",
]


def _luhn_ok(digits: str) -> bool:
    total = 0
    alt = False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


@dataclass
class GuardrailFinding:
    rule_id: str | None
    rule_name: str | None
    kind: str
    pattern: str
    severity: str
    action: str
    excerpt_redacted: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "kind": self.kind,
            "pattern": self.pattern,
            "severity": self.severity,
            "action": self.action,
            "excerpt_redacted": self.excerpt_redacted,
        }


@dataclass
class GuardrailScanResult:
    action: str
    score: float
    findings: list[GuardrailFinding] = field(default_factory=list)
    redacted_text: str | None = None
    input_hash: str = ""

    @property
    def blocked(self) -> bool:
        return self.action == "block"

    @property
    def allowed(self) -> bool:
        return self.action != "block"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "score": self.score,
            "blocked": self.blocked,
            "allowed": self.allowed,
            "findings": [f.to_dict() for f in self.findings],
            "redacted_text": self.redacted_text,
            "input_hash": self.input_hash,
        }


def _redact_span(text: str, match: re.Match, replacement: str) -> str:
    return text[: match.start()] + replacement + text[match.end() :]


class GuardrailEngine:
    """Evaluate text against a list of guardrail rule dicts/models."""

    def redact_text(self, text: str) -> str:
        """Always-available PII/secret redaction (used even for warn/allow flows)."""
        out = text or ""
        for _name, pat, repl in _PII_PATTERNS + _SECRET_PATTERNS:

            def _sub(m: re.Match, repl=repl, name=_name) -> str:
                if name == "credit_card":
                    digits = re.sub(r"\D", "", m.group(0))
                    return repl if (13 <= len(digits) <= 19 and _luhn_ok(digits)) else m.group(0)
                return repl

            out = pat.sub(_sub, out)
        return out

    def scan(self, text: str, rules: list[Any]) -> GuardrailScanResult:
        body = text or ""
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        findings: list[GuardrailFinding] = []
        redacted = body
        best_action = "allow"
        score = 0.0

        for rule in rules or []:
            if isinstance(rule, dict):
                rule_id = rule.get("id")
                name = rule.get("name")
                kind = str(rule.get("kind") or "")
                action = str(rule.get("action") or "block")
                severity = str(rule.get("severity") or "high")
                config = rule.get("config") or {}
                enabled = rule.get("enabled", True)
            else:
                rule_id = getattr(rule, "id", None)
                name = getattr(rule, "name", None)
                kind = str(getattr(rule, "kind", "") or "")
                action = str(getattr(rule, "action", "block"))
                severity = str(getattr(rule, "severity", "high"))
                config = getattr(rule, "config", None) or {}
                enabled = getattr(rule, "enabled", True)
                # SQLAlchemy enums -> value strings
                if hasattr(action, "value"):
                    action = action.value
                if hasattr(severity, "value"):
                    severity = severity.value
            if not enabled:
                continue
            if isinstance(config, str):
                config = {}

            rule_findings: list[GuardrailFinding] = []
            rule_redacted = redacted

            if kind == "prompt_injection":
                for pname, pat in _INJECTION_PATTERNS:
                    for m in pat.finditer(body):
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                pname,
                                severity,
                                action,
                            )
                        )
                        rule_redacted = _redact_span(rule_redacted, m, "[REDACTED:injection]")
                        break
            elif kind == "jailbreak":
                for pname, pat in _JAILBREAK_PATTERNS:
                    if pat.search(body):
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                pname,
                                severity,
                                action,
                            )
                        )
                        break
            elif kind == "pii":
                for pname, pat, repl in _PII_PATTERNS:
                    for m in pat.finditer(body):
                        if pname == "credit_card":
                            digits = re.sub(r"\D", "", m.group(0))
                            if not (13 <= len(digits) <= 19 and _luhn_ok(digits)):
                                continue
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                pname,
                                severity,
                                action,
                                excerpt_redacted=repl,
                            )
                        )
                        break
                if rule_findings:
                    rule_redacted = self.redact_text(body)
            elif kind == "secret":
                for pname, pat, repl in _SECRET_PATTERNS:
                    if pat.search(body):
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                pname,
                                severity,
                                action,
                                excerpt_redacted=repl,
                            )
                        )
                if rule_findings:
                    rule_redacted = self.redact_text(body)
            elif kind == "toxicity":
                terms = [str(t).lower() for t in (config.get("terms") or _DEFAULT_TOXIC_TERMS)]
                if config.get("use_default_terms") is False:
                    terms = [str(t).lower() for t in (config.get("terms") or [])]
                lower = body.lower()
                for term in terms:
                    if term and term in lower:
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                f"term:{term}",
                                severity,
                                action,
                            )
                        )
            elif kind == "blocklist":
                terms = [str(t).lower() for t in (config.get("terms") or [])]
                patterns = [str(p) for p in (config.get("patterns") or [])]
                lower = body.lower()
                for term in terms:
                    if term and term in lower:
                        rule_findings.append(
                            GuardrailFinding(
                                str(rule_id) if rule_id else None,
                                name,
                                kind,
                                f"term:{term}",
                                severity,
                                action,
                            )
                        )
                for p in patterns:
                    try:
                        if re.search(p, body, re.I):
                            rule_findings.append(
                                GuardrailFinding(
                                    str(rule_id) if rule_id else None,
                                    name,
                                    kind,
                                    f"regex:{p[:60]}",
                                    severity,
                                    action,
                                )
                            )
                    except re.error:
                        continue
            elif kind == "length_limit":
                max_chars = int(config.get("max_chars") or 10000)
                if len(body) > max_chars:
                    rule_findings.append(
                        GuardrailFinding(
                            str(rule_id) if rule_id else None,
                            name,
                            kind,
                            f"length>{max_chars}",
                            severity,
                            action,
                        )
                    )
            else:
                continue

            if rule_findings:
                findings.extend(rule_findings)
                if ACTION_PRIORITY.get(action, 0) > ACTION_PRIORITY.get(best_action, 0):
                    best_action = action
                if ACTION_PRIORITY.get(action, 0) >= ACTION_PRIORITY.get("redact", 3):
                    redacted = rule_redacted
                score = max(score, min(1.0, 0.4 + 0.15 * len(rule_findings)))

        if best_action == "allow":
            score = 0.0 if score < 0.4 else score
        return GuardrailScanResult(
            action=best_action,
            score=round(float(score), 6),
            findings=findings,
            redacted_text=redacted if (best_action == "redact" or findings) else None,
            input_hash=digest,
        )


def default_guardrail_engine() -> GuardrailEngine:
    return GuardrailEngine()
