"""Unit tests for Phase 5 OTLP JSON & protobuf parsing and distributed trace ingestion."""

from __future__ import annotations

import json
import struct
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.dependencies import require_api_key_project
from app.core.exceptions import ConflictError, ValidationError
from app.main import app
from app.models import Span, Trace, TraceStatus
from app.services.otlp import parse_otlp_payload
from app.services.trace import TraceService


def _pb_varint(value: int) -> bytes:
    out = bytearray()
    v = int(value)
    while v > 0x7F:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def _pb_bytes(field_num: int, data: bytes) -> bytes:
    return _pb_varint((field_num << 3) | 2) + _pb_varint(len(data)) + data


def _pb_fixed64(field_num: int, value: int) -> bytes:
    return _pb_varint((field_num << 3) | 1) + struct.pack("<Q", value)


def _pb_kv(key: str, *, str_val: str | None = None, int_val: int | None = None) -> bytes:
    if str_val is not None:
        any_val = _pb_bytes(1, str_val.encode("utf-8"))
    elif int_val is not None:
        any_val = _pb_varint((3 << 3) | 0) + _pb_varint(int_val)
    else:
        any_val = b""
    return _pb_bytes(1, key.encode("utf-8")) + _pb_bytes(2, any_val)


def _sample_otlp_protobuf(trace_hex: str, span_hex: str, parent_hex: str = "") -> bytes:
    span = b"".join(
        [
            _pb_bytes(1, bytes.fromhex(trace_hex)),
            _pb_bytes(2, bytes.fromhex(span_hex)),
            _pb_bytes(4, bytes.fromhex(parent_hex)) if parent_hex else b"",
            _pb_bytes(5, b"otlp-chat-completion"),
            _pb_varint((6 << 3) | 0) + _pb_varint(3),
            _pb_fixed64(7, 1_700_000_000_000_000_000),
            _pb_fixed64(8, 1_700_000_000_250_000_000),
            _pb_kv("gen_ai.system", str_val="openai"),
            _pb_kv("gen_ai.request.model", str_val="gpt-4o-mini"),
            _pb_kv("gen_ai.usage.input_tokens", int_val=120),
            _pb_kv("gen_ai.usage.output_tokens", int_val=30),
        ]
    )
    # wrap span field 9 KV correctly: KeyValue messages go into field 9
    span_attrs = b"".join(
        [
            _pb_bytes(9, _pb_kv("gen_ai.system", str_val="openai")),
            _pb_bytes(9, _pb_kv("gen_ai.request.model", str_val="gpt-4o-mini")),
            _pb_bytes(9, _pb_kv("gen_ai.usage.input_tokens", int_val=120)),
            _pb_bytes(9, _pb_kv("gen_ai.usage.output_tokens", int_val=30)),
            _pb_bytes(
                11,
                _pb_fixed64(1, 1_700_000_000_050_000_000) + _pb_bytes(2, b"token.chunk"),
            ),
            _pb_bytes(15, _pb_varint((3 << 3) | 0) + _pb_varint(1)),
        ]
    )
    raw_span = b"".join(
        [
            _pb_bytes(1, bytes.fromhex(trace_hex)),
            _pb_bytes(2, bytes.fromhex(span_hex)),
            _pb_bytes(4, bytes.fromhex(parent_hex)) if parent_hex else b"",
            _pb_bytes(5, b"otlp-chat-completion"),
            _pb_varint((6 << 3) | 0) + _pb_varint(3),
            _pb_fixed64(7, 1_700_000_000_000_000_000),
            _pb_fixed64(8, 1_700_000_000_250_000_000),
            span_attrs,
        ]
    )
    _ = span  # unused placeholder avoided
    resource = _pb_bytes(1, _pb_kv("service.name", str_val="planner-svc")) + _pb_bytes(
        1, _pb_kv("deployment.environment", str_val="staging")
    )
    scope = _pb_bytes(1, b"opentelemetry.instrumentation.openai") + _pb_bytes(2, b"0.4.0")
    scope_spans = _pb_bytes(1, scope) + _pb_bytes(2, raw_span)
    rs = _pb_bytes(1, resource) + _pb_bytes(2, scope_spans)
    return _pb_bytes(1, rs)


