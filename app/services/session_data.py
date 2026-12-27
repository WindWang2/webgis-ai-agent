"""会话数据管理器 - 存储大对象并提供游标引用"""
import asyncio
import copy
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
import logging
from pathlib import Path
from typing import Any, Callable, Optional
from collections import OrderedDict, deque
from datetime import datetime, timezone

from app.services.session_data_protocol import (
    BaseSessionStore,
    IDLE_SESSION_TTL,
    _layer_matches_removal_family,
    session_activity_is_idle,
)

logger = logging.getLogger(__name__)

# V3 闭环：每 session 地图动作 ACK 上限（超出按插入序淘汰最旧）。
# Redis 后端（session_data_redis）同名常量必须保持一致（ADR-0035 协议对齐）。
MAX_MAP_ACTION_EVENTS = 200


class SessionPayloadBudgetExceeded(ValueError):
    """单个产物超过会话字节上限（``SESSION_STORE_MAX_BYTES``）。

    仍是 ``ValueError``：既有按 ``ValueError`` 捕获的调用方行为不变。单独成
    类型是为了让宿主把「工具结果太大」（结果规模问题，应回给模型一份可执行
    的缩小建议）与真正的服务故障（应 500 + 告警）区分开 —— 视觉闭环 QA
    Case 4 实测：982 所学校的双环缓冲一个结果就超限，此前冒泡成
    ``/pi-tools/execute`` 500，codemode 脚本随之中止。
    """

    def __init__(self, message: str = "session payload exceeds the per-session byte budget",
                 *, payload_bytes: Optional[int] = None, max_bytes: Optional[int] = None) -> None:
        super().__init__(message)
        self.payload_bytes = payload_bytes
        self.max_bytes = max_bytes


# ── ADR-0104 决策 #6(f)：RELOAD_REF 持久化（durable session-side spill）──────
# 既有 LRU/字节预算淘汰（store() 内 while 循环）会把 payload+alias+descriptor
# 永久删除 —— 之后模型再引用该 ref 只能得到"引用的 ref/alias 不存在"。淘汰时
# 先把 payload 落到本会话专属的持久副本（有界、原子写、TTL 对齐会话生命周期），
# ref_resolver 在 NOT_FOUND 前先回退查这份副本（ref→durable），并盖 reload 溯源。
#
# 开关 GIS_REF_SPILL=0 关闭（默认开）；GIS_REF_SPILL_DIR 覆盖落盘根目录；
# GIS_REF_SPILL_TTL_S / GIS_REF_SPILL_MAX_BYTES 界定 TTL 与每 session 字节上限。
# 仅内存后端接此钩子（Redis 后端本身已有会话级持久性）。

_REF_SPILL_FALSE_VALUES = {"0", "false", "no", "off"}

#: TTL 默认 24h —— 与会话生命周期对齐的保守上界（clear_session 会主动 purge）。
REF_SPILL_TTL_S = int(os.getenv("GIS_REF_SPILL_TTL_S", "86400"))
#: 每 session 持久副本字节上限（超出按 mtime 淘汰最旧）。
REF_SPILL_MAX_SESSION_BYTES = int(os.getenv("GIS_REF_SPILL_MAX_BYTES", str(32 * 1024 * 1024)))
#: 单个 payload 落盘上限（更大的 payload 不 spill —— 有界磁盘占用优先）。
REF_SPILL_MAX_SINGLE_BYTES = int(os.getenv("GIS_REF_SPILL_MAX_SINGLE_BYTES", str(8 * 1024 * 1024)))


def ref_spill_enabled() -> bool:
    return os.getenv("GIS_REF_SPILL", "1").strip().lower() not in _REF_SPILL_FALSE_VALUES


class RefSpillStore:
    """Evicted ref payload 的持久副本库（per-session 隔离、有界、原子写、TTL）。

    - 布局：``<root>/<sha256(session_id)[:24]>/<sha256(ref_id)[:24]>.json``，
      envelope 为 ``{"ref_id", "spilled_at", "data"}``；session_id/ref_id 不直接
      出现在路径里（防路径注入）。
    - 原子写：先写同目录临时文件再 ``os.replace``（同文件系统原子）。
    - 有界：单 payload ≤ REF_SPILL_MAX_SINGLE_BYTES；每 session 总量 ≤
      REF_SPILL_MAX_SESSION_BYTES（超出按 mtime 淘汰最旧）。
    - TTL：读路径惰性过期（mtime 距今超 TTL → 删除并按 miss 处理）；
      ``purge_session`` 在 clear_session 时主动清目录。
    - 全部方法为同步磁盘 I/O，调用方（store/evict 热路径）负责 ``to_thread``。
    - 任何失败都只降级为"无持久副本"（返回 False/None），绝不阻断调用方。
    """

    def __init__(
        self,
        root_dir: Optional[str] = None,
        *,
        ttl_s: int = REF_SPILL_TTL_S,
        max_session_bytes: int = REF_SPILL_MAX_SESSION_BYTES,
        max_single_bytes: int = REF_SPILL_MAX_SINGLE_BYTES,
    ) -> None:
        self._root_override = root_dir
        self._ttl_s = ttl_s
        self._max_session_bytes = max_session_bytes
        self._max_single_bytes = max_single_bytes
        # F375：spill 经 asyncio.to_thread 在任意多 worker 线程并发执行 ——
        # 配额检查 + 临时文件写入 + 原子替换必须在同一把锁内串行，防止并发
        # 各自读到旧总量把会话磁盘 spill 超配。
        self._spill_lock = threading.RLock()

    # -- paths ------------------------------------------------------------
    def root_dir(self) -> Path:
        if self._root_override:
            return Path(self._root_override)
        env_dir = os.getenv("GIS_REF_SPILL_DIR")
        if env_dir:
            return Path(env_dir)
        try:
            from app.core.config import settings
            # 默认落 DATA_DIR（与 mapspec/checkpoint 同一部署矩阵契约 #760：
            # k8s/compose 均挂共享卷；TMP_DIR 在容器层，重启即丢，撑不起
            # "durable" 语义）。
            base = getattr(settings, "DATA_DIR", "") or "./data"
        except Exception:  # noqa: BLE001 — 配置不可用时退到相对 data
            base = "./data"
        return Path(base) / "ref_spill"

    @staticmethod
    def _session_dir_name(session_id: str) -> str:
        return hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _ref_file_name(ref_id: str) -> str:
        return hashlib.sha256(str(ref_id).encode("utf-8")).hexdigest()[:24] + ".json"

    def _session_dir(self, session_id: str) -> Path:
        return self.root_dir() / self._session_dir_name(session_id)

    def _ref_path(self, session_id: str, ref_id: str) -> Path:
        return self._session_dir(session_id) / self._ref_file_name(ref_id)

    # -- core API ----------------------------------------------------------
    def spill(self, session_id: str, ref_id: str, data: Any) -> bool:
        """持久化一份 evicted payload。返回 True = 落盘成功。"""
        if not ref_spill_enabled() or data is None:
            return False
        try:
            envelope = json.dumps(
                {
                    "ref_id": str(ref_id),
                    "spilled_at": datetime.now(timezone.utc).isoformat(),
                    "data": data,
                },
                ensure_ascii=False,
            )
            blob = envelope.encode("utf-8")
        except Exception as e:  # noqa: BLE001 — 不可序列化的 payload 不 spill
            logger.debug("ref spill serialize failed for %s: %s", ref_id, e)
            return False
        if len(blob) > self._max_single_bytes:
            return False
        sdir = self._session_dir(session_id)
        tmp = None
        try:
            with self._spill_lock:
                sdir.mkdir(parents=True, exist_ok=True)
                self._enforce_session_cap(sdir, incoming=len(blob))
                final = self._ref_path(session_id, ref_id)
                tmp = final.with_name(
                    final.name + f".tmp{os.getpid()}.{threading.get_ident()}")
                tmp.write_bytes(blob)
                os.replace(tmp, final)
            return True
        except Exception as e:  # noqa: BLE001 — spill 永不阻断淘汰主路径
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            logger.debug("ref spill write failed for %s: %s", ref_id, e)
            return False

    def _enforce_session_cap(self, sdir: Path, incoming: int) -> None:
        entries = []
        total = 0
        for p in sdir.glob("*.json"):
            try:
                st = p.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
        if total + incoming <= self._max_session_bytes:
            return
        for _mtime, size, p in sorted(entries):  # 最旧（mtime 最小）先淘汰
            if total + incoming <= self._max_session_bytes:
                break
            try:
                p.unlink()
                total -= size
            except OSError:
                continue

    def _expired(self, path: Path) -> bool:
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            return True
        if age <= self._ttl_s:
            return False
        try:
            path.unlink()
        except OSError:
            pass
        return True

    def has(self, session_id: str, ref_id: str) -> bool:
        """持久副本是否存在（未过期）。"""
        if not ref_spill_enabled():
            return False
        p = self._ref_path(session_id, ref_id)
        try:
            if not p.is_file():
                return False
        except OSError:
            return False
        return not self._expired(p)

    def load(self, session_id: str, ref_id: str) -> Optional[Any]:
        """读取持久副本 payload；miss/过期/损坏 → None。"""
        if not ref_spill_enabled():
            return None
        p = self._ref_path(session_id, ref_id)
        try:
            if not p.is_file() or self._expired(p):
                return None
            envelope = json.loads(p.read_bytes().decode("utf-8"))
        except Exception as e:  # noqa: BLE001 — 损坏副本按 miss 处理（不静默成功）
            logger.debug("ref spill read failed for %s: %s", ref_id, e)
            return None
        if not isinstance(envelope, dict) or "data" not in envelope:
            return None
        return envelope["data"]

    def purge_session(self, session_id: str) -> None:
        """会话生命周期终点：清掉该 session 的全部持久副本。"""
        try:
            shutil.rmtree(self._session_dir(session_id), ignore_errors=True)
        except Exception as e:  # noqa: BLE001
            logger.debug("ref spill purge failed for %s: %s", session_id, e)


