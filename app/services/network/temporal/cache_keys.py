"""时变分析的 cache key 语义（WP4）。

时间敏感结果**不可复用静态 cache**：本模块生成的指纹把 departure/
timezone/时刻表版本/约束/算法版本全部编入；执行键前缀
``temporal_accessibility`` 与其他任务族隔离（submit_durable_job 的
``build_execution_key`` 惯例 = ``{task_type}:{session}:{sha32}``）。

指纹只含 cache 相关语义字段（不含完整几何——需求/供给以稳定指纹入键，
完整数据走任务参数）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

#: 算法版本：任何求解语义变化（FIFO/CSA/聚合口径）必须递增
TEMPORAL_ALGORITHM_VERSION = "temporal-net-v1"

#: 任务族（进 build_execution_key 的 task_type 位）
TEMPORAL_TASK_TYPE = "temporal_accessibility"


def fingerprint_demand_facility(
    demand_points: List[dict], facilities: List[dict]
) -> str:
    """需求/供给的稳定指纹（排序 JSON 的 sha256 前 32 位）。

    只取 cache 语义字段（id/坐标/权重/时段/开放/容量），忽略展示性
    字段（name 等）——改名不影响 cache 命中；数值变化必变键。
    """
    slim_demands = [
        {
            "id": str(d.get("demand_id")),
            "lon": round(float(d["lon"]), 7),
            "lat": round(float(d["lat"]), 7),
            "weight": float(d.get("weight", 1.0)),
            "zone": str(d.get("zone_id", "")),
            "periods": d.get("periods") or [],
        }
        for d in demand_points
    ]
    slim_facilities = [
        {
            "id": str(f.get("facility_id")),
            "lon": round(float(f["lon"]), 7),
            "lat": round(float(f["lat"]), 7),
            "capacity": float(f.get("capacity", 1.0)),
            "hours": f.get("hours") or [],
        }
        for f in facilities
    ]
    payload = json.dumps(
        {"demands": slim_demands, "facilities": slim_facilities},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def build_temporal_cache_fingerprint(
    *,
    network_fingerprint: str,
    timetable_version: str,
    service_date: str,
    timezone: str,
    windows: List[dict],
    demand_facility_fingerprint: str,
    constraints: Optional[Dict[str, Any]] = None,
    algorithm_version: str = TEMPORAL_ALGORITHM_VERSION,
) -> str:
    """时变可达性结果的 cache 指纹。

    任何一项变化都会改变键：网络版本、时刻表版本、服务日、时区、
    窗口（departure/cutoff/mode 组合）、需求/供给指纹、约束、算法版本。
    """
    slim_windows = [
        {
            "label": str(w.get("label", "")),
            "departure_s": int(w["departure_s"]),
            "cutoff_minutes": float(w.get("cutoff_minutes", 15)),
            "mode": str(w.get("mode", "walk")),
        }
        for w in windows
    ]
    payload = json.dumps(
        {
            "algorithm": algorithm_version,
            "network": network_fingerprint,
            "timetable": timetable_version,
            "service_date": service_date,
            "timezone": timezone,
            "windows": slim_windows,
            "input": demand_facility_fingerprint,
            "constraints": sorted((constraints or {}).items()),
        },
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def temporal_execution_key(session_id: Optional[str], fingerprint: str) -> str:
    """完整执行键（与 build_execution_key 同构；独立命名空间防静态复用）。"""
    session = session_id or "-"
    return f"{TEMPORAL_TASK_TYPE}:{session}:{fingerprint}"
