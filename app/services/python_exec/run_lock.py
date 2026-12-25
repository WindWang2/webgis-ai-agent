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

Agent 工具面（F176）：LLM 工具 ``execute_python`` / ``python_workspace`` 经
``hold_session_run_lock`` 参与同一把锁 —— 此前它们只走进程内锁，多实例下另一
实例可在指纹复核后改写脚本，或与运行并发执行。
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import threading
import time
from typing import AsyncIterator, Callable, Optional
import uuid
import weakref

from sqlalchemy import Table, delete, insert, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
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
#: Agent 工具等待他实例持锁的上限（F176）。工具调用是交互式的（LLM 同步等待
#: 结果），远小于执行器的 600s 排队上限 —— 等不到就 typed busy 让调用方重试。
TOOL_RUN_LOCK_WAIT_MAX_S = 5.0
#: Agent 工具取锁时锁存储瞬时失联的退避基数（× 连续失败次数；在等待预算内重试）。
TOOL_RUN_LOCK_DB_RETRY_BACKOFF_S = 0.5
#: F252：跨实例异步排队容量准入锁（独立 key 命名空间，短租约）。
QUEUE_ADMISSION_LEASE_S = 15.0
QUEUE_ADMISSION_WAIT_MAX_S = 5.0
_QUEUE_ADMISSION_KEY_PREFIX = "__pyexec_queue_admission__:"

SessionFactory = Callable[[], AsyncSession]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def instance_owner() -> str:
    """进程级持有者标识（进程内唯一；跨进程必然不同）。"""
    return uuid.uuid4().hex


class SessionRunLockBusy(RuntimeError):
    """Agent 工具等待会话运行锁超时（另一实例持有）—— typed ``PYTHON_RUN_LOCK_BUSY``。"""

    code = "PYTHON_RUN_LOCK_BUSY"

    def __init__(self, session_id: str, waited_s: float) -> None:
        super().__init__(
            "Another instance holds the session run lock; "
            f"the wait budget ({waited_s:g}s) expired before dispatch."
        )
        self.session_id = session_id
        self.waited_s = waited_s


class SessionRunLockUnavailable(RuntimeError):
    """Agent 工具取锁时共享存储失联 —— typed ``PYTHON_RUN_LOCK_UNAVAILABLE``（≠ 锁被占用）。"""

    code = "PYTHON_RUN_LOCK_UNAVAILABLE"

    def __init__(self, session_id: str) -> None:
        super().__init__(
            "Session run lock store stayed unreachable; the tool did not run."
        )
        self.session_id = session_id


@dataclass
class HeldSessionRunLock:
    """Agent 工具持锁期间的句柄。"""

    #: False = 本进程无异步会话工厂，未取得跨实例锁（仅进程内锁）。
    cross_instance: bool = True
    #: True = 持有期间续约失败（他人接管 / 行消失），已请求取消本进程内任务。
    lock_lost: bool = False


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


# ── Agent 工具面（F176）───────────────────────────────────────────────────

_TOOL_QUEUE_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()
_TOOL_QUEUE_LOCKS_GUARD = threading.Lock()


def _tool_queue_lock(session_id: str) -> asyncio.Lock:
    """同进程同会话工具调用方的 FIFO 排队锁（per-loop 注册表）。

    与 ``workspace.session_workspace_lock`` 同款但**独立**：``run_python_in_session``
    在其内部持有那把锁，这里若复用同一把再调用它会自锁。有了排队锁，同进程
    争用与此前一样按 FIFO 串行（不产生 busy、不轮询 DB），只有跨实例争用才
    进入有界等待。锁序恒为 排队锁 → 跨实例锁 → ``session_workspace_lock``。
    """
    loop = asyncio.get_running_loop()
    with _TOOL_QUEUE_LOCKS_GUARD:
        per_loop = _TOOL_QUEUE_LOCKS.get(loop)
        if per_loop is None:
            per_loop = {}
            _TOOL_QUEUE_LOCKS[loop] = per_loop
        lock = per_loop.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[session_id] = lock
        return lock


def _async_session_factory() -> Optional[SessionFactory]:
    """与 ``runs`` 取锁同一异步会话工厂（``database.AsyncSessionLocal``；缺席为 None）。"""
    from app.core import database

    return database.AsyncSessionLocal


def _factory_absent_is_fatal() -> bool:
    """多实例部署（production/staging）中异步会话工厂缺席必须 fail-closed（F252）。"""
    try:
        from app.core.config import settings

        return bool(settings.is_deployed_environment())
    except Exception:  # noqa: BLE001 — 配置不可读时按多实例部署保守处理
        return True


