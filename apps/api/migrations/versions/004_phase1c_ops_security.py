"""Add Phase 1C sessions, durable jobs, transactional outbox, operational summaries, and audit columns."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "004_phase1c_ops_security"
down_revision = "003_explorer_indexes"
branch_labels = None
depends_on = None

jobstatus_enum = postgresql.ENUM(
    "pending",
    "dispatched",
    "running",
    "retry_scheduled",
    "succeeded",
    "failed",
    "dead_lettered",
    "cancelled",
    name="jobstatus",
    create_type=False,
)
outboxstatus_enum = postgresql.ENUM(
    "pending",
    "dispatched",
    "failed",
    name="outboxstatus",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    jobstatus_enum.create(bind, checkfirst=True)
    outboxstatus_enum.create(bind, checkfirst=True)

    # Extend audit_logs
    op.alter_column("audit_logs", "org_id", existing_type=sa.String(36), nullable=True)
    op.add_column("audit_logs", sa.Column("project_id", sa.String(36), nullable=True))
    op.add_column(
        "audit_logs",
        sa.Column("actor_type", sa.String(32), nullable=False, server_default="user"),
    )
    op.add_column(
        "audit_logs",
        sa.Column("outcome", sa.String(32), nullable=False, server_default="success"),
    )
    op.add_column("audit_logs", sa.Column("request_id", sa.String(64), nullable=True))
    op.create_index("idx_audit_logs_org_timestamp", "audit_logs", ["org_id", "timestamp"])
    op.create_index("idx_audit_logs_project_id", "audit_logs", ["project_id"])
    op.create_index("idx_audit_logs_action", "audit_logs", ["action"])

    # user_sessions
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), nullable=False),
        sa.Column("token_family_id", sa.String(36), nullable=False),
        sa.Column("refresh_token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("previous_refresh_token_hash", sa.String(64), nullable=True),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(100), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("idx_user_sessions_family_id", "user_sessions", ["token_family_id"])
    op.create_index("idx_user_sessions_expires_at", "user_sessions", ["expires_at"])
    op.create_index("idx_user_sessions_prev_hash", "user_sessions", ["previous_refresh_token_hash"])

    # background_jobs
    op.create_table(
        "background_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("trace_id", sa.String(36), nullable=True),
        sa.Column("job_type", sa.String(64), nullable=False),
        sa.Column("status", jobstatus_enum, nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(128), nullable=True),
        sa.Column("last_error_code", sa.String(64), nullable=True),
        sa.Column("sanitized_error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("metadata", postgresql.JSONB, nullable=True),
        sa.Column("result_summary", postgresql.JSONB, nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.trace_id"], ondelete="SET NULL"),
    )
    op.create_index(
        "idx_bg_jobs_project_status_created",
        "background_jobs",
        ["project_id", "status", "created_at"],
    )
    op.create_index("idx_bg_jobs_status_available", "background_jobs", ["status", "available_at"])
    op.create_index("idx_bg_jobs_lease_expires", "background_jobs", ["lease_expires_at"])
    op.create_index("idx_bg_jobs_trace_id", "background_jobs", ["trace_id"])

    # outbox_events
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), nullable=False, unique=True),
        sa.Column("task_name", sa.String(128), nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("status", outboxstatus_enum, nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_by", sa.String(128), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["job_id"], ["background_jobs.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_outbox_status_next_attempt", "outbox_events", ["status", "next_attempt_at"])
    op.create_index("idx_outbox_claimed_at", "outbox_events", ["claimed_at"])

    # job_attempts
    op.create_table(
        "job_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("sanitized_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["background_jobs.id"], ondelete="CASCADE"),
    )
    op.create_index("idx_job_attempts_job_id", "job_attempts", ["job_id"])

    # trace_processing_summaries
    op.create_table(
        "trace_processing_summaries",
        sa.Column("trace_id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("processing_status", sa.String(32), nullable=False),
        sa.Column("span_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_span_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("computed_duration_ms", sa.Float(), nullable=True),
        sa.Column("models", postgresql.JSONB, nullable=True),
        sa.Column("providers", postgresql.JSONB, nullable=True),
        sa.Column("source_job_id", sa.String(36), nullable=True),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["trace_id"], ["traces.trace_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "idx_trace_proc_summaries_project", "trace_processing_summaries", ["project_id"]
    )

    # project_operational_summaries
    op.create_table(
        "project_operational_summaries",
        sa.Column("project_id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("processed_trace_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_trace_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dead_letter_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("trace_retention_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("audit_retention_days", sa.Integer(), nullable=False, server_default="365"),
        sa.Column("last_processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("project_operational_summaries")
    op.drop_index("idx_trace_proc_summaries_project", table_name="trace_processing_summaries")
    op.drop_table("trace_processing_summaries")
    op.drop_index("idx_job_attempts_job_id", table_name="job_attempts")
    op.drop_table("job_attempts")
    op.drop_index("idx_outbox_claimed_at", table_name="outbox_events")
    op.drop_index("idx_outbox_status_next_attempt", table_name="outbox_events")
    op.drop_table("outbox_events")
    op.drop_index("idx_bg_jobs_trace_id", table_name="background_jobs")
    op.drop_index("idx_bg_jobs_lease_expires", table_name="background_jobs")
    op.drop_index("idx_bg_jobs_status_available", table_name="background_jobs")
    op.drop_index("idx_bg_jobs_project_status_created", table_name="background_jobs")
    op.drop_table("background_jobs")
    op.drop_index("idx_user_sessions_prev_hash", table_name="user_sessions")
    op.drop_index("idx_user_sessions_expires_at", table_name="user_sessions")
    op.drop_index("idx_user_sessions_family_id", table_name="user_sessions")
    op.drop_index("idx_user_sessions_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")

    op.drop_index("idx_audit_logs_action", table_name="audit_logs")
    op.drop_index("idx_audit_logs_project_id", table_name="audit_logs")
    op.drop_index("idx_audit_logs_org_timestamp", table_name="audit_logs")
    op.drop_column("audit_logs", "request_id")
    op.drop_column("audit_logs", "outcome")
    op.drop_column("audit_logs", "actor_type")
    op.drop_column("audit_logs", "project_id")
    op.alter_column("audit_logs", "org_id", existing_type=sa.String(36), nullable=False)

    bind = op.get_bind()
    outboxstatus_enum.drop(bind, checkfirst=True)
    jobstatus_enum.drop(bind, checkfirst=True)
