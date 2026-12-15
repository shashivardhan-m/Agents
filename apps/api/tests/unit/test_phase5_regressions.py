"""Phase 5 regression tests for defects discovered during browser and runtime validation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.models import DatasetItem
from app.schemas import DatasetItemResponse


def test_arp_p5_001_dataset_item_response_reads_item_metadata_not_sqlalchemy_metadata():
    """DatasetItemResponse.model_validate must read item_metadata instead of Base.metadata."""
    item = DatasetItem(
        id=str(uuid.uuid4()),
        dataset_id=str(uuid.uuid4()),
        version_id=str(uuid.uuid4()),
        external_id="ex-1",
        input_text="What is 2+2?",
        expected_output="4",
        actual_output="4",
        context_text="2+2 equals 4.",
        item_metadata={"source": "regression_test"},
        created_at=datetime.now(UTC),
    )
    validated = DatasetItemResponse.model_validate(item)
    assert validated.metadata == {"source": "regression_test"}
    assert validated.model_dump()["metadata"] == {"source": "regression_test"}
