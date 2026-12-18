"""0123: python 执行工作台 v2 — 异步运行 / 运行状态内省列（ADR-0348）。

Revision ID: 0123_python_workbench_v2
Revises: 0122_ramp_editor_approval_countersign

additive 幂等 DDL（0121 同款守卫，可在 create_all 开发库上重复执行）；
两方言（SQLite/PostgreSQL）等价；无数据回填。

- ``python_exec_runs.mode``：``sync|async``（WP1 异步作业执行；同步模式保留，
  默认 sync —— ADR-0348 D1）。
- ``python_exec_runs.state``：运行结束后的变量 / 第三方包内省投影（WP4，
  JSON：variables / packages / declared_imports / missing_packages；不存
  对象本体，只有名称 / 类型 / 大小摘要）。
- ``python_exec_runs.result_data`` / ``result_images``：结构化 RESULT 与
  预览图投影（WP1 异步轮询与同步输出同形；JSON）。
- ``python_exec_runs.lease_until``：执行器租约（重启/失联 running 行有界
  恢复；review P1-7）。
- ``ck_python_exec_run_status`` 重建：状态闭词表新增 ``queued``（异步模式
  的排队态；g5201_turn_attempts 的 batch 重建先例）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0123_python_workbench_v2"
down_revision: Union[str, Sequence[str], None] = "0122_ramp_editor_approval_countersign"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STATUS_OLD = (
    "status IN ('running', 'succeeded', 'failed', 'cancelled', 'timeout')"
)
_STATUS_NEW = (
    "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'timeout')"
)


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _table_exists("python_exec_runs"):
        return
    if not _column_exists("python_exec_runs", "mode"):
        op.add_column(
            "python_exec_runs",
            sa.Column("mode", sa.String(8), nullable=False, server_default="sync"),
        )
    if not _column_exists("python_exec_runs", "state"):
        op.add_column("python_exec_runs", sa.Column("state", sa.JSON(), nullable=True))
    if not _column_exists("python_exec_runs", "result_data"):
        op.add_column("python_exec_runs", sa.Column("result_data", sa.JSON(), nullable=True))
    if not _column_exists("python_exec_runs", "result_images"):
        op.add_column("python_exec_runs", sa.Column("result_images", sa.JSON(), nullable=True))
    if not _column_exists("python_exec_runs", "lease_until"):
        op.add_column("python_exec_runs", sa.Column("lease_until", sa.DateTime(), nullable=True))
    with op.batch_alter_table("python_exec_runs") as batch:
        batch.drop_constraint("ck_python_exec_run_status", type_="check")
        batch.create_check_constraint("ck_python_exec_run_status", _STATUS_NEW)


def downgrade() -> None:
    if not _table_exists("python_exec_runs"):
        return
    # 收敛回旧词表前，把 queued 行归并为 cancelled（不丢行、不违约束）。
    op.execute(
        "UPDATE python_exec_runs SET status = 'cancelled' "
        "WHERE status = 'queued'"
    )
    with op.batch_alter_table("python_exec_runs") as batch:
        batch.drop_constraint("ck_python_exec_run_status", type_="check")
        batch.create_check_constraint("ck_python_exec_run_status", _STATUS_OLD)
    if _column_exists("python_exec_runs", "lease_until"):
        op.drop_column("python_exec_runs", "lease_until")
    if _column_exists("python_exec_runs", "result_images"):
        op.drop_column("python_exec_runs", "result_images")
    if _column_exists("python_exec_runs", "result_data"):
        op.drop_column("python_exec_runs", "result_data")
    if _column_exists("python_exec_runs", "state"):
        op.drop_column("python_exec_runs", "state")
    if _column_exists("python_exec_runs", "mode"):
        op.drop_column("python_exec_runs", "mode")
