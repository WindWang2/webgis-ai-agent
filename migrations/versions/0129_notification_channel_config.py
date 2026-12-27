"""0129: 通知渠道扩展 — channel_config 配置列 + 渠道词表扩充（ADR-0361）。

Revision ID: 0129_notification_channel_config
Revises: 0128_notification_delivery_self_heal

additive 幂等 DDL（0128 同款守卫，可在 create_all 开发库上重复执行）；
两方言（SQLite/PostgreSQL）等价；无数据回填。

- ``workflow_notification_subscriptions.channel_config``：可空 JSON 列，
  各渠道私有配置（email_digest：recipients/cadence/subject_prefix；
  IM 渠道本波无必需键，列位预留）。可空 = webhook 既有行零变化。
- ``ck_wfnotifsub_channel``：渠道词表扩为
  webhook / email_digest / dingtalk / feishu / wecom。
  SQLite 走 batch_alter_table（表重建，a1b2c3d4e5f6 同款）；PostgreSQL
  直 ALTER。替换前先查旧约束是否存在（幂等）。
  Boolean 列纪律不涉及（本迁移无 Boolean 列）。
"""
from typing import Sequence, Union

from alembic import op, context
import sqlalchemy as sa

revision: str = "0129_notification_channel_config"
down_revision: Union[str, Sequence[str], None] = "0128_notification_delivery_self_heal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: 渠道词表（模型 SUBSCRIPTION_CHANNELS 同一真值）。
_CHANNEL_CHECK_SQL = (
    "channel IN ('webhook', 'email_digest', 'dingtalk', 'feishu', 'wecom')"
)


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _constraint_exists(table: str, name: str) -> bool:
    return name in {
        c["name"] for c in sa.inspect(op.get_bind()).get_unique_constraints(table)
    } | {
        c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(table)
    }


def _is_sqlite() -> bool:
    return context.get_context().dialect.name == "sqlite"


def upgrade() -> None:
    if _table_exists("workflow_notification_subscriptions"):
        if not _column_exists("workflow_notification_subscriptions", "channel_config"):
            op.add_column(
                "workflow_notification_subscriptions",
                sa.Column("channel_config", sa.JSON(), nullable=True))
        if _constraint_exists(
                "workflow_notification_subscriptions", "ck_wfnotifsub_channel"):
            if _is_sqlite():
                with op.batch_alter_table(
                        "workflow_notification_subscriptions") as batch_op:
                    batch_op.drop_constraint(
                        "ck_wfnotifsub_channel", type_="check")
                    batch_op.create_check_constraint(
                        "ck_wfnotifsub_channel", _CHANNEL_CHECK_SQL)
            else:
                op.drop_constraint(
                    "ck_wfnotifsub_channel", "workflow_notification_subscriptions",
                    type_="check")
                op.create_check_constraint(
                    "ck_wfnotifsub_channel", "workflow_notification_subscriptions",
                    _CHANNEL_CHECK_SQL)


def downgrade() -> None:
    if _table_exists("workflow_notification_subscriptions"):
        # Old CHECK cannot represent IM channel rows. Refuse before any DDL,
        # rather than leaving a partially rebuilt SQLite schema.
        if _column_exists("workflow_notification_subscriptions", "channel"):
            bind = op.get_bind()
            incompatible = bind.execute(sa.text(
                "SELECT 1 FROM workflow_notification_subscriptions "
                "WHERE channel NOT IN ('webhook', 'email_digest') LIMIT 1"
            )).first()
            if incompatible is not None:
                raise RuntimeError(
                    "0129 downgrade refused before schema changes: "
                    "workflow_notification_subscriptions contains IM/unsupported "
                    "channel rows that cannot fit the old channel CHECK. Back up "
                    "and explicitly reconcile those rows before retrying; no rows "
                    "were deleted."
                )
        if _column_exists("workflow_notification_subscriptions", "channel_config"):
            op.drop_column(
                "workflow_notification_subscriptions", "channel_config")
        if _constraint_exists(
                "workflow_notification_subscriptions", "ck_wfnotifsub_channel"):
            if _is_sqlite():
                with op.batch_alter_table(
                        "workflow_notification_subscriptions") as batch_op:
                    batch_op.drop_constraint(
                        "ck_wfnotifsub_channel", type_="check")
                    batch_op.create_check_constraint(
                        "ck_wfnotifsub_channel",
                        "channel IN ('webhook', 'email_digest')")
            else:
                op.drop_constraint(
                    "ck_wfnotifsub_channel", "workflow_notification_subscriptions",
                    type_="check")
                op.create_check_constraint(
                    "ck_wfnotifsub_channel", "workflow_notification_subscriptions",
                    "channel IN ('webhook', 'email_digest')")
