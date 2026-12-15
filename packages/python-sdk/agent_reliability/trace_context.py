"""W3C Trace Context (traceparent) propagation helpers for distributed agent systems."""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agent_reliability.client import Client

_OTEL_SPAN_NAMESPACE = uuid.UUID("a4b8f19c-4f2d-4f63-9c12-71c94c8e2a10")
_TRACEPARENT_RE = re.compile(
    r"^\s*([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})\s*$",
    re.IGNORECASE,
)


def uuid_to_otel_trace_id(trace_id: str) -> str:
    """Convert a UUID trace_id into a 32-char lowercase hex W3C trace ID."""
    return uuid.UUID(str(trace_id)).hex


def uuid_to_otel_span_id(span_id: str) -> str:
    """Derive a deterministic 16-char lowercase hex span ID from a UUID span_id."""
    parsed = uuid.UUID(str(span_id))
    return parsed.hex[:16]


def otel_ids_to_arp_uuids(trace_hex: str, span_hex: str | None = None) -> tuple[str, str | None]:
    """Convert W3C hex trace/span IDs into canonical ARP UUIDs matching backend OTLP ingest."""
    trace_uuid = str(uuid.UUID(hex=trace_hex.lower()))
    if not span_hex or span_hex == "0" * 16:
        return trace_uuid, None
    span_uuid = str(uuid.uuid5(_OTEL_SPAN_NAMESPACE, f"{trace_uuid}:{span_hex.lower()}"))
    return trace_uuid, span_uuid


def format_traceparent(trace_id: str, span_id: str, *, sampled: bool = True) -> str:
    """Format a W3C traceparent header (`00-<trace_id_32hex>-<span_id_16hex>-01`)."""
    trace_hex = uuid_to_otel_trace_id(trace_id)
    span_hex = uuid_to_otel_span_id(span_id)
    flags = "01" if sampled else "00"
    return f"00-{trace_hex}-{span_hex}-{flags}"


def parse_traceparent(header: str | None) -> dict[str, str] | None:
    """Parse a W3C `traceparent` header into normalized hex and deterministic ARP UUIDs."""
    if not header or not isinstance(header, str):
        return None
    m = _TRACEPARENT_RE.match(header)
    if not m:
        return None
    version, trace_hex, span_hex, flags = (g.lower() for g in m.groups())
    if version == "ff" or trace_hex == "0" * 32 or span_hex == "0" * 16:
        return None
    trace_uuid, parent_span_uuid = otel_ids_to_arp_uuids(trace_hex, span_hex)
    return {
        "version": version,
        "otel_trace_id": trace_hex,
        "otel_parent_span_id": span_hex,
        "trace_flags": flags,
        "trace_id": trace_uuid,
        "parent_span_id": parent_span_uuid or "",
    }


def inject_trace_headers(
    headers: dict[str, str] | None = None,
    *,
    client: Client | None = None,
    trace_id: str | None = None,
    span_id: str | None = None,
) -> dict[str, str]:
    """Inject W3C `traceparent` and ARP trace context headers for outgoing service requests."""
    out = dict(headers or {})
    resolved_trace_id = trace_id
    resolved_span_id = span_id

    if client is not None:
        active_trace = client._trace_ctx_var.get()
        stack = client._span_stack_var.get()
        if resolved_trace_id is None and active_trace is not None:
            resolved_trace_id = active_trace.trace_id
        if resolved_span_id is None and stack:
            resolved_span_id = stack[-1].span_id

    if resolved_trace_id and resolved_span_id:
        out["traceparent"] = format_traceparent(resolved_trace_id, resolved_span_id)
        out["x-arp-trace-id"] = str(uuid.UUID(str(resolved_trace_id)))
        out["x-arp-parent-span-id"] = str(uuid.UUID(str(resolved_span_id)))
    elif resolved_trace_id:
        out["x-arp-trace-id"] = str(uuid.UUID(str(resolved_trace_id)))
    return out


def extract_trace_context(headers: dict[str, Any] | None) -> dict[str, str] | None:
    """Extract ARP/W3C trace context from incoming HTTP headers (case-insensitive)."""
    if not headers:
        return None
    lowered = {str(k).lower(): str(v) for k, v in headers.items() if v is not None}
    arp_trace = lowered.get("x-arp-trace-id")
    arp_parent = lowered.get("x-arp-parent-span-id")
    if arp_trace:
        try:
            ctx: dict[str, str] = {"trace_id": str(uuid.UUID(arp_trace))}
            if arp_parent:
                ctx["parent_span_id"] = str(uuid.UUID(arp_parent))
            if lowered.get("traceparent"):
                ctx["traceparent"] = lowered["traceparent"].strip()
            return ctx
        except ValueError:
            pass
    return parse_traceparent(lowered.get("traceparent"))
