"""能力代际投影（capability epoch）—— 只读观测面（GOAL-20261130-01）。

权威与投影纪律（与 pi_tool_spec / runtime_manifest 同源，**不是第二事实源**）：

- surface 代际权威 = runtime manifest fingerprint（``pi_tool_spec.
  current_registry_generation``）；worker 侧事实 = spawn 时锚定的
  ``rpc.spawn_surface_generation``；
- config 代际权威 = ``model_config.config_generation()``；worker 侧事实 =
  ``rpc.spawn_config_generation``；
- 本模块只把两侧事实**有界投影**为闭词表状态与变更历史，绝不回写、绝不
  触发回收（回收权威在 ``agent_pi_bridge._recycle_worker`` / turn 边界）。

状态词表（闭集；与既有词表分域不共用——dump ``exposure`` 是披露面、
doctor status 是诊断面、runtime_mode 是运行模式面）：

- ``up_to_date``   两侧代际事实一致（非空且比对成功）；
- ``stale``        不一致且自动换代已武装（kill switch ON）→ 下一 turn 边界回收；
- ``pending``      不一致、换代已武装，但该 worker 有在飞 turn（本轮旧代跑完）；
- ``blocked``      不一致但 kill switch 关闭 —— 诚实披露"有漂移且不自动处理"；
- ``unknown``      任一侧无代际事实（v2 dump / 探测失败）—— fail-open 照旧；
- ``unavailable``  worker 进程死/未初始化。

fail-open 语义不变：本投影是观测面，缺席/异常一律降级为 ``unknown``，
绝不阻断 dispatch、准入或回收。

变更历史（transition ring）：有界 deque（≤32 条），记录 anchored refresh
前后的 generation 摘要（fp16）与工具面增删改清单（每类 ≤16 个名字）——
"没有代事实不能宣称已更新"的证据面；只含工具名与指纹前缀，无 session/
owner/路径（高基数隐私纪律）。
"""
from __future__ import annotations

import logging
import os
import time
from collections import deque
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ── 闭词表 ────────────────────────────────────────────────────────────────
EPOCH_UP_TO_DATE = "up_to_date"
EPOCH_STALE = "stale"
EPOCH_PENDING = "pending"
EPOCH_BLOCKED = "blocked"
EPOCH_UNKNOWN = "unknown"
EPOCH_UNAVAILABLE = "unavailable"

EPOCH_STATES = (
    EPOCH_UP_TO_DATE,
    EPOCH_STALE,
    EPOCH_PENDING,
    EPOCH_BLOCKED,
    EPOCH_UNKNOWN,
    EPOCH_UNAVAILABLE,
)

#: 指纹展示截断（digest/报告面；完整指纹永不外泄到用户级视图）。
_FP_DISPLAY_LEN = 16
#: 变更历史容量（有限安全历史；防高基数泄漏与无界内存）。
_RING_CAPACITY = 32
#: 每条变更记录的 added/removed/changed 名字上限。
_DIFF_NAMES_MAX = 16


def _env_enabled(name: str, default: str = "1") -> bool:
    raw = (os.getenv(name, default) or default).strip().lower()
    return raw not in ("0", "false", "off", "no")


def hot_recycle_enabled() -> bool:
    """``PI_SURFACE_HOT_RECYCLE`` 总闸（与 agent_pi_bridge 同口径）。"""
    return _env_enabled("PI_SURFACE_HOT_RECYCLE", "1")


def anchored_refresh_enabled() -> bool:
    """``PI_CAPABILITY_EPOCH_REFRESH`` 总闸（与 runtime_manifest 同口径）。"""
    return _env_enabled("PI_CAPABILITY_EPOCH_REFRESH", "1")


def _fp16(value: Any) -> str:
    return str(value or "")[:_FP_DISPLAY_LEN]


# ── 状态判定（纯函数，可测） ─────────────────────────────────────────────