def test_parse_otlp_json_genai_and_links():
    trace_hex = "4bf92f3577b34da6a3ce929d0e0e4736"
    root_hex = "00f067aa0ba902b7"
    child_hex = "aabbccddeeff0011"
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "gateway-api"}},
                        {
                            "key": "deployment.environment.name",
                            "value": {"stringValue": "production"},
                        },
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "arp.otel", "version": "1.2.0"},
                        "spans": [
                            {
                                "traceId": trace_hex,
                                "spanId": root_hex,
                                "name": "agent.dispatch",
                                "kind": 2,
                                "startTimeUnixNano": "1700000000000000000",
                                "endTimeUnixNano": "1700000000400000000",
                                "attributes": [
                                    {
                                        "key": "gen_ai.operation.name",
                                        "value": {"stringValue": "invoke_agent"},
                                    }
                                ],
                                "status": {"code": 1},
                            },
                            {
                                "traceId": trace_hex,
                                "spanId": child_hex,
                                "parentSpanId": root_hex,
                                "name": "openai.chat",
                                "kind": 3,
                                "startTimeUnixNano": "1700000000050000000",
                                "endTimeUnixNano": "1700000000300000000",
                                "attributes": [
                                    {"key": "gen_ai.system", "value": {"stringValue": "openai"}},
                                    {
                                        "key": "gen_ai.request.model",
                                        "value": {"stringValue": "gpt-4o"},
                                    },
                                    {
                                        "key": "gen_ai.usage.input_tokens",
                                        "value": {"intValue": "55"},
                                    },
                                    {
                                        "key": "gen_ai.usage.output_tokens",
                                        "value": {"intValue": "15"},
                                    },
                                ],
                                "links": [
                                    {
                                        "traceId": trace_hex,
                                        "spanId": root_hex,
                                        "attributes": [
                                            {
                                                "key": "link.kind",
                                                "value": {"stringValue": "follows"},
                                            }
                                        ],
                                    }
                                ],
                                "events": [
                                    {
                                        "name": "retry.backoff",
                                        "timeUnixNano": "1700000000090000000",
                                    }
                                ],
                                "status": {"code": 2, "message": "upstream secret sk-123456789012"},
                            },
                        ],
                    }
                ],
            }
        ]
    }
    decoded = parse_otlp_payload(
        json.dumps(payload).encode("utf-8"), content_type="application/json"
    )
    assert len(decoded) == 1
    tr = decoded[0]
    assert tr.trace_id == str(uuid.UUID(hex=trace_hex))
    assert tr.environment == "production"
    assert tr.status == "error"
    assert len(tr.spans) == 2
    llm_span = tr.spans[1]
    assert llm_span["span_type"] == "llm"
    assert llm_span["provider"] == "openai"
    assert llm_span["model"] == "gpt-4o"
    assert llm_span["total_tokens"] == 70
    assert llm_span["parent_span_id"] == tr.spans[0]["span_id"]
    assert llm_span["attributes"]["otel.scope"]["name"] == "arp.otel"
    assert len(llm_span["attributes"]["otel.links"]) == 1
    assert len(llm_span["attributes"]["otel.events"]) == 1


def test_parse_otlp_protobuf_and_reject_malformed():
    trace_hex = "11223344556677889900aabbccddeeff"
    span_hex = "0102030405060708"
    pb = _sample_otlp_protobuf(trace_hex, span_hex)
    decoded = parse_otlp_payload(pb, content_type="application/x-protobuf")
    assert len(decoded) == 1
    tr = decoded[0]
    assert tr.environment == "staging"
    sp = tr.spans[0]
    assert sp["span_type"] == "llm"
    assert sp["provider"] == "openai"
    assert sp["model"] == "gpt-4o-mini"
    assert sp["input_tokens"] == 120
    assert sp["output_tokens"] == 30
    assert sp["total_tokens"] == 150
    assert sp["attributes"]["otel.scope"]["name"] == "opentelemetry.instrumentation.openai"
    assert sp["attributes"]["otel.events"][0]["name"] == "token.chunk"

    with pytest.raises(ValidationError):
        parse_otlp_payload(b"\x08", content_type="application/x-protobuf")
    with pytest.raises(ValidationError):
        parse_otlp_payload(b"{bad json", content_type="application/json")


