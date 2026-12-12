"""Configurable resource limits for trace ingestion to prevent memory and DB exhaustion."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from app.core.config import settings
from app.core.exceptions import ValidationError

_INGEST_SEMAPHORE: asyncio.Semaphore | None = None
_INGEST_SEMAPHORE_LIMIT: int | None = None


def get_ingest_semaphore() -> asyncio.Semaphore:
    """Return a bounded concurrency semaphore matching configured MAX_CONCURRENT_INGESTIONS."""
    global _INGEST_SEMAPHORE, _INGEST_SEMAPHORE_LIMIT
    limit = max(1, int(settings.MAX_CONCURRENT_INGESTIONS))
    if _INGEST_SEMAPHORE is None or _INGEST_SEMAPHORE_LIMIT != limit:
        _INGEST_SEMAPHORE = asyncio.Semaphore(limit)
        _INGEST_SEMAPHORE_LIMIT = limit
    return _INGEST_SEMAPHORE


def validate_json_depth_and_strings(
    value: Any,
    field_name: str,
    *,
    max_depth: int | None = None,
    max_string_length: int | None = None,
) -> None:
    """Validate nested JSON structure depth and string lengths iteratively."""
    depth_limit = max_depth if max_depth is not None else settings.MAX_METADATA_NESTING_DEPTH
    str_limit = max_string_length if max_string_length is not None else settings.MAX_STRING_LENGTH

    if value is None:
        return

    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > depth_limit:
            raise ValidationError(f"{field_name} exceeds maximum nesting depth of {depth_limit}")
        if isinstance(current, str):
            if len(current) > str_limit:
                raise ValidationError(
                    f"{field_name} string exceeds maximum length of {str_limit} characters"
                )
        elif isinstance(current, dict):
            if len(current) > 256:
                raise ValidationError(f"{field_name} object contains too many keys")
            for k, v in current.items():
                if len(str(k)) > 256:
                    raise ValidationError(f"{field_name} key exceeds maximum length of 256")
                stack.append((v, depth + 1))
        elif isinstance(current, list):
            if len(current) > 512:
                raise ValidationError(f"{field_name} array exceeds maximum length of 512")
            for item in current:
                stack.append((item, depth + 1))


def validate_span_attributes(attributes: dict[str, Any] | None, idx: int) -> None:
    """Validate span attributes count, serialized byte budget, nesting depth, and string lengths."""
    if attributes is None:
        return
    if not isinstance(attributes, dict):
        raise ValidationError(f"spans[{idx}].attributes must be an object")
    if len(attributes) > settings.MAX_ATTRIBUTES_PER_SPAN:
        raise ValidationError(
            f"spans[{idx}].attributes exceeds maximum count of {settings.MAX_ATTRIBUTES_PER_SPAN}"
        )
    for k, v in attributes.items():
        if len(str(k)) > 256:
            raise ValidationError(f"spans[{idx}].attributes key exceeds 256 characters")
        validate_json_depth_and_strings(v, f"spans[{idx}].attributes.{k}")
        try:
            encoded_len = len(json.dumps(v, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"spans[{idx}].attributes.{k} is not JSON-serializable") from exc
        if encoded_len > settings.MAX_ATTRIBUTE_VALUE_BYTES:
            max_bytes = settings.MAX_ATTRIBUTE_VALUE_BYTES
            raise ValidationError(
                f"spans[{idx}].attributes.{k} exceeds maximum byte size of {max_bytes}"
            )


def validate_trace_resource_limits(trace_data: dict[str, Any]) -> None:
    """Validate trace string lengths, metadata nesting, and span count before graph/DB work."""
    for field in ("name",):
        val = trace_data.get(field)
        if isinstance(val, str) and len(val) > min(255, settings.MAX_STRING_LENGTH):
            raise ValidationError(f"Trace {field} exceeds maximum length")

    metadata = trace_data.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            raise ValidationError("Trace metadata must be an object")
        validate_json_depth_and_strings(metadata, "trace.metadata")
        try:
            meta_bytes = len(json.dumps(metadata, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Trace metadata is not JSON-serializable") from exc
        if meta_bytes > settings.MAX_ATTRIBUTE_VALUE_BYTES * 8:
            raise ValidationError("Trace metadata exceeds maximum serialized size")

    spans_data = trace_data.get("spans", [])
    if not isinstance(spans_data, list):
        raise ValidationError("Trace spans must be a list")
    if len(spans_data) > settings.MAX_SPANS_PER_TRACE:
        raise ValidationError(
            f"Trace spans exceed maximum allowed count of {settings.MAX_SPANS_PER_TRACE}"
        )
