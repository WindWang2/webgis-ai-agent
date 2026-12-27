"""0127: python 执行工作台 v4 — 环境锁 / 环境声明原文 / 回放来源列（ADR-0358）。

Revision ID: 0127_python_workbench_v4
Revises: 0126_python_workbench_v3

additive 幂等 DDL（0121/0126 同款守卫，可在 create_all 开发库上重复执行）；
两方言（SQLite/PostgreSQL）等价；无数据回填；无 Boolean 列。

- ``python_exec_runs.env_lock``：环境锁（WP2）—— 本次运行实际 import 的
  第三方包与版本固化（``{generated_at, packages:[{name,version}]}``），
  可查看 / 复制；再次运行可按锁校验（只读对照，不安装任何包）。
- ``python_exec_runs.env_requirements``：提交时的环境声明原文（WP4 回放
  数据面；声明行列表）。
- ``python_exec_runs.replay_of_run_id``：回放来源运行（WP4）—— 经回放
  草稿提交的运行记录回指来源。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0127_python_workbench_v4"
down_revision: Union[str, Sequence[str], None] = "0126_python_workbench_v3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if _table_exists("python_exec_runs"):
        if not _column_exists("python_exec_runs", "env_lock"):
            op.add_column("python_exec_runs", sa.Column("env_lock", sa.JSON(), nullable=True))
        if not _column_exists("python_exec_runs", "env_requirements"):
            op.add_column("python_exec_runs", sa.Column("env_requirements", sa.JSON(), nullable=True))
        if not _column_exists("python_exec_runs", "replay_of_run_id"):
            op.add_column("python_exec_runs", sa.Column("replay_of_run_id", sa.String(36), nullable=True))


def downgrade() -> None:
    if _table_exists("python_exec_runs"):
        for column in ("replay_of_run_id", "env_requirements", "env_lock"):
            if _column_exists("python_exec_runs", column):
                op.drop_column("python_exec_runs", column)
