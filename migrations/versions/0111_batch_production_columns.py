"""0111: batch_production —— 有界参数批次父层的父子关系列

Revision ID: 0111_batch_production_columns
Revises: sqv_spatial_query_views
Create Date: 2026-12-01

workflow_instances 两个**可空加性列**（约定照抄 0022 re-entrant
_column_exists 先例；upgrade/downgrade 对称可重入）：

- ``batch_job_id``   ：产生该实例的批次 durable job（analysis_tasks.id
  的字符串形态）。NULL = 非批次实例（普通/子工作流/克隆路径不受影响）。
- ``batch_child_key``：批次内稳定 child 标识（请求合同 BatchChildSpec.key；
  同一 child 重试的新 attempt = 新实例行同 key）。NULL = 非批次实例。

不加新表、不加 CHECK、不触碰既有列 —— 子实例状态权威仍在实例行本身；
父批次只是这两个指针列的派生视图（ADR-0313）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0111_batch_production_columns"
down_revision: Union[str, Sequence[str], None] = "sqv_spatial_query_views"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "workflow_instances"
_INDEX = "ix_workflow_instances_batch_job_id"


def _column_exists(table: str, column: str) -> bool:
    return column in {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _index_exists(name: str) -> bool:
    return name in {
        i["name"] for i in sa.inspect(op.get_bind()).get_indexes(_TABLE)}


def upgrade() -> None:
    if not _column_exists(_TABLE, "batch_job_id"):
        op.add_column(
            _TABLE,
            sa.Column("batch_job_id", sa.String(length=64),
                      nullable=True, server_default=""))
    if not _column_exists(_TABLE, "batch_child_key"):
        op.add_column(
            _TABLE,
            sa.Column("batch_child_key", sa.String(length=96),
                      nullable=True, server_default=""))
    if not _index_exists(_INDEX):
        op.create_index(_INDEX, _TABLE, ["batch_job_id"])


def downgrade() -> None:
    if _index_exists(_INDEX):
        op.drop_index(_INDEX, table_name=_TABLE)
    if _column_exists(_TABLE, "batch_child_key"):
        op.drop_column(_TABLE, "batch_child_key")
    if _column_exists(_TABLE, "batch_job_id"):
        op.drop_column(_TABLE, "batch_job_id")
