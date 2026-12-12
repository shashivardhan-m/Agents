"""Regression tests for TraceService validation, ORM mapping, and atomic rollback."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ValidationError
from app.models import Environment, TraceStatus
from app.services.trace import TraceService


def _make_mock_db() -> AsyncMock:
    db = AsyncMock()
    db.get_bind = MagicMock(return_value=None)
    db.add = MagicMock()
    db.add_all = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


def test_trace_service_assigns_db():
    """TraceService constructor must assign self.db."""
    db = _make_mock_db()
    service = TraceService(db)
    assert service.db is db


@pytest.mark.asyncio
async def test_ingest_trace_rejects_invalid_uuid_before_db_write():
    """Invalid trace_id, span_id, or parent_span_id fails validation before touching DB."""
    db = _make_mock_db()
    service = TraceService(db)
    project_id = uuid.uuid4()

    with pytest.raises(ValidationError, match="trace_id"):
        await service.ingest_trace(
            project_id,
            {
                "trace_id": "not-a-uuid",
                "name": "bad",
                "start_time": datetime.now(timezone.utc),
                "spans": [],
            },
        )

    with pytest.raises(ValidationError, match="span_id"):
        await service.ingest_trace(
            project_id,
            {
                "trace_id": str(uuid.uuid4()),
                "name": "bad-span",
                "start_time": datetime.now(timezone.utc),
                "spans": [
                    {
                        "span_id": "bad-span-id",
                        "span_name": "s",
                        "span_type": "llm",
                        "start_time": datetime.now(timezone.utc),
                    }
                ],
            },
        )

    db.execute.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_trace_rejects_invalid_timestamps_and_mismatched_span_trace_id():
    """Invalid timestamps (end < start) and mismatched span.trace_id raise ValidationError."""
    db = _make_mock_db()
    service = TraceService(db)
    project_id = uuid.uuid4()
    trace_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    with pytest.raises(ValidationError, match="earlier than start_time"):
        await service.ingest_trace(
            project_id,
            {
                "trace_id": trace_id,
                "start_time": now,
                "end_time": now - timedelta(seconds=5),
                "spans": [],
            },
        )

    with pytest.raises(ValidationError, match="does not match trace"):
        await service.ingest_trace(
            project_id,
            {
                "trace_id": trace_id,
                "start_time": now,
                "spans": [
                    {
                        "span_id": str(uuid.uuid4()),
                        "trace_id": str(uuid.uuid4()),
                        "span_name": "wrong-parent",
                        "span_type": "custom",
                        "start_time": now,
                    }
                ],
            },
        )

    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_trace_rolls_back_on_span_insertion_failure():
    """If span flush fails, TraceService rolls back the entire transaction without committing trace."""
    db = _make_mock_db()
    insert_result = MagicMock()
    insert_result.scalar_one_or_none.return_value = str(uuid.uuid4())
    db.execute = AsyncMock(return_value=insert_result)
    db.flush = AsyncMock(side_effect=IntegrityError("insert", {}, Exception("duplicate span")))

    service = TraceService(db)
    trace_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)

    with pytest.raises(Exception):
        await service.ingest_trace(
            uuid.uuid4(),
            {
                "trace_id": trace_id,
                "name": "atomic-test",
                "status": "ended",
                "environment": "production",
                "start_time": now,
                "end_time": now + timedelta(milliseconds=250),
                "metadata": {"k": "v"},
                "spans": [
                    {
                        "span_id": str(uuid.uuid4()),
                        "span_name": "step",
                        "span_type": "llm",
                        "status": "ended",
                        "start_time": now,
                        "end_time": now + timedelta(milliseconds=100),
                    }
                ],
            },
        )

    db.rollback.assert_awaited_once()
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_ingest_trace_preserves_submitted_status_duration_and_metadata():
    """TraceService preserves trace/span status, end_time, duration_ms, and trace_metadata."""
    db = _make_mock_db()
    trace_id = str(uuid.uuid4())
    project_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    end = now + timedelta(milliseconds=420)

    insert_result = MagicMock()
    insert_result.scalar_one_or_none.return_value = trace_id
    db.execute = AsyncMock(return_value=insert_result)

    service = TraceService(db)
    persisted_mock = MagicMock()
    persisted_mock.trace_id = trace_id
    service.trace_repo.get_by_id_with_spans = AsyncMock(return_value=persisted_mock)

    result = await service.ingest_trace(
        project_id,
        {
            "trace_id": trace_id,
            "name": "preserved-trace",
            "status": "error",
            "environment": "staging",
            "start_time": now.isoformat(),
            "end_time": end.isoformat(),
            "duration_ms": 420.0,
            "metadata": {"session_id": "abc"},
            "spans": [
                {
                    "span_id": str(uuid.uuid4()),
                    "span_name": "failing-llm",
                    "span_type": "llm",
                    "status": "error",
                    "start_time": now.isoformat(),
                    "end_time": end.isoformat(),
                    "error_type": "TimeoutError",
                    "sanitized_error": "timed out",
                }
            ],
        },
    )

    assert result is persisted_mock
    db.commit.assert_awaited_once()

    # Check the SQL insert compiled values preserved trace_metadata, status, environment
    stmt = db.execute.call_args[0][0]
    compiled_params = stmt.compile().params
    assert compiled_params["status"] == TraceStatus.ERROR
    assert compiled_params["environment"] == Environment.STAGING
    assert compiled_params["duration_ms"] == 420.0
    assert compiled_params["metadata"] == {"session_id": "abc"}

    # Check added Span preserved status and computed duration
    added_spans = db.add_all.call_args[0][0]
    assert len(added_spans) == 1
    assert added_spans[0].status == TraceStatus.ERROR
    assert added_spans[0].duration_ms == pytest.approx(420.0)
