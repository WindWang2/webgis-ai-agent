"""0118: atlas v5 + workflow v5 — 模板版本化/共享、审批状态机、预算阈值事件（ADR-0338）。

Revision ID: 0118_atlas_v5_workflow_v5
Revises: 0117_atlas_templates
Create Date: 2026-12-12

全部 additive 幂等 DDL（0110/0117 同款 ``_table_exists`` / ``_column_exists``
守卫，可在 create_all 开发库上重复执行）：

1. ``atlas_templates`` 加列（WP1 版本化 + WP2 共享）：``lineage_id``/
   ``version``/``change_note``/``is_latest``（版本族；旧行回填
   lineage_id=id, version=1, is_latest=true——单版语义无损升级；布尔列
   回填必须用布尔字面量，PostgreSQL 不接受整数字面量）+
   ``visibility``/``status``/``published_at``/``deprecated_at``（共享
   生命周期；词表沿 CompositionTemplateAsset 先例，status 末态按
   ADR-0338 用 deprecated）+ 唯一索引 ``(lineage_id, version)``；
2. 新表 ``atlas_approvals``（WP3 审批状态机）：一 job 一行审批态；
3. 新表 ``atlas_approval_events``（WP3 审计事件，append-only）；
4. 新表 ``workflow_budgets``（WP6 预算：project/workflow 作用域 +
   opt-in 调度暂停位）；
5. 新表 ``workflow_budget_events``（WP6 typed 事件；
   ``(budget_id, run_id)`` 唯一 = 每 run 至多触发一次）；
6. ``workflows`` 加列（WP8 模板共享，仅模板行消费）：
   ``template_visibility``/``template_status``/``template_published_at``/
   ``template_source_id``（订阅溯源）。

两方言（SQLite/PostgreSQL）等价；存量行显式回填见下方各 UPDATE
（atlas_templates 的 lineage_id/version/is_latest/visibility/status 与
workflows 的 template_*——server_default 无法按行回填 NULL 或需跨方言
字面量类型，显式 UPDATE 让回填承诺不依赖方言默认行为）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0118_atlas_v5_workflow_v5"
down_revision: Union[str, Sequence[str], None] = "0117_atlas_templates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _index_exists(name: str, table: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # ── 1. atlas_templates 版本化 + 共享列 ─────────────────────────────
    if _table_exists("atlas_templates"):
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("atlas_templates")}
        # review P0-2：server_default 必须走 Column **构造参数**（构造后
        # 赋值不渲染进 DDL——SQLAlchemy 2.0 实测）；ALTER ADD COLUMN 的
        # DEFAULT 只兜住新增行，既有行另走下方显式 UPDATE 回填。
        for name, coltype, default in (
            ("lineage_id", sa.String(36), None),
            ("version", sa.Integer(), "1"),
            ("change_note", sa.Text(), None),
            ("is_latest", sa.Boolean(), sa.true()),
            ("visibility", sa.String(16), "private"),
            ("status", sa.String(16), "draft"),
            ("published_at", sa.DateTime(), None),
            ("deprecated_at", sa.DateTime(), None),
            ("project_id", sa.String(255), None),
            ("org_id", sa.Integer(), None),
        ):
            if name not in columns:
                op.add_column("atlas_templates", sa.Column(
                    name, coltype, nullable=True, server_default=default))
        # 旧行显式回填（单版语义无损升级）：不依赖 server_default 对存量
        # 行的方言差异（SQLite ALTER ADD COLUMN 带 DEFAULT 会回填存量行，
        # PostgreSQL 11+ 亦回填——但显式 UPDATE 让回填承诺不依赖该行为）。
        bind = op.get_bind()
        bind.execute(sa.text(
            "UPDATE atlas_templates SET lineage_id = id WHERE lineage_id IS NULL"))
        bind.execute(sa.text(
            "UPDATE atlas_templates SET version = 1 WHERE version IS NULL"))
        # is_latest 是 sa.Boolean() 列：必须用布尔字面量（true/false）。
        # PostgreSQL 上整数字面量报 DatatypeMismatch（column "is_latest" is
        # of type boolean but expression is of type integer）——SQLite 无
        # 严格类型所以本地链路暴露不了；两方言下 `true` 均可执行。
        bind.execute(sa.text(
            "UPDATE atlas_templates SET is_latest = true WHERE is_latest IS NULL"))
        bind.execute(sa.text(
            "UPDATE atlas_templates SET visibility = 'private' WHERE visibility IS NULL"))
        bind.execute(sa.text(
            "UPDATE atlas_templates SET status = 'draft' WHERE status IS NULL"))
        if not _index_exists("uq_atlas_template_lineage_version", "atlas_templates"):
            op.create_index(
                "uq_atlas_template_lineage_version", "atlas_templates",
                ["lineage_id", "version"], unique=True)
        if not _index_exists("idx_atlas_template_market", "atlas_templates"):
            op.create_index(
                "idx_atlas_template_market", "atlas_templates",
                ["status", "visibility"])
        if not _index_exists("idx_atlas_template_project", "atlas_templates"):
            op.create_index(
                "idx_atlas_template_project", "atlas_templates", ["project_id"])

    # ── 2/3. 审批状态机 + 审计事件 ─────────────────────────────────────
    if not _table_exists("atlas_approvals"):
        op.create_table(
            "atlas_approvals",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("job_id", sa.BigInteger(), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("session_id", sa.String(255), nullable=True),
            sa.Column("owner_token", sa.String(64), nullable=True),
            sa.Column("approval_status", sa.String(16), nullable=False,
                      server_default="draft"),
            sa.Column("submitted_by", sa.String(255), nullable=True),
            sa.Column("submitted_at", sa.DateTime(), nullable=True),
            sa.Column("reviewed_by", sa.String(255), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.Column("published_by", sa.String(255), nullable=True),
            sa.Column("published_at", sa.DateTime(), nullable=True),
            sa.Column("rejected_by", sa.String(255), nullable=True),
            sa.Column("rejected_at", sa.DateTime(), nullable=True),
            sa.Column("reject_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "approval_status IN ('draft', 'review', 'approved', 'published')",
                name="ck_atlas_approval_status",
            ),
        )
        op.create_index(
            "uq_atlas_approval_job", "atlas_approvals", ["job_id"], unique=True)
        op.create_index(
            "idx_atlas_approval_project", "atlas_approvals",
            ["project_id", "approval_status"])
    if not _table_exists("atlas_approval_events"):
        op.create_table(
            "atlas_approval_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("approval_id", sa.String(36), nullable=False),
            sa.Column("job_id", sa.BigInteger(), nullable=True),
            sa.Column("action", sa.String(16), nullable=False),
            sa.Column("actor", sa.String(255), nullable=True),
            sa.Column("from_status", sa.String(16), nullable=True),
            sa.Column("to_status", sa.String(16), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "action IN ('submit', 'approve', 'reject', 'publish')",
                name="ck_atlas_approval_event_action",
            ),
        )
        op.create_index(
            "idx_atlas_approval_event_approval", "atlas_approval_events",
            ["approval_id", "created_at"])

    # ── 4/5. 预算 + 阈值事件 ───────────────────────────────────────────
    if not _table_exists("workflow_budgets"):
        op.create_table(
            "workflow_budgets",
            sa.Column("id", sa.String(255), primary_key=True),
            sa.Column("scope", sa.String(16), nullable=False),
            sa.Column("project_id", sa.String(255), nullable=False),
            sa.Column("workflow_id", sa.String(255), nullable=True),
            sa.Column("threshold_micro_usd", sa.BigInteger(), nullable=False),
            sa.Column("pause_scheduling", sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default=sa.true()),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "scope IN ('project', 'workflow')", name="ck_workflow_budget_scope"),
            sa.CheckConstraint(
                "threshold_micro_usd > 0", name="ck_workflow_budget_threshold_pos"),
        )
        op.create_index(
            "idx_workflow_budget_scope", "workflow_budgets",
            ["scope", "project_id", "workflow_id"])
    if not _table_exists("workflow_budget_events"):
        op.create_table(
            "workflow_budget_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("budget_id", sa.String(255), nullable=False),
            # 反规范化项目域（预算删除后事件仍可按项目列账——append-only
            # 证据不随预算行消失）。
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("event", sa.String(64), nullable=False,
                      server_default="budget_threshold_exceeded"),
            sa.Column("run_id", sa.String(255), nullable=True),
            sa.Column("cost_micro_usd", sa.BigInteger(), nullable=True),
            sa.Column("threshold_micro_usd", sa.BigInteger(), nullable=True),
            sa.Column("cost_source", sa.String(16), nullable=True),
            sa.Column("scope", sa.String(16), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "event = 'budget_threshold_exceeded'",
                name="ck_workflow_budget_event_kind"),
        )
        op.create_index(
            "uq_workflow_budget_event_run", "workflow_budget_events",
            ["budget_id", "run_id"], unique=True)
        op.create_index(
            "idx_workflow_budget_event_budget", "workflow_budget_events",
            ["budget_id", "created_at"])
        op.create_index(
            "idx_workflow_budget_event_project", "workflow_budget_events",
            ["project_id", "created_at"])

    # ── 6. workflows 模板共享列 ────────────────────────────────────────
    if _table_exists("workflows"):
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("workflows")}
        for name, coltype, default in (
            ("template_visibility", sa.String(16), "private"),
            ("template_status", sa.String(16), "draft"),
            ("template_published_at", sa.DateTime(), None),
            ("template_source_id", sa.String(255), None),
        ):
            if name not in columns:
                op.add_column("workflows", sa.Column(
                    name, coltype, nullable=True, server_default=default))
        # 存量模板哨兵行回填（review P0-2 同承诺：不依赖方言默认回填行为）。
        bind = op.get_bind()
        bind.execute(sa.text(
            "UPDATE workflows SET template_visibility = 'private' "
            "WHERE template_visibility IS NULL"))
        bind.execute(sa.text(
            "UPDATE workflows SET template_status = 'draft' "
            "WHERE template_status IS NULL"))


def downgrade() -> None:
    if _table_exists("workflows"):
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("workflows")}
        for name in ("template_source_id", "template_published_at",
                     "template_status", "template_visibility"):
            if name in columns:
                op.drop_column("workflows", name)
    if _table_exists("workflow_budget_events"):
        for idx in ("idx_workflow_budget_event_project",
                    "idx_workflow_budget_event_budget",
                    "uq_workflow_budget_event_run"):
            if _index_exists(idx, "workflow_budget_events"):
                op.drop_index(idx, table_name="workflow_budget_events")
        op.drop_table("workflow_budget_events")
    if _table_exists("workflow_budgets"):
        if _index_exists("idx_workflow_budget_scope", "workflow_budgets"):
            op.drop_index("idx_workflow_budget_scope", table_name="workflow_budgets")
        op.drop_table("workflow_budgets")
    if _table_exists("atlas_approval_events"):
        if _index_exists("idx_atlas_approval_event_approval", "atlas_approval_events"):
            op.drop_index("idx_atlas_approval_event_approval", table_name="atlas_approval_events")
        op.drop_table("atlas_approval_events")
    if _table_exists("atlas_approvals"):
        if _index_exists("idx_atlas_approval_project", "atlas_approvals"):
            op.drop_index("idx_atlas_approval_project", table_name="atlas_approvals")
        if _index_exists("uq_atlas_approval_job", "atlas_approvals"):
            op.drop_index("uq_atlas_approval_job", table_name="atlas_approvals")
        op.drop_table("atlas_approvals")
    if _table_exists("atlas_templates"):
        # SQLite：先删依赖列的索引再删列（索引存在时 drop column 报
        # "error in index ... after drop column"）。
        if _index_exists("idx_atlas_template_market", "atlas_templates"):
            op.drop_index("idx_atlas_template_market", table_name="atlas_templates")
        if _index_exists("idx_atlas_template_project", "atlas_templates"):
            op.drop_index("idx_atlas_template_project", table_name="atlas_templates")
        if _index_exists("uq_atlas_template_lineage_version", "atlas_templates"):
            op.drop_index("uq_atlas_template_lineage_version", table_name="atlas_templates")
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("atlas_templates")}
        for name in ("org_id", "project_id", "deprecated_at", "published_at",
                     "status", "visibility",
                     "is_latest", "change_note", "version", "lineage_id"):
            if name in columns:
                op.drop_column("atlas_templates", name)