def epoch_state(
    spawned: Any,
    current: Any,
    *,
    auto_recycle_armed: bool,
    worker_alive: bool = True,
    turn_in_flight: bool = False,
) -> str:
    """双侧代际事实 → 闭词表状态（纯函数；不存在任何隐式 IO）。"""
    if not worker_alive:
        return EPOCH_UNAVAILABLE
    spawned_s = str(spawned or "")
    current_s = str(current or "")
    if not spawned_s or not current_s:
        return EPOCH_UNKNOWN
    if spawned_s == current_s:
        return EPOCH_UP_TO_DATE
    if not auto_recycle_armed:
        return EPOCH_BLOCKED
    return EPOCH_PENDING if turn_in_flight else EPOCH_STALE


def _current_surface_generation() -> str:
    try:
        from app.services.chat.pi_tool_spec import current_registry_generation

        return str(current_registry_generation() or "")
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        return ""


def _current_config_generation() -> str:
    try:
        from app.services.chat.model_config import config_generation

        return str(config_generation() or "")
    except Exception:  # noqa: BLE001 — 观测面绝不阻断
        return ""


def bridge_epoch_state(bridge: Any) -> Dict[str, Any]:
    """单个 worker 的代际投影（有界；防御式读取，任何缺席 → unknown）。

    ``bridge`` 是 ``app.agent_pi_bridge.PiBridge`` 实例（或测试替身）；
    只读访问既有公共面（``is_alive`` / rpc 的 spawn 锚定字段），不触发
    spawn/stop/回收。
    """
    rpc = getattr(bridge, "_rpc", None)
    spawn_surface = str(getattr(rpc, "spawn_surface_generation", "") or "")
    spawn_config = str(getattr(rpc, "spawn_config_generation", "") or "")
    alive = False
    try:
        alive_fn = getattr(bridge, "is_alive", None)
        alive = bool(alive_fn()) if callable(alive_fn) else False
    except Exception:  # noqa: BLE001
        alive = False
    turn_in_flight = getattr(bridge, "_active_turn_sid", None) is not None
    armed = hot_recycle_enabled()
    # P3-7（R1-A）：每维度读一次 current 存局部 —— 展示值与状态判定同源，
    # 不因两次读跨越一次并发换代而不一致。
    current_surface = _current_surface_generation()
    current_config = _current_config_generation()
    return {
        "alive": alive,
        "turn_in_flight": bool(turn_in_flight),
        "surface": {
            "spawned": _fp16(spawn_surface),
            "current": _fp16(current_surface),
            "state": epoch_state(
                spawn_surface, current_surface,
                auto_recycle_armed=armed,
                worker_alive=alive,
                turn_in_flight=turn_in_flight,
            ),
        },
        "config": {
            "spawned": _fp16(spawn_config),
            "current": _fp16(current_config),
            "state": epoch_state(
                spawn_config, current_config,
                auto_recycle_armed=armed,
                worker_alive=alive,
                turn_in_flight=turn_in_flight,
            ),
        },
    }


def session_epoch_summary(bridge: Any) -> Dict[str, str]:
    """会话级用户面摘要（**无指纹、无 worker 计数**——只两个状态词）。"""
    state = bridge_epoch_state(bridge)
    return {
        "surface_state": str(state.get("surface", {}).get("state", EPOCH_UNKNOWN)),
        "config_state": str(state.get("config", {}).get("state", EPOCH_UNKNOWN)),
    }


def pool_epoch_snapshot(bridges: Optional[List[Any]] = None) -> Dict[str, Any]:
    """池级运维投影（digest/admin 面；≤ 池上限的有界 worker 列表）。

    ``bridges`` 缺省时经 ``agent_pi_bridge`` 取现役池（懒导入防环；池未
    初始化 → 空 workers + unknown，绝不为了观测而构建池/进程）。
    """
    workers: List[Dict[str, Any]] = []
    if bridges is None:
        try:
            from app.agent_pi_bridge import get_bridge_pool

            pool = get_bridge_pool()
            bridges = list(getattr(pool, "bridges", None) or []) if pool else []
        except Exception:  # noqa: BLE001 — 池缺席是合法观测结果
            bridges = []
    for idx, bridge in enumerate(list(bridges or [])[:16]):
        try:
            entry = bridge_epoch_state(bridge)
        except Exception:  # noqa: BLE001
            entry = {
                "alive": False,
                "turn_in_flight": False,
                "surface": {"spawned": "", "current": "", "state": EPOCH_UNKNOWN},
                "config": {"spawned": "", "current": "", "state": EPOCH_UNKNOWN},
            }
        entry["worker"] = idx
        workers.append(entry)
    total = len(list(bridges or []))
    return {
        "workers": workers,
        # F5（R1-B）：worker_count 反映真实池规模；workers 面截断时如实标注
        "worker_count": total,
        "truncated": total > len(workers),
        "hot_recycle_enabled": hot_recycle_enabled(),
        "anchored_refresh_enabled": anchored_refresh_enabled(),
    }


