"""0115: workflow schedules + webhook hooks/deliveries (ADR-0331).

Revision ID: 0115_workflow_schedules_hooks_deliveries
Revises: 0114_workflow_package_project_scope
Create Date: 2026-12-06

Three additive tables for the workflow "when / who triggered / how it ran"
capability set:

- ``workflow_schedules`` — cron/interval + timezone + misfire policy rows
  polled by the schedule tick (FOR UPDATE SKIP LOCKED claim);
- ``workflow_webhook_hooks`` — HMAC trigger hooks; token/secret stored as
  SHA-256 digests only (plaintext returned once at creation);
- ``workflow_webhook_deliveries`` — delivery ledger whose unique
  ``delivery_id`` constraint IS the replay defense.

Pure ``op.create_table`` DDL (0110 idempotent template): safe on every
dialect, no ALTER TABLE, no dialect branch. ``_table_exists`` guards make
the migration re-runnable next to ``create_all`` dev/test databases.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0115_workflow_schedules_hooks_deliveries"
down_revision: Union[str, Sequence[str], None] = "0114_workflow_package_project_scope"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("workflow_schedules"):
        op.create_table(
            "workflow_schedules",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column(
                "workflow_id",
                sa.String(255),
                sa.ForeignKey("workflows.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("expr", sa.String(255), nullable=False),
            sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
            sa.Column("misfire", sa.String(16), nullable=False, server_default="skip"),
            sa.Column("inputs_json", sa.JSON(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("next_run_at", sa.DateTime(), nullable=True),
            sa.Column("last_run_at", sa.DateTime(), nullable=True),
            sa.Column("last_run_id", sa.String(255), nullable=True),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "kind IN ('cron', 'interval')", name="ck_workflow_schedule_kind",
            ),
            sa.CheckConstraint(
                "misfire IN ('skip', 'run_once')", name="ck_workflow_schedule_misfire",
            ),
        )
        op.create_index(
            "idx_workflow_schedule_due", "workflow_schedules",
            ["enabled", "next_run_at"],
        )
        op.create_index(
            "idx_workflow_schedule_workflow", "workflow_schedules", ["workflow_id"],
        )

    if not _table_exists("workflow_webhook_hooks"):
        op.create_table(
            "workflow_webhook_hooks",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column(
                "workflow_id",
                sa.String(255),
                sa.ForeignKey("workflows.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token_sha256", sa.String(64), nullable=False),
            sa.Column("secret_sha256", sa.String(64), nullable=False),
            sa.Column("algo", sa.String(32), nullable=False, server_default="hmac-sha256"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index(
            "uq_workflow_webhook_hook_token", "workflow_webhook_hooks",
            ["token_sha256"], unique=True,
        )
        op.create_index(
            "idx_workflow_webhook_hook_workflow", "workflow_webhook_hooks",
            ["workflow_id"],
        )

    if not _table_exists("workflow_webhook_deliveries"):
        op.create_table(
            "workflow_webhook_deliveries",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("delivery_id", sa.String(255), nullable=False),
            sa.Column(
                "hook_id",
                sa.String(255),
                sa.ForeignKey("workflow_webhook_hooks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("received_at", sa.DateTime(), nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="accepted"),
            sa.Column("run_id", sa.String(255), nullable=True),
            sa.Column("detail", sa.String(255), nullable=True),
            sa.Column("sig_sha256", sa.String(64), nullable=False, server_default=""),
        )
        op.create_index(
            "uq_workflow_webhook_delivery_id", "workflow_webhook_deliveries",
            ["delivery_id"], unique=True,
        )
        op.create_index(
            "uq_workflow_webhook_delivery_sig", "workflow_webhook_deliveries",
            ["hook_id", "sig_sha256"], unique=True,
        )
        op.create_index(
            "idx_workflow_webhook_delivery_hook", "workflow_webhook_deliveries",
            ["hook_id"],
        )


def downgrade() -> None:
    if _table_exists("workflow_webhook_deliveries"):
        op.drop_index("idx_workflow_webhook_delivery_hook", table_name="workflow_webhook_deliveries")
        op.drop_index("uq_workflow_webhook_delivery_sig", table_name="workflow_webhook_deliveries")
        op.drop_index("uq_workflow_webhook_delivery_id", table_name="workflow_webhook_deliveries")
        op.drop_table("workflow_webhook_deliveries")
    if _table_exists("workflow_webhook_hooks"):
        op.drop_index("idx_workflow_webhook_hook_workflow", table_name="workflow_webhook_hooks")
        op.drop_index("uq_workflow_webhook_hook_token", table_name="workflow_webhook_hooks")
        op.drop_table("workflow_webhook_hooks")
    if _table_exists("workflow_schedules"):
        op.drop_index("idx_workflow_schedule_workflow", table_name="workflow_schedules")
        op.drop_index("idx_workflow_schedule_due", table_name="workflow_schedules")
        op.drop_table("workflow_schedules")
