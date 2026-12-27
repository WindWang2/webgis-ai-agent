"""G41 有界缓存（WP11）。

键包含：源 ref + 单调 content_revision + 内容指纹 + 两字段/估计字段 + 单位
+ 度量类型 + 全部计划参数 + 算法版本。旧源刷新不会自动沿用新统计标签而保留
旧 paint。缓存只放有界摘要（统计口径/类表/图例 digest），绝不放完整 feature
数组或全量媒体。
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Optional, Tuple

_MAX_ENTRIES = 64
_MAX_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()
_cache: "Dict[Tuple[Any, ...], Dict[str, Any]]" = {}
_bytes = 0


def cache_key(
    *,
    ref_id: str,
    content_revision: int,
    content_fingerprint: str,
    plan_digest: str,
    algorithm_version: str,
    fields: Tuple[str, ...],
    units: Tuple[str, ...],
    measure_kind: str,
) -> Tuple[Any, ...]:
    return (
        ref_id, content_revision, content_fingerprint, plan_digest,
        algorithm_version, tuple(fields), tuple(units), measure_kind,
    )


def get(key: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
    with _lock:
        value = _cache.get(key)
        return dict(value) if value is not None else None


def put(key: Tuple[Any, ...], value: Dict[str, Any]) -> None:
    global _bytes
    import json
    try:
        size = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
    except Exception:
        size = 4096
    if size > _MAX_BYTES:
        return
    with _lock:
        if key in _cache:
            return
        while _cache and (len(_cache) >= _MAX_ENTRIES or _bytes + size > _MAX_BYTES):
            _, evicted = _cache.popitem()
            try:
                _bytes -= len(json.dumps(evicted, ensure_ascii=False,
                                        default=str).encode("utf-8"))
            except Exception:
                pass
        _cache[key] = dict(value)
        _bytes += size


def clear() -> None:
    global _bytes
    with _lock:
        _cache.clear()
        _bytes = 0


# ── 预览计划缓存（preview→commit 转录漂移吸收）────────────────────────────
#
# QA case08 实证死亡循环：commit 契约强制 agent 重传完整 plan，长嵌套计划
# 经 LLM 再转录必有漂移（浮点精度/键序/hex 大小写），candidate_digest 永不
# 匹配 → STALE_PREVIEW 136 次重试无一成功。digest 本就是内容寻址承诺令牌——
# preview 时按计划摘要存根，commit 凭 digest 复原权威计划，重传文本仅作
#  advisory 对照（漂移写 disclosure，绝不阻断）。
#
# 键：(session_id, candidate_digest)。有界：每会话 8 条 FIFO + 全局 256 条。

_preview_plan_lock = threading.Lock()
_preview_plans: "Dict[Tuple[str, str], Dict[str, Any]]" = {}
_PREVIEW_MAX_PER_SESSION = 8
_PREVIEW_MAX_TOTAL = 256


def put_preview_plan(session_id: str, candidate_digest: str,
                     layer_id: str, plan_payload: Dict[str, Any]) -> None:
    """preview 落盘权威计划（model_dump 可逆形）。"""
    key = (session_id, candidate_digest)
    with _preview_plan_lock:
        if key in _preview_plans:
            return
        # 会话内 FIFO
        session_keys = [k for k in _preview_plans if k[0] == session_id]
        while len(session_keys) >= _PREVIEW_MAX_PER_SESSION:
            evict = session_keys.pop(0)
            _preview_plans.pop(evict, None)
        # 全局 FIFO
        while len(_preview_plans) >= _PREVIEW_MAX_TOTAL:
            _preview_plans.pop(next(iter(_preview_plans)), None)
        from datetime import datetime, timezone
        _preview_plans[key] = {
            "layer_id": layer_id,
            "plan": dict(plan_payload),
            "stored_at": datetime.now(timezone.utc).isoformat(),
        }


def get_preview_plan(session_id: str, candidate_digest: str) -> Optional[Dict[str, Any]]:
    """commit 凭 digest 复原权威计划；miss → None（退化重传文本路径）。"""
    with _preview_plan_lock:
        entry = _preview_plans.get((session_id, candidate_digest))
        return dict(entry) if entry is not None else None


def clear_preview_plans() -> None:
    with _preview_plan_lock:
        _preview_plans.clear()
