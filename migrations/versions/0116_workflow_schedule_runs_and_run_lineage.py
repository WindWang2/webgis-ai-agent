"""0116: workflow schedule execution history + run lineage + webhook rotation grace (ADR-0334).

Revision ID: 0116_workflow_schedule_runs_run_lineage
Revises: 0115_workflow_schedules_hooks_deliveries
Create Date: 2026-12-08

Additive schema for the workflow runtime v3 capability set:

- ``workflow_schedule_runs`` — per-trigger execution ledger; its unique
  ``(schedule_id, slot)`` constraint doubles as the durable dispatch
  idempotency lock (slot = the claimed due occurrence);
- ``workflow_runs.parent_run_id`` / ``workflow_runs.resume_from_node`` —
  plain lineage pointers (no FK, same convention as durable_job_id);
- ``workflow_webhook_hooks.grace_secret_sha256`` / ``.grace_until`` —
  secret-rotation grace window (old digest accepted until the deadline).

Pure create_table/add_column DDL (0110 idempotent template): safe on every
dialect, no dialect branch; ``_table_exists`` / ``_column_exists`` guards
make the migration re-runnable next to ``create_all`` dev/test databases.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0116_workflow_schedule_runs_run_lineage"
down_revision: Union[str, Sequence[str], None] = "0115_workflow_schedules_hooks_deliveries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _index_exists(name: str, table: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if not _table_exists("workflow_schedule_runs"):
        op.create_table(
            "workflow_schedule_runs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "schedule_id",
                sa.String(255),
                sa.ForeignKey("workflow_schedules.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("slot", sa.String(64), nullable=False),
            sa.Column("run_id", sa.String(255), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("triggered_at", sa.DateTime(), nullable=False),
            sa.Column("error_code", sa.String(64), nullable=True),
            sa.CheckConstraint(
                "status IN ('pending', 'triggered', 'failed', 'skipped')",
                name="ck_workflow_schedule_run_status",
            ),
        )
        op.create_index(
            "uq_workflow_schedule_run_slot", "workflow_schedule_runs",
            ["schedule_id", "slot"], unique=True,
        )
        op.create_index(
            "idx_workflow_schedule_run_history", "workflow_schedule_runs",
            ["schedule_id", "triggered_at"],
        )

    if not _column_exists("workflow_runs", "parent_run_id"):
        op.add_column("workflow_runs", sa.Column("parent_run_id", sa.String(255), nullable=True))
    if not _column_exists("workflow_runs", "resume_from_node"):
        op.add_column("workflow_runs", sa.Column("resume_from_node", sa.String(128), nullable=True))
    if not _index_exists("idx_workflow_run_parent", "workflow_runs"):
        op.create_index("idx_workflow_run_parent", "workflow_runs", ["parent_run_id"])
    # ADR-0334 WP4 续跑幂等（review P1-3）：部分唯一索引——同
    # (parent, from_node) 至多一个非 failed/cancelled 子 run（DB 级守卫
    # 关闭 check-then-act 并发窗口；failed/cancelled 不占键位）。
    if not _index_exists("uq_workflow_run_resume_child", "workflow_runs"):
        op.create_index(
            "uq_workflow_run_resume_child", "workflow_runs",
            ["parent_run_id", "resume_from_node"], unique=True,
            sqlite_where=sa.text(
                "resume_from_node IS NOT NULL "
                "AND status NOT IN ('failed', 'cancelled')"
            ),
            postgresql_where=sa.text(
                "resume_from_node IS NOT NULL "
                "AND status NOT IN ('failed', 'cancelled')"
            ),
        )

    if not _column_exists("workflow_webhook_hooks", "grace_secret_sha256"):
        op.add_column(
            "workflow_webhook_hooks",
            sa.Column("grace_secret_sha256", sa.String(64), nullable=True),
        )
    if not _column_exists("workflow_webhook_hooks", "grace_until"):
        op.add_column(
            "workflow_webhook_hooks",
            sa.Column("grace_until", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    if _column_exists("workflow_webhook_hooks", "grace_until"):
        op.drop_column("workflow_webhook_hooks", "grace_until")
    if _column_exists("workflow_webhook_hooks", "grace_secret_sha256"):
        op.drop_column("workflow_webhook_hooks", "grace_secret_sha256")
    if _index_exists("uq_workflow_run_resume_child", "workflow_runs"):
        op.drop_index("uq_workflow_run_resume_child", table_name="workflow_runs")
    if _index_exists("idx_workflow_run_parent", "workflow_runs"):
        op.drop_index("idx_workflow_run_parent", table_name="workflow_runs")
    if _column_exists("workflow_runs", "resume_from_node"):
        op.drop_column("workflow_runs", "resume_from_node")
    if _column_exists("workflow_runs", "parent_run_id"):
        op.drop_column("workflow_runs", "parent_run_id")
    if _table_exists("workflow_schedule_runs"):
        op.drop_index("idx_workflow_schedule_run_history", table_name="workflow_schedule_runs")
        op.drop_index("uq_workflow_schedule_run_slot", table_name="workflow_schedule_runs")
        op.drop_table("workflow_schedule_runs")