def queue_admission_key(session_id: str) -> str:
    """异步排队准入锁的独立 key（哈希防超长/碰撞，不与运行锁共享 key）。"""
    digest = hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:32]
    return f"{_QUEUE_ADMISSION_KEY_PREFIX}{digest}"


@asynccontextmanager
async def hold_queue_admission_lock(
    db: AsyncSession,
    session_id: str,
    *,
    owner: Optional[str] = None,
    lease_s: float = QUEUE_ADMISSION_LEASE_S,
    wait_max_s: float = QUEUE_ADMISSION_WAIT_MAX_S,
) -> AsyncIterator[None]:
    """跨实例异步排队容量准入临界区（F252）。

    容量检查（DB queued 行数）+ 建行 + 入队必须在同一跨实例互斥区内完成，
    否则两个 API 实例可同时通过 ``MAX_QUEUE_PER_SESSION`` 检查。复用
    ``python_exec_session_locks`` 租约表，但使用独立 key 命名空间，不与
    运行锁（同会话串行）互相阻塞。
    """
    key = queue_admission_key(session_id)
    holder = owner or instance_owner()
    deadline = time.monotonic() + wait_max_s
    while True:
        acquired = await acquire_session_run_lock(
            db, key, run_id="queue-admission", owner=holder, lease_s=lease_s
        )
        if acquired:
            break
        if time.monotonic() >= deadline:
            raise SessionRunLockBusy(session_id, wait_max_s)
        await asyncio.sleep(RUN_LOCK_POLL_INTERVAL_S)
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        try:
            # 仅在调用方异常退出时回滚（PostgreSQL 上失败语句会留下 aborted 事务）；
            # 正常退出不回滚 —— 即便 refresh() 打开了只读事务，rollback 也会
            # expire 调用方已加载的 ORM 行，随后访问 row.created_at 会触发
            # MissingGreenlet。
            if failed and db.in_transaction():
                await db.rollback()
            await release_session_run_lock(db, key, owner=holder)
        except Exception:  # 释放失败由租约过期兜底（不掩盖调用方原始异常）
            logger.warning(
                "[python_exec_run_lock] queue admission lock release failed session=%s",
                session_id[:16], exc_info=True,
            )


@asynccontextmanager
async def hold_session_run_lock(
    session_id: str,
    *,
    run_id: str,
    cancel_event: Optional[asyncio.Event] = None,
    wait_max_s: Optional[float] = None,
    session_factory: Optional[SessionFactory] = None,
) -> AsyncIterator[HeldSessionRunLock]:
    """Agent 工具持跨实例会话运行锁执行一段工作（F176；与工作台运行 API 同一把锁）。

    - **同进程先 FIFO 串行**：同会话的工具调用按到达顺序排队（同此前的进程内锁
      语义，不产生 busy），只有另一实例持锁才进入有界等待；
    - **有界等待**：``wait_max_s``（默认 ``TOOL_RUN_LOCK_WAIT_MAX_S``）内轮询取锁，
      超时抛 typed ``SessionRunLockBusy`` —— 调用方不执行；
    - **持有期间后台续约**（工作可超过租约：``execute_python`` 最长 120s+）；续约
      返回 False（他人接管 / 行消失）→ 置位 ``cancel_event`` 取消本进程内任务
      （与 ``runs`` 看门狗同一纪律）并经 ``HeldSessionRunLock.lock_lost`` 披露；
    - **任何出口都释放**（先 rollback 再释放；释放失败由租约过期兜底）；
    - 异步会话工厂缺席（Celery worker 进程不建 AsyncEngine）→ 无跨实例语义，退化
      为仅进程内锁并告警（行为同此前）；工厂在位但锁存储失联 → typed
      ``SessionRunLockUnavailable``，不执行（与 ``runs`` 同步路径 503 同口径）。
    """
    async with _tool_queue_lock(session_id):
        factory = session_factory or _async_session_factory()
        if factory is None:
            if _factory_absent_is_fatal():
                # F252：多实例部署（production/staging，含 Celery worker）中
                # 工厂缺席时不能退化为仅进程内锁 —— 跨实例并发会破坏会话
                # 串行/工作区隔离；fail-closed 让工具以 typed 不可用拒绝执行。
                raise SessionRunLockUnavailable(session_id)
            logger.warning(
                "[python_exec_run_lock] async session factory unavailable — tool runs "
                "without the cross-instance session lock (in-process lock only) session=%s",
                session_id[:16],
            )
            yield HeldSessionRunLock(cross_instance=False)
            return
        owner = instance_owner()
        wait_s = TOOL_RUN_LOCK_WAIT_MAX_S if wait_max_s is None else wait_max_s
        await _acquire_tool_lock(
            factory, session_id, owner=owner, run_id=run_id, wait_max_s=wait_s
        )
        held = HeldSessionRunLock()
        renewer = asyncio.create_task(
            _renew_tool_lock(
                factory, session_id, owner=owner, held=held, cancel_event=cancel_event
            ),
            name=f"pyexec-toollock-{session_id[:12]}",
        )
        try:
            yield held
        finally:
            # shield：工具超时取消等收尾路径不得打断释放（否则锁行滞留到租约过期）。
            await asyncio.shield(
                _release_tool_lock(factory, session_id, owner=owner, renewer=renewer)
            )


