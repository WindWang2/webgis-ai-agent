"""GOAL-20261129-02: spatial_query_views —— 持久命名空间查询视图存储面

Revision ID: sqv_spatial_query_views
Revises: g5203_merge_pi_and_publications
Create Date: 2026-11-29

单张 additive 新表（约定照抄 g46_linked_exploration_views / 0107_data_join_authoring
先例：create_all coexistence guard 可重入 DDL；downgrade 反序回滚）：

- spatial_query_views

CHECK 词表与 app/models/spatial_query_view.py 一字不差（wiring drift 闸
tests/test_deploy_migration_wiring.py / tests/test_alembic_metadata.py 依赖）。
匹配要素集不入行 —— 物化结果活在会话 ref，行内只持 ref 指针与计数证据。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "sqv_spatial_query_views"
down_revision: Union[str, Sequence[str], None] = "g5203_merge_pi_and_publications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("spatial_query_views"):
        op.create_table(
            "spatial_query_views",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("org_id", sa.Integer(), nullable=True),
            sa.Column("session_id", sa.String(length=255), nullable=False),
            sa.Column("project_id", sa.String(length=255), nullable=True),
            sa.Column("created_by", sa.String(length=255), nullable=True),
            sa.Column("title", sa.String(length=200), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("definition", sa.JSON(), nullable=False),
            sa.Column("definition_digest", sa.String(length=64), nullable=False),
            sa.Column("params", sa.JSON(), nullable=True),
            sa.Column("fingerprint", sa.String(length=64), nullable=False),
            sa.Column("source_ref", sa.String(length=255), nullable=False),
            sa.Column("source_revision", sa.Integer(), nullable=False),
            sa.Column("snapshot", sa.JSON(), nullable=True),
            sa.Column("snapshot_digest", sa.String(length=128), nullable=True),
            sa.Column("preview", sa.JSON(), nullable=True),
            sa.Column("preview_digest", sa.String(length=128), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "revision >= 1", name="ck_spatial_query_view_revision"),
            sa.CheckConstraint(
                "status IN ('draft','archived')",
                name="ck_spatial_query_view_status"),
            sa.CheckConstraint(
                "source_revision >= 1", name="ck_spatial_query_view_src_rev"),
        )
        op.create_index(
            "idx_spatial_query_views_session", "spatial_query_views",
            ["session_id", "created_at"],
        )


def downgrade() -> None:
    if _table_exists("spatial_query_views"):
        op.drop_index(
            "idx_spatial_query_views_session", table_name="spatial_query_views")
        op.drop_table("spatial_query_views")
