"""0126: python 执行工作台 v3 — 输入/文件投影列 + 跨实例会话运行锁表（ADR-0354）。

Revision ID: 0126_python_workbench_v3
Revises: 0124_notification_subscriptions_deliveries

additive 幂等 DDL（0121/0123 同款守卫，可在 create_all 开发库上重复执行）；
两方言（SQLite/PostgreSQL）等价；无数据回填。

- ``python_exec_runs.staged_inputs``：本次运行暂存输入投影（WP1；异步与
  同步同一口径 —— StagedInput.to_dict 列表，JSON）。
- ``python_exec_runs.created_files`` / ``modified_files``：新建与被修改
  文件清单（WP1；成功路径的快照集合差，JSON 相对路径列表）。
- 新表 ``python_exec_session_locks``：跨实例会话级运行锁（WP3；租约行，
  复用既有数据库，不引入新依赖 —— 行语义见 app/services/python_exec/
  run_lock.py）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0126_python_workbench_v3"
down_revision: Union[str, Sequence[str], None] = "0124_notification_subscriptions_deliveries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LOCK_TABLE = "python_exec_session_locks"


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if _table_exists("python_exec_runs"):
        if not _column_exists("python_exec_runs", "staged_inputs"):
            op.add_column("python_exec_runs", sa.Column("staged_inputs", sa.JSON(), nullable=True))
        if not _column_exists("python_exec_runs", "created_files"):
            op.add_column("python_exec_runs", sa.Column("created_files", sa.JSON(), nullable=True))
        if not _column_exists("python_exec_runs", "modified_files"):
            op.add_column("python_exec_runs", sa.Column("modified_files", sa.JSON(), nullable=True))
    if not _table_exists(_LOCK_TABLE):
        op.create_table(
            _LOCK_TABLE,
            # 会话即锁名：一行一把锁（PK 兜底 + 条件更新做租约接管）。
            # review：全部查询（takeover/renew/release）都以 session_id PK
            # 定位，无按 lease_until 全表扫的路径 —— 不建冗余索引。
            sa.Column("session_id", sa.String(255), nullable=False),
            sa.Column("owner", sa.String(128), nullable=False),
            sa.Column("run_id", sa.String(36), nullable=False),
            sa.Column("lease_until", sa.DateTime(), nullable=False),
            sa.PrimaryKeyConstraint("session_id", name="pk_python_exec_session_lock"),
        )


def downgrade() -> None:
    if _table_exists(_LOCK_TABLE):
        op.drop_table(_LOCK_TABLE)
    if _table_exists("python_exec_runs"):
        for column in ("modified_files", "created_files", "staged_inputs"):
            if _column_exists("python_exec_runs", column):
                op.drop_column("python_exec_runs", column)
