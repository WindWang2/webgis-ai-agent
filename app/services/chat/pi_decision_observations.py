"""决策辅助采样账本（GOAL-20261230-P 组 C / ADR-0366）。

ADR-0355 的缺口：真实分类调用只在「规则无法裁决且 ≥2 候选并列」时触发、
每回合上限 1，但线上精度没有采样，触发原因/候选集/成本/延迟没有统一
账本。本模块提供**进程内有界观测账本**：

  - ``record_decision_observation``：wiring 层每次决策辅助尝试记一条
    （类别 / 候选数 / 触发原因码 / 结论状态 / 置信 / 是否采纳 / 延迟 /
    token 数）；never-raise，绝不影响决策主链；
  - ``recent_decision_observations``：会话过滤投影（观测端点消费）；
  - ``decision_observation_stats``：按状态/类别/原因码的合计（面板消费）；
  - ``dump_decision_observations_jsonl``：本地采样账本导出（评估入口
    ``scripts/pi_decision_assist_eval.py`` 落盘用；只含决策元数据，无用户
    query 原文、无凭据）。

口径声明：本地评估 = stub 传输回放；线上精度没有采样——本账本只记
**已发生**的触发事实，不构造精度假值。
"""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path
from typing import Any

_RING_MAX = 256
_CANDIDATES_MAX = 8
_FIELD_STR_MAX = 96

_observations: deque[dict[str, Any]] = deque(maxlen=_RING_MAX)


def _clip_str(value: Any, limit: int = _FIELD_STR_MAX) -> str:
    return str(value or "")[:limit]


def record_decision_observation(
    *,
    session_id: str = "",
    category: str = "",
    request_id: str = "",
    domain: str = "",
    status: str = "",
    reason_code: str = "",
    choice: str = "",
    applied: bool = False,
    confidence: float | None = None,
    response_id: str = "",
    candidates_count: int = 0,
    candidates: tuple[str, ...] | list[str] = (),
    latency_ms: int = 0,
    usage_total_tokens: int = 0,
) -> None:
    """记一条决策辅助观测（never-raise，有界 ring）。"""
    try:
        _observations.append({
            "ts": time.time(),
            "session_id": _clip_str(session_id, 64),
            "category": _clip_str(category, 48),
            "request_id": _clip_str(request_id, 64),
            "domain": _clip_str(domain, 48),
            "status": _clip_str(status, 32),
            "reason_code": _clip_str(reason_code, 64),
            "choice": _clip_str(choice, 48),
            "applied": bool(applied),
            "confidence": (
                round(float(confidence), 4)
                if isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
                else None
            ),
            "response_id": _clip_str(response_id, 64),
            "candidates_count": max(0, int(candidates_count)),
            "candidates": [_clip_str(c, 48) for c in tuple(candidates)[:_CANDIDATES_MAX]],
            "latency_ms": max(0, int(latency_ms)),
            "usage_total_tokens": max(0, int(usage_total_tokens)),
        })
    except Exception:  # noqa: BLE001 — 观测面绝不打断决策主链
        return


def recent_decision_observations(
    session_id: str, limit: int = 16,
) -> list[dict[str, Any]]:
    """会话过滤投影（最新在前；空 session 不投影任何归属事件）。"""
    if not session_id:
        return []
    hits = [o for o in _observations if o.get("session_id") == str(session_id)[:64]]
    return list(reversed(hits))[: max(0, int(limit))]


def decision_observation_stats() -> dict[str, Any]:
    """合计投影：按状态 / 类别 / 触发原因码分桶 + 延迟分位。"""
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    applied_count = 0
    latencies: list[int] = []
    for o in _observations:
        by_status[o["status"] or "unknown"] = by_status.get(o["status"] or "unknown", 0) + 1
        by_category[o["category"] or "unknown"] = by_category.get(o["category"] or "unknown", 0) + 1
        reason = o["reason_code"] or (o["status"] or "unknown")
        by_reason[reason] = by_reason.get(reason, 0) + 1
        if o["applied"]:
            applied_count += 1
        latencies.append(o["latency_ms"])
    latencies.sort()
    total = len(_observations)

    def _pctl(p: float) -> int | None:
        if not latencies:
            return None
        idx = min(len(latencies) - 1, max(0, int(round(p * (len(latencies) - 1)))))
        return latencies[idx]

    return {
        "total": total,
        "applied": applied_count,
        "by_status": by_status,
        "by_category": by_category,
        "by_reason": by_reason,
        "latency_p50_ms": _pctl(0.50),
        "latency_p95_ms": _pctl(0.95),
    }


def dump_decision_observations_jsonl(path: str | Path) -> int:
    """导出采样账本 JSONL（时间序）；返回条数。落盘失败抛给调用方。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with target.open("w", encoding="utf-8") as fh:
        for o in _observations:
            fh.write(json.dumps(o, ensure_ascii=False, sort_keys=True) + "\n")
            count += 1
    return count


def reset_decision_observations() -> None:
    """测试专用清空。"""
    _observations.clear()
