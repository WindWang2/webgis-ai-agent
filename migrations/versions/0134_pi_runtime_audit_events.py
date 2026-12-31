"""0134: Pi 运行时审计事件表（catalog 自愈 / 回合预算终态的可持久化审计面）。

Revision ID: 0134_pi_runtime_audit_events
Revises: 0133_product_expression_audit
（集成收口：原 down=0131_workflow_schedule_run_running_status；合并 #2573 的
0133 后按迁移协议「合并时重挂到彼时链头」口径改挂 0133，保持单头。）

GOAL-20261230-P 组 B（ADR-0366）：catalog 中毒自愈（PR #2568 引入的一次性
respawn + 120s cooldown）与回合预算终态（300s 整轮预算耗尽 / stall / 空正文
settle 携工具进展）此前只有 logger 与进程内计数 —— 重启即失忆，QA 取证与
事后对账没有持久化事实。本迁移新增 ``pi_runtime_audit_events`` 追加型事件表：

- ``kind`` 封闭词表 CHECK（catalog 自愈四态 + 回合预算三态），新词表须走
  迁移扩 CHECK —— 与 workflow_schedule_runs.status 同纪律；
- ``detail_json`` 只装决策元数据（模型 id 截断、时长、cooldown 余量等），
  写入方（``app/services/chat/pi_runtime_audit.py``）负责凭据/绝对路径
  脱敏 —— 表面不存任何凭据形态字段；
- 追加型：零 UPDATE/DELETE 路径；索引仅 (created_at) / (session_id) /
  (kind)，服务 QA 取证与观测端点的会话过滤投影；
- 无 ORM 模型：写入方走显式列构造的 insert-only 轻量表（不进 ORM
  metadata），fresh create_all 开发库上表缺席时写入方诚实降级（never-raise，
  进程内指标仍在）—— 这是刻意的松耦合，不是漏登记；
- additive 幂等 DDL（0129/0131 同款守卫：表已存在则跳过，可在 create_all
  开发库上重复执行）；SQLite/PostgreSQL 同一条 CREATE TABLE（无方言分支）；
- downgrade：直接 DROP TABLE（追加型表无状态可丢；事件属运营元数据，
  回退时舍弃新事件即可，不做归档）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0134_pi_runtime_audit_events"
down_revision: Union[str, Sequence[str], None] = "0133_product_expression_audit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "pi_runtime_audit_events"

#: 与 app/services/chat/pi_runtime_audit.py 的 _KINDS 同一真值（closed wordlist）。
_KIND_CHECK = "kind IN ('catalog_heal_worker_missing', 'catalog_heal_cooldown_skip', 'catalog_heal_respawn', 'catalog_heal_failed', 'turn_budget_exhausted', 'turn_stall_exhausted', 'turn_empty_settled_with_progress')"


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("session_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("turn_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("detail_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.CheckConstraint(_KIND_CHECK, name="ck_pi_runtime_audit_event_kind"),
    )
    op.create_index("ix_pi_runtime_audit_events_created_at", _TABLE, ["created_at"])
    op.create_index("ix_pi_runtime_audit_events_session_id", _TABLE, ["session_id"])
    op.create_index("ix_pi_runtime_audit_events_kind", _TABLE, ["kind"])


def downgrade() -> None:
    if _table_exists(_TABLE):
        op.drop_index("ix_pi_runtime_audit_events_kind", table_name=_TABLE)
        op.drop_index("ix_pi_runtime_audit_events_session_id", table_name=_TABLE)
        op.drop_index("ix_pi_runtime_audit_events_created_at", table_name=_TABLE)
        op.drop_table(_TABLE)
