"""Python 执行工作台异步执行器（ADR-0348 WP1 / WP2）。

进程内 asyncio 派发：``python_exec_runs`` 行（``queued`` → ``running`` →
终态）即 durable 事实源；同一会话的运行按提交序**串行**执行（执行体仍是
``runner.run_python_in_session``，沙箱语义零改动 —— 不引入第二执行面）。

为何不接 Celery（DECISIONS D1，ADR-0348 详述）：
1. 无 Redis 部署/测试环境 ``task_always_eager=True``，``send_task`` 在
   请求线程内同步直调 —— POST 无法「立即返回 run_id」；
2. 沙箱会话锁是 per-event-loop ``asyncio.Lock``，worker 里每任务新 loop
   会让串行化失效；
3. 取消要亚秒级送达执行体（DB 轮询看门狗是 2.5s 粒度）。

进程内注册表面（``cancel`` 端点的中断通道）：
- ``_ACTIVE``：run_id → 取消句柄（``asyncio.Event``）—— 同步与异步运行
  共用（同步 POST 的执行协程也经 ``register_active`` 登记）；
- ``_QUEUES``：session_id → 待执行 payload FIFO（单消费者 task 串行排空）；
- ``_INFLIGHT``：已出队、认领/执行中的 run_id（孤儿清扫的对账面，避免
  popleft→claim 间隙误判已受理任务丢失）；
- ``_SUBMIT_LOCKS``：会话提交临界区锁（保证 post-commit enqueue 顺序与
  提交序一致，避免并发 POST 乱序）。

边界（诚实披露）：进程重启后 running/queued 行失去内存载荷，由 lease
清扫收敛为 failed（typed ``PYTHON_RUN_EXECUTOR_LOST``）；多进程部署下
取消/串行化为尽力而为（与 v1 cancel 同边界，typed 披露）。
"""
from __future__ import annotations

import asyncio
import logging
import weakref
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

#: 同会话排队帽（超出 → 409 typed ``PYTHON_QUEUE_FULL``，防排队刷库）。
MAX_QUEUE_PER_SESSION = 8
#: cancel 端点等待执行体中断收口的有界窗口（kill 2s + drain 2s + 余量）。
CANCEL_REAP_WAIT_S = 6.0


class QueueFullError(Exception):
    """同会话排队数超帽（路由层翻译为 409 typed）。"""


@dataclass
class ActiveRun:
    """一次在途运行的取消句柄（同步/异步共用）。"""

    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    started_monotonic: float = 0.0
    #: ADR-0354 WP3：跨实例运行锁丢失（看门狗续约失败）时置位——
    #: 收口路径据此以 typed ``PYTHON_RUN_LOCK_LOST`` 披露。
    lock_lost: bool = False
    #: 用户经 cancel 端点主动取消（``request_cancel`` 置位）。锁丢失与
    #: 用户取消同时发生时，收口路径据此优先保留用户取消语义，不把
    #: 用户主动取消误标为 ``PYTHON_RUN_LOCK_LOST``。
    user_cancel_requested: bool = False


@dataclass
class QueuedPayload:
    """异步运行的执行载荷（代码不落库，随队列驻留内存 —— 隐私口径不变）。"""

    run_id: str
    session_id: str
    code: Optional[str] = None
    script_path: Optional[str] = None
    save_as: Optional[str] = None
    args: Optional[list[str]] = None
    input_refs: Optional[list[str]] = None
    timeout_s: Optional[int] = None


_ACTIVE: dict[str, ActiveRun] = {}
_QUEUES: dict[str, deque[QueuedPayload]] = {}
#: 已出队但尚未完成认领/执行的 run_id（清扫白名单）。
_INFLIGHT: dict[str, str] = {}
_SUBMIT_LOCKS: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_DISPATCHERS: dict[str, asyncio.Task[None]] = {}
#: 任务集合防 GC（asyncio 文档要求强引用在途 task）。
_DISPATCH_TASKS: set[asyncio.Task[None]] = set()


def register_active(run_id: str) -> ActiveRun:
    """登记在途运行的取消句柄（cancel 端点的中断通道）。"""
    import time

    handle = ActiveRun(started_monotonic=time.monotonic())
    _ACTIVE[run_id] = handle
    return handle


def unregister_active(run_id: str) -> None:
    _ACTIVE.pop(run_id, None)


def cancel_event_for(run_id: str) -> Optional[asyncio.Event]:
    handle = _ACTIVE.get(run_id)
    return handle.cancel_event if handle is not None else None


