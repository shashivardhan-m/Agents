"""Phase 2: evaluation engine, datasets, experiments, prompts, guardrails, alerts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "006_phase2_evaluation"
down_revision = "005_phase1d_provenance"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB


def _json(name, nullable=True):
    return sa.Column(name, JSONB, nullable=nullable)


def _ts(name):
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "datasets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False, server_default="evaluation"),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("project_id", "name", name="uq_datasets_project_name"),
    )
    op.create_index("idx_datasets_project", "datasets", ["project_id"])

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.String(36),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="ready"),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("dataset_id", "version", name="uq_dataset_versions_dataset_version"),
    )
    op.create_index("idx_dataset_versions_dataset", "dataset_versions", ["dataset_id"])

    op.create_table(
        "dataset_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.String(36),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "version_id",
            sa.String(36),
            sa.ForeignKey("dataset_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(255), nullable=True),
        sa.Column("input_text", sa.Text(), nullable=True),
        sa.Column("expected_output", sa.Text(), nullable=True),
        sa.Column("actual_output", sa.Text(), nullable=True),
        sa.Column("context_text", sa.Text(), nullable=True),
        _json("contexts"),
        _json("tags"),
        _json("metadata"),
        _ts("created_at"),
    )
    op.create_index("idx_dataset_items_version", "dataset_items", ["version_id"])
    op.create_index("idx_dataset_items_dataset", "dataset_items", ["dataset_id"])

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column(
            "dataset_version_id",
            sa.String(36),
            sa.ForeignKey("dataset_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("trace_id", sa.String(36), nullable=True),
        sa.Column("experiment_id", sa.String(36), nullable=True),
        _json("evaluator_types", nullable=False),
        _json("config"),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("job_id", sa.String(36), nullable=True),
        _json("aggregate_metrics"),
        _json("summary"),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("sanitized_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
    )
    op.create_index("idx_eval_runs_project_status", "eval_runs", ["project_id", "status"])
    op.create_index("idx_eval_runs_project_created", "eval_runs", ["project_id", "created_at"])
    op.create_index("idx_eval_runs_trace", "eval_runs", ["trace_id"])

    op.create_table(
        "eval_results",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "eval_run_id",
            sa.String(36),
            sa.ForeignKey("eval_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dataset_item_id", sa.String(36), nullable=True),
        sa.Column("trace_id", sa.String(36), nullable=True),
        sa.Column("span_id", sa.String(36), nullable=True),
        sa.Column("evaluator_type", sa.String(64), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("verdict", sa.String(32), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        _json("evidence"),
        _json("metrics"),
        _ts("created_at"),
    )
    op.create_index("idx_eval_results_run", "eval_results", ["eval_run_id"])
    op.create_index(
        "idx_eval_results_project_type", "eval_results", ["project_id", "evaluator_type"]
    )
    op.create_index("idx_eval_results_trace", "eval_results", ["trace_id"])

    op.create_table(
        "claim_assessments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "eval_run_id",
            sa.String(36),
            sa.ForeignKey("eval_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("eval_result_id", sa.String(36), nullable=True),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dataset_item_id", sa.String(36), nullable=True),
        sa.Column("trace_id", sa.String(36), nullable=True),
        sa.Column("claim_text", sa.Text(), nullable=False),
        sa.Column("claim_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("support_status", sa.String(32), nullable=False),
        sa.Column("support_score", sa.Float(), nullable=True),
        sa.Column("nli_label", sa.String(32), nullable=True),
        _json("nli_scores"),
        _json("evidence_texts"),
        sa.Column("rationale", sa.Text(), nullable=True),
        _ts("created_at"),
    )
    op.create_index("idx_claim_assessments_run", "claim_assessments", ["eval_run_id"])
    op.create_index("idx_claim_assessments_project", "claim_assessments", ["project_id"])

    op.create_table(
        "prompt_templates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("project_id", "name", name="uq_prompts_project_name"),
    )
    op.create_index("idx_prompts_project", "prompt_templates", ["project_id"])

    op.create_table(
        "prompt_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "prompt_id",
            sa.String(36),
            sa.ForeignKey("prompt_templates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("template_text", sa.Text(), nullable=False),
        _json("variables"),
        _json("model_params"),
        sa.Column("changelog", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("prompt_id", "version", name="uq_prompt_versions_prompt_version"),
    )
    op.create_index("idx_prompt_versions_prompt", "prompt_versions", ["prompt_id"])

    op.create_table(
        "experiments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("experiment_type", sa.String(64), nullable=False, server_default="prompt"),
        sa.Column("prompt_version_id", sa.String(36), nullable=True),
        sa.Column("dataset_version_id", sa.String(36), nullable=True),
        sa.Column("baseline_experiment_run_id", sa.String(36), nullable=True),
        _json("config"),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("idx_experiments_project", "experiments", ["project_id"])

    op.create_table(
        "experiment_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("eval_run_id", sa.String(36), nullable=True),
        sa.Column("dataset_version_id", sa.String(36), nullable=True),
        sa.Column("variant_name", sa.String(255), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("prompt_version_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        _json("metrics"),
        _json("comparison"),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("idx_experiment_runs_experiment", "experiment_runs", ["experiment_id"])

    op.create_table(
        "regression_comparisons",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("baseline_eval_run_id", sa.String(36), nullable=False),
        sa.Column("candidate_eval_run_id", sa.String(36), nullable=False),
        sa.Column("baseline_experiment_run_id", sa.String(36), nullable=True),
        sa.Column("candidate_experiment_run_id", sa.String(36), nullable=True),
        sa.Column("verdict", sa.String(32), nullable=False),
        _json("delta_metrics"),
        _json("regressions"),
        _json("improvements"),
        _json("thresholds"),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
    )
    op.create_index("idx_regression_project", "regression_comparisons", ["project_id"])

    op.create_table(
        "guardrail_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False, server_default="block"),
        sa.Column("severity", sa.String(32), nullable=False, server_default="high"),
        _json("config"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("idx_guardrail_rules_project", "guardrail_rules", ["project_id"])

    op.create_table(
        "guardrail_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rule_id", sa.String(36), nullable=True),
        sa.Column("trace_id", sa.String(36), nullable=True),
        sa.Column("action_taken", sa.String(32), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("input_hash", sa.String(64), nullable=True),
        _json("matched_patterns"),
        sa.Column("redacted_text", sa.Text(), nullable=True),
        _json("details"),
        _ts("created_at"),
    )
    op.create_index("idx_guardrail_decisions_project", "guardrail_decisions", ["project_id"])
    op.create_index(
        "idx_guardrail_decisions_created", "guardrail_decisions", ["project_id", "created_at"]
    )

    op.create_table(
        "alert_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("metric", sa.String(64), nullable=False),
        sa.Column("operator", sa.String(16), nullable=False, server_default="lt"),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("severity", sa.String(32), nullable=False, server_default="high"),
        _json("channels"),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("idx_alert_rules_project", "alert_rules", ["project_id"])

    op.create_table(
        "alert_incidents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "alert_rule_id",
            sa.String(36),
            sa.ForeignKey("alert_rules.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column(
            "project_id",
            sa.String(36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default="firing"),
        sa.Column("metric_value", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("severity", sa.String(32), nullable=False, server_default="high"),
        _json("payload"),
        _ts("fired_at"),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acked_by", sa.String(36), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
    )
    op.create_index(
        "idx_alert_incidents_project_status", "alert_incidents", ["project_id", "status"]
    )
    op.create_index(
        "idx_alert_incidents_rule_fired", "alert_incidents", ["alert_rule_id", "fired_at"]
    )


def downgrade() -> None:
    for t in [
        "alert_incidents",
        "alert_rules",
        "guardrail_decisions",
        "guardrail_rules",
        "regression_comparisons",
        "experiment_runs",
        "experiments",
        "prompt_versions",
        "prompt_templates",
        "claim_assessments",
        "eval_results",
        "eval_runs",
        "dataset_items",
        "dataset_versions",
        "datasets",
    ]:
        op.drop_table(t)
