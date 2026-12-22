"""0128: 通知投递入队失败自愈 — self_heal_count 预算列（ADR-0359 WP3）。

Revision ID: 0128_notification_delivery_self_heal
Revises: 0127_python_workbench_v4

集成期重编（ADR-0359 / 迁移协议 §6「后写一方重编号」）：初版取 max+1 为 0127，
与 P4（ADR-0358，已按 ``migrations/.alloc.json`` 登记段位并领号 0127）撞号——
合并模拟 ``simulate_merge`` 判 BLOCKED；本波未走领号即写文件，责任在本波。
消解：重编为 0128、挂 P4 的 0127 之后（单链单头），并在 ``.alloc.json`` 补登记
段位与预留。

additive 幂等 DDL（0126 同款守卫，可在 create_all 开发库上重复执行）；
两方言（SQLite/PostgreSQL）等价；无数据回填。

- ``workflow_notification_deliveries.self_heal_count``：入队失败自愈
  已用预算（Integer NOT NULL，server_default '0'）。自愈扫描先扣预算
  再入队——入队再失败也计入，杜绝坏 broker 下的无限循环；上限见
  ``notification_delivery.SELF_HEAL_MAX_PER_ROW``。既有行语义不变
  （0 = 从未自愈），故无回填。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0128_notification_delivery_self_heal"
down_revision: Union[str, Sequence[str], None] = "0127_python_workbench_v4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if _table_exists("workflow_notification_deliveries"):
        if not _column_exists("workflow_notification_deliveries", "self_heal_count"):
            op.add_column(
                "workflow_notification_deliveries",
                # server_default="0" 与模型列同一字面（P2-6：避免
                # autogenerate 漂移误报）。
                sa.Column("self_heal_count", sa.Integer(), nullable=False,
                          server_default="0"))


def downgrade() -> None:
    if _table_exists("workflow_notification_deliveries"):
        if _column_exists("workflow_notification_deliveries", "self_heal_count"):
            op.drop_column("workflow_notification_deliveries", "self_heal_count")
