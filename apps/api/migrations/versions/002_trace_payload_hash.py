"""Add payload_hash to traces for deterministic conflict detection."""

from alembic import op
import sqlalchemy as sa


revision = "002_trace_payload_hash"
down_revision = "initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add payload_hash column to traces."""
    op.add_column("traces", sa.Column("payload_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    """Remove payload_hash column from traces."""
    op.drop_column("traces", "payload_hash")