def is_active(run_id: str) -> bool:
    return run_id in _ACTIVE


def queued_count(session_id: str) -> int:
    return len(_QUEUES.get(session_id, ()))


def queue_of(session_id: str) -> tuple[QueuedPayload, ...]:
    """会话队列的只读视图（孤儿清扫的对账面）。"""
    return tuple(_QUEUES.get(session_id, ()))


def tracked_run_ids(session_id: str) -> set[str]:
    """队列 + 认领中 + 活跃执行的 run_id（孤儿/租约清扫白名单）。"""
    tracked = {p.run_id for p in _QUEUES.get(session_id, ())}
    tracked.update(run_id for run_id, sid in _INFLIGHT.items() if sid == session_id)
    return tracked


def submission_lock(session_id: str) -> asyncio.Lock:
    """会话提交临界区锁（FIFO 的原子分配点）。"""
    lock = _SUBMIT_LOCKS.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _SUBMIT_LOCKS[session_id] = lock
    return lock


def remove_queued(run_id: str) -> bool:
    """取消尚未认领的 payload（释放排队帽）；返回是否命中。

    不删除空 deque：旧 dispatcher 仍在执行前一个 payload，随后提交的新
    payload 必须继续进入同一队列（review P1-1）。
    """
    for queue in _QUEUES.values():
        for idx, payload in enumerate(queue):
            if payload.run_id == run_id:
                del queue[idx]
                return True
    return False


def enqueue(payload: QueuedPayload) -> int:
    """入队并保证该会话的单消费者派发 task 在跑；返回排队位置（0 = 下一个执行）。"""
    queue = _QUEUES.setdefault(payload.session_id, deque())
    if len(queue) >= MAX_QUEUE_PER_SESSION:
        raise QueueFullError(
            f"session {payload.session_id} async queue is full "
            f"(>{MAX_QUEUE_PER_SESSION} pending runs)"
        )
    queue.append(payload)
    position = len(queue) - 1
    _ensure_dispatcher(payload.session_id)
    return position


def _ensure_dispatcher(session_id: str) -> None:
    existing = _DISPATCHERS.get(session_id)
    if existing is not None and not existing.done():
        return
    task = asyncio.create_task(_drain_session(session_id), name=f"pyexec-dispatch-{session_id[:12]}")
    _DISPATCHERS[session_id] = task
    _DISPATCH_TASKS.add(task)
    task.add_done_callback(_DISPATCH_TASKS.discard)


async def _drain_session(session_id: str) -> None:
    """单消费者：按 FIFO 逐个执行（串行由本循环 + 沙箱会话锁双保险）。"""
    from app.services.python_exec import runs as run_store  # 延迟导入（runs → executor 环）

    queue = _QUEUES.get(session_id)
    if queue is None:
        return
    try:
        while queue:
            payload = queue.popleft()
            # popleft→claim 之间无 await，但 execute_queued_run 内 await 期间
            # 必须仍在清扫白名单（P1-1）。
            _INFLIGHT[payload.run_id] = payload.session_id
            try:
                await run_store.execute_queued_run(payload)
            except asyncio.CancelledError:
                raise  # 关停取消：绝不允许被吞掉后继续排空队列（ADR-0354 review）
            except Exception:  # noqa: BLE001 — 单次执行故障不拖垮队列
                logger.exception(
                    "[python_exec_executor] queued run failed run=%s session=%s",
                    payload.run_id,
                    session_id[:16],
                )
            finally:
                _INFLIGHT.pop(payload.run_id, None)
    finally:
        current = asyncio.current_task()
        if _DISPATCHERS.get(session_id) is current:
            _DISPATCHERS.pop(session_id, None)
        if not queue and _QUEUES.get(session_id) is queue:
            _QUEUES.pop(session_id, None)
        elif _QUEUES.get(session_id) is not queue and _QUEUES.get(session_id):
            # 防御：若未来再次出现新 deque，旧 dispatcher 结束后必须接力。
            _ensure_dispatcher(session_id)


def request_cancel(run_id: str) -> bool:
    """向在途运行投递取消信号（同进程）；返回是否命中注册表。

    同时置位 ``user_cancel_requested``（review：锁丢失与用户取消同时
    发生时，收口路径优先保留用户取消语义，不误标 ``LOCK_LOST``）。
    """
    handle = _ACTIVE.get(run_id)
    if handle is None:
        return False
    handle.user_cancel_requested = True
    handle.cancel_event.set()
    return True
