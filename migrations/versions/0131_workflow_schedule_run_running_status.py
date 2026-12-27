"""0131: 调度执行台账 status 词表加入 running（run_now 同步在途，F374 follow-up）。

Revision ID: 0131_workflow_schedule_run_running_status
Revises: 0129_notification_channel_config

只扩 ``workflow_schedule_runs.ck_workflow_schedule_run_status`` 一个 CHECK：
``pending`` 从此专指「tick 已认领、durable job 待建」，补偿扫描
（``recover_orphan_pending_ticks``）只认它；``run_now`` 同步执行、从不建
durable job，其台账行改以 ``running`` 落账 → ``triggered`` / ``failed``。
此前 run_now 行也是 ``pending``，任何耗时超过补偿宽限期（60s）的手动运行
都会被其它 worker 的周期 tick 当成孤儿再投一遍。

- 无数据回填：``running`` 只由新代码写入，升级时库里不存在该状态的行；
- additive 幂等 DDL（0129 同款守卫，可在 create_all 开发库上重复执行）；
  SQLite 走 batch_alter_table（表重建，连带复制
  ``uq_workflow_schedule_run_slot`` / ``idx_workflow_schedule_run_history``）；
  PostgreSQL 直 ALTER。替换前先查旧约束是否存在（幂等）；
- Boolean 列纪律不涉及（本迁移无 Boolean 列）；
- downgrade：仍有 ``running`` 行（手动运行在途）则**拒绝**——旧词表装不下，
  而把它们改回 ``pending`` 会让旧代码的补偿扫描当孤儿重复投递（正是本迁移
  要堵的洞）。等在途的 run_now 收尾后再回退；不做任何删行。
"""
from typing import Sequence, Union

from alembic import op, context
import sqlalchemy as sa

revision: str = "0131_workflow_schedule_run_running_status"
down_revision: Union[str, Sequence[str], None] = "0129_notification_channel_config"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "workflow_schedule_runs"
_CONSTRAINT = "ck_workflow_schedule_run_status"

#: 与模型 WorkflowScheduleRun.__table_args__ 的 CheckConstraint 同一真值。
NEW_CHECK_SQL = "status IN ('pending', 'running', 'triggered', 'failed', 'skipped')"
OLD_CHECK_SQL = "status IN ('pending', 'triggered', 'failed', 'skipped')"


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _constraint_exists(table: str, name: str) -> bool:
    return name in {
        c["name"] for c in sa.inspect(op.get_bind()).get_unique_constraints(table)
    } | {
        c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints(table)
    }


def _is_sqlite() -> bool:
    return context.get_context().dialect.name == "sqlite"


def _replace_check(new_sql: str) -> None:
    if _is_sqlite():
        with op.batch_alter_table(_TABLE) as batch_op:
            batch_op.drop_constraint(_CONSTRAINT, type_="check")
            batch_op.create_check_constraint(_CONSTRAINT, new_sql)
    else:
        op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
        op.create_check_constraint(_CONSTRAINT, _TABLE, new_sql)


def upgrade() -> None:
    if _table_exists(_TABLE) and _constraint_exists(_TABLE, _CONSTRAINT):
        _replace_check(NEW_CHECK_SQL)


def downgrade() -> None:
    if _table_exists(_TABLE) and _constraint_exists(_TABLE, _CONSTRAINT):
        # 在途的手动运行装不回旧词表；先于任何 DDL 拒绝，避免 SQLite
        # 留下半重建的 schema。
        in_flight = op.get_bind().execute(sa.text(
            f"SELECT 1 FROM {_TABLE} WHERE status = 'running' LIMIT 1"
        )).first()
        if in_flight is not None:
            raise RuntimeError(
                "0131 downgrade refused before schema changes: "
                f"{_TABLE} contains rows with status='running' (a run_now "
                "still in flight) that the old status CHECK cannot represent. "
                "Let the in-flight run_now finish (the row becomes "
                "triggered/failed) and retry; no rows were modified."
            )
        _replace_check(OLD_CHECK_SQL)