@pytest.mark.asyncio
async def test_otlp_distributed_merge_idempotency_and_endpoint():
    proj_id = uuid.uuid4()
    other_proj_id = uuid.uuid4()
    org_id = uuid.uuid4()
    store: dict[str, Trace] = {}

    class _FakeTraceRepo:
        def __init__(self) -> None:
            self.spans_by_trace: dict[str, dict[str, Span]] = {}

        async def get_by_id_unscoped(self, trace_id: str):
            return store.get(trace_id)

        async def get_by_id_with_spans(self, trace_id: str, project_id: uuid.UUID):
            tr = store.get(trace_id)
            if tr and str(tr.project_id) == str(project_id):
                return tr
            return None

    class _FakeProjectRepo:
        async def get_by_id(self, pid: uuid.UUID):
            return SimpleNamespace(id=str(pid), org_id=str(org_id))

    fake_db = AsyncMock()
    fake_db.get_bind = MagicMock(return_value=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    fake_db.execute = AsyncMock(
        return_value=MagicMock(
            scalar_one_or_none=MagicMock(
                return_value=SimpleNamespace(id=str(proj_id), org_id=org_id)
            )
        )
    )
    fake_db.flush = AsyncMock()
    fake_db.commit = AsyncMock()
    fake_db.rollback = AsyncMock()

    def _add(obj):
        if isinstance(obj, Trace):
            obj.spans = []
            store[obj.trace_id] = obj

    def _add_all(objs):
        for s in objs:
            if isinstance(s, Span) and s.trace_id in store:
                existing_ids = {x.span_id for x in store[s.trace_id].spans}
                if s.span_id not in existing_ids:
                    store[s.trace_id].spans.append(s)

    fake_db.add = MagicMock(side_effect=_add)
    fake_db.add_all = MagicMock(side_effect=_add_all)

    fake_trace_repo = _FakeTraceRepo()

    async def _override_db():
        yield fake_db

    # Monkeypatch repo lookup on TraceService.__init__ via get_trace_service dependency
    orig_init = TraceService.__init__

    def _patched_init(self, db):
        orig_init(self, db)
        self.trace_repo = fake_trace_repo  # type: ignore[assignment]
        self.project_repo = _FakeProjectRepo()  # type: ignore[assignment]

    TraceService.__init__ = _patched_init  # type: ignore[method-assign]
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[require_api_key_project] = lambda: proj_id

    trace_hex = "abcdef0123456789abcdef0123456789"
    root_hex = "1111111111111111"
    remote_hex = "2222222222222222"

    try:
        svc_a_payload = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "svc-alpha"}}
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": trace_hex,
                                    "spanId": root_hex,
                                    "name": "svc-alpha.entry",
                                    "startTimeUnixNano": "1700000000000000000",
                                    "endTimeUnixNano": "1700000000200000000",
                                    "status": {"code": 1},
                                }
                            ]
                        }
                    ],
                }
            ]
        }
        svc_b_pb = _sample_otlp_protobuf(trace_hex, remote_hex, parent_hex=root_hex)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.post(
                "/api/v1/traces/otlp",
                json=svc_a_payload,
                headers={"X-API-Key": "test"},
            )
            assert r1.status_code == 200
            assert r1.json()["accepted_spans"] == 1

            # Second independent service exports binary protobuf child span referencing svc-alpha
            r2 = await client.post(
                "/api/v1/traces/otlp",
                content=svc_b_pb,
                headers={"Content-Type": "application/x-protobuf", "X-API-Key": "test"},
            )
            assert r2.status_code == 200
            assert r2.content == b""

            # Replay exact protobuf batch -> idempotent, zero duplicate spans inserted
            r3 = await client.post(
                "/api/v1/traces/otlp",
                content=svc_b_pb,
                headers={"Content-Type": "application/x-protobuf", "X-API-Key": "test"},
            )
            assert r3.status_code == 200

            bad = await client.post(
                "/api/v1/traces/otlp",
                content=b"\x08",
                headers={"Content-Type": "application/x-protobuf", "X-API-Key": "test"},
            )
            assert bad.status_code == 422

        ts = TraceService(fake_db)
        tree = await ts.get_trace_tree(str(uuid.UUID(hex=trace_hex)), proj_id)
        assert tree is not None
        assert tree["span_count"] == 2
        assert len(tree["spans"]) == 1
        assert tree["spans"][0]["span_name"] == "svc-alpha.entry"
        assert len(tree["spans"][0]["children"]) == 1
        assert tree["spans"][0]["children"][0]["span_name"] == "otlp-chat-completion"
        assert tree["status"] == TraceStatus.ENDED

        with pytest.raises(ConflictError):
            await ts.ingest_otlp_traces(
                other_proj_id,
                parse_otlp_payload(svc_b_pb, content_type="application/x-protobuf"),
            )
    finally:
        TraceService.__init__ = orig_init  # type: ignore[method-assign]
        app.dependency_overrides.clear()
