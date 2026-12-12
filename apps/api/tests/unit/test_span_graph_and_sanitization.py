"""Unit regression tests for ARP-011 span graph validation and ARP-014 error sanitization."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.exceptions import ValidationError
from app.main import get_application
from app.middleware import ErrorHandlerMiddleware, RequestIDMiddleware, redact_sensitive_text
from app.models import Environment, Span, SpanType, Trace, TraceStatus
from app.services.trace import MAX_SPAN_DEPTH, TraceService


def _make_mock_db() -> AsyncMock:
    db = AsyncMock()
    db.get_bind = MagicMock(return_value=None)
    db.add = MagicMock()
    db.add_all = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


def _span_dict(
    span_id: str,
    *,
    parent_span_id: str | None = None,
    name: str = "op",
    offset_ms: int = 0,
) -> dict:
    start = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc) + timedelta(milliseconds=offset_ms)
    end = start + timedelta(milliseconds=5)
    return {
        "span_id": span_id,
        "span_name": name,
        "span_type": "custom",
        "status": "ended",
        "parent_span_id": parent_span_id,
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
    }


def test_valid_unordered_and_multi_root_span_graph():
    """Valid unordered spans and multiple roots pass graph validation."""
    db = _make_mock_db()
    service = TraceService(db)
    trace_id = str(uuid.uuid4())
    r1, r2, c1, gc1 = (str(uuid.uuid4()) for _ in range(4))

    # Child and grandchild submitted BEFORE their parents
    spans = service._build_validated_spans(
        trace_id,
        [
            _span_dict(gc1, parent_span_id=c1, name="grandchild", offset_ms=20),
            _span_dict(c1, parent_span_id=r1, name="child", offset_ms=10),
            _span_dict(r2, parent_span_id=None, name="root-2", offset_ms=30),
            _span_dict(r1, parent_span_id=None, name="root-1", offset_ms=0),
        ],
    )
    assert len(spans) == 4


def test_rejects_missing_and_external_parent_spans():
    """Spans referencing missing or external parent_span_id are rejected."""
    db = _make_mock_db()
    service = TraceService(db)
    trace_id = str(uuid.uuid4())
    s1 = str(uuid.uuid4())
    missing_parent = str(uuid.uuid4())

    with pytest.raises(ValidationError, match="missing or external parent"):
        service._build_validated_spans(
            trace_id,
            [_span_dict(s1, parent_span_id=missing_parent)],
        )


def test_rejects_self_reference_and_cycles():
    """Self-references, 2-node cycles, and longer cycles are rejected."""
    db = _make_mock_db()
    service = TraceService(db)
    trace_id = str(uuid.uuid4())

    # Self-reference
    s_self = str(uuid.uuid4())
    with pytest.raises(ValidationError, match="itself"):
        service._build_validated_spans(
            trace_id,
            [_span_dict(s_self, parent_span_id=s_self)],
        )

    # 2-node cycle (no roots)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    with pytest.raises(ValidationError, match="Cycle detected"):
        service._build_validated_spans(
            trace_id,
            [
                _span_dict(a, parent_span_id=b),
                _span_dict(b, parent_span_id=a),
            ],
        )

    # 3-node cycle alongside a valid root
    root, c1, c2, c3 = (str(uuid.uuid4()) for _ in range(4))
    with pytest.raises(ValidationError, match="Cycle detected"):
        service._build_validated_spans(
            trace_id,
            [
                _span_dict(root, parent_span_id=None),
                _span_dict(c1, parent_span_id=c3),
                _span_dict(c2, parent_span_id=c1),
                _span_dict(c3, parent_span_id=c2),
            ],
        )


def test_rejects_excessive_depth_without_recursion_error():
    """Hierarchy deeper than MAX_SPAN_DEPTH is rejected cleanly without RecursionError."""
    db = _make_mock_db()
    service = TraceService(db)
    trace_id = str(uuid.uuid4())

    ids = [str(uuid.uuid4()) for _ in range(MAX_SPAN_DEPTH + 5)]
    spans_data = [
        _span_dict(
            ids[i],
            parent_span_id=ids[i - 1] if i > 0 else None,
            offset_ms=i,
        )
        for i in range(len(ids))
    ]

    with pytest.raises(ValidationError, match="maximum depth"):
        service._build_validated_spans(trace_id, spans_data)


@pytest.mark.asyncio
async def test_get_trace_tree_builds_deep_tree_iteratively_with_every_span_once():
    """get_trace_tree handles deep valid trees iteratively and emits every span once."""
    db = _make_mock_db()
    service = TraceService(db)
    project_id = uuid.uuid4()
    trace_id = str(uuid.uuid4())
    now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

    depth = 200
    ids = [str(uuid.uuid4()) for _ in range(depth)]
    orm_spans = [
        Span(
            span_id=ids[i],
            trace_id=trace_id,
            parent_span_id=ids[i - 1] if i > 0 else None,
            span_name=f"span-{i}",
            span_type=SpanType.CUSTOM,
            status=TraceStatus.ENDED,
            start_time=now + timedelta(milliseconds=i),
            end_time=now + timedelta(milliseconds=i + 1),
            duration_ms=1.0,
            currency="USD",
        )
        for i in reversed(range(depth))
    ]
    trace = Trace(
        trace_id=trace_id,
        project_id=str(project_id),
        name="deep-trace",
        status=TraceStatus.ENDED,
        start_time=now,
        end_time=now + timedelta(milliseconds=depth),
        duration_ms=float(depth),
        environment=Environment.DEVELOPMENT,
        spans=orm_spans,
    )
    service.trace_repo.get_by_id_with_spans = AsyncMock(return_value=trace)

    tree = await service.get_trace_tree(trace_id, project_id)
    assert tree is not None
    assert len(tree["spans"]) == 1

    # Walk iteratively to verify every span appears once in exact chain order
    seen: list[str] = []
    cur = tree["spans"][0]
    while cur is not None:
        seen.append(cur["span_id"])
        assert len(cur["children"]) <= 1
        cur = cur["children"][0] if cur["children"] else None
    assert seen == ids


def test_redact_sensitive_text():
    """Sensitive DSNs, bearer tokens, and passwords are redacted."""
    raw = (
        "connection failed for postgresql+asyncpg://arp_user:arp_secret_pw@db:5432/arp_db "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def password=topsecret123"
    )
    cleaned = redact_sensitive_text(raw)
    assert "arp_secret_pw" not in cleaned
    assert "arp_user" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "topsecret123" not in cleaned
    assert "***:***" in cleaned


@pytest.mark.asyncio
async def test_error_handler_sanitizes_database_exceptions():
    """Unhandled SQLAlchemy errors never expose SQL, DSNs, or internal driver messages."""
    test_app = FastAPI()
    test_app.add_middleware(ErrorHandlerMiddleware)
    test_app.add_middleware(RequestIDMiddleware)

    @test_app.get("/boom-operational")
    async def boom_op():
        raise OperationalError(
            "SELECT * FROM users WHERE password = 'secret'",
            {},
            Exception("FATAL: password authentication failed for user arp_user at 10.0.0.5:5432"),
        )

    @test_app.get("/boom-integrity")
    async def boom_int():
        raise IntegrityError(
            "INSERT INTO traces (trace_id) VALUES ($1)",
            {"$1": "abc"},
            Exception('duplicate key value violates unique constraint "traces_pkey"'),
        )

    transport = httpx.ASGITransport(app=test_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r1 = await client.get("/boom-operational")
        assert r1.status_code == 503
        body1 = r1.json()
        assert body1["detail"] == "Database service temporarily unavailable"
        assert body1["request_id"]
        assert "SELECT" not in r1.text
        assert "arp_user" not in r1.text
        assert "10.0.0.5" not in r1.text

        r2 = await client.get("/boom-integrity")
        assert r2.status_code == 409
        body2 = r2.json()
        assert body2["detail"] == "Resource conflict"
        assert body2["request_id"]
        assert "INSERT INTO" not in r2.text
        assert "traces_pkey" not in r2.text
