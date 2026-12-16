"""0119: workflow v6 — 通知总线 / 订阅跟踪 / 运行 SLA / 审批角色授权（ADR-0341）。

Revision ID: 0119_workflow_v6_governance
Revises: 0118_atlas_v5_workflow_v5
Create Date: 2026-12-13

全部 additive 幂等 DDL（0118 同款 ``_table_exists`` / ``_column_exists``
守卫，可在 create_all 开发库上重复执行）：

1. 新表 ``workflow_notifications``（WP5 通知事件总线）：项目级 typed
   通知（4 态词表 CHECK）+ 反规范化 ``project_id`` + ``read_at`` 已读位；
2. 新表 ``template_subscriptions``（WP1 订阅跟踪）：v5 订阅副本行的
   跟踪登记（``tracking ∈ (latest, pinned)`` × ``auto_upgrade`` ×
   ``last_seen_version``；``(domain, subscriber_template_id)`` 唯一）；
3. 新表 ``workflow_slas``（WP4 运行 SLA）：project/workflow 目标维度 ×
   三项判据（可空 = 不判）+ 状态机位（``last_state``/幂等
   ``last_evaluated_run_id``）；
4. 新表 ``approval_role_grants``（WP3 审批角色授权）：项目 × 用户 ×
   多角色（逗号分隔；``(project_id, user_id)`` 唯一）；
5. ``workflow_budgets`` 加列 ``usage_scope``（WP2 统一预算口径，
   NOT NULL DEFAULT 'workflow_runs' = v5 基数语义零漂移）；
6. ``workflow_budget_events`` 加列 ``usage_scope`` / ``usage_breakdown_json``
   （事件面的口径披露）。

两方言（SQLite/PostgreSQL）等价；无数据回填（新列为常量 DEFAULT，
存量行由 DDL DEFAULT 兜住）。Boolean 列仅出现在新表 create_table
（``sa.Boolean()`` + ``server_default=sa.false()/sa.true()`` 构造参数——
0118 教训：禁整数字面量，ALTER ADD COLUMN 的 DEFAULT 不回填存量行的
语义在此不适用，因存量表无 Boolean 新列）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0119_workflow_v6_governance"
down_revision: Union[str, Sequence[str], None] = "0118_atlas_v5_workflow_v5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # ── 1. workflow_notifications 通知事件总线（WP5）───────────────────
    if not _table_exists("workflow_notifications"):
        op.create_table(
            "workflow_notifications",
            sa.Column("id", sa.String(255), primary_key=True),
            # 反规范化项目域（来源对象删除后通知仍按项目列账）。
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("type", sa.String(64), nullable=False),
            sa.Column("payload_json", sa.JSON(), nullable=True),
            sa.Column("read_at", sa.DateTime(), nullable=True),
            sa.Column("read_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "type IN ('budget_threshold_exceeded', 'sla_breached', "
                "'sla_recovered', 'template_version_available')",
                name="ck_workflow_notification_type"),
        )
        op.create_index(
            "idx_workflow_notification_project", "workflow_notifications",
            ["project_id", "created_at"])
        op.create_index(
            "idx_workflow_notification_type", "workflow_notifications",
            ["project_id", "type"])

    # ── 2. template_subscriptions 订阅跟踪（WP1）───────────────────────
    if not _table_exists("template_subscriptions"):
        op.create_table(
            "template_subscriptions",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("domain", sa.String(16), nullable=False),
            sa.Column("source_template_id", sa.String(255), nullable=False),
            sa.Column("source_lineage_id", sa.String(255), nullable=False),
            sa.Column("subscriber_project_id", sa.String(255), nullable=False),
            sa.Column("subscriber_template_id", sa.String(255), nullable=False),
            sa.Column("tracking", sa.String(16), nullable=False,
                      server_default="pinned"),
            sa.Column("auto_upgrade", sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column("last_seen_version", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "domain IN ('workflow', 'atlas')",
                name="ck_template_subscription_domain"),
            sa.CheckConstraint(
                "tracking IN ('latest', 'pinned')",
                name="ck_template_subscription_tracking"),
        )
        op.create_index(
            "uq_template_subscription_copy", "template_subscriptions",
            ["domain", "subscriber_template_id"], unique=True)
        op.create_index(
            "idx_template_subscription_source", "template_subscriptions",
            ["domain", "source_lineage_id"])
        op.create_index(
            "idx_template_subscription_project", "template_subscriptions",
            ["subscriber_project_id"])

    # ── 3. workflow_slas 运行 SLA（WP4）───────────────────────────────
    if not _table_exists("workflow_slas"):
        op.create_table(
            "workflow_slas",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("scope", sa.String(16), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("workflow_id", sa.String(255), nullable=True),
            sa.Column("max_duration_ms", sa.BigInteger(), nullable=True),
            sa.Column("min_success_rate", sa.Float(), nullable=True),
            sa.Column("max_queue_minutes", sa.BigInteger(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default=sa.true()),
            sa.Column("last_state", sa.String(16), nullable=True),
            sa.Column("last_evaluated_run_id", sa.String(255), nullable=True),
            sa.Column("last_evaluated_at", sa.DateTime(), nullable=True),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "scope IN ('project', 'workflow')", name="ck_workflow_sla_scope"),
            sa.CheckConstraint(
                "last_state IS NULL OR last_state IN ('ok', 'breached')",
                name="ck_workflow_sla_state"),
        )
        op.create_index(
            "idx_workflow_sla_scope", "workflow_slas",
            ["scope", "project_id", "workflow_id"])

    # ── 4. approval_role_grants 审批角色授权（WP3）─────────────────────
    if not _table_exists("approval_role_grants"):
        op.create_table(
            "approval_role_grants",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("user_id", sa.String(255), nullable=False),
            sa.Column("roles", sa.String(64), nullable=False),
            sa.Column("granted_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "roles <> ''", name="ck_approval_role_grant_shape"),
        )
        op.create_index(
            "uq_approval_role_grant", "approval_role_grants",
            ["project_id", "user_id"], unique=True)

    # ── 5. workflow_budgets.usage_scope（WP2 统一预算口径）──────────────
    if _table_exists("workflow_budgets") and not _column_exists(
            "workflow_budgets", "usage_scope"):
        op.add_column(
            "workflow_budgets",
            sa.Column("usage_scope", sa.String(16), nullable=False,
                      server_default="workflow_runs"))

    # ── 6. workflow_budget_events 口径披露列（WP2）─────────────────────
    if _table_exists("workflow_budget_events"):
        if not _column_exists("workflow_budget_events", "usage_scope"):
            op.add_column(
                "workflow_budget_events",
                sa.Column("usage_scope", sa.String(16), nullable=True))
        if not _column_exists("workflow_budget_events", "usage_breakdown_json"):
            op.add_column(
                "workflow_budget_events",
                sa.Column("usage_breakdown_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    # additive 迁移：downgrade 只撤本波新增面（幂等守卫同 upgrade）。
    if _table_exists("workflow_budget_events"):
        if _column_exists("workflow_budget_events", "usage_breakdown_json"):
            op.drop_column("workflow_budget_events", "usage_breakdown_json")
        if _column_exists("workflow_budget_events", "usage_scope"):
            op.drop_column("workflow_budget_events", "usage_scope")
    if _table_exists("workflow_budgets") and _column_exists(
            "workflow_budgets", "usage_scope"):
        op.drop_column("workflow_budgets", "usage_scope")
    if _table_exists("approval_role_grants"):
        op.drop_table("approval_role_grants")
    if _table_exists("workflow_slas"):
        op.drop_table("workflow_slas")
    if _table_exists("template_subscriptions"):
        op.drop_table("template_subscriptions")
    if _table_exists("workflow_notifications"):
        op.drop_table("workflow_notifications")
