"""0124: workflow notification subscriptions + deliveries (ADR-0356).

Revision ID: 0124_notification_subscriptions_deliveries
Revises: 0123_python_workbench_v2
Create Date: 2026-12-19

Two additive tables for the workflow notification outbound channel:

- ``workflow_notification_subscriptions`` — project-scoped subscription
  rules (workflow/event-type/severity/channel matrix); secret stored as
  SHA-256 digest only (plaintext returned once at creation — same
  discipline as inbound hooks, 0115); handshake gate states.
- ``workflow_notification_deliveries`` — append-only delivery ledger whose
  unique ``(subscription_id, notification_id, chain_seq)`` constraint IS
  the idempotency anchor: fanout always writes ``chain_seq=0`` (same event
  is auto-delivered to the same subscription at most once) while manual
  redelivery appends a new chain row, preserving prior-chain audit;
  ``superseded`` is the terminal state for rows replaced by a redelivery
  chain. Retry state machine driven by the celery countdown chain.

Pure ``op.create_table`` DDL (0110/0115 idempotent template): safe on
every dialect, no ALTER TABLE, no dialect branch. ``_table_exists``
guards make the migration re-runnable next to ``create_all`` dev/test
databases. Boolean columns use ``sa.true()/sa.false()`` server defaults
— never integer literals (0118 lesson).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0124_notification_subscriptions_deliveries"
down_revision: Union[str, Sequence[str], None] = "0123_python_workbench_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("workflow_notification_subscriptions"):
        op.create_table(
            "workflow_notification_subscriptions",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("workflow_id", sa.String(255), nullable=True),
            sa.Column("event_types", sa.JSON(), nullable=True),
            sa.Column("severities", sa.JSON(), nullable=True),
            sa.Column("channel", sa.String(16), nullable=False, server_default="webhook"),
            sa.Column("target_url", sa.String(2048), nullable=False, server_default=""),
            sa.Column("secret_digest", sa.String(64), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("handshake_state", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("handshake_attempted_at", sa.DateTime(), nullable=True),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "channel IN ('webhook', 'email_digest')",
                name="ck_wfnotifsub_channel",
            ),
            sa.CheckConstraint(
                "handshake_state IN ('pending', 'verified', 'failed')",
                name="ck_wfnotifsub_handshake_state",
            ),
        )
        op.create_index(
            "idx_wfnotifsub_project", "workflow_notification_subscriptions",
            ["project_id", "enabled"],
        )

    if not _table_exists("workflow_notification_deliveries"):
        op.create_table(
            "workflow_notification_deliveries",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column(
                "subscription_id",
                sa.String(255),
                sa.ForeignKey(
                    "workflow_notification_subscriptions.id", ondelete="CASCADE",
                ),
                nullable=False,
            ),
            sa.Column("notification_id", sa.String(255), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("chain_seq", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            sa.Column("last_reason_code", sa.String(32), nullable=True),
            sa.Column("last_http_status", sa.Integer(), nullable=True),
            sa.Column("last_error", sa.String(500), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
            sa.Column("delivered_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "status IN ('pending', 'delivering', 'success', 'retrying', 'failed', 'superseded')",
                name="ck_wfnotifdel_status",
            ),
        )
        op.create_index(
            "uq_wfnotifdel_sub_notification", "workflow_notification_deliveries",
            ["subscription_id", "notification_id", "chain_seq"], unique=True,
        )
        op.create_index(
            "idx_wfnotifdel_status_next", "workflow_notification_deliveries",
            ["status", "next_attempt_at"],
        )
        op.create_index(
            "idx_wfnotifdel_project", "workflow_notification_deliveries",
            ["project_id", "created_at"],
        )


def downgrade() -> None:
    if _table_exists("workflow_notification_deliveries"):
        op.drop_index("idx_wfnotifdel_project", table_name="workflow_notification_deliveries")
        op.drop_index("idx_wfnotifdel_status_next", table_name="workflow_notification_deliveries")
        op.drop_index("uq_wfnotifdel_sub_notification", table_name="workflow_notification_deliveries")
        op.drop_table("workflow_notification_deliveries")
    if _table_exists("workflow_notification_subscriptions"):
        op.drop_index("idx_wfnotifsub_project", table_name="workflow_notification_subscriptions")
        op.drop_table("workflow_notification_subscriptions")
