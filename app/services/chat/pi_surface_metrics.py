"""Pi 工具面进程级指标（ADR-0253 D5 / T9）。

四个回归门指标的单一事实源：
- ``invalid_tool_name``：面外裸名 / wrap-reject（resolve_pi_tool_call reject）；
- ``schema_validation_rejected``：pre-dispatch 校验闸拒绝；
- ``proxy_wrapped``：经 webgis_execute 代理的长尾调用（fallback 面观测）；
- ``direct_surface``：注册面/原生平名直调。

外加最近一次 per-turn 激活面投影快照（surface_bytes / budget / dropped /
dynamic_count）——由 ``pi_native_surface.compute_turn_active_tools`` 写入。

PI-08（ADR-0286 D4）：进程级时延聚合 —— spawn→ready 墙钟（rpc 客户端
start 成功路径）与 turn TTFT（bridge turn 收口），有界窗口百分位
（p50/p95，窗口 256）；以及 registry 代漂移回收计数（surface_recycles）。

进程级单调计数 + 有界最近拒绝样本（诊断用）；无锁单写线程安全依赖
GIL 的 ``+=``/赋值原子性（与 tool_metrics.aggregator 同等强度）。
``PI_SURFACE_METRICS=0`` 整体关闭（读值恒零，绝不阻断任何路径）。
"""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict

_ENABLED = os.getenv("PI_SURFACE_METRICS", "1") != "0"

#: 最近拒绝样本上限（诊断窗口，防无界）。
_REJECT_SAMPLE_MAX = 32

#: 时延聚合窗口（每 kind 最多保留样本数；p50/p95 在窗口上计算）。
_TIMING_WINDOW = 256

#: 已知时延 kind（白名单，防基数无界）。
TIMING_KINDS = ("spawn_ready_ms", "ttft_ms")

_counters: Dict[str, int] = {
    "invalid_tool_name": 0,
    "schema_validation_rejected": 0,
    "proxy_wrapped": 0,
    "direct_surface": 0,
    "duplicate_tool_end_dropped": 0,
    "surface_recycles": 0,
    "composition_rejected": 0,
}
_reject_samples: deque = deque(maxlen=_REJECT_SAMPLE_MAX)
_last_surface: Dict[str, Any] = {}
_probe_surface_samples = 0
_last_probe_surface: Dict[str, Any] = {}
_timing_samples: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=_TIMING_WINDOW))


def _enabled() -> bool:
    return _ENABLED


def record_invalid_tool_name(tool: str, *, reason: str = "") -> None:
    if not _enabled():
        return
    _counters["invalid_tool_name"] += 1
    _reject_samples.append({
        "kind": "invalid_tool_name",
        "tool": str(tool)[:96],
        "reason": str(reason)[:160],
        "ts": time.time(),
    })


def record_validation_reject(tool: str, issues: list) -> None:
    if not _enabled():
        return
    _counters["schema_validation_rejected"] += 1
    _reject_samples.append({
        "kind": "schema_validation_rejected",
        "tool": str(tool)[:96],
        "issues": [str(i.get("path", ""))[:64] for i in (issues or [])[:8]],
        "ts": time.time(),
    })


def record_surface_call(*, proxied: bool, tool: str = "") -> None:
    """每次真实 dispatch 分类后调用：proxy 长尾 vs 注册面直调。"""
    if not _enabled():
        return
    key = "proxy_wrapped" if proxied else "direct_surface"
    _counters[key] += 1


def record_duplicate_tool_end(tool_call_id: str = "") -> None:
    """PI-04（ADR-0286 D2）：重复 ``tool_execution_end`` 被丢弃的计数。

    Pi 重复回传同一 toolCallId 的终结事件时（vendor 重试/协议重发），
    dispatch cache 已单次消费，第二份走 cache-miss 会向客户端补发降级
    ``step_result`` —— bridge 层去重后在此计数（观测重复是否真实发生）。
    """
    if not _enabled():
        return
    _counters["duplicate_tool_end_dropped"] += 1
    _reject_samples.append({
        "kind": "duplicate_tool_end_dropped",
        "tool": str(tool_call_id)[:96],
        "reason": "duplicate terminal tool event suppressed",
        "ts": time.time(),
    })


def record_composition_reject(tool: str, *, reason: str = "", depth: int = 0) -> None:
    """GOAL-20261201-01（WP03/WP04）：组合 admission 拒绝计数（预算/嵌套副作用）。

    reason 为封闭词表（tracker.REJECT_*）；观测面 —— 拒绝响应本身独立返回。
    """
    if not _enabled():
        return
    _counters["composition_rejected"] += 1
    _reject_samples.append({
        "kind": "composition_rejected",
        "tool": str(tool)[:96],
        "reason": f"{str(reason)[:96]} depth={int(depth)}",
        "ts": time.time(),
    })


def record_surface_recycle(reason: str = "") -> None:
    """PI-03（ADR-0286 D4）：registry 代漂移引发的 worker 回收计数。"""
    if not _enabled():
        return
    _counters["surface_recycles"] += 1
    _reject_samples.append({
        "kind": "surface_recycle",
        "tool": "",
        "reason": str(reason)[:160],
        "ts": time.time(),
    })


# ── ADR-0366（GOAL-20261230-P 组 B）：catalog 中毒自愈可观测 ────────────────
# PR #2568 的 _heal_catalog_poisoned_worker 此前只有 logger —— 四个分支
# （worker_catalog_missing 触发 / cooldown 跳过 / respawn 成功 / respawn 失败）
# 无指标无审计。此处补进程内计数 + 有界样本；持久化审计事件由
# pi_runtime_audit.record_pi_runtime_audit_event 承担（桥内同点双写）。

