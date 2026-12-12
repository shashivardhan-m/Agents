"""Add composite index on traces (project_id, start_time) for explorer pagination."""

from alembic import op


revision = "003_explorer_indexes"
down_revision = "002_trace_payload_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "idx_traces_project_start_time",
        "traces",
        ["project_id", "start_time"],
    )


def downgrade() -> None:
    op.drop_index("idx_traces_project_start_time", table_name="traces")
