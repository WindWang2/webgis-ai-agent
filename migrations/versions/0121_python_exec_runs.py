"""0121: python execution workbench — 运行记录表 python_exec_runs（ADR-0345）。

Revision ID: 0121_python_exec_runs
Revises: 0120_yearbook_local_cartography

additive 幂等 DDL（0120 同款 ``_table_exists`` 守卫，可在 create_all 开发库
上重复执行）；两方言（SQLite/PostgreSQL）等价；无数据回填。

新表 ``python_exec_runs``（WP1 运行记录）：一次工作台 Python 运行一行。
- 执行本体仍走 ``app/services/python_exec/runner.py`` 沙箱（不引入第二沙箱）；
  本表只做**运行事实记录**：状态闭词表、代码指纹（sha256 + 字节数，不存
  原文）、stdout/stderr 有界摘要、脱敏公开错误、产物登记投影。
- 归属：``session_id`` + ``owner_token`` 投影（与 YearbookPublication 同
  纪律——查询侧归属谓词，anonymous 会话凭 owner_token 复核）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0121_python_exec_runs"
down_revision: Union[str, Sequence[str], None] = "0120_yearbook_local_cartography"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _index_exists(name: str, table: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if not _table_exists("python_exec_runs"):
        op.create_table(
            "python_exec_runs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("session_id", sa.String(255), nullable=False),
            sa.Column("status", sa.String(16), nullable=False,
                      server_default="running"),
            sa.Column("script_label", sa.String(300), nullable=False,
                      server_default="<inline>"),
            sa.Column("code_sha256", sa.String(64), nullable=False,
                      server_default=""),
            sa.Column("code_bytes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("input_refs", sa.JSON(), nullable=True),
            sa.Column("exit_code", sa.Integer(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("stdout_summary", sa.Text(), nullable=True),
            sa.Column("stderr_summary", sa.Text(), nullable=True),
            sa.Column("stdout_truncated", sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column("stderr_truncated", sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column("error_code", sa.String(64), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("correction_hint", sa.Text(), nullable=True),
            sa.Column("outputs", sa.JSON(), nullable=True),
            sa.Column("geojson_refs", sa.JSON(), nullable=True),
            sa.Column("owner_token", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("finished_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint(
                "status IN ('running', 'succeeded', 'failed', 'cancelled', 'timeout')",
                name="ck_python_exec_run_status",
            ),
        )
    if not _index_exists("idx_python_exec_run_session", "python_exec_runs"):
        op.create_index(
            "idx_python_exec_run_session", "python_exec_runs",
            ["session_id", "created_at"])


def downgrade() -> None:
    if _table_exists("python_exec_runs"):
        op.drop_table("python_exec_runs")
