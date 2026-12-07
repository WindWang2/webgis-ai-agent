"""Distributed per-session lock for multi-worker safety (CONCURRENCY-V2).

The architecture is single-process-per-pod by design (Pi subprocess ownership +
localhost HTTP callback, ADR-0006). But production k8s runs replicas:2 + HPA, so
two pods can process the same session concurrently unless routing is sticky.
This module provides defense-in-depth: a Redis-backed per-session lock so a
MapSpec mutation (or any critical per-session section) is mutually exclusive
across pods when Redis is reachable, with a transparent fallback to an in-process
asyncio.Lock when Redis is unavailable (single-worker / test / outage).

Contract:
- ``async with session_lock(session_id): ...`` — mutually exclusive per session.
- Resilient (review P2-1): a Redis error at acquire time (incl. post-startup
  outages) degrades to an in-process lock for that acquisition — it NEVER raises
  unhandled or blocks the request indefinitely.
- TTL + token-checked Lua release so a slow holder never releases a different
  owner's lock; best-effort renewal while held.
- The in-process fallback registry is bounded with waiter-aware eviction (review
  P2-5): only locks that are unlocked with zero waiters are evictable.
"""
from __future__ import annotations

import asyncio
import os
import logging
import secrets
import threading
import weakref
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import AsyncIterator, Dict, Optional, Self

logger = logging.getLogger(__name__)

#: F12: 旧 loop 上 client 的异步关闭任务是 fire-and-forget —— 丢弃引用会让它
#: 在运行前被 GC，且对任何 background-task drain 不可见。保持强引用直到任务
#: 完成（与 execution_engine 的 _background_tasks 同一模式）。
_client_close_tasks: set = set()


def _track_client_close(task: asyncio.Task) -> None:
    _client_close_tasks.add(task)
    task.add_done_callback(_client_close_tasks.discard)


# #1690：release() 的 Redis DEL 同样是 fire-and-forget —— 与 client close 同一
# 条 F12 纪律：强引用保持到任务完成，否则 GC 压力下 DEL 可能在发出前就被回收，
# 且对任何 background-task drain 不可见（此前 release 路径零覆盖）。
_release_tasks: set = set()


def _track_release(task: asyncio.Task) -> None:
    _release_tasks.add(task)
    task.add_done_callback(_release_tasks.discard)

_DEFAULT_TTL_MS = 30_000          # 30s base TTL
_DEFAULT_ACQUIRE_TIMEOUT_S = 30.0 # 30s acquire budget (matches cartographic observation holders)
_RENEW_INTERVAL_S = 8.0           # renew well before TTL expiry
# B-4：同步上下文递交释放的有界等待（清理路径不可无界阻塞；超时后 TTL 兜底）。
_SYNC_RELEASE_TIMEOUT_S = 5.0
_FALLBACK_CAP = 4096              # bound the in-process fallback registry
# Lua: release only if we still own the token (avoid releasing another's lock).
_RELEASE_SCRIPT = (
    b"if redis.call('get', KEYS[1]) == ARGV[1] then "
    b"return redis.call('del', KEYS[1]) else return 0 end"
)

# #397: token-checked renewal. A plain pexpire would blindly extend whatever
# value the key holds — including the NEW owner's token after ours expired and
# was re-acquired — silently breaking mutual exclusion. Renew only if the key
# still holds OUR token; a 0 return means ownership was lost and the loop stops.
_RENEW_SCRIPT = (
    b"if redis.call('get', KEYS[1]) == ARGV[1] then "
    b"return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
)


class LockError(Exception):
    """Base error for session lock failures."""


class LockContentionError(TimeoutError, LockError):
    """Raised when lock cannot be acquired within the deadline due to contention."""


class LockDegradedError(LockError):
    """Raised when Redis acquire fails and fail_on_degraded is True."""


class LockLostError(LockError):
    """Raised when lock ownership is lost during the critical section."""


