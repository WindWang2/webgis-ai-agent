"""时变可达性的 durable 批量入口（WP4）。

规模裁决（先拒绝后物化 / 小题不做 job）：

- demands × facilities × windows ≤ ``INLINE_MAX_PAIRS``：进程内直接解
  （秒级），返回完整结果 —— 不为小查询付 durable 的排队开销；
- 超出：走 ``submit_durable_job``（Celery worker、进度落库、可取消、
  幂等键防双击）。执行键 = ``temporal_accessibility:{session}:{fp32}``，
  指纹含 departure/timezone/时刻表版本/算法版本 —— 时间敏感结果
  **不会**命中静态或异时缓存。

超大范围（demands/facilities/windows 任一绝对超界）在服务层 typed
拒绝（MAX_DEMANDS/MAX_FACILITIES/MAX_WINDOWS）——这里不做分批拼接，
诚实拒绝比隐式拼接更可核验（goal §3 纪律）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.network.temporal.cache_keys import (
    TEMPORAL_TASK_TYPE,
    build_temporal_cache_fingerprint,
    fingerprint_demand_facility,
)

#: 进程内直解的窗格预算（demands×facilities×windows 联合上限）
INLINE_MAX_CELL = 2_000


def should_defer_to_job(n_demands: int, n_facilities: int, n_windows: int) -> bool:
    return n_demands * n_facilities * n_windows > INLINE_MAX_CELL


def submit_temporal_accessibility(
    *,
    network_input: Any,
    schedule_input: Optional[dict],
    timezone: str,
    service_date_iso: str,
    demands: List[dict],
    facilities: List[dict],
    windows: List[dict],
    constraints: Optional[Dict[str, Any]] = None,
    network_fingerprint: str = "",
    timetable_version: str = "",
    session_id: Optional[str] = None,
) -> dict:
    """提交批量时变可达性 durable job（幂等）。

    返回 submit_durable_job 的响应（job_id / status / 幂等复用标记）。
    """
    # 延迟导入：避免 tools 包在 import 期拉起 celery/DB 栈
    from app.services.jobs.submit import submit_durable_job
    from app.services.spatial_tasks import run_temporal_accessibility

    # R1-P1 防御纵深：调用方未提供指纹时在此计算 —— 网络/时刻表**必须**
    # 入执行键，任何路径都不可能跨路网/跨时刻表幂等复用
    if not network_fingerprint:
        from app.services.network.graph_builder import NetworkGraphBuilder
        from app.services.network.models import TravelProfile

        network_fingerprint = NetworkGraphBuilder().compute_fingerprint(
            network_input, TravelProfile(name="walking"),
            snap_tolerance=1e-5, split_intersections=False)
    if not timetable_version and schedule_input:
        import hashlib as _hashlib

        timetable_version = _hashlib.sha256(
            __import__("json").dumps(schedule_input, sort_keys=True,
                                     ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:16]

    fp = build_temporal_cache_fingerprint(
        network_fingerprint=network_fingerprint,
        timetable_version=timetable_version,
        service_date=service_date_iso,
        timezone=timezone,
        windows=windows,
        demand_facility_fingerprint=fingerprint_demand_facility(
            demands, facilities),
        constraints=constraints,
    )
    return submit_durable_job(
        celery_task=run_temporal_accessibility,
        task_type=TEMPORAL_TASK_TYPE,
        display_name=f"时变可达性批量求解（{len(windows)} 窗口）",
        params={
            # cache 语义字段全部入 params（进 build_execution_key 哈希）：
            # departure/timezone/版本/指纹 —— 时间敏感，绝不复用静态键
            "cache_fingerprint": fp,
            "service_date": service_date_iso,
            "timezone": timezone,
            "windows": windows,
            "network_fingerprint": network_fingerprint,
            "timetable_version": timetable_version,
            "algorithm_version": "temporal-net-v1",
            "constraints": constraints or {},
        },
        task_args=(
            network_input,
            schedule_input,
            timezone,
            service_date_iso,
            demands,
            facilities,
            windows,
            constraints or {},
            session_id,
        ),
        session_id=session_id,
    )