_catalog_heal_counters: Dict[str, int] = defaultdict(int)
_catalog_heal_samples: Deque[Dict[str, Any]] = deque(maxlen=_REJECT_SAMPLE_MAX)


def record_catalog_heal(outcome: str, *, model: str = "", detail: str = "") -> None:
    """catalog 自愈分支计数（outcome 封闭词表：triggered/cooldown_skipped/
    respawned/failed）。``model`` 只记模型 id（非凭据），截断防膨胀。"""
    if not _enabled():
        return
    key = f"catalog_heal_{outcome}"
    _catalog_heal_counters[key] += 1
    _catalog_heal_samples.append({
        "outcome": str(outcome)[:32],
        "model": str(model)[:96],
        "detail": str(detail)[:160],
        "ts": time.time(),
    })


def catalog_heal_stats() -> Dict[str, Any]:
    """自愈计数投影（观测端点消费）：计数 + 有界最近样本（最新在前）。"""
    return {
        "counters": dict(_catalog_heal_counters),
        "recent": list(reversed(_catalog_heal_samples))[:16],
    }


def record_timing(kind: str, value_ms: float) -> None:
    """PI-08（ADR-0286 D4）：时延样本入窗（白名单 kind；负值/NaN 忽略）。"""
    if not _enabled() or kind not in TIMING_KINDS:
        return
    try:
        v = float(value_ms)
    except (TypeError, ValueError):
        return
    if v != v or v < 0:  # NaN / negative — 不入窗
        return
    _timing_samples[kind].append(v)


def _percentile(sorted_vals: list, q: float) -> float:
    """最近邻插值百分位（窗口 ≥1 样本时调用方保证非空）。"""
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, round(q * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


def _snapshot_list(seq) -> list:
    """review P2-6：deque 并发 append 与读侧迭代可抛 mutated-during-iteration
    —— 捕获后重试一次（bounded deque，两次仍失败按当前快照空窗处理）。"""
    for _ in range(2):
        try:
            return list(seq)
        except RuntimeError:
            continue
    return []


def _timings_snapshot() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for kind in TIMING_KINDS:
        vals = sorted(_snapshot_list(_timing_samples.get(kind, ())))
        short = kind[:-3] if kind.endswith("_ms") else kind  # "ttft_ms" → "ttft"
        out[f"{short}_samples"] = len(vals)
        if vals:
            out[f"{short}_p50_ms"] = round(_percentile(vals, 0.50), 1)
            out[f"{short}_p95_ms"] = round(_percentile(vals, 0.95), 1)
    return out


#: 预算探测的保留会话标识（精确匹配，不用子串 —— 生产会话即使含
#: ``probe`` 字样也不被误排除）。pi_doctor、pi-observability 端点与
#: 预算 CLI 的探测都走这些隔离身份。
PROBE_SURFACE_SESSION_IDS = frozenset({
    "pi-doctor", "pi-observability", "budget-report", "budget-cli",
})


def is_probe_surface_session(session_id: Any) -> bool:
    """预算探测会话判定（封闭名单；未知/空会话按生产口径，不误伤）。"""
    return str(session_id or "") in PROBE_SURFACE_SESSION_IDS


def record_surface_projection(
    *,
    surface_bytes: int = 0,
    budget: int = 0,
    dropped: int = 0,
    dynamic_count: int = 0,
    session_id: str = "",
) -> None:
    """per-turn 激活面投影快照（last-wins，供 /metrics/digest 观测）。

    键面固定 → 就地逐键覆写，不存在「清空后短暂为空」的快照窗口。
    ADR-0351 WP5：预算探测会话不进生产 last-wins 口径；探测样本单独
    计数并保留独立最近投影，避免 pi_doctor / pi-observability 的只读
    测量把生产面板刷成 canonical 探测面。
    """
    if not _enabled():
        return
    projection = {
        "surface_bytes": int(surface_bytes),
        "surface_budget": int(budget),
        "budget_dropped": int(dropped),
        "dynamic_count": int(dynamic_count),
        "ts": time.time(),
    }
    if is_probe_surface_session(session_id):
        global _probe_surface_samples
        _probe_surface_samples += 1
        _last_probe_surface.update(projection)
        return
    _last_surface.update(projection)


def snapshot() -> Dict[str, Any]:
    """只读快照（/api/v1/metrics/digest 的 ``pi_surface`` 段）。"""
    out: Dict[str, Any] = {k: int(v) for k, v in _counters.items()}
    total = out["proxy_wrapped"] + out["direct_surface"]
    out["surface_calls_total"] = total
    out["proxy_fallback_rate"] = (
        round(out["proxy_wrapped"] / total, 4) if total else 0.0
    )
    out["last_surface_projection"] = dict(_last_surface)
    out["probe_surface_samples"] = int(_probe_surface_samples)
    out["last_probe_surface_projection"] = dict(_last_probe_surface)
    out["recent_rejects"] = _snapshot_list(_reject_samples)
    # PI-08（ADR-0286 D4）：时延聚合（有界窗口百分位）。
    out["timings"] = _timings_snapshot()
    return out


def reset_for_tests() -> None:
    global _probe_surface_samples
    for k in _counters:
        _counters[k] = 0
    _reject_samples.clear()
    _last_surface.clear()
    _last_probe_surface.clear()
    _probe_surface_samples = 0
    _timing_samples.clear()
