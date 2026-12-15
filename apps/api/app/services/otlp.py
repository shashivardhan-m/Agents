"""OpenTelemetry (OTLP/HTTP) JSON and protobuf trace ingestion parser and mapper."""

from __future__ import annotations

import base64
import json
import struct
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.config import settings
from app.core.exceptions import ValidationError
from app.middleware import redact_sensitive_text

_OTEL_SPAN_NAMESPACE = uuid.UUID("a4b8f19c-4f2d-4f63-9c12-71c94c8e2a10")
_MAX_ANYVALUE_DEPTH = 16


@dataclass
class OTLPDecodedTrace:
    """Normalized ARP trace payload decoded from one trace_id within an OTLP request."""

    trace_id: str
    otel_trace_id: str
    name: str
    status: str
    start_time: datetime
    end_time: datetime | None
    duration_ms: float | None
    environment: str
    metadata: dict[str, Any]
    spans: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure-Python Protobuf Wire Reader for OTLP ExportTraceServiceRequest
# ---------------------------------------------------------------------------


def _read_varint(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < end:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            raise ValidationError("Malformed OTLP protobuf: varint overflow")
    raise ValidationError("Malformed OTLP protobuf: truncated varint")


def _to_signed_int64(val: int) -> int:
    val &= 0xFFFFFFFFFFFFFFFF
    return val - 0x10000000000000000 if (val & 0x8000000000000000) else val


def _read_field_value(buf: bytes, pos: int, end: int, wire_type: int) -> tuple[Any, int]:
    if wire_type == 0:
        return _read_varint(buf, pos, end)
    if wire_type == 1:
        if pos + 8 > end:
            raise ValidationError("Malformed OTLP protobuf: truncated 64-bit value")
        return buf[pos : pos + 8], pos + 8
    if wire_type == 2:
        length, pos = _read_varint(buf, pos, end)
        if length < 0 or pos + length > end:
            raise ValidationError("Malformed OTLP protobuf: truncated length-delimited field")
        return buf[pos : pos + length], pos + length
    if wire_type == 5:
        if pos + 4 > end:
            raise ValidationError("Malformed OTLP protobuf: truncated 32-bit value")
        return buf[pos : pos + 4], pos + 4
    raise ValidationError(f"Malformed OTLP protobuf: unsupported wire type {wire_type}")


def _decode_utf8(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError("Malformed OTLP protobuf: invalid UTF-8 string") from exc


def _iter_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    fields: list[tuple[int, int, Any]] = []
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _read_varint(buf, pos, end)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num <= 0:
            raise ValidationError("Malformed OTLP protobuf: invalid field number 0")
        value, pos = _read_field_value(buf, pos, end, wire_type)
        fields.append((field_num, wire_type, value))
    return fields


def _decode_any_value_pb(buf: bytes, depth: int = 0) -> Any:
    if depth > _MAX_ANYVALUE_DEPTH:
        return "<max_depth_exceeded>"
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 2:
            return _decode_utf8(val)
        if fnum == 2 and wtype == 0:
            return bool(val)
        if fnum == 3 and wtype == 0:
            return _to_signed_int64(val)
        if fnum == 4 and wtype == 1:
            return struct.unpack("<d", val)[0]
        if fnum == 5 and wtype == 2:
            return [
                _decode_any_value_pb(av, depth + 1)
                for fn, wt, av in _iter_fields(val)
                if fn == 1 and wt == 2
            ]
        if fnum == 6 and wtype == 2:
            out: dict[str, Any] = {}
            for fn, wt, kvb in _iter_fields(val):
                if fn == 1 and wt == 2:
                    k, v = _decode_kv_pb(kvb, depth + 1)
                    if k:
                        out[k] = v
            return out
        if fnum == 7 and wtype == 2:
            return base64.b64encode(val).decode("ascii")
    return None


def _decode_kv_pb(buf: bytes, depth: int = 0) -> tuple[str, Any]:
    key = ""
    value: Any = None
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 2:
            key = _decode_utf8(val)
        elif fnum == 2 and wtype == 2:
            value = _decode_any_value_pb(val, depth)
    return key, value


def _decode_kv_list_pb(fields: list[tuple[int, int, Any]], target_field: int) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for fnum, wtype, val in fields:
        if fnum == target_field and wtype == 2:
            k, v = _decode_kv_pb(val)
            if k:
                attrs[k] = v
    return attrs


def _decode_status_pb(buf: bytes) -> dict[str, Any]:
    message = ""
    code = 0
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 2 and wtype == 2:
            message = _decode_utf8(val)
        elif fnum == 3 and wtype == 0:
            code = int(val)
    return {"message": message, "code": code}


def _decode_event_pb(buf: bytes) -> dict[str, Any]:
    fields = _iter_fields(buf)
    ts_ns = 0
    name = ""
    for fnum, wtype, val in fields:
        if fnum == 1 and wtype == 1:
            ts_ns = struct.unpack("<Q", val)[0]
        elif fnum == 2 and wtype == 2:
            name = _decode_utf8(val)
    return {
        "timeUnixNano": str(ts_ns),
        "name": name,
        "attributes": _decode_kv_list_pb(fields, 3),
    }


def _decode_link_pb(buf: bytes) -> dict[str, Any]:
    fields = _iter_fields(buf)
    trace_id = b""
    span_id = b""
    trace_state = ""
    for fnum, wtype, val in fields:
        if fnum == 1 and wtype == 2:
            trace_id = val
        elif fnum == 2 and wtype == 2:
            span_id = val
        elif fnum == 3 and wtype == 2:
            trace_state = _decode_utf8(val)
    return {
        "traceId": trace_id.hex(),
        "spanId": span_id.hex(),
        "traceState": trace_state,
        "attributes": _decode_kv_list_pb(fields, 4),
    }


def _decode_span_pb(buf: bytes) -> dict[str, Any]:
    fields = _iter_fields(buf)
    raw: dict[str, Any] = {
        "traceId": "",
        "spanId": "",
        "traceState": "",
        "parentSpanId": "",
        "name": "",
        "kind": 0,
        "startTimeUnixNano": 0,
        "endTimeUnixNano": 0,
        "attributes": {},
        "events": [],
        "links": [],
        "status": {},
    }
    for fnum, wtype, val in fields:
        if fnum == 1 and wtype == 2:
            raw["traceId"] = val.hex()
        elif fnum == 2 and wtype == 2:
            raw["spanId"] = val.hex()
        elif fnum == 3 and wtype == 2:
            raw["traceState"] = _decode_utf8(val)
        elif fnum == 4 and wtype == 2:
            raw["parentSpanId"] = val.hex()
        elif fnum == 5 and wtype == 2:
            raw["name"] = _decode_utf8(val)
        elif fnum == 6 and wtype == 0:
            raw["kind"] = int(val)
        elif fnum == 7 and wtype == 1:
            raw["startTimeUnixNano"] = struct.unpack("<Q", val)[0]
        elif fnum == 8 and wtype == 1:
            raw["endTimeUnixNano"] = struct.unpack("<Q", val)[0]
        elif fnum == 11 and wtype == 2:
            raw["events"].append(_decode_event_pb(val))
        elif fnum == 13 and wtype == 2:
            raw["links"].append(_decode_link_pb(val))
        elif fnum == 15 and wtype == 2:
            raw["status"] = _decode_status_pb(val)
    raw["attributes"] = _decode_kv_list_pb(fields, 9)
    return raw


def _decode_otlp_protobuf_dict(payload: bytes) -> dict[str, Any]:
    """Decode binary OTLP ExportTraceServiceRequest into canonical dict form."""
    if not payload:
        raise ValidationError("Empty OTLP protobuf payload")
    resource_spans_list: list[dict[str, Any]] = []
    for fnum, wtype, rs_bytes in _iter_fields(payload):
        if fnum != 1 or wtype != 2:
            continue
        rs_fields = _iter_fields(rs_bytes)
        res_attrs: dict[str, Any] = {}
        scope_spans_list: list[dict[str, Any]] = []
        schema_url = ""
        for rfnum, rwtype, rval in rs_fields:
            if rfnum == 1 and rwtype == 2:
                res_attrs = _decode_kv_list_pb(_iter_fields(rval), 1)
            elif rfnum == 2 and rwtype == 2:
                ss_fields = _iter_fields(rval)
                scope_info: dict[str, Any] = {}
                spans_list: list[dict[str, Any]] = []
                ss_schema = ""
                for sfnum, swtype, sval in ss_fields:
                    if sfnum == 1 and swtype == 2:
                        sc_fields = _iter_fields(sval)
                        sc_name = ""
                        sc_ver = ""
                        for scf, scwt, scv in sc_fields:
                            if scf == 1 and scwt == 2:
                                sc_name = _decode_utf8(scv)
                            elif scf == 2 and scwt == 2:
                                sc_ver = _decode_utf8(scv)
                        scope_info = {
                            "name": sc_name,
                            "version": sc_ver,
                            "attributes": _decode_kv_list_pb(sc_fields, 3),
                        }
                    elif sfnum == 2 and swtype == 2:
                        spans_list.append(_decode_span_pb(sval))
                    elif sfnum == 3 and swtype == 2:
                        ss_schema = _decode_utf8(sval)
                scope_spans_list.append(
                    {"scope": scope_info, "spans": spans_list, "schemaUrl": ss_schema}
                )
            elif rfnum == 3 and rwtype == 2:
                schema_url = _decode_utf8(rval)
        resource_spans_list.append(
            {
                "resource": {"attributes": res_attrs},
                "scopeSpans": scope_spans_list,
                "schemaUrl": schema_url,
            }
        )
    return {"resourceSpans": resource_spans_list}


# ---------------------------------------------------------------------------
# OTLP JSON Normalization & GenAI Semantic Convention Mapping
# ---------------------------------------------------------------------------


def _decode_any_value_json(raw: Any, depth: int = 0) -> Any:
    if depth > _MAX_ANYVALUE_DEPTH:
        return "<max_depth_exceeded>"
    if not isinstance(raw, dict):
        return raw
    if "stringValue" in raw:
        return str(raw["stringValue"])
    if "boolValue" in raw:
        return bool(raw["boolValue"])
    if "intValue" in raw:
        try:
            return int(raw["intValue"])
        except (TypeError, ValueError):
            return str(raw["intValue"])
    if "doubleValue" in raw:
        try:
            return float(raw["doubleValue"])
        except (TypeError, ValueError):
            return raw["doubleValue"]
    if "bytesValue" in raw:
        return raw["bytesValue"]
    if "arrayValue" in raw and isinstance(raw["arrayValue"], dict):
        vals = raw["arrayValue"].get("values") or []
        return [_decode_any_value_json(v, depth + 1) for v in vals]
    if "kvlistValue" in raw and isinstance(raw["kvlistValue"], dict):
        vals = raw["kvlistValue"].get("values") or []
        return _decode_attrs_any(vals, depth + 1)
    return raw


def _decode_attrs_any(raw_attrs: Any, depth: int = 0) -> dict[str, Any]:
    if isinstance(raw_attrs, dict):
        return dict(raw_attrs)
    if not isinstance(raw_attrs, list):
        return {}
    out: dict[str, Any] = {}
    for item in raw_attrs:
        if isinstance(item, dict) and item.get("key"):
            out[str(item["key"])] = _decode_any_value_json(item.get("value"), depth)
    return out


def _normalize_id_hex(raw: Any, expected_bytes: int, field_name: str, *, required: bool) -> str:
    if raw is None or raw == "":
        if required:
            raise ValidationError(f"OTLP span missing required {field_name}")
        return ""
    if isinstance(raw, (bytes, bytearray)):
        hex_str = bytes(raw).hex()
    elif isinstance(raw, str):
        stripped = raw.strip()
        # OTLP/JSON uses lowercase hex, while protobuf JSON formatting can use base64.
        try:
            int(stripped, 16)
            is_hex = len(stripped) == expected_bytes * 2
        except ValueError:
            is_hex = False
        if is_hex:
            hex_str = stripped.lower()
        else:
            try:
                decoded = base64.b64decode(stripped, validate=True)
                hex_str = decoded.hex()
            except Exception as exc:
                raise ValidationError(f"Invalid OTLP {field_name} encoding") from exc
    else:
        raise ValidationError(f"Invalid OTLP {field_name} type")

    if len(hex_str) != expected_bytes * 2 or hex_str == "0" * (expected_bytes * 2):
        if not required and (not hex_str or hex_str == "0" * (expected_bytes * 2)):
            return ""
        raise ValidationError(
            f"OTLP {field_name} must represent {expected_bytes} non-zero bytes "
            f"(got {len(hex_str) // 2})"
        )
    return hex_str


def _otlp_trace_id_to_uuid(trace_hex: str) -> str:
    return str(uuid.UUID(hex=trace_hex))


def _otlp_span_id_to_uuid(trace_uuid: str, span_hex: str) -> str:
    return str(uuid.uuid5(_OTEL_SPAN_NAMESPACE, f"{trace_uuid}:{span_hex.lower()}"))


def _ns_to_datetime(ns_raw: Any, *, field_name: str, required: bool) -> datetime | None:
    if ns_raw in (None, "", 0, "0"):
        if required:
            raise ValidationError(f"OTLP span missing {field_name}")
        return None
    try:
        ns_int = int(ns_raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid OTLP timestamp {field_name}") from exc
    if ns_int <= 0:
        if required:
            raise ValidationError(f"OTLP span has non-positive {field_name}")
        return None
    secs, rem_ns = divmod(ns_int, 1_000_000_000)
    return datetime.fromtimestamp(secs, tz=UTC).replace(microsecond=rem_ns // 1_000)


def _infer_span_type(span_name: str, attrs: dict[str, Any]) -> str:
    explicit = attrs.get("arp.span_type") or attrs.get("span.type")
    if isinstance(explicit, str) and explicit.lower() in {
        "llm",
        "tool",
        "retriever",
        "agent",
        "chain",
        "custom",
    }:
        return explicit.lower()

    op = str(attrs.get("gen_ai.operation.name") or "").lower()
    if op in {"chat", "completion", "text_completion", "generate_content", "llm"} or (
        "gen_ai.request.model" in attrs
        or "gen_ai.response.model" in attrs
        or "llm.model_name" in attrs
    ):
        return "llm"
    if op in {"execute_tool", "tool"} or "gen_ai.tool.name" in attrs or "tool.name" in attrs:
        return "tool"
    if op in {"retrieve", "embeddings", "retriever"} or any(
        k.startswith("retrieval.") or k.startswith("retriever.") for k in attrs
    ):
        return "retriever"
    if op in {"invoke_agent", "create_agent", "agent"} or any(
        k.startswith(("gen_ai.agent.", "crewai.", "agent.")) for k in attrs
    ):
        return "agent"
    if op in {"chain", "workflow", "graph"} or any(
        k.startswith(("langgraph.", "chain.")) for k in attrs
    ):
        return "chain"
    lowered = span_name.lower()
    if "tool" in lowered:
        return "tool"
    if "retriev" in lowered or "embed" in lowered:
        return "retriever"
    return "custom"


def _map_status(status_obj: Any) -> tuple[str, str | None, str | None]:
    if not isinstance(status_obj, dict):
        return "ended", None, None
    code_raw = status_obj.get("code", 0)
    code_str = str(code_raw).upper()
    is_error = code_raw == 2 or code_str in {"STATUS_CODE_ERROR", "ERROR", "2"}
    message = status_obj.get("message")
    if is_error:
        sanitized = redact_sensitive_text(str(message)) if message else "OpenTelemetry span error"
        return "error", "OTLPError", sanitized[: settings.MAX_STRING_LENGTH]
    return "ended", None, None


def _as_non_neg_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        iv = int(value)
        return iv if iv >= 0 else None
    except (TypeError, ValueError):
        return None


def _as_non_neg_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        fv = float(value)
        return fv if fv >= 0 else None
    except (TypeError, ValueError):
        return None


def parse_otlp_payload(
    raw_body: bytes,
    *,
    content_type: str | None = None,
) -> list[OTLPDecodedTrace]:
    """Parse OTLP JSON or protobuf ExportTraceServiceRequest into grouped traces."""
    ctype = (content_type or "application/json").split(";")[0].strip().lower()
    if ctype in {"application/x-protobuf", "application/protobuf"}:
        doc = _decode_otlp_protobuf_dict(raw_body)
    elif ctype in {"application/json", "text/json", ""}:
        try:
            doc = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Invalid OTLP JSON payload") from exc
    else:
        raise ValidationError(f"Unsupported OTLP Content-Type: {ctype}")

    if not isinstance(doc, dict):
        raise ValidationError("OTLP payload must decode to an object")

    resource_spans = doc.get("resourceSpans")
    if resource_spans is None:
        resource_spans = doc.get("resource_spans", [])
    if not isinstance(resource_spans, list):
        raise ValidationError("OTLP resourceSpans must be a list")

    grouped: dict[str, OTLPDecodedTrace] = {}
    total_spans = 0

    for rs in resource_spans:
        if not isinstance(rs, dict):
            raise ValidationError("Invalid OTLP resourceSpans element")
        res_obj = rs.get("resource") or {}
        res_attrs = _decode_attrs_any(res_obj.get("attributes"))
        service_name = str(res_attrs.get("service.name") or "otel-service")
        env_raw = str(
            res_attrs.get("deployment.environment.name")
            or res_attrs.get("deployment.environment")
            or "development"
        ).lower()
        environment = (
            env_raw if env_raw in {"development", "staging", "production"} else "development"
        )

        scope_spans = rs.get("scopeSpans") or rs.get("scope_spans") or []
        if not isinstance(scope_spans, list):
            raise ValidationError("OTLP scopeSpans must be a list")

        for ss in scope_spans:
            if not isinstance(ss, dict):
                raise ValidationError("Invalid OTLP scopeSpans element")
            scope = ss.get("scope") or {}
            scope_meta = {
                "name": scope.get("name"),
                "version": scope.get("version"),
                "attributes": _decode_attrs_any(scope.get("attributes")),
            }
            raw_spans = ss.get("spans") or []
            if not isinstance(raw_spans, list):
                raise ValidationError("OTLP spans must be a list")

            for sp in raw_spans:
                if not isinstance(sp, dict):
                    raise ValidationError("Invalid OTLP span element")
                total_spans += 1
                if total_spans > settings.MAX_SPANS_PER_TRACE * 20:
                    raise ValidationError("OTLP payload exceeds maximum span count limit")

                trace_hex = _normalize_id_hex(
                    sp.get("traceId") or sp.get("trace_id"), 16, "traceId", required=True
                )
                span_hex = _normalize_id_hex(
                    sp.get("spanId") or sp.get("span_id"), 8, "spanId", required=True
                )
                parent_hex = _normalize_id_hex(
                    sp.get("parentSpanId") or sp.get("parent_span_id"),
                    8,
                    "parentSpanId",
                    required=False,
                )

                trace_uuid = _otlp_trace_id_to_uuid(trace_hex)
                span_uuid = _otlp_span_id_to_uuid(trace_uuid, span_hex)
                parent_uuid = _otlp_span_id_to_uuid(trace_uuid, parent_hex) if parent_hex else None

                start_dt = _ns_to_datetime(
                    sp.get("startTimeUnixNano") or sp.get("start_time_unix_nano"),
                    field_name="startTimeUnixNano",
                    required=True,
                )
                assert start_dt is not None
                end_dt = _ns_to_datetime(
                    sp.get("endTimeUnixNano") or sp.get("end_time_unix_nano"),
                    field_name="endTimeUnixNano",
                    required=False,
                )
                if end_dt is not None and end_dt < start_dt:
                    raise ValidationError("OTLP span endTimeUnixNano precedes startTimeUnixNano")
                duration_ms = (
                    round((end_dt - start_dt).total_seconds() * 1000.0, 4)
                    if end_dt is not None
                    else None
                )

                raw_span_attrs = _decode_attrs_any(sp.get("attributes"))
                span_name = str(sp.get("name") or "otel-span")[:255]
                span_status, error_type, sanitized_error = _map_status(sp.get("status"))
                span_type = _infer_span_type(span_name, raw_span_attrs)

                # Extract GenAI semantic conventions cleanly
                provider = (
                    raw_span_attrs.get("gen_ai.provider.name")
                    or raw_span_attrs.get("gen_ai.system")
                    or raw_span_attrs.get("llm.vendor")
                )
                model = (
                    raw_span_attrs.get("gen_ai.response.model")
                    or raw_span_attrs.get("gen_ai.request.model")
                    or raw_span_attrs.get("llm.model_name")
                )
                in_tokens = _as_non_neg_int(
                    raw_span_attrs.get("gen_ai.usage.input_tokens")
                    or raw_span_attrs.get("gen_ai.usage.prompt_tokens")
                )
                out_tokens = _as_non_neg_int(
                    raw_span_attrs.get("gen_ai.usage.output_tokens")
                    or raw_span_attrs.get("gen_ai.usage.completion_tokens")
                )
                tot_tokens = _as_non_neg_int(raw_span_attrs.get("gen_ai.usage.total_tokens"))
                if tot_tokens is None and in_tokens is not None and out_tokens is not None:
                    tot_tokens = in_tokens + out_tokens
                est_cost = _as_non_neg_float(
                    raw_span_attrs.get("gen_ai.usage.cost") or raw_span_attrs.get("llm.usage.cost")
                )
                finish_reasons = raw_span_attrs.get("gen_ai.response.finish_reasons")
                finish_reason = (
                    str(finish_reasons[0])[:64]
                    if isinstance(finish_reasons, list) and finish_reasons
                    else (str(finish_reasons)[:64] if finish_reasons is not None else None)
                )

                # Events & Links preserved structurally
                norm_events: list[dict[str, Any]] = []
                for ev in sp.get("events") or []:
                    if isinstance(ev, dict):
                        ev_dt = _ns_to_datetime(
                            ev.get("timeUnixNano") or ev.get("time_unix_nano"),
                            field_name="event.timeUnixNano",
                            required=False,
                        )
                        norm_events.append(
                            {
                                "name": str(ev.get("name") or ""),
                                "timestamp": ev_dt.isoformat() if ev_dt else None,
                                "attributes": _decode_attrs_any(ev.get("attributes")),
                            }
                        )

                norm_links: list[dict[str, Any]] = []
                for lk in sp.get("links") or []:
                    if isinstance(lk, dict):
                        l_trace_hex = _normalize_id_hex(
                            lk.get("traceId") or lk.get("trace_id"),
                            16,
                            "link.traceId",
                            required=False,
                        )
                        l_span_hex = _normalize_id_hex(
                            lk.get("spanId") or lk.get("span_id"),
                            8,
                            "link.spanId",
                            required=False,
                        )
                        l_trace_uuid = _otlp_trace_id_to_uuid(l_trace_hex) if l_trace_hex else None
                        l_span_uuid = (
                            _otlp_span_id_to_uuid(l_trace_uuid, l_span_hex)
                            if (l_trace_uuid and l_span_hex)
                            else None
                        )
                        norm_links.append(
                            {
                                "otel_trace_id": l_trace_hex or None,
                                "otel_span_id": l_span_hex or None,
                                "trace_id": l_trace_uuid,
                                "span_id": l_span_uuid,
                                "trace_state": (
                                    lk.get("traceState") or lk.get("trace_state") or None
                                ),
                                "attributes": _decode_attrs_any(lk.get("attributes")),
                            }
                        )

                merged_attrs = dict(raw_span_attrs)
                merged_attrs["otel.trace_id"] = trace_hex
                merged_attrs["otel.span_id"] = span_hex
                if parent_hex:
                    merged_attrs["otel.parent_span_id"] = parent_hex
                merged_attrs["traceparent"] = f"00-{trace_hex}-{span_hex}-01"
                if sp.get("traceState") or sp.get("trace_state"):
                    merged_attrs["otel.trace_state"] = sp.get("traceState") or sp.get("trace_state")
                if sp.get("kind") is not None:
                    merged_attrs["otel.span_kind"] = sp.get("kind")
                merged_attrs["otel.resource"] = res_attrs
                merged_attrs["otel.scope"] = scope_meta
                if norm_events:
                    merged_attrs["otel.events"] = norm_events
                if norm_links:
                    merged_attrs["otel.links"] = norm_links

                span_dict: dict[str, Any] = {
                    "span_id": span_uuid,
                    "trace_id": trace_uuid,
                    "parent_span_id": parent_uuid,
                    "span_name": span_name,
                    "span_type": span_type,
                    "status": span_status,
                    "start_time": start_dt,
                    "end_time": end_dt,
                    "duration_ms": duration_ms,
                    "provider": str(provider)[:100] if provider else None,
                    "model": str(model)[:100] if model else None,
                    "input_tokens": in_tokens,
                    "output_tokens": out_tokens,
                    "total_tokens": tot_tokens,
                    "estimated_cost": est_cost,
                    "finish_reason": finish_reason,
                    "provider_request_id": (
                        str(raw_span_attrs["gen_ai.response.id"])[:128]
                        if raw_span_attrs.get("gen_ai.response.id") is not None
                        else None
                    ),
                    "usage_source": "otlp" if tot_tokens is not None else None,
                    "error_type": error_type,
                    "sanitized_error": sanitized_error,
                    "attributes": merged_attrs,
                }

                grp = grouped.get(trace_uuid)
                if grp is None:
                    root_name = span_name if not parent_uuid else f"{service_name}:{span_name}"
                    grp = OTLPDecodedTrace(
                        trace_id=trace_uuid,
                        otel_trace_id=trace_hex,
                        name=root_name[:255],
                        status=span_status,
                        start_time=start_dt,
                        end_time=end_dt,
                        duration_ms=duration_ms,
                        environment=environment,
                        metadata={
                            "instrumentation": "opentelemetry",
                            "otel_trace_id": trace_hex,
                            "services": [service_name],
                            "resource": res_attrs,
                        },
                        spans=[span_dict],
                    )
                    grouped[trace_uuid] = grp
                else:
                    grp.spans.append(span_dict)
                    if not parent_uuid:
                        grp.name = span_name[:255]
                    if span_status == "error":
                        grp.status = "error"
                    if start_dt < grp.start_time:
                        grp.start_time = start_dt
                    if end_dt is not None and (grp.end_time is None or end_dt > grp.end_time):
                        grp.end_time = end_dt
                    if grp.end_time is not None:
                        grp.duration_ms = round(
                            (grp.end_time - grp.start_time).total_seconds() * 1000.0, 4
                        )
                    services = grp.metadata.setdefault("services", [])
                    if service_name not in services:
                        services.append(service_name)

    return list(grouped.values())