# ── 变更历史（有界 ring） ────────────────────────────────────────────────

_ring: deque = deque(maxlen=_RING_CAPACITY)


def record_capability_transition(
    *,
    reason: str,
    before_fingerprint: str,
    after_fingerprint: str,
    added: Optional[List[str]] = None,
    removed: Optional[List[str]] = None,
    changed: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """记录一次 anchored refresh 的变更证据（有界；只名字与指纹前缀）。"""
    entry: Dict[str, Any] = {
        "at_unix": float(time.time()),
        "reason": str(reason or "")[:64],
        "before_fp": _fp16(before_fingerprint),
        "after_fp": _fp16(after_fingerprint),
        "added": [str(n) for n in (added or [])][:_DIFF_NAMES_MAX],
        "removed": [str(n) for n in (removed or [])][:_DIFF_NAMES_MAX],
        "changed": [str(n) for n in (changed or [])][:_DIFF_NAMES_MAX],
        "truncated": {
            "added": len(added or []) > _DIFF_NAMES_MAX,
            "removed": len(removed or []) > _DIFF_NAMES_MAX,
            "changed": len(changed or []) > _DIFF_NAMES_MAX,
        },
    }
    _ring.append(entry)
    return entry


def epoch_transitions_snapshot(limit: int = _RING_CAPACITY) -> List[Dict[str, Any]]:
    """最近的变更证据（新→旧，≤limit；只读）。"""
    items = list(_ring)
    items.reverse()
    return items[: max(0, min(int(limit), _RING_CAPACITY))]


def reset_epoch_transitions_for_tests() -> None:
    _ring.clear()


def diff_tool_projections(
    before: Dict[str, Any],
    after: Dict[str, Any],
) -> Dict[str, List[str]]:
    """两次 manifest 工具投影 → {added, removed, changed}（有界清单）。

    ``changed`` 的判据是投影内容不等（v5 起含 descriptor_fingerprint ——
    同名 schema/权限/副作用变化落入此桶）。
    """
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(
        name for name in (set(before) & set(after))
        if before[name] != after[name]
    )
    return {
        "added": added[:_DIFF_NAMES_MAX],
        "removed": removed[:_DIFF_NAMES_MAX],
        "changed": changed[:_DIFF_NAMES_MAX],
    }


def refresh_evidence(gen_before: str, gen_after: str) -> Dict[str, Any]:
    """技能上传/刷新响应的有界代际证据（无凭据/路径/会话；指纹只出前缀）。

    ``native_mode`` 与 D4 报告同规则：unknown / up_to_date / pending / blocked —— "没有代事实不能宣称已更新"。
    """
    before = str(gen_before or "")
    after = str(gen_after or "")
    if not before or not after:
        native_mode = EPOCH_UNKNOWN
    elif not anchored_refresh_enabled():
        # F2（R1-B）：anchored refresh 被关闭时 generation 不再反映 registry
        # 真相 —— "before == after" 不能当作"无需动作"的证据，诚实报
        # blocked（有漂移不可见且不自动处理），note/证据面指向开关。
        native_mode = EPOCH_BLOCKED
    elif before == after:
        native_mode = EPOCH_UP_TO_DATE
    else:
        native_mode = (
            EPOCH_PENDING if hot_recycle_enabled() else EPOCH_BLOCKED
        )
    return {
        "generation_before": before[:_FP_DISPLAY_LEN],
        "generation_after": after[:_FP_DISPLAY_LEN],
        "generation_changed": bool(before and after and before != after),
        "native_mode": native_mode,
    }
