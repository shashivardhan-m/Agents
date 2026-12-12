"""Initial database schema for Agent Reliability Platform."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "initial"
down_revision = None
branch_labels = None
depends_on = None

accountstatus_enum = postgresql.ENUM("active", "suspended", "deleted", name="accountstatus", create_type=False)
role_enum = postgresql.ENUM("owner", "admin", "developer", "viewer", name="role", create_type=False)
membershipstatus_enum = postgresql.ENUM("active", "pending", "inactive", name="membershipstatus", create_type=False)
environment_enum = postgresql.ENUM("development", "staging", "production", name="environment", create_type=False)
tracestatus_enum = postgresql.ENUM("created", "started", "ended", "error", name="tracestatus", create_type=False)
spantype_enum = postgresql.ENUM("llm", "agent", "tool", "retrieval", "embedding", "chain", "custom", name="spantype", create_type=False)


def upgrade() -> None:
    """Create initial database schema."""
    op.execute('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"')

    bind = op.get_bind()
    accountstatus_enum.create(bind, checkfirst=True)
    role_enum.create(bind, checkfirst=True)
    membershipstatus_enum.create(bind, checkfirst=True)
    environment_enum.create(bind, checkfirst=True)
    tracestatus_enum.create(bind, checkfirst=True)
    spantype_enum.create(bind, checkfirst=True)

    # Users table
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("hashed_password", sa.Text, nullable=True),
        sa.Column("auth_provider", sa.String(50), nullable=True, comment="oauth2, password, etc"),
        sa.Column("auth_id", sa.String(255), nullable=True, comment="OAuth subject or external ID"),
        sa.Column(
            "status",
            accountstatus_enum,
            nullable=False,
            server_default="active",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), onupdate=sa.text("NOW()"), nullable=False),
    )

    # Organizations table
    op.create_table(
        "organizations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )

    # Organization memberships table (many-to-many)
    op.create_table(
        "organization_memberships",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), primary_key=True),
        sa.Column(
            "role",
            role_enum,
            nullable=False,
            server_default="developer",
        ),
        sa.Column(
            "status",
            membershipstatus_enum,
            nullable=False,
            server_default="active",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
    )

    # Projects table
    op.create_table(
        "projects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column(
            "environment",
            environment_enum,
            nullable=False,
            server_default="development",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), onupdate=sa.text("NOW()"), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_projects_org_id", "projects", ["org_id"])

    # API keys table
    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("key_prefix", sa.String(8), nullable=False),
        sa.Column("key_hash", sa.Text, nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_api_keys_project_id", "api_keys", ["project_id"])
    op.create_index("idx_api_keys_prefix", "api_keys", ["key_prefix"])
    op.create_index("idx_api_keys_expires", "api_keys", ["expires_at"])

    # Traces table
    op.create_table(
        "traces",
        sa.Column("trace_id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column(
            "status",
            tracestatus_enum,
            nullable=False,
            server_default="created",
        ),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Float, nullable=True),
        sa.Column(
            "environment",
            environment_enum,
            nullable=False,
        ),
        sa.Column("metadata", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_traces_project_id", "traces", ["project_id"])
    op.create_index("idx_traces_status", "traces", ["status"])
    op.create_index("idx_traces_start_time", "traces", ["start_time"])
    op.create_index("idx_traces_created_at", "traces", ["created_at"])

    # Spans table
    op.create_table(
        "spans",
        sa.Column("span_id", sa.String(36), primary_key=True),
        sa.Column("trace_id", sa.String(36), nullable=False),
        sa.Column("parent_span_id", sa.String(36), nullable=True),
        sa.Column("span_name", sa.String(255), nullable=False),
        sa.Column(
            "span_type",
            spantype_enum,
            nullable=False,
        ),
        sa.Column(
            "status",
            tracestatus_enum,
            nullable=False,
            server_default="created",
        ),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Float, nullable=True),
        sa.Column("provider", sa.String(100), nullable=True),
        sa.Column("model", sa.String(100), nullable=True),
        sa.Column("input_tokens", sa.Integer, nullable=True),
        sa.Column("output_tokens", sa.Integer, nullable=True),
        sa.Column("total_tokens", sa.Integer, nullable=True),
        sa.Column("estimated_cost", sa.Float, nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("error_type", sa.String(255), nullable=True),
        sa.Column("sanitized_error", sa.Text, nullable=True),
        sa.Column("attributes", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("idx_spans_trace_id", "spans", ["trace_id"])
    op.create_index("idx_spans_parent_span_id", "spans", ["parent_span_id"])
    op.create_index("idx_spans_span_type", "spans", ["span_type"])
    op.create_index("idx_spans_provider", "spans", ["provider"])
    op.create_index("idx_spans_model", "spans", ["model"])

    # Events table
    op.create_table(
        "events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("span_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attributes", postgresql.JSONB, nullable=True),
        sa.ForeignKeyConstraint(["span_id"], ["spans.span_id"], ondelete="CASCADE"),
    )
    op.create_index("idx_events_span_id", "events", ["span_id"])

    # Audit logs table
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("resource_type", sa.String(100), nullable=False),
        sa.Column("resource_id", sa.String(36), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("sanitized_metadata", postgresql.JSONB, nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index("idx_audit_logs_org_id", "audit_logs", ["org_id"])

    # Add foreign key from spans to traces
    op.create_foreign_key("fk_spans_trace_id", "spans", "traces", ["trace_id"], ["trace_id"], ondelete="CASCADE")


def downgrade() -> None:
    """Drop all tables in reverse order."""
    op.drop_table("audit_logs")
    op.drop_table("events")
    op.drop_table("spans")
    op.drop_table("traces")
    op.drop_table("api_keys")
    op.drop_table("projects")
    op.drop_table("organization_memberships")
    op.drop_table("organizations")
    op.drop_table("users")

    bind = op.get_bind()
    spantype_enum.drop(bind, checkfirst=True)
    tracestatus_enum.drop(bind, checkfirst=True)
    environment_enum.drop(bind, checkfirst=True)
    membershipstatus_enum.drop(bind, checkfirst=True)
    role_enum.drop(bind, checkfirst=True)
    accountstatus_enum.drop(bind, checkfirst=True)