class _InProcessLock:
    """Thin wrapper so the fallback path has the same context-manager API with timeout support."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    @property
    def idle(self) -> bool:
        """True iff unlocked AND no waiters — safe to evict (review P2-5)."""
        return (not self._lock.locked()) and (not self._lock._waiters)

    async def acquire(self, timeout_s: Optional[float] = None) -> None:
        if timeout_s is not None and timeout_s > 0:
            try:
                await asyncio.wait_for(self._lock.acquire(), timeout=timeout_s)
            except (asyncio.TimeoutError, TimeoutError):
                raise LockContentionError(
                    f"session in-process lock contention: could not acquire within {timeout_s:.1f}s"
                )
        else:
            await self._lock.acquire()

    def locked(self) -> bool:
        return self._lock.locked()

    def release(self) -> None:
        self._lock.release()

    async def __aenter__(self) -> Self:
        await self.acquire()
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()


class _ResilientSessionLock:
    """One-shot per-session lock: Redis when reachable, in-process on any error.

    Acquisition never raises an unhandled Redis error: on connection failure /
    timeout it logs once and falls back to the supplied in-process lock so the
    caller's critical section is still serialized within the process.
    """

    def __init__(
        self,
        client: object,
        key: str,
        fallback: _InProcessLock,
        ttl_ms: int = _DEFAULT_TTL_MS,
        acquire_timeout_s: float = _DEFAULT_ACQUIRE_TIMEOUT_S,
        fail_on_degraded: bool = False,
        fail_on_lost: bool = False,
        redis_configured: bool = False,
    ):
        self._client = client
        self._key = key
        self._fallback = fallback
        self._ttl_ms = ttl_ms
        self._acquire_timeout_s = acquire_timeout_s
        self._fail_on_degraded = fail_on_degraded
        self._fail_on_lost = fail_on_lost
        self._redis_configured = redis_configured
        self._mode: str = "inprocess"   # "redis" | "inprocess" | "degraded"
        self._token: Optional[str] = None
        self._renewer: Optional[asyncio.Task] = None
        self._lost: bool = False
        # B-4（review-fix-rereview-20261108）：redis 模式下记录 acquire 所在
        # loop —— 同步上下文释放时把 DEL 递交回该 loop（redis-py 连接池
        # loop 亲和，临时 asyncio.run 循环上必失败）。
        self._bound_loop: Optional[asyncio.AbstractEventLoop] = None
        # Object-local ownership, unlike fallback.locked() (which may be held
        # by a different acquisition after this one has been released).
        self._held: bool = False

    @property
    def mode(self) -> str:
        """Lock acquisition mode: 'redis', 'inprocess', or 'degraded'."""
        return self._mode

    @property
    def is_redis_backed(self) -> bool:
        """True if lock is actively held in Redis."""
        return self._mode == "redis"

    @property
    def is_degraded(self) -> bool:
        """True if Redis was configured but failed to acquire, degrading to in-process."""
        return self._mode == "degraded"

    @property
    def lost(self) -> bool:
        """True if Redis lock ownership was lost during the critical section."""
        return self._lost

    @property
    def is_locked(self) -> bool:
        if self._mode == "redis":
            return bool(self._token and not self._lost)
        return self._fallback._lock.locked()

    def locked(self) -> bool:
        return self.is_locked

    async def acquire(self, timeout_s: Optional[float] = None) -> "_ResilientSessionLock":
        if timeout_s is not None:
            old_timeout = self._acquire_timeout_s
            self._acquire_timeout_s = timeout_s
            try:
                return await self.__aenter__()
            finally:
                self._acquire_timeout_s = old_timeout
        return await self.__aenter__()

    def release(self) -> None:
        self._held = False
        if self._mode == "redis":
            if self._renewer:
                self._renewer.cancel()
            if self._token and not self._lost and self._client is not None:
                # #1690：release 跑在清理路径（finally / done-callback）—— 取协程与
                # 调度的任何失败都必须可观测且绝不向上抛（收窄旧的宽 except 语义）。
                try:
                    coro = self._client.eval(_RELEASE_SCRIPT, 1, self._key, self._token)
                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        loop = None
                    if loop is not None and not loop.is_closed():
                        # #1690：F12 强引用纪律（同 _track_client_close）—— 保持到 DEL
                        # 完成，绝不让 GC 提前回收。旧代码丢弃 create_task 返回值，
                        # DEL 是否发出不可观测。
                        _track_release(loop.create_task(coro))
                    elif (
                        self._bound_loop is not None
                        and self._bound_loop.is_running()
                        and self._bound_loop is not loop
                    ):
                        # B-4（review-fix-rereview-20261108）：无运行 loop 的同步
                        # 上下文（工作线程）—— 把 DEL 递交到 client 绑定的 loop。
                        # 此前 asyncio.run 临时循环上 redis-py 连接池（loop 亲和）
                        # 必失败：DEL 从未生效，同 session 后续 acquire 全排队到
                        # TTL 自然过期，且每次释放创建/销毁一个事件循环。
                        # 有界等待（清理路径不可无界阻塞）；超时/失败可观测，
                        # TTL 仍是兜底。
                        try:
                            fut = asyncio.run_coroutine_threadsafe(coro, self._bound_loop)
                            _track_release(fut)
                            fut.result(timeout=_SYNC_RELEASE_TIMEOUT_S)
                        except Exception as e:  # noqa: BLE001 — 可观测但不致命
                            logger.warning(
                                "session lock sync release failed for %s: %s "
                                "(lock will expire at TTL)",
                                self._key, e,
                            )
                    else:
                        # #1690 语义保持：无运行 loop 且绑定 loop 不可递交（关停/
                        # 孤立对象）—— 不再 asyncio.run 一个必败的临时循环；诚实
                        # 记 warning，锁等 TTL 过期。
                        # R2-N6：已创建的 coro 显式关闭 —— 不泄漏 "coroutine
                        # was never awaited" RuntimeWarning。
                        coro.close()
                        logger.warning(
                            "session lock sync release for %s has no usable event "
                            "loop (client loop closed/unbound) — relying on TTL expiry",
                            self._key,
                        )
                except Exception as e:  # noqa: BLE001 — 可观测但不致命
                    logger.warning(
                        "session lock release scheduling failed for %s: %s",
                        self._key, e,
                    )
        else:
            self._fallback.release()

    async def __aenter__(self) -> Self:
        if self._client is not None:
            try:
                self._token = secrets.token_hex(16)
                # #1694 PERF-P3-02：__aenter__ 必在运行中的 loop 内 —— 用
                # get_running_loop() 取代弃用的 get_event_loop()（后者在无
                # 当前 loop 的上下文会静默新建，loop 亲和性判断失真）。
                deadline = asyncio.get_running_loop().time() + self._acquire_timeout_s
                while True:
                    ok = await self._client.set(
                        self._key, self._token, nx=True, px=self._ttl_ms
                    )
                    if ok:
                        self._mode = "redis"
                        self._held = True
                        self._bound_loop = asyncio.get_running_loop()
                        self._renewer = asyncio.create_task(self._renew_loop())
                        return self
                    if asyncio.get_running_loop().time() > deadline:
                        raise LockContentionError(
                            f"session lock contention: could not acquire {self._key} in {self._acquire_timeout_s:.1f}s"
                        )
                    await asyncio.sleep(0.05)
            except (LockContentionError, TimeoutError, asyncio.TimeoutError):
                # Genuine contention (another owner holds it): do NOT silently
                # fall back — that would break cross-pod mutual exclusion. Re-raise
                # so the caller surfaces a real "busy" rather than a lost update.
                raise
            except Exception as e:
                # Redis unavailable / errored → degrade to in-process for this
                # acquisition. Observable, non-fatal unless fail_on_degraded=True.
                if self._fail_on_degraded:
                    raise LockDegradedError(
                        f"session lock Redis acquire failed for {self._key} (fail_on_degraded=True): {e}"
                    ) from e
                logger.warning(
                    "session lock Redis acquire failed for %s, degrading to in-process: %s",
                    self._key, e,
                )
                self._mode = "degraded"
                self._token = None
        elif self._redis_configured:
            # Redis was configured in environment but client failed initialization
            self._mode = "degraded"
            if self._fail_on_degraded:
                raise LockDegradedError(
                    f"session lock Redis client unavailable for {self._key} (fail_on_degraded=True)"
                )

        # In-process fallback (also the path when no client is configured).
        await self._fallback.acquire(timeout_s=self._acquire_timeout_s)
        self._held = True
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._held = False
        if self._mode == "redis":
            if self._renewer:
                self._renewer.cancel()
                try:
                    await self._renewer
                except (asyncio.CancelledError, Exception):
                    pass
            if self._token and not self._lost:
                try:
                    await self._client.eval(_RELEASE_SCRIPT, 1, self._key, self._token)
                except Exception as e:  # release failure is observable but non-fatal
                    logger.warning("session lock release failed for %s: %s", self._key, e)
            if self._lost and self._fail_on_lost and exc_type is None:
                raise LockLostError(
                    f"session lock ownership for {self._key} was lost during the critical section"
                )
        else:
            self._fallback.release()

    async def _renew_loop(self) -> None:
        """Extend the TTL while held so a slow operation doesn't lose ownership.

        Renewal 异常（Redis 抖动）按 best-effort 重试；但连续失败跨越一个
        完整 TTL 窗口后，锁必然已过期（最后一次成功续约距今 > TTL），此时
        必须如实置位 ``lost`` 并停止续约 —— 否则 ``fail_on_lost`` 调用方会
        在无锁状态下无限写下去（跨 Pod 互斥被静默丢弃，audit 05 #4）。
        预算内的瞬时抖动仍被容忍，不改变既有语义。
        """
        renew_failures = 0
        try:
            while True:
                await asyncio.sleep(_RENEW_INTERVAL_S)
                try:
                    renewed = await self._client.eval(
                        _RENEW_SCRIPT, 1, self._key, self._token, self._ttl_ms
                    )
                except Exception:
                    # 连续失败预算：floor(ttl/间隔)+1 次失败即覆盖整个 TTL 窗口
                    # （整数毫秒运算避免浮点边界；下限 2：至少两次才判定，
                    # 避免单次毛刺误报丢失）。默认 ttl=30s/间隔=8s → 4 次失败
                    # = 32s > 30s TTL，判定时锁必然已过期。
                    renew_failures += 1
                    interval_ms = max(int(_RENEW_INTERVAL_S * 1000), 1)
                    # R1 review note：budget×interval 即丢失检测延迟下界。小 ttl（如
                    # ttl_ms < interval_ms×2）会顶到 max(...,2) 下限，检测延迟被拉长到
                    # 2×interval —— 调用方传小 ttl 时应同步调小 renew interval。
                    budget = max(self._ttl_ms // interval_ms + 1, 2)
                    if renew_failures >= budget:
                        self._lost = True
                        logger.warning(
                            "session lock renew for %s failed %d consecutive times "
                            "(> TTL window) — marking lock lost and stopping renewal",
                            self._key, renew_failures,
                        )
                        break
                    continue  # best-effort; the initial TTL still bounds stale locks
                renew_failures = 0
                if not renewed:
                    # Key expired and someone else owns it (or it vanished) —
                    # mark as lost and stop extending a lock we no longer hold.
                    self._lost = True
                    logger.warning(
                        "session lock renew lost ownership of %s — stopping renewal",
                        self._key,
                    )
                    break
        except asyncio.CancelledError:
            pass


class SessionLockRegistry:
    """Per-session lock registry: Redis-backed when available, else in-process.

    Re-verifies Redis reachability periodically (does not cache the "unavailable"
    decision forever — review P2-1) and bounds the in-process fallback table with
    waiter-aware eviction (review P2-5).
    """

    def __init__(self) -> None:
        self._client = None
        # The cached client's connection pool is bound to the event loop that
        # was running when it was created (F12); tracked here so a loop change
        # (event-loop restart, pytest per-test loops) triggers a rebuild.
        self._bound_loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_check_s: float = 0.0
        self._fallback_locks: Dict[str, _InProcessLock] = {}
        # #1681（loop-affinity）：in-process 回退锁按运行 loop 分桶持有 ——
        # asyncio.Lock 在首次「有竞争」的 await 时绑定所在 loop，跨 loop 复用
        # 同一把锁会 RuntimeError / 静默双持。旧实现在 loop 变化时 clear()
        # **整张**表：那会连其它存活 loop（如 geocompute 专用 bridge loop，
        # _async_bridge）的锁一起销毁，导致同一 loop 的后续 acquire 拿到新锁
        # 而双持（Redis 降级期进程内互斥静默失效）。改为每 loop 一张表
        # （session_data_redis._loop_clients / health._refresh_guards 同款
        # per-loop 模式）：条目随 loop GC 自动回收（WeakKeyDictionary），
        # 已关闭 loop 的死桶显式扫除。跨 loop 的互斥缺口是 asyncio.Lock 的
        # 硬约束（ADR-0096 既有结论），per-loop 分桶至少保证**每个 loop
        # 内部**的互斥不再被别的 loop 的调用摧毁。
        self._fallback_by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[str, _InProcessLock]]" = (
            weakref.WeakKeyDictionary()
        )
        # 多线程多 loop（REST loop ↔ bridge loop）可并发调用 _fallback_lock，
        # 分桶表的遍历/写与 threading 侧同纪律加锁（session_data_redis
        # 的 _client_lock 同款）。
        self._fallback_guard = threading.Lock()

    @staticmethod
    async def _close_client(client: object) -> None:
        """Best-effort close of a client bound to a dead loop; failures expected."""
        try:
            await client.aclose()
        except Exception:
            pass

    def _get_client(self) -> Optional[object]:
        import time as _time
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        # F12: if the running loop changed, the cached client's pool is bound to
        # the old (likely closed) loop — every op raises "Event loop is closed"
        # and locking silently degrades to in-process. Rebuild on the current
        # loop (same pattern as RedisRateLimiter._ensure_client /
        # RedisSessionStore._ensure_connected).
        if self._client is not None and self._bound_loop is not loop:
            old, self._client = self._client, None
            self._bound_loop = None
            self._last_check_s = 0.0  # don't let the 60s re-verify gate delay the rebuild
            if loop is not None:
                # F12: 保持强引用直到关闭任务完成 —— create_task 的返回值被丢弃
                # 时任务可能在运行前就被 GC，且对 background-task drain 不可见。
                _track_client_close(loop.create_task(self._close_client(old)))
        now = _time.monotonic()
        # Re-verify at most every 60s so a transient Redis outage is recovered.
        if self._client is not None or (now - self._last_check_s) < 60.0:
            return self._client
        self._last_check_s = now
        # E-9（#900）：Settings 优先（单一事实来源），env 直读兜底以支持
        # 运行期/测试在 settings 装配后改写 REDIS_URL 的既有语义（#745 测试）。
        from app.core.config import settings as _settings

        redis_url = os.getenv("REDIS_URL") or _settings.REDIS_URL or None
        use_redis = os.getenv("USE_REDIS", "").lower() in ("true", "1", "yes") or bool(_settings.USE_REDIS)
        if not redis_url or not use_redis:
            return None
        try:
            import redis.asyncio as aioredis  # local import: don't pay cost if unused
            # #745: bound the client — without socket timeouts a half-open
            # Redis connection blocks the SET NX await forever; the 10 s
            # acquire deadline is only checked BETWEEN attempts, so every
            # MapSpec mutation + ACK evaluation hung on the request path
            # instead of degrading to the in-process fallback (the exact
            # resilience scenario this module exists for). Values ≤ the
            # acquire deadline so the except-fallback fires inside ~10 s.
            self._client = aioredis.from_url(
                redis_url,
                decode_responses=False,
                socket_timeout=2.0,
                socket_connect_timeout=2.0,
            )
            self._bound_loop = loop
            logger.info("SessionLockRegistry: Redis-backed distributed locks enabled")
        except Exception as e:  # noqa: BLE001
            logger.warning("SessionLockRegistry: Redis unavailable, using in-process locks: %s", e)
            self._client = None
        return self._client

    def _fallback_lock(self, session_id: str) -> _InProcessLock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            # 无运行 loop（同步调用方/关停路径）：用无 loop 桶（锁同样惰性
            # 绑定，首次竞争的 await 落在使用方自己的 loop 上）。
            bucket = self._fallback_locks
        else:
            # #1681：只回收已关闭 loop 的死桶，绝不再整表 clear()。
            with self._fallback_guard:
                for dead in [lp for lp in self._fallback_by_loop if lp.is_closed()]:
                    self._fallback_by_loop.pop(dead, None)
                bucket = self._fallback_by_loop.setdefault(loop, {})
        lock = bucket.get(session_id)
        if lock is None:
            self._evict_idle_fallbacks(bucket)
            lock = _InProcessLock()
            bucket[session_id] = lock
        return lock

    def _evict_idle_fallbacks(self, bucket: Dict[str, _InProcessLock]) -> None:
        """Bound one fallback bucket: drop only unlocked, zero-waiter locks."""
        if len(bucket) < _FALLBACK_CAP:
            return
        for sid in [s for s, lk in bucket.items() if lk.idle]:
            bucket.pop(sid, None)
            if len(bucket) < _FALLBACK_CAP * 3 // 4:
                break

    def _is_redis_configured(self) -> bool:
        from app.core.config import settings as _settings
        redis_url = os.getenv("REDIS_URL") or _settings.REDIS_URL or None
        use_redis = os.getenv("USE_REDIS", "").lower() in ("true", "1", "yes") or bool(_settings.USE_REDIS)
        return bool(redis_url and use_redis)

    def lock(
        self,
        session_id: str,
        ttl_ms: int = _DEFAULT_TTL_MS,
        acquire_timeout_s: float = _DEFAULT_ACQUIRE_TIMEOUT_S,
        fail_on_degraded: Optional[bool] = None,
        fail_on_lost: Optional[bool] = None,
    ):
        """Return an async context manager mutually exclusive for ``session_id``."""
        client = self._get_client()
        configured = self._is_redis_configured()
        if fail_on_degraded is None:
            fail_on_degraded = configured
        if fail_on_lost is None:
            fail_on_lost = configured
        fallback = self._fallback_lock(session_id)
        return _ResilientSessionLock(
            client,
            f"webgis:sessionlock:{session_id}",
            fallback,
            ttl_ms=ttl_ms,
            acquire_timeout_s=acquire_timeout_s,
            fail_on_degraded=fail_on_degraded,
            fail_on_lost=fail_on_lost,
            redis_configured=self._is_redis_configured(),
        )


# Module-level singleton. Production uses Redis; tests (USE_REDIS=false) get
# in-process locks. Either way the per-session mutual exclusion holds within a
# process; Redis extends it across pods.
session_lock_registry = SessionLockRegistry()


def session_lock(
    session_id: str,
    ttl_ms: int = _DEFAULT_TTL_MS,
    acquire_timeout_s: float = _DEFAULT_ACQUIRE_TIMEOUT_S,
    fail_on_degraded: Optional[bool] = None,
    fail_on_lost: Optional[bool] = None,
) -> _ResilientSessionLock:
    """Return an async context manager mutually exclusive for session_id."""
    return session_lock_registry.lock(
        session_id,
        ttl_ms=ttl_ms,
        acquire_timeout_s=acquire_timeout_s,
        fail_on_degraded=fail_on_degraded,
        fail_on_lost=fail_on_lost,
    )


class _SessionLockScope:
    """Revocable capability inherited only by work spawned inside a turn."""

    def __init__(self, session_id: str, lock: _ResilientSessionLock) -> None:
        self.session_id = session_id
        self.lock = lock
        self.active = True
        # Tool tasks in one turn still need to serialize read/modify/write.
        self.mutex = asyncio.Lock()
        self.borrower: Optional[asyncio.Task] = None

    @property
    def lost(self) -> bool:
        return not self.active or not self.lock._held or self.lock.lost


_BOUND_SESSION_LOCK: ContextVar[Optional[_SessionLockScope]] = ContextVar(
    "bound_session_lock", default=None,
)


@dataclass(frozen=True)
class _SessionLockBinding:
    token: Token
    scope: Optional[_SessionLockScope]


def bind_session_lock(session_id: str, lock: object) -> _SessionLockBinding:
    """Publish a real, already acquired same-session lock to turn descendants.

    A session name, arbitrary object, or another owner's locked fallback is
    not proof of ownership. Stream acquisition may run in a helper task, so
    validation uses the actual acquisition object, not asyncio.current_task().
    """
    scope = None
    if (
        isinstance(lock, _ResilientSessionLock)
        and lock._key == f"webgis:sessionlock:{session_id}"
        and lock._held
        and lock.is_locked
    ):
        scope = _SessionLockScope(session_id, lock)
    return _SessionLockBinding(_BOUND_SESSION_LOCK.set(scope), scope)


def unbind_session_lock(binding: _SessionLockBinding) -> None:
    scope = binding.scope
    if scope is not None:
        # ContextVar.reset alone does not revoke copies in detached child tasks.
        scope.active = False
    try:
        _BOUND_SESSION_LOCK.reset(binding.token)
    except ValueError:
        # Generator close can run in a different task context. Do not erase
        # an unrelated turn binding in the closer's context.
        if _BOUND_SESSION_LOCK.get() is scope:
            _BOUND_SESSION_LOCK.set(None)


def current_session_lock(session_id: str) -> Optional[_ResilientSessionLock]:
    scope = _BOUND_SESSION_LOCK.get()
    if scope is not None and scope.session_id == session_id and not scope.lost:
        return scope.lock
    return None


@asynccontextmanager
async def mutation_session_lock(
    session_id: str, *, registry: Optional[SessionLockRegistry] = None,
    fail_on_degraded: bool = True, fail_on_lost: bool = True,
) -> AsyncIterator[_ResilientSessionLock | _SessionLockScope]:
    """Borrow a verified turn lock, or acquire normally outside that turn.

    Opt-in for nested mutations only: ordinary registry.lock() remains
    non-reentrant and independent requests still contend on the real lock.
    Inner scopes never renew in the background or release the outer lock.
    """
    scope = _BOUND_SESSION_LOCK.get()
    if scope is None or scope.session_id != session_id or not scope.active:
        async with (registry or session_lock_registry).lock(
            session_id, fail_on_degraded=fail_on_degraded, fail_on_lost=fail_on_lost,
        ) as lock:
            yield lock
        return

    task = asyncio.current_task()
    nested = scope.borrower is task
    if not nested:
        await scope.mutex.acquire()
        scope.borrower = task
    try:
        lock = scope.lock
        if scope.lost:
            raise LockLostError(f"session lock ownership for {session_id} was lost")
        if fail_on_degraded and lock.is_degraded:
            raise LockDegradedError(f"session lock for {session_id} is degraded")
        if lock.is_redis_backed:
            # Check the token at reuse time, rather than trusting a renewer that
            # might not have run since a long event-loop stall or Redis expiry.
            try:
                owned = await lock._client.eval(
                    _RENEW_SCRIPT, 1, lock._key, lock._token, lock._ttl_ms,
                )
            except Exception as exc:
                raise LockLostError(f"cannot verify session lock for {session_id}") from exc
            if not owned:
                lock._lost = True
                raise LockLostError(f"session lock ownership for {session_id} was lost")
        if scope.lost:
            raise LockLostError(f"session lock ownership for {session_id} was lost")
        yield scope
        if fail_on_lost and scope.lost:
            raise LockLostError(f"session lock ownership for {session_id} was lost")
    finally:
        if not nested:
            scope.borrower = None
            scope.mutex.release()


class NoOpSessionLock:
    """子代理微会话的空会话锁（deep-review 并发修复）。

    父 turn（chat/chat_stream）全程持有同一 session_id 的非重入 session 锁，
    工具波内委派的子引擎若再取同一把锁必然自阻塞 —— acquire 预算耗尽后
    LockContentionError，spawn_subagent 整链假失败。子代理的会话隔离由
    独立 _sessions LRU、#436 输入侧隔离与 #407 注册表级写抑制保证，无需
    会话级互斥；刻意不做全局可重入锁（父 turn 的跨请求互斥语义不变）。
    接口与 session_lock() 的返回对齐（acquire/locked/release + async with），
    以复用 chat_stream 的 keepalive 轮询与 _AcquiredLock 适配器。
    """

    async def acquire(self, timeout_s: Optional[float] = None) -> "NoOpSessionLock":
        return self

    def locked(self) -> bool:
        return False

    def release(self) -> None:
        return None

    async def __aenter__(self) -> "NoOpSessionLock":
        return self

    async def __aexit__(self, exc_type: object = None, exc_val: object = None, exc_tb: object = None) -> None:
        return None
