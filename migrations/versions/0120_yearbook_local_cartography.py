"""0120: yearbook local cartography workbench — 年鉴发布版本指针 + 审计事件（ADR-0340）。

Revision ID: 0120_yearbook_local_cartography
Revises: 0119_workflow_v6_governance
Renumbered 2026-12-13: originally landed as 0119_yearbook_local_cartography without a
migrations/.alloc.json reservation (both #2418 and #2419 took prefix 0119); the alloc
regime (V9 P6) requires file name == revision id == reservation, so this file now owns
0120 and chains after 0119_workflow_v6_governance. Local DBs that already stamped the
old id: `alembic stamp 0120_yearbook_local_cartography` then `alembic upgrade head`.
Create Date: 2026-12-12

全部 additive 幂等 DDL（0110/0117/0118 同款 ``_table_exists`` 守卫，可在
create_all 开发库上重复执行）；两方言（SQLite/PostgreSQL）等价；无数据回填：

1. 新表 ``yearbook_publications``（WP5/WP6 发布版本指针）：一个版本一行
   （``(product_id, version)`` 唯一），``is_current`` 单列当前指针，
   ``snapshot`` 冻结发布快照，``rollback_of`` 回滚血缘（revert 语义，
   照 lakehouse ``rollback_branch`` 先例——历史只增不减）；
2. 新表 ``yearbook_publication_events``（WP6 审计事件，append-only，
   闭词表 ``publish`` / ``rollback``；列形状照 ``AtlasApprovalEvent``，
   P4 面 zero-touch）。

批量出图 job 本体走统一 durable 表 ``analysis_tasks``（``JobKind.yearbook_batch``
纯加性枚举成员）——本迁移不触既有表。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0120_yearbook_local_cartography"
down_revision: Union[str, Sequence[str], None] = "0119_workflow_v6_governance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _index_exists(name: str, table: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    # ── 1. 年鉴发布版本指针（一版本一行；revert 回滚建新行）────────────
    if not _table_exists("yearbook_publications"):
        op.create_table(
            "yearbook_publications",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("product_id", sa.String(36), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("is_current", sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column("batch_job_id", sa.BigInteger(), nullable=True),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("status", sa.String(16), nullable=False,
                      server_default="published"),
            sa.Column("snapshot", sa.JSON(), nullable=False),
            sa.Column("rollback_of", sa.String(36), nullable=True),
            sa.Column("published_by", sa.String(255), nullable=True),
            sa.Column("published_at", sa.DateTime(), nullable=True),
            sa.Column("project_id", sa.String(255), nullable=True),
            sa.Column("session_id", sa.String(255), nullable=True),
            sa.Column("owner_token", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "status IN ('published', 'superseded')",
                name="ck_yearbook_publication_status",
            ),
            sa.CheckConstraint("version >= 1",
                               name="ck_yearbook_publication_version"),
        )
    if not _index_exists("uq_yearbook_publication_version", "yearbook_publications"):
        op.create_index(
            "uq_yearbook_publication_version", "yearbook_publications",
            ["product_id", "version"], unique=True)
    if not _index_exists("idx_yearbook_publication_current", "yearbook_publications"):
        op.create_index(
            "idx_yearbook_publication_current", "yearbook_publications",
            ["product_id", "is_current"])
    if not _index_exists("idx_yearbook_publication_job", "yearbook_publications"):
        op.create_index(
            "idx_yearbook_publication_job", "yearbook_publications",
            ["batch_job_id"])

    # ── 2. 年鉴发布审计事件（append-only）─────────────────────────────
    if not _table_exists("yearbook_publication_events"):
        op.create_table(
            "yearbook_publication_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("product_id", sa.String(36), nullable=False),
            sa.Column("publication_id", sa.String(36), nullable=True),
            sa.Column("action", sa.String(16), nullable=False),
            sa.Column("actor", sa.String(255), nullable=True),
            sa.Column("from_version", sa.Integer(), nullable=True),
            sa.Column("to_version", sa.Integer(), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "action IN ('publish', 'rollback')",
                name="ck_yearbook_pub_event_action",
            ),
        )
    if not _index_exists("idx_yearbook_pub_event_product", "yearbook_publication_events"):
        op.create_index(
            "idx_yearbook_pub_event_product", "yearbook_publication_events",
            ["product_id", "created_at"])


def downgrade() -> None:
    if _table_exists("yearbook_publication_events"):
        op.drop_table("yearbook_publication_events")
    if _table_exists("yearbook_publications"):
        op.drop_table("yearbook_publications")