#: 进程级单例（内存后端淘汰钩子 / ref_resolver 回退共用）。
ref_spill_store = RefSpillStore()


class MemorySessionStore(BaseSessionStore):

    """In-memory SessionStore implementation with cursor support (LRU)"""
    def __init__(self, capacity: int = 200):
        # session_id -> {ref_id -> data}
        self._store: dict[str, OrderedDict[str, Any]] = {}
        # #750: 会话清理标记（进程内 TTL）——跨副本场景走 Redis 后端实现
        self._clearing_markers: dict[str, float] = {}
        # session_id -> {alias -> ref_id}
        self._aliases: dict[str, dict[str, str]] = {}
        # session_id -> {state_key -> value} (e.g., base_layer, current_view)
        self._map_state: dict[str, dict[str, Any]] = {}
        # session_id -> deque of recent user actions (max 20)
        self._event_log: dict[str, deque] = {}
        # session_id -> {action_id -> 地图动作终态 ACK}（V3 闭环；插入序 = 到达顺序）
        self._map_action_events: dict[str, OrderedDict[str, dict]] = {}
        # V3 Performance: session_id -> {ref_id -> descriptor_dict}
        self._descriptors: dict[str, dict[str, Any]] = {}
        # V5-E: session_id -> {ref_id -> int} monotonic content revision
        # (bumped on every overwrite; lets tile URLs/descriptor consumers
        # detect same-ref content changes — the #1112 long-term mechanism).
        self._ref_revisions: dict[str, dict[str, int]] = {}
        # DA-P2-1：增量字节记账——session_id -> {ref_id -> bytes} 与
        # session_id -> total_bytes。此前 store() 每次对全部存量条目重估
        # 字节（O(N×budget)/次写且跑在事件循环上，200 条满员时每写一次
        # 最坏 ~4M 节点访问）。尺寸在写入点一次算好，淘汰/删除/覆写时
        # O(1) 增减。
        self._ref_sizes: dict[str, dict[str, int]] = {}
        self._session_bytes: dict[str, int] = {}
        self.capacity = capacity
        # BUG-14: serialize read-modify-write mutations of the layers list so
        # two concurrent update_layer_in_state calls don't clobber each other.
        # A single instance lock is sufficient for the in-memory backend (it is
        self._lock_obj: Optional[asyncio.Lock] = None
        self._lock_bound_loop: Optional[asyncio.AbstractEventLoop] = None
        self._map_action_lock_obj: Optional[asyncio.Lock] = None
        self._map_action_lock_bound_loop: Optional[asyncio.AbstractEventLoop] = None
        # 评审[High]：map_state 专属锁 —— get_map_state 在锁内穿越 to_thread
        # deepcopy（大 state ~100ms 级），所有对既有 session state dict 的
        # 就地写方（set_map_state / set_map_state_fields / commit_mapspec_state /
        # update_layer_in_state / remove_layer_from_state /
        # set_map_spec_fingerprint）在同一把锁上与之互斥。store() 与
        # clear_session() 仅在 _lock 下做整条目插入/删除、不触碰既有内层
        # dict —— 二者不得改为就地更新，否则绕过本互斥。不复用 _lock：
        # 拷贝窗口不该把 ref store/get 一并挂起（与 _map_action_lock 同款
        # 的 per-loop 重绑定模式）。
        self._map_state_lock_obj: Optional[asyncio.Lock] = None
        self._map_state_lock_bound_loop: Optional[asyncio.AbstractEventLoop] = None
        # Session last-touch order for cleanup_idle_sessions (not first-insert).
        # Values are unix timestamps of last activity (0/None = brand-new / unknown).
        self._session_order: OrderedDict[str, float] = OrderedDict()

    @staticmethod
    def _touch_cache_item(session_cache: Any, ref_id: str) -> None:
        """Update LRU recency for an item in session_cache.

        Prefers OrderedDict.move_to_end() for O(1) in-place reordering.
        Falls back to pop/reinsert for standard dict instances.
        """
        if hasattr(session_cache, "move_to_end"):
            session_cache.move_to_end(ref_id)
        elif ref_id in session_cache:
            session_cache[ref_id] = session_cache.pop(ref_id)

    @property
    def _lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._lock_bound_loop is not loop or self._lock_obj is None:
            self._lock_obj = asyncio.Lock()
            self._lock_bound_loop = loop
        return self._lock_obj

    @_lock.setter
    def _lock(self, val: Any) -> None:
        self._lock_obj = val
        try:
            self._lock_bound_loop = asyncio.get_running_loop()
        except RuntimeError:
            self._lock_bound_loop = None

    @property
    def _map_action_lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._map_action_lock_bound_loop is not loop or self._map_action_lock_obj is None:
            self._map_action_lock_obj = asyncio.Lock()
            self._map_action_lock_bound_loop = loop
        return self._map_action_lock_obj

    @_map_action_lock.setter
    def _map_action_lock(self, val: Any) -> None:
        self._map_action_lock_obj = val
        try:
            self._map_action_lock_bound_loop = asyncio.get_running_loop()
        except RuntimeError:
            self._map_action_lock_bound_loop = None

    @property
    def _map_state_lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if self._map_state_lock_bound_loop is not loop or self._map_state_lock_obj is None:
            self._map_state_lock_obj = asyncio.Lock()
            self._map_state_lock_bound_loop = loop
        return self._map_state_lock_obj

    @_map_state_lock.setter
    def _map_state_lock(self, val: Any) -> None:
        self._map_state_lock_obj = val
        try:
            self._map_state_lock_bound_loop = asyncio.get_running_loop()
        except RuntimeError:
            self._map_state_lock_bound_loop = None

    def _touch_session(self, session_id: str) -> None:
        self._session_order[session_id] = time.time()
        self._session_order.move_to_end(session_id)

    @staticmethod
    def _invalidate_derived_caches(session_id: str, *ref_ids: str, reason: str = "REPLACE") -> None:
        """V5-C: delegate to the unified ref lifecycle contract."""
        from app.services.ref_lifecycle import invalidate_ref_caches, RefInvalidationReason
        invalidate_ref_caches(
            session_id, list(ref_ids),
            reason=RefInvalidationReason(reason),
            include_payload_cache=False,  # in-process store IS the payload truth
        )

    @staticmethod
    def _measure_payload_bytes(data: Any, control_size: Optional[int], max_bytes: int) -> int:
        """入库尺寸：控制面引用精确量，其余走有界估算。

        估算声称超限时再做一次精确序列化确认：拒收对代理很贵（丢掉一个
        工具结果、逼模型绕路），而超限路径本身罕见，多一次 dumps 可接受。
        视觉闭环 QA Case 4 r6：286 所学校的合并环带实测 2.1MB，旧估算给出
        63.4MB，被 50MB 上限误杀。
        """
        if control_size is not None:
            return control_size
        try:
            from app.lib.json_size import estimate_json_bytes as _est_bytes
            size = _est_bytes(data) if isinstance(data, (dict, list)) else len(str(data).encode())
        except Exception:
            return 0
        if size > max_bytes and isinstance(data, (dict, list)):
            from app.services.session_control_budget import encoded_size
            try:
                return encoded_size(data)
            except Exception:
                return size
        return size

    async def store(self, session_id: str, data: Any, prefix: str = "data") -> str:
        """存储数据并返回生成的游标 ID"""
        from app.services.session_control_refs import is_control_ref
        from app.services.session_control_budget import encoded_size
        control_size = await asyncio.to_thread(encoded_size, data) if is_control_ref(f"ref:{prefix}-") else None
        # #912 byte cap: each entry can be 5k FC (~5MB). 200 × 5MB = 1GB per session.
        # SESSION_STORE_MAX_BYTES (env, default 50MB) bounds memory before OOM.
        _max_bytes = int(os.getenv("SESSION_STORE_MAX_BYTES", "52428800"))
        # 尺寸是纯计算，放在全 store 锁之外（超限确认可能要一次完整序列化）。
        _new_size = await asyncio.to_thread(self._measure_payload_bytes, data, control_size, _max_bytes)
        spills = []
        async with self._lock:
            if session_id not in self._store:
                self._store[session_id] = OrderedDict()
            # 同步起点：若此 session 还没碰过 map_state，这里也算它的起点
            if session_id not in self._map_state:
                self._map_state[session_id] = {"_started_at": datetime.now(timezone.utc).isoformat()}

            # 16 hex chars = 64 bits entropy. ref_id + session_id 是能力令牌，需难以枚举。
            ref_id = f"ref:{prefix}-{uuid.uuid4().hex[:16]}"

            # 维护容量：按 LRU 淘汰最久未访问的项（entry 计数 + 字节预算）
            session_cache = self._store[session_id]
            if _new_size > _max_bytes:
                raise SessionPayloadBudgetExceeded(
                    "session payload exceeds the per-session byte budget",
                    payload_bytes=int(_new_size), max_bytes=int(_max_bytes),
                )

            # DA-P2-1: O(1) incremental accounting (sizes maintained at each write
            # point: store/overwrite/delete/evict/clear). A lazy one-off sync only
            # for a session created before this field existed (defensive).
            sizes = self._ref_sizes.get(session_id)
            if sizes is None or len(sizes) != len(session_cache):
                sizes = self._ref_sizes.setdefault(session_id, {})
                total_bytes = 0
                for r_id, v in session_cache.items():
                    try:
                        from app.lib.json_size import estimate_json_bytes as _eb2
                        sz = _eb2(v) if isinstance(v, (dict, list)) else len(str(v).encode())
                    except Exception:
                        sz = 0
                    sizes[r_id] = sz
                    total_bytes += sz
                self._session_bytes[session_id] = total_bytes
            total_bytes = self._session_bytes.get(session_id, 0)

            from app.services.session_control_refs import CONTROL_REF_PREFIXES

            control_prefixes = CONTROL_REF_PREFIXES
            control_bytes = sum(size for rid, size in sizes.items() if rid.startswith(control_prefixes))
            eligible = [rid for rid in session_cache if not rid.startswith(control_prefixes)]
            while eligible and not ref_id.startswith(control_prefixes) and (
                len(eligible) >= self.capacity or total_bytes - control_bytes + _new_size > _max_bytes
            ):
                # ADR-0104 #6(f)：淘汰前先把 payload 落持久副本（RELOAD_REF 回退的
                # "durable"半边）。peek→spill→pop；spill 失败绝不阻断淘汰本身。
                oldest_ref = eligible.pop(0)
                evict_data = session_cache.get(oldest_ref)
                if evict_data is not None:
                    spills.append((oldest_ref, evict_data))
                session_cache.pop(oldest_ref, None)
                total_bytes -= sizes.pop(oldest_ref, 0)
                self._remove_alias_by_ref(session_id, oldest_ref)
                if session_id in self._descriptors:
                    self._descriptors[session_id].pop(oldest_ref, None)
                self._ref_revisions.get(session_id, {}).pop(oldest_ref, None)
                self._invalidate_derived_caches(session_id, oldest_ref, reason='EVICT')
                logger.debug(f"Session {session_id}: evicted {oldest_ref} (capacity={self.capacity})")

            if ref_id.startswith(control_prefixes):
                from app.services.session_control_budget import trim_memory_for_write
                trim_memory_for_write(self, session_id, ref_id, data, _new_size)
                total_bytes = self._session_bytes.get(session_id, 0)
            session_cache[ref_id] = data
            sizes[ref_id] = _new_size
            self._session_bytes[session_id] = total_bytes + _new_size
            self._ref_revisions.setdefault(session_id, {})[ref_id] = 1
            self._touch_session(session_id)

        # Disk and descriptor work must not hold the process-wide cache lock.
        for spilled_ref, payload in spills:
            try:
                await asyncio.to_thread(ref_spill_store.spill, session_id, spilled_ref, payload)
            except Exception as exc:
                logger.debug("Session %s: spill %s failed: %s", session_id, spilled_ref, exc)
        try:
            from app.schemas.ref_descriptor import compute_descriptor
            descriptor = await asyncio.to_thread(compute_descriptor, ref_id, data)
            async with self._lock:
                if (self._store.get(session_id, {}).get(ref_id) is data
                        and self._ref_revisions.get(session_id, {}).get(ref_id) == 1):
                    self._descriptors.setdefault(session_id, {})[ref_id] = descriptor.to_dict()
        except Exception as exc:
            logger.warning("Failed to compute descriptor for %s: %s", ref_id, exc)
        from app.lib.runtime.ref_capture import note_created_ref
        note_created_ref(ref_id)
        return ref_id

    async def overwrite(self, session_id: str, ref_id: str, data: Any, *, expected_revision: Optional[int] = None) -> bool:
        """Overwrite the data stored at an existing ``ref_id``.

        Unlike ``store`` (which always mints a new ref_id), this writes back to the
        SAME key so callers that hold the original ref_id (e.g. plan_mode's
        ``update_plan_status``) read the updated payload on the next ``get``.

        F258：overwrite 与 store 共用单载荷上限（``SESSION_STORE_MAX_BYTES``）
        与会话总字节预算/LRU 淘汰 —— 超限拒绝（``SessionPayloadBudgetExceeded``），
        不再直接替换对象绕过预算。

        Returns True if the ref_id existed and was updated, False otherwise.
        """
        from app.services.session_control_refs import is_control_ref
        from app.services.session_control_budget import encoded_size

        is_control = is_control_ref(ref_id)
        if not is_control:
            # G-2 hot-path guard: same object re-persisted (plan_mode persists
            # step_results after every wave) — skip the O(features) size
            # estimate + descriptor recompute. Re-checked after reacquiring the
            # lock below; this pre-check avoids the size work entirely.
            async with self._lock:
                session_cache = self._store.get(session_id)
                if not session_cache or ref_id not in session_cache:
                    return False
                if expected_revision is not None:
                    current = session_cache[ref_id]
                    if not isinstance(current, dict) or current.get("revision", 0) != expected_revision:
                        return False
                if data is session_cache[ref_id]:
                    self._touch_cache_item(session_cache, ref_id)
                    self._touch_session(session_id)
                    return True

        # 尺寸是纯计算，放在全 store 锁之外（与 store() 同纪律）。
        _max_bytes = int(os.getenv("SESSION_STORE_MAX_BYTES", "52428800"))
        control_size = await asyncio.to_thread(encoded_size, data) if is_control else None
        new_size = await asyncio.to_thread(
            self._measure_payload_bytes, data, control_size, _max_bytes
        )
        spills: list[tuple[str, Any]] = []
        async with self._lock:
            session_cache = self._store.get(session_id)
            if not session_cache or ref_id not in session_cache:
                return False
            if expected_revision is not None:
                current = session_cache[ref_id]
                if not isinstance(current, dict) or current.get("revision", 0) != expected_revision:
                    return False
            if data is session_cache[ref_id] and not is_control:
                self._touch_cache_item(session_cache, ref_id)
                self._touch_session(session_id)
                return True
            if new_size > _max_bytes:
                raise SessionPayloadBudgetExceeded(
                    "session payload exceeds the per-session byte budget",
                    payload_bytes=int(new_size), max_bytes=int(_max_bytes),
                )
            # DA-P2-1：覆写尺寸 O(1) 增减；旧会话缺账本时先做一次防御性同步。
            sizes = self._ref_sizes.get(session_id)
            if sizes is None or len(sizes) != len(session_cache):
                sizes = self._ref_sizes.setdefault(session_id, {})
                total_bytes = 0
                for r_id, v in session_cache.items():
                    try:
                        from app.lib.json_size import estimate_json_bytes as _eb2
                        sz = _eb2(v) if isinstance(v, (dict, list)) else len(str(v).encode())
                    except Exception:
                        sz = 0
                    sizes[r_id] = sz
                    total_bytes += sz
                self._session_bytes[session_id] = total_bytes
            total_bytes = self._session_bytes.get(session_id, 0)
            old_size = sizes.get(ref_id, 0)
            from app.services.session_control_refs import CONTROL_REF_PREFIXES

            if is_control:
                from app.services.session_control_budget import trim_memory_for_write
                trim_memory_for_write(self, session_id, ref_id, data, new_size)
                total_bytes = self._session_bytes.get(session_id, 0)
            else:
                control_bytes = sum(
                    size for rid, size in sizes.items()
                    if rid.startswith(CONTROL_REF_PREFIXES)
                )
                eligible = [
                    rid for rid in session_cache
                    if rid != ref_id and not rid.startswith(CONTROL_REF_PREFIXES)
                ]
                # 非控制面总量 = 其他非控制项 + 新载荷；超预算按 LRU 淘汰（与 store 同口径）。
                while eligible and (
                    total_bytes - control_bytes - old_size + new_size > _max_bytes
                ):
                    oldest_ref = eligible.pop(0)
                    evict_data = session_cache.get(oldest_ref)
                    if evict_data is not None:
                        spills.append((oldest_ref, evict_data))
                    session_cache.pop(oldest_ref, None)
                    total_bytes -= sizes.pop(oldest_ref, 0)
                    self._remove_alias_by_ref(session_id, oldest_ref)
                    if session_id in self._descriptors:
                        self._descriptors[session_id].pop(oldest_ref, None)
                    self._ref_revisions.get(session_id, {}).pop(oldest_ref, None)
                    self._invalidate_derived_caches(session_id, oldest_ref, reason='EVICT')
                    logger.debug(
                        f"Session {session_id}: evicted {oldest_ref} (overwrite byte budget)"
                    )
            session_cache[ref_id] = data
            self._session_bytes[session_id] = total_bytes - old_size + new_size
            sizes[ref_id] = new_size
            self._invalidate_derived_caches(session_id, ref_id, reason='OVERWRITE')
            # V5-E: same ref identity, new content — bump the revision.
            revs = self._ref_revisions.setdefault(session_id, {})
            revs[ref_id] = revs.get(ref_id, 1) + 1
            rev_after = revs[ref_id]
            # overwrite is the durability path for plans/checkpoints — bump LRU
            # recency so a just-updated plan is not the next eviction victim.
            self._touch_cache_item(session_cache, ref_id)
            self._touch_session(session_id)

        # 被预算淘汰的条目落持久副本（与 store() 同款；不持有缓存锁）。
        for spilled_ref, payload in spills:
            try:
                await asyncio.to_thread(ref_spill_store.spill, session_id, spilled_ref, payload)
            except Exception as exc:
                logger.debug(
                    "Session %s: spill %s failed: %s", session_id, spilled_ref, exc
                )

        # B-1（review-fix-rereview-20261108）：descriptor 计算移出全 store 锁
        # —— 与 store() 的既定纪律一致（"Disk and descriptor work must not
        # hold the process-wide cache lock"）。overwrite 是 plan_mode 每波后
        # 重持久化 step_results 的热路径，此前在临界区内 await to_thread 跑
        # O(features) 计算，任意会话的 store/get/delete 全部排队停顿。
        # #1113 P3-5 语义保持：覆写后重算 descriptor（旧描述符留置 = 谎报
        # 形状）；计算失败按同款 pop + warning，后续 getter 惰性重算。
        # G-2: identical-object overwrites 已在上方锁内短路跳过本段。
        try:
            from app.schemas.ref_descriptor import compute_descriptor
            descriptor = await asyncio.to_thread(compute_descriptor, ref_id, data)
        except Exception as e:
            logger.warning(f"V3: Failed to recompute descriptor for {ref_id} on overwrite: {e}")
            async with self._lock:
                # 只有条目仍是本对象且 revision 未被更新的覆写推进时才清
                # 描述符 —— 不得误删并发更新写入的新描述符。
                if (self._store.get(session_id, {}).get(ref_id) is data
                        and self._ref_revisions.get(session_id, {}).get(ref_id) == rev_after):
                    self._descriptors.get(session_id, {}).pop(ref_id, None)
            return True
        # 迟到守卫（store() 同款）：计算窗口内同 ref 又被覆写（对象身份/
        # revision 已变）时，本描述符对旧 payload —— 丢弃，不覆盖新真相。
        async with self._lock:
            if (self._store.get(session_id, {}).get(ref_id) is data
                    and self._ref_revisions.get(session_id, {}).get(ref_id) == rev_after):
                if session_id not in self._descriptors:
                    self._descriptors[session_id] = {}
                self._descriptors[session_id][ref_id] = descriptor.to_dict()
        return True

    async def delete_ref(self, session_id: str, ref_id: str) -> bool:
        """Drop one stored ref (and its descriptor/alias). Returns False if missing."""
        async with self._lock:
            session_cache = self._store.get(session_id)
            if not session_cache or ref_id not in session_cache:
                return False
            session_cache.pop(ref_id, None)
            self._remove_alias_by_ref(session_id, ref_id)
            if session_id in self._descriptors:
                self._descriptors[session_id].pop(ref_id, None)
            # DA-P2-1：删除尺寸 O(1) 扣减
            sizes = self._ref_sizes.get(session_id)
            if sizes is not None and ref_id in sizes:
                self._session_bytes[session_id] = (
                    self._session_bytes.get(session_id, 0) - sizes.pop(ref_id)
                )
            self._invalidate_derived_caches(session_id, ref_id, reason='DELETE')
            self._ref_revisions.get(session_id, {}).pop(ref_id, None)
            return True

    async def set_alias_if_absent(self, session_id: str, ref_id: str, alias: str) -> bool:
        async with self._lock:
            if ref_id not in self._store.get(session_id, {}):
                return False
            aliases = self._aliases.setdefault(session_id, {})
            if alias in aliases:
                return False
            aliases[alias] = ref_id
            return True

    async def set_alias(self, session_id: str, ref_id: str, alias: str) -> None:
        """为引用 ID 设置别名"""
        async with self._lock:
            if ref_id not in self._store.get(session_id, {}):
                raise ValueError("cannot alias a missing session ref")
            if session_id not in self._aliases:
                self._aliases[session_id] = {}
            self._aliases[session_id][alias] = ref_id
            self._touch_session(session_id)

    async def resolve_alias(self, session_id: str, ref_or_alias: str) -> str:
        """Resolve a ref or alias to its canonical ref_id.

        /review P3-5: public accessor replacing six call sites that previously
        reached into `_aliases` directly. If `ref_or_alias` matches an alias
        registered in this session, returns the underlying ref_id. Otherwise
        returns the input unchanged (caller can decide whether that's an error).
        """
        return self._aliases.get(session_id, {}).get(ref_or_alias, ref_or_alias)

    async def resolve_aliases(self, session_id: str, strings: list[str]) -> dict[str, str]:
        """Batch form of resolve_alias: one call for the whole list."""
        aliases = self._aliases.get(session_id, {})
        return {s: aliases.get(s, s) for s in strings}

    async def get_shared(self, session_id: str, ref_id_or_alias: str) -> Optional[Any]:
        """P-1（#874）：共享只读读取 —— 返回存储对象本体（零拷贝）。

        进程内后端自己就是权威副本，无需额外缓存：overwrite/delete/evict
        天然反映在下一次读取。只读约定见
        app/services/ref_payload_cache.py；需要可变副本走 ``get()``。
        """
        async with self._lock:
            session_cache = self._store.get(session_id)
            if not session_cache:
                return None
            ref_id = ref_id_or_alias
            aliases = self._aliases.get(session_id, {})
            if ref_id_or_alias in aliases:
                ref_id = aliases[ref_id_or_alias]
            data = session_cache.get(ref_id)
            if data is None:
                return None
            # LRU touch（与 get() 一致；dict 本体共享，move_to_end 保热度）
            self._touch_cache_item(session_cache, ref_id)
            self._touch_session(session_id)
            return data

    async def get(self, session_id: str, ref_id_or_alias: str) -> Optional[Any]:
        """根据游标 ID 或别名获取原始数据
        
        返回深拷贝副本以统一内存/Redis 后端语义（#701-2）：
        - Redis 侧每次 json.loads 天然返回新对象
        - 内存侧必须 deepcopy，消除可变别名
        调用方就地改 payload 不影响存储；显式更新需调 store_* 方法。
        """
        async with self._lock:
            session_cache = self._store.get(session_id)
            if not session_cache:
                return None
            
            # 尝试作为别名查找
            ref_id = ref_id_or_alias
            aliases = self._aliases.get(session_id, {})
            if ref_id_or_alias in aliases:
                ref_id = aliases[ref_id_or_alias]
            
            if ref_id not in session_cache:
                return None
            
            # 移动到末尾 (LRU)
            self._touch_cache_item(session_cache, ref_id)
            self._touch_session(session_id)
            data = session_cache[ref_id]

        # 返回深拷贝副本（与 Redis 侧语义对齐）。
        # #799: 与 Redis 后端一致地下线程 —— 50k 要素级 ref 的内联 deepcopy
        # 在事件循环上是 ~100ms 级停顿（降级模式同样不应冻结循环）。
        return await asyncio.to_thread(copy.deepcopy, data)

    # P2-1: get_ref_data was a byte-identical override of
    # BaseSessionStore.get_ref_data and has been removed. The inherited Base
    # implementation delegates to self.get() and self.get_session_metadata()
    # (both overridden below), which carry the backend-specific logic.

    async def list_refs(self, session_id: str) -> dict[str, str]:
        """列出所有引用及其别名"""
        from app.lib.runtime.ref_cursors import CONTEXT_OFFLOAD_REF_PREFIX
        aliases = self._aliases.get(session_id, {})
        # 反转别名映射以便查找
        ref_to_alias = {v: k for k, v in aliases.items()}
        
        results = {}
        session_cache = self._store.get(session_id, {})
        for ref_id in session_cache:
            if not ref_id.startswith(CONTEXT_OFFLOAD_REF_PREFIX):
                results[ref_id] = ref_to_alias.get(ref_id, "")
        return results

    def _remove_alias_by_ref(self, session_id: str, ref_id: str):
        """根据 ref_id 移除对应的别名"""
        if session_id in self._aliases:
            aliases = self._aliases[session_id]
            to_delete = [k for k, v in aliases.items() if v == ref_id]
            for k in to_delete:
                del aliases[k]

    async def set_map_state_fields(self, session_id: str, fields: dict) -> bool:
        """#1073: 一批状态字段一次写入（服务端真值，无 seq 语义）。

        Redis 后端为单 WATCH/MULTI（spec 与 CAS 令牌原子落地）；内存后端
        语义上等价（写入全程持 ``_map_state_lock``，写方彼此串行；与读者
        get_map_state 经审查 S1 快照 + copy-on-write 纪律互不撕裂）。
        """
        if not fields:
            return True
        async with self._map_state_lock:
            if session_id not in self._map_state:
                self._map_state[session_id] = {}
                self._map_state[session_id].setdefault(
                    "_started_at", datetime.now(timezone.utc).isoformat()
                )
            self._map_state[session_id].update(fields)
        return True

    async def get_state_field(self, session_id: str, field: str) -> Any:
        """v2(audit P6)：定向读单字段 —— 覆盖协议默认（全量 get_map_state
        deepcopy 整个状态含 mapspec）为单字段浅拷贝（列表字段拷贝列表，
        防 #701 的引用逃逸）。"""
        state = self._map_state.get(session_id, {})
        value = state.get(field)
        return copy.deepcopy(value)

    async def commit_mapspec_state(
        self, session_id: str, fields: dict, layer_op: Optional[tuple] = None,
    ) -> bool:
        """v2(audit F4): MapSpec commit 单事务（内存后端语义等价实现）。

        与 Redis 后端的 WATCH/MULTI 语义对齐：fields 写入 + layers 的
        read-modify-write 原子完成（写方全程持 ``_map_state_lock`` 彼此
        串行；与读者 get_map_state 经审查 S1 的浅快照 + copy-on-write
        纪律互不撕裂，无 crash 窗口）。
        layer_op 语义见 RedisSessionStore.commit_mapspec_state。
        """
        if not fields and layer_op is None:
            return True
        async with self._map_state_lock:
            if session_id not in self._map_state:
                self._map_state[session_id] = {}
                self._map_state[session_id].setdefault(
                    "_started_at", datetime.now(timezone.utc).isoformat()
                )
            state = self._map_state[session_id]
            if layer_op is not None:
                op, layer_id, layer_payload = layer_op
                layers = list(state.get("layers") or [])
                if op == "upsert":
                    for i, layer in enumerate(layers):
                        if layer.get("id") == layer_id:
                            # 审查 S1：copy-on-write —— 读者可能正在工作线程里
                            # deepcopy 旧 layer dict，绝不就地 update。
                            layers[i] = {**layer, **layer_payload}
                            break
                    else:
                        layers.append({"id": layer_id, **layer_payload})
                elif op == "remove":
                    layers = [
                        layer for layer in layers
                        if not _layer_matches_removal_family(layer.get("id"), layer_id)
                    ]
                elif op == "replace":
                    layers = list(layer_payload or [])
                state["layers"] = layers
            state.update(fields)
        return True

    async def set_map_state(self, session_id: str, key: str, value: Any, seq: Optional[int] = None) -> bool:
        """设置地图状态元数据

        F4: ``viewport`` 有两个写入方（turn-start 快照 + 前端节流 POST），
        无序号时按到达顺序 last-write-wins，慢速旧 POST 会覆盖新状态。这里为
        每个 key 维护单调 ``seq``：带 ``seq`` 的写入仅在严格新于已存 seq 时
        生效（否则拒绝并返回 False），乱序到达统一收敛到最新 seq。不带 seq
        的写入（服务端真相：ws_service / layer_manager / mapspec）总是生效，
        且不推进已存 seq —— 客户端下一次带 seq 的写入不会被误拒。

        评审[High]：写入持 ``_map_state_lock``，写方（read-modify-write）
        彼此串行。已持锁的内部路径（update/remove_layer_in_state）直接调
        ``_set_map_state_unlocked`` —— asyncio.Lock 不可重入。与读者
        （get_map_state 的 S1 浅快照）经 copy-on-write 纪律互不撕裂。
        """
        async with self._map_state_lock:
            return self._set_map_state_unlocked(session_id, key, value, seq)

    def _set_map_state_unlocked(
        self, session_id: str, key: str, value: Any, seq: Optional[int] = None,
    ) -> bool:
        """set_map_state 的锁内核心（调用方必须已持有 ``_map_state_lock``）。"""
        if session_id not in self._map_state:
            self._map_state[session_id] = {}
            # 首次写入即视为 session 起点（避免单独维护"创建"路径）
            self._map_state[session_id].setdefault("_started_at", datetime.now(timezone.utc).isoformat())
        state = self._map_state[session_id]
        if seq is not None:
            stored_seq = state.get(f"_{key}_seq", 0)
            if seq <= stored_seq:
                return False  # stale out-of-order write — resolve to latest seq
            state[f"_{key}_seq"] = seq
        state[key] = value
        state[f"_{key}_updated_at"] = datetime.now(timezone.utc).isoformat()
        self._touch_session(session_id)
        return True

    async def get_started_at(self, session_id: str) -> Optional[str]:
        """返回 session 首次接触时间 (ISO 字符串)，未存在则 None。"""
        state = self._map_state.get(session_id, {})
        return state.get("_started_at")

    async def get_map_state(self, session_id: str) -> dict[str, Any]:
        """获取当前地图所有状态。

        #749: 返回深拷贝——直接返回存储 dict 时，任何调用方就地改动都会
        污染其它读者并绕过 set_map_state 的 seq/F4 单调检查（#701-2 的
        copy 纪律此前只覆盖了 get()，未覆盖 map_state）。#799: deepcopy
        下线程（与 Redis 后端一致），大 state 不再内联阻塞事件循环。

        评审[High]（融合定案）：读侧走审查 S1 的「循环线程浅快照 + 工作线程
        deepcopy 快照」—— 即便存在绕过 ``_map_state_lock`` 的裸写（或未来
        新写方），快照对象图对被就地改写的两层（顶层 dict / layer dict，
        后者由 copy-on-write 保证）也是私有的，不会撕裂。写方彼此在
        ``_map_state_lock`` 上串行（read-modify-write 原子性）；读侧不持该
        锁，写方不再排队等待 ~100ms 级拷贝窗口，也无「锁内穿越 to_thread」
        的死锁面。

        #1626(c) copy-on-write 约定（无代码强制，靠写方纪律）：layer 的
        **嵌套对象（source/paint/layout）只进不出** —— 现有写方
        （commit_mapspec_state / update_layer_in_state）均整体替换 layer
        dict（``layers[i] = {**layer, **updates}``），绝不在快照可能持有
        引用的嵌套对象上就地改写。快照只私有化「顶层 dict + layers 列表
        + 各 layer dict」两层；未来新写方若就地改 ``layer["source"]`` 等
        嵌套对象，to_thread 内的 deepcopy 可能撕裂或抛
        ``RuntimeError: dictionary changed size during iteration``。
        """
        import copy as _copy

        # 审查 S1：deepcopy 在工作线程执行，而事件循环线程会并发改写存储
        # dict（set_map_state 新增 _<key>_seq 键 / state.update 等）——直接
        # deepcopy 活 dict 会 "dictionary changed size during iteration" 或
        # 得到撕裂快照。先在循环线程上做有界浅快照（顶层 dict + layers
        # 列表及其各 layer dict），线程里只 deepcopy 快照。
        snapshot = dict(self._map_state.get(session_id, {}))
        layers = snapshot.get("layers")
        if isinstance(layers, list):
            snapshot["layers"] = [
                dict(layer) if isinstance(layer, dict) else layer for layer in layers
            ]
        return await asyncio.to_thread(_copy.deepcopy, snapshot)

    async def mutate_map_state(
        self, session_id: str, key: str, mutator: Callable[[Any], Any],
    ) -> Any:
        """F333：地图状态单键的原子 read-modify-write（返回 mutator 的新值）。

        ``get_map_state`` 在 to_thread 里 deepcopy（主动让出执行权），再
        ``set_map_state`` 二次加锁 —— 整环「读→改→写」的调用方（地图操作
        回执环）在两步之间可被并发写方交错：双方基于同一旧环写回，后写
        覆盖前写，已生效操作的回执丢失。本原语在同一把 ``_map_state_lock``
        内读取当前值 → ``mutator`` → 写回，读改写之间不让出。
        """
        async with self._map_state_lock:
            current = self._map_state.get(session_id, {}).get(key)
            updated = mutator(current)
            self._set_map_state_unlocked(session_id, key, updated)
            return updated

    def invalidate_local_cache(self, session_id: str) -> None:
        """Memory is authoritative in-process, so no read cache can be stale."""
        del session_id

    async def get_map_spec_fingerprint(self, session_id: str):
        """#687：mapspec 指纹定向读（内存后端形态；语义同 Redis 版）。"""
        st = self._map_state.get(session_id)
        if not st:
            return None
        fp = st.get("_mapspec_fp")
        return fp if isinstance(fp, str) else None

    async def set_map_spec_fingerprint(self, session_id: str, fingerprint: str) -> None:
        """#687：mapspec 指纹定向写（内存后端形态）。"""
        async with self._map_state_lock:
            self._map_state.setdefault(session_id, {})["_mapspec_fp"] = fingerprint

    async def update_layer_in_state(self, session_id: str, layer_id: str, updates: dict) -> bool:
        """更新地图状态中单个图层的属性"""
        # BUG-14: hold the lock across the whole read-modify-write so a
        # concurrent update/remove on the same layers list can't interleave and
        # lose one side's mutation.
        async with self._map_state_lock:
            layers = list(self._map_state.get(session_id, {}).get("layers", []))
            for i, layer in enumerate(layers):
                if layer.get("id") == layer_id:
                    # 审查 S1：copy-on-write（见 commit_mapspec_state）
                    layers[i] = {**layer, **updates}
                    break
            else:
                layers.append({"id": layer_id, **updates})
            return self._set_map_state_unlocked(session_id, "layers", layers)

    async def remove_layer_from_state(self, session_id: str, layer_id: str) -> bool:
        """从地图状态中移除指定图层。

        #1074(F-12): 族谓词（id / id-前缀子层）与 spec 侧
        _should_remove_layer 对称 —— 此前精确 id 匹配让伴生子层
        （x-label 等）从期望态消失却在 map_state.layers 残留。
        """
        # BUG-14: same read-modify-write race as update_layer_in_state.
        async with self._map_state_lock:
            layers = self._map_state.get(session_id, {}).get("layers", [])
            return self._set_map_state_unlocked(
                session_id, "layers",
                [
                    layer for layer in layers
                    if not _layer_matches_removal_family(layer.get("id"), layer_id)
                ],
            )

    async def append_event(self, session_id: str, event: str, data: dict) -> None:
        """追加用户操作到事件日志"""
        if session_id not in self._event_log:
            self._event_log[session_id] = deque(maxlen=20)
        self._event_log[session_id].append({
            "event": event,
            "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        self._touch_session(session_id)

    async def get_event_log(self, session_id: str) -> list[dict]:
        """获取近期用户操作日志"""
        return list(self._event_log.get(session_id, []))

    async def append_map_action_event(self, session_id: str, event: dict) -> bool:
        """追加地图动作终态 ACK（V3 闭环），按 action_id 幂等。

        首达终态获胜：同一 action_id 已存在时拒绝并返回 False（前端重连/重试
        会重复上报，首个到达的终态即真相）。每 session 上限
        MAX_MAP_ACTION_EVENTS，超出时按插入序淘汰最旧条目。

        F27 不变量：action_id 判重 + 插入是 check-then-insert 临界区，全程持有
        ``_map_action_lock``。此前临界区碰巧没有 await（原子性是"偶然"成立的）；
        任何未来在临界区内引入的 await 都必须保持在锁内，否则并发重复写会
        同时通过判重，破坏首达终态获胜语义。
        """
        action_id = str(event.get("action_id") or "")
        if not action_id:
            return False
        async with self._map_action_lock:
            events = self._map_action_events.setdefault(session_id, OrderedDict())
            if action_id in events:
                return False
            while len(events) >= MAX_MAP_ACTION_EVENTS:
                events.popitem(last=False)
            events[action_id] = dict(event)
            return True

    async def get_map_action_events(self, session_id: str) -> list[dict]:
        """返回该 session 当前全部地图动作 ACK（按到达顺序）。"""
        return list(self._map_action_events.get(session_id, {}).values())

    async def get_session_metadata(self, session_id: str) -> dict[str, Any]:
        """获取会话元数据（聚合查询以减少 Redis 等后端往返）"""
        return {
            "map_state": await self.get_map_state(session_id),
            "list_refs": await self.list_refs(session_id),
            "event_log": await self.get_event_log(session_id),
            "started_at": await self.get_started_at(session_id),
        }

    async def get_ref_descriptor(self, session_id: str, ref_id: str) -> Optional[dict]:
        """Return a cached descriptor, lazily recomputing it from a live ref.

        V5-E: stamps the live content_revision onto the descriptor so consumers
        always read the CURRENT revision, never a stale snapshot.
        """
        d = self._descriptors.get(session_id, {}).get(ref_id)
        if d is not None:
            d = copy.deepcopy(d)
            d["content_revision"] = self._ref_revisions.get(session_id, {}).get(ref_id, d.get("content_revision", 0))
            return d

        async with self._lock:
            session_cache = self._store.get(session_id)
            if not session_cache or ref_id not in session_cache:
                return None
            data = session_cache[ref_id]
            revision = self._ref_revisions.get(session_id, {}).get(ref_id, 0)
            self._touch_cache_item(session_cache, ref_id)
            self._touch_session(session_id)

        try:
            from app.schemas.ref_descriptor import compute_descriptor
            descriptor = await asyncio.to_thread(compute_descriptor, ref_id, data)
            d = descriptor.to_dict()
        except Exception as e:
            logger.warning("V3: Failed to compute descriptor for %s: %s", ref_id, e)
            return None

        async with self._lock:
            if (self._store.get(session_id, {}).get(ref_id) is not data
                    or self._ref_revisions.get(session_id, {}).get(ref_id) != revision):
                return None
            self._descriptors.setdefault(session_id, {})[ref_id] = d

        d = copy.deepcopy(d)
        d["content_revision"] = revision
        return d

    async def ref_exists(self, session_id: str, ref_id: str) -> bool:
        """O(1) existence check; mirrors ``get()``'s LRU recency side-effect.

        On a hit, moves the ref to the MRU end of the session's LRU order
        (``move_to_end``, O(1)) so a metadata-only descriptor poll keeps the
        payload alive under capacity eviction — same recency semantics as a
        payload ``get()``. Unlike ``get()`` it does NOT read or re-store the
        payload data itself (no pop/re-insert), so nothing is copied or
        deserialized. Returns False on a miss (no reordering).
        """
        session_cache = self._store.get(session_id)
        if not session_cache or ref_id not in session_cache:
            return False
        self._touch_cache_item(session_cache, ref_id)
        self._touch_session(session_id)
        return True

    async def set_session_clearing(self, session_id: str, ttl_s: int = 30) -> None:
        """#750: single-process deployment — an in-memory marker with expiry."""
        import time as _time
        self._clearing_markers[session_id] = _time.monotonic() + ttl_s
        # 方向 9（ADR-0255）：会话终结 → 待写记忆候选一并丢弃（review F5：
        # 防止已清理会话的候选在下个同 id 会话复活；缓冲本身另有全局 LRU）。
        try:
            from app.services.gis_memory.pending import pending_memory_buffer

            pending_memory_buffer.discard(session_id)
        except Exception:  # noqa: BLE001 — 清理面绝不阻断
            pass

    async def unset_session_clearing(self, session_id: str) -> None:
        self._clearing_markers.pop(session_id, None)

    async def is_session_clearing(self, session_id: str) -> bool:
        import time as _time
        deadline = self._clearing_markers.get(session_id)
        if deadline is None:
            return False
        if _time.monotonic() > deadline:
            self._clearing_markers.pop(session_id, None)
            return False
        return True

    async def clear_session(self, session_id: str) -> None:
        """清理会话数据"""
        # C13：截图 blob 引用随会话终点释放（读索引须在 map_state pop 之前；
        # fail-open —— GC 是增值面，绝不阻断会话清理语义）。
        try:
            from app.services.gis_harness.visual_observation.blob_refs import (
                release_session_screenshots,
            )

            await release_session_screenshots(session_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Session {session_id}: visual screenshot release failed: {e}")
        try:
            import asyncio

            from app.services.georeferencing.refs import purge_session_georef_state

            # issue #2193：flock JSON store + BlobStore 释放是同步 IO，卸载到
            # 工作线程（Redis 版 session_data_redis 已是 to_thread 同模式）。
            await asyncio.to_thread(purge_session_georef_state, session_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Session {session_id}: georeferencing state release failed: {e}")
        async with self._lock:
            self._store.pop(session_id, None)
            self._aliases.pop(session_id, None)
            self._map_state.pop(session_id, None)
            self._event_log.pop(session_id, None)
            self._map_action_events.pop(session_id, None)
            self._descriptors.pop(session_id, None)
            self._ref_revisions.pop(session_id, None)
            self._ref_sizes.pop(session_id, None)
            self._session_bytes.pop(session_id, None)
            self._session_order.pop(session_id, None)
            # ADR-0104 #6(f)：会话终点同步清持久副本（TTL 的主动半边）。
            try:
                ref_spill_store.purge_session(session_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Session {session_id}: ref spill purge failed: {e}")
            from app.services.mvt import spatial_index_cache, tile_lru_cache
            spatial_index_cache.invalidate_session(session_id)
            tile_lru_cache.invalidate_session(session_id)
            # #470：会话没了，盘上状态（mapspec revisions/checkpoints/raster PNGs）
            # 一并回收。失败容忍（purge 内部记日志不抛）—— 磁盘清理失败不得阻断
            # 上面的内存清理或调用方（idle 淘汰 / DELETE 会话）的语义。
            try:
                from app.services.mapspec.store import purge_session_disk_state
                await purge_session_disk_state(session_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Session {session_id}: disk state purge failed: {e}")

    def is_session_active(self, session_id: str) -> bool:
        """会话是否仍在本 store 中持有状态（供磁盘清扫判断存活性）。"""
        return (
            session_id in self._store
            or session_id in self._map_state
            or session_id in self._session_order
        )

    async def cleanup_idle_sessions(self, max_sessions: int = 100) -> None:
        """Evict idle overflow sessions; never drop recently-active ones.

        #1386 R02: max_sessions is a cap on *idle* overflow, not a hammer that
        clears live (or score==0 brand-new) sessions just because the 101st
        concurrent session arrived.
        """
        order = self._session_order
        if not order:
            order = OrderedDict((sid, 0.0) for sid in self._store)
        if len(order) <= max_sessions:
            return
        now = time.time()
        overflow = len(order) - max_sessions
        idle_sids = [
            sid for sid, ts in order.items()
            if session_activity_is_idle(ts, now, ttl=IDLE_SESSION_TTL)
        ]
        to_remove = idle_sids[:overflow]
        for sid in to_remove:
            await self.clear_session(sid)
        if to_remove:
            logger.info(f"Cleaned up {len(to_remove)} idle sessions")

def create_session_data_manager():
    """Factory: returns Redis-backed or in-memory manager based on config.

    审计 TEST-13 / B3：本函数在模块 import 时同步调用（session_data_manager 单例）。
    原实现里 import 时同步 `manager.ping()` —— ping() 会创建/复用一个 event loop
    跑一次再关闭，导致 Redis 连接池绑定到那个错误的 loop，后续 pytest-asyncio 用
    新 loop 时报 "Future attached to a different loop"。

    现在的修复：不再在 import 期做任何 Redis I/O。
    - RedisSessionDataManager 的 __init__ 只存配置，不创建客户端；
    - ping() 改为 async，仅在运行中的 loop 里 await 时才懒构造客户端并连池；
    - 这里只决定"用哪种后端"，不做连通性探测。

    连通性：Redis 不可达时由各 async 方法的 try/except RedisError 降级处理
    （store/get/append_event 等已隔离异常），语义与原"启动期降级"等价，
    但不再有 import 期阻塞或 event loop 错配。
    仅当 redis 库本身缺失（ImportError）或构造异常时，才在这里回退到内存版。
    """
    from app.core.config import settings
    if settings.USE_REDIS:
        try:
            from app.services.session_data_redis import RedisSessionDataManager
            manager = RedisSessionDataManager(settings.REDIS_URL)
            logger.info("SessionDataManager: using Redis backend (lazy connect)")
            return manager
        except ImportError as e:
            # redis 库未安装 -> 退化到内存后端
            logger.warning(f"redis library unavailable ({e}), falling back to in-memory")
        except Exception as e:
            # 构造期异常（非连通性，因为 __init__ 不连 Redis）-> 退化到内存后端
            logger.warning(f"RedisSessionDataManager construction failed ({e}), falling back to in-memory")
    logger.info("SessionDataManager: using in-memory backend")
    return MemorySessionStore()


# Backward-compatible alias
SessionDataManager = MemorySessionStore

# Singleton — created once at import time via factory.
session_data_manager = create_session_data_manager()
