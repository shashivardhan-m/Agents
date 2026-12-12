"""Add Phase 1D trace provenance and real LLM execution/streaming span columns."""

from alembic import op
import sqlalchemy as sa

revision = "005_phase1d_provenance"
down_revision = "004_phase1c_ops_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "traces",
        sa.Column(
            "provenance",
            sa.String(length=32),
            nullable=False,
            server_default="user_submitted",
        ),
    )
    op.create_index("idx_traces_project_provenance", "traces", ["project_id", "provenance"])

    op.add_column("spans", sa.Column("time_to_first_token_ms", sa.Float(), nullable=True))
    op.add_column("spans", sa.Column("is_streaming", sa.Boolean(), nullable=True))
    op.add_column("spans", sa.Column("finish_reason", sa.String(length=64), nullable=True))
    op.add_column("spans", sa.Column("provider_request_id", sa.String(length=128), nullable=True))
    op.add_column("spans", sa.Column("usage_source", sa.String(length=32), nullable=True))
    op.add_column("spans", sa.Column("pricing_version", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("spans", "pricing_version")
    op.drop_column("spans", "usage_source")
    op.drop_column("spans", "provider_request_id")
    op.drop_column("spans", "finish_reason")
    op.drop_column("spans", "is_streaming")
    op.drop_column("spans", "time_to_first_token_ms")

    op.drop_index("idx_traces_project_provenance", table_name="traces")
    op.drop_column("traces", "provenance")
