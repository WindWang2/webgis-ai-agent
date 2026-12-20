"""跨实例会话级运行锁（ADR-0354 WP3）—— 共享存储上的租约锁。

多进程 / 多实例部署下，同会话的 Python 运行串行此前是尽力而为（进程内
``executor.submission_lock`` 只保证单进程内 FIFO）。本模块把会话级运行
锁放到共享存储：复用既有数据库的租约行（表 ``python_exec_session_locks``，
迁移 0124），不引入新依赖；选型理由见 planning DECISIONS D1（不与
``distributed_lock.py`` 的变异锁共用 key 空间、默认测试 lane 无 Redis）。

语义：
- ``acquire``：INSERT 租约行；已占用时尝试**租约过期接管**（条件 UPDATE
  ``WHERE lease_until <= now``）——持有者进程退出 / 租约过期后锁被释放，
  不产生僵尸任务；
- ``renew``：持有者条件续约（rowcount=0 = 锁已被他人接管或行已消失 =
  丢失）；续约失败的持有者必须释放并取消本进程内的任务（``runs`` 层把
  cancel_event 置位并以 typed ``PYTHON_RUN_LOCK_LOST`` 披露）；
- ``release``：持有者幂等删除。

单实例部署行为不变：锁空闲即取得，执行完 finally 释放。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Table, delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

#: 默认租约（同步沙箱上限 120s + 余量；执行期按 renew_interval_s 持续续约）。
RUN_LOCK_LEASE_S = 150.0
#: 默认续约间隔（租约的 1/5；丢失检测延迟上界 ≈ 一个间隔）。
RUN_LOCK_RENEW_INTERVAL_S = 30.0
#: 异步执行器等待他实例持锁时的轮询间隔。
RUN_LOCK_POLL_INTERVAL_S = 0.25
#: 等待共享锁的默认上限（超出 typed ``PYTHON_RUN_LOCK_BUSY`` 收口，防执行器永久悬挂）。
RUN_LOCK_WAIT_MAX_S = 600.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def instance_owner() -> str:
    """进程级持有者标识（进程内唯一；跨进程必然不同）。"""
    return uuid.uuid4().hex


async def acquire_session_run_lock(
    db: AsyncSession,
    session_id: str,
    *,
    run_id: str,
    owner: str,
    lease_s: float = RUN_LOCK_LEASE_S,
) -> bool:
    """取得会话运行锁（INSERT；占用时按租约过期接管）。

    返回 True = 本进程持有；False = 另一存活持有者占用。
    """
    now = _utcnow()
    for _attempt in (1, 2):
        try:
            await db.execute(
                insert(_lock_table()).values(
                    session_id=session_id,
                    owner=owner,
                    run_id=str(run_id)[:36],
                    lease_until=now + timedelta(seconds=lease_s),
                )
            )
            await db.commit()
            return True
        except IntegrityError:
            # 行已存在 —— 回滚后走接管路径。仅捕唯一冲突（review：连接
            # 类故障不该被吞成「锁被占用」的假阴性）。
            await db.rollback()
        takeover = await db.execute(
            update(_lock_table())
            .where(_lock_table().c.session_id == session_id, _lock_table().c.lease_until <= now)
            .values(owner=owner, run_id=str(run_id)[:36], lease_until=now + timedelta(seconds=lease_s))
        )
        await db.commit()
        if takeover.rowcount:
            return True
        # review：takeover 零行可能是「持有者恰在本回滚与接管之间 release」
        # 的竞态（空闲锁返回 False → 瞬时假 409 / 多等一轮）—— 重试一次
        # INSERT（第二次仍 IntegrityError 且 takeover 仍零行 = 真占用）。
    return False


async def renew_session_run_lock(
    db: AsyncSession,
    session_id: str,
    *,
    owner: str,
    lease_s: float = RUN_LOCK_LEASE_S,
) -> bool:
    """持有者续约；返回 False = 锁已丢失（他人接管 / 行消失）。"""
    result = await db.execute(
        update(_lock_table())
        .where(_lock_table().c.session_id == session_id, _lock_table().c.owner == owner)
        .values(lease_until=_utcnow() + timedelta(seconds=lease_s))
    )
    await db.commit()
    return bool(result.rowcount)


async def release_session_run_lock(db: AsyncSession, session_id: str, *, owner: str) -> None:
    """持有者释放（幂等；非持有者调用零行 = 无副作用）。"""
    await db.execute(
        delete(_lock_table()).where(
            _lock_table().c.session_id == session_id, _lock_table().c.owner == owner
        )
    )
    await db.commit()


async def is_lock_held_by_other(
    db: AsyncSession, session_id: str, *, owner: str
) -> bool:
    """另一存活持有者是否占用（诊断 / 测试用；过期租约不算占用）。"""
    row = (
        await db.execute(
            select(_lock_table().c.owner, _lock_table().c.lease_until).where(
                _lock_table().c.session_id == session_id
            )
        )
    ).first()
    if row is None:
        return False
    lock_owner, lease_until = str(row[0]), row[1]
    if lock_owner == owner:
        return False
    return lease_until is not None and lease_until > _utcnow()


def _lock_table() -> Table:
    from app.models.python_exec_run import PythonExecSessionLock

    return PythonExecSessionLock.__table__