async def _acquire_tool_lock(
    factory: SessionFactory,
    session_id: str,
    *,
    owner: str,
    run_id: str,
    wait_max_s: float,
) -> None:
    """有界等待取锁；超时按最后一次失败的性质区分 typed busy / unavailable。"""
    deadline = time.monotonic() + wait_max_s
    transient_errors = 0
    store_error: Optional[BaseException] = None
    while True:
        try:
            async with factory() as db:
                acquired = await acquire_session_run_lock(
                    db, session_id, run_id=run_id, owner=owner, lease_s=RUN_LOCK_LEASE_S
                )
            if acquired:
                return
            store_error = None
        except DBAPIError as exc:
            # 锁存储瞬时失联 ≠ 锁被占用：预算内退避重试。「INSERT 已提交、回执
            # 丢失」时补做一次 owner 条件释放，免得本进程自己的锁行滞留到租约
            # 过期、会话被自己阻塞 150s。
            store_error = exc
            transient_errors += 1
            # 存储失联时这次释放多半同样失败（预期内）—— 只留 debug，不刷告警。
            await _release_quietly(factory, session_id, owner=owner, warn=False)
        if time.monotonic() >= deadline:
            if store_error is not None:
                raise SessionRunLockUnavailable(session_id) from store_error
            raise SessionRunLockBusy(session_id, wait_max_s)
        if store_error is None:
            await asyncio.sleep(RUN_LOCK_POLL_INTERVAL_S)
        else:
            await asyncio.sleep(min(TOOL_RUN_LOCK_DB_RETRY_BACKOFF_S * transient_errors, 2.0))


async def _renew_tool_lock(
    factory: SessionFactory,
    session_id: str,
    *,
    owner: str,
    held: HeldSessionRunLock,
    cancel_event: Optional[asyncio.Event],
) -> None:
    """持锁期间续约；续约失败 → 取消本进程内任务（互斥可能已被他人接管）。"""
    while True:
        await asyncio.sleep(RUN_LOCK_RENEW_INTERVAL_S)
        try:
            async with factory() as rdb:
                ok = await renew_session_run_lock(
                    rdb, session_id, owner=owner, lease_s=RUN_LOCK_LEASE_S
                )
        except Exception:  # 瞬时抖动重试，租约兜底（与 runs 看门狗同款；续约 False 才是丢锁）
            logger.warning(
                "[python_exec_run_lock] tool lock renew error session=%s", session_id[:16]
            )
            continue
        if not ok:
            logger.warning(
                "[python_exec_run_lock] session run lock lost session=%s — cancelling "
                "in-process tool work",
                session_id[:16],
            )
            held.lock_lost = True
            if cancel_event is not None:
                cancel_event.set()
            return


async def _release_tool_lock(
    factory: SessionFactory,
    session_id: str,
    *,
    owner: str,
    renewer: Optional[asyncio.Task[None]],
) -> None:
    if renewer is not None:
        renewer.cancel()
        await asyncio.gather(renewer, return_exceptions=True)
    await _release_quietly(factory, session_id, owner=owner)


async def _release_quietly(
    factory: SessionFactory, session_id: str, *, owner: str, warn: bool = True
) -> None:
    """尽力而为释放：先 rollback 再释放（PostgreSQL 上语句失败后事务处于 aborted 态）。"""
    try:
        async with factory() as db:
            await db.rollback()
            await release_session_run_lock(db, session_id, owner=owner)
    except Exception:  # 租约本身兜底过期：释放失败不以异常取代调用方的原始结果
        log = logger.warning if warn else logger.debug
        log(
            "[python_exec_run_lock] tool lock release failed session=%s",
            session_id[:16], exc_info=True,
        )
