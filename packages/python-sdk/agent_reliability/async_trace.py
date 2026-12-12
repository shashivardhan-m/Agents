"""Async trace context helper built on ContextVar-isolated Trace."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from agent_reliability.trace import Trace


class AsyncTraceContext(Trace):
    """Async trace context manager delegating to ContextVar-safe Trace."""

    def __init__(
        self,
        client,
        name: str,
        environment: str = "development",
        metadata: dict[str, Any] | None = None,
    ):
        super().__init__(
            client=client,
            trace_id=str(uuid.uuid4()),
            name=name,
            start_time=datetime.now(timezone.utc),
            environment=environment,
            metadata=metadata,
        )
