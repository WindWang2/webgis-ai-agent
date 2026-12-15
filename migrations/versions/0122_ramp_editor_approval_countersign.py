"""0122: ramp editor + approval countersign — 色带分级模板 / 审批会签 / 委派（ADR-0346）。

Revision ID: 0122_ramp_editor_approval_countersign
Revises: 0120_yearbook_local_cartography
Create Date: 2026-12-16

全部 additive 幂等 DDL（0118/0119/0120 同款 ``_table_exists`` /
``_column_exists`` 守卫，可在 create_all 开发库上重复执行）；两方言
（SQLite/PostgreSQL）等价；无数据回填，不触 P1/P2/P3/P5 占用面：

1. 新表 ``cartography_ramp_templates``（WP3 模板面）：palette+breaks+
   分级方法一组一模板，归属三元组投影（project/session/owner_token）；
2. 新表 ``approval_countersign_configs``（WP6 会签）：一审批目标一行
   (``(domain, target_id)`` 唯一），required ≥ 2，active/cancelled；
3. 新表 ``approval_countersign_approvals``（WP6 会签批准）：一评审者一行
   (``(config_id, reviewer)`` 唯一 —— 同评审者重复批准 DB 级兜底)，
   ``delegated_by`` 委派链入账；
4. 新表 ``approval_delegations``（WP7 委派台账）：撤回 = active→withdrawn
   行态翻转，行不删（审计只增不减；不扩 atlas_approval_events 闭词表）；
5. ``atlas_approvals`` 加列 ``approval_mode``（'single'|'countersign'，
   可空 = 存量单审批语义不变）+ ``required_approvals``（会签门槛数）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision: str = "0122_ramp_editor_approval_countersign"
down_revision: Union[str, Sequence[str], None] = "0120_yearbook_local_cartography"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)
    }


def upgrade() -> None:
    # ── 1. 制图样式模板（色带 + 分级 + 断点）────────────────────────────
    if not _table_exists("cartography_ramp_templates"):
        op.create_table(
            "cartography_ramp_templates",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("method", sa.String(32), nullable=False),
            sa.Column("class_count", sa.Integer(), nullable=False),
            sa.Column("palette_name", sa.String(32), nullable=True),
            sa.Column("custom_colors", sa.JSON(), nullable=True),
            sa.Column("breaks", sa.JSON(), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("session_id", sa.String(255), nullable=True),
            sa.Column("owner_token", sa.String(64), nullable=True),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index(
            "idx_carto_ramp_template_project",
            "cartography_ramp_templates",
            ["project_id", "created_at"],
        )
        op.create_index(
            "idx_carto_ramp_template_owner",
            "cartography_ramp_templates",
            ["owner_token", "created_at"],
        )

    # ── 2. 会签配置（一目标一行；required ≥ 2）──────────────────────────
    if not _table_exists("approval_countersign_configs"):
        op.create_table(
            "approval_countersign_configs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("domain", sa.String(16), nullable=False),
            sa.Column("target_id", sa.String(64), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("required_approvals", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False,
                      server_default="active"),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "domain IN ('atlas', 'workflow')",
                name="ck_approval_countersign_domain",
            ),
            sa.CheckConstraint(
                "status IN ('active', 'cancelled')",
                name="ck_approval_countersign_status",
            ),
        )
        op.create_index(
            "uq_approval_countersign_target",
            "approval_countersign_configs",
            ["domain", "target_id"],
            unique=True,
            # 部分唯一索引：同一目标至多一个 **active** 配置（cancelled
            # 行留账不占位——驳回/重提周期可重建）。
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        )
        op.create_index(
            "idx_approval_countersign_project",
            "approval_countersign_configs",
            ["project_id", "status"],
        )

    # ── 3. 会签批准行（一评审者一行；重复批准唯一约束兜底）──────────────
    if not _table_exists("approval_countersign_approvals"):
        op.create_table(
            "approval_countersign_approvals",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("config_id", sa.String(36), nullable=False),
            sa.Column("domain", sa.String(16), nullable=False),
            sa.Column("target_id", sa.String(64), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("reviewer", sa.String(255), nullable=False),
            sa.Column("delegated_by", sa.String(255), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "domain IN ('atlas', 'workflow')",
                name="ck_approval_countersign_approval_domain",
            ),
        )
        op.create_index(
            "uq_approval_countersign_reviewer",
            "approval_countersign_approvals",
            ["config_id", "reviewer"],
            unique=True,
        )
        op.create_index(
            "idx_approval_countersign_approval_target",
            "approval_countersign_approvals",
            ["domain", "target_id"],
        )

    # ── 4. 委派台账（撤回 = 行态翻转，行不删）───────────────────────────
    if not _table_exists("approval_delegations"):
        op.create_table(
            "approval_delegations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("config_id", sa.String(36), nullable=False),
            sa.Column("domain", sa.String(16), nullable=False),
            sa.Column("target_id", sa.String(64), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("delegator", sa.String(255), nullable=False),
            sa.Column("delegatee", sa.String(255), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("status", sa.String(16), nullable=False,
                      server_default="active"),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
            sa.Column("withdrawn_by", sa.String(255), nullable=True),
            sa.CheckConstraint(
                "domain IN ('atlas', 'workflow')",
                name="ck_approval_delegation_domain",
            ),
            sa.CheckConstraint(
                "status IN ('active', 'withdrawn')",
                name="ck_approval_delegation_status",
            ),
        )
        op.create_index(
            "idx_approval_delegation_config",
            "approval_delegations",
            ["config_id", "status"],
        )
        op.create_index(
            "idx_approval_delegation_delegatee",
            "approval_delegations",
            ["delegatee", "status"],
        )

    # ── 5. atlas_approvals 会签加列（可空 = 存量单审批语义不变）─────────
    if _table_exists("atlas_approvals"):
        if not _column_exists("atlas_approvals", "approval_mode"):
            op.add_column(
                "atlas_approvals",
                sa.Column("approval_mode", sa.String(16), nullable=True),
            )
        if not _column_exists("atlas_approvals", "required_approvals"):
            op.add_column(
                "atlas_approvals",
                sa.Column("required_approvals", sa.Integer(), nullable=True),
            )


def downgrade() -> None:
    if _table_exists("atlas_approvals"):
        if _column_exists("atlas_approvals", "required_approvals"):
            op.drop_column("atlas_approvals", "required_approvals")
        if _column_exists("atlas_approvals", "approval_mode"):
            op.drop_column("atlas_approvals", "approval_mode")
    for name in (
        "approval_delegations",
        "approval_countersign_approvals",
        "approval_countersign_configs",
        "cartography_ramp_templates",
    ):
        if _table_exists(name):
            op.drop_table(name)
