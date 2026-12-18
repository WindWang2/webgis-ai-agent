"""公开数据源健康与缓存统计只读接口（ADR-0352 WP5）。

#2462 引入了公开 API 会话缓存（``public_api_cache``）与 provider 健康记账
（``provider_health``），但前端此前只在开发环境的地图探针里有只读证据。
本路由把两个模块的既有状态投影为单一的只读 GET：

- ``providers``：地图 provider 的健康事实（最近成功/失败时间、连续失败次数、
  是否处于熔断退避、每分钟放行调用数）；无记录的 provider 输出「零事实」行
  （consecutive_errors=0、时间戳 None=从未发生），绝不编造健康；
- ``cache``：公开 API 会话缓存的命中/未命中、命中率、条目数、最旧条目年龄。

披露边界（ADR-0352）：这是**只读观测面**——不触发探活、不清缓存、不改
退避状态；认证走 auth-enforcing ``get_current_user``（全局基础设施状态，
非会话作用域数据，无匿名降级语义）。
"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from app.core.auth import get_current_user
from app.lib.public_api_cache import cache_stats
from app.services.provider_health import PROVIDER_NAMES, health_tracker

router = APIRouter(prefix="/public-source-status", tags=["Data Fabric / 公开数据源健康"])


def _provider_row(name: str, snapshot: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """snapshot（可能缺该 provider 的任何记录）→ 零事实行（时间戳 None=未知）。"""
    entry = snapshot.get(name) or {}
    last_ok = entry.get("last_success_ts")
    last_fail = entry.get("last_failure_ts")
    return {
        "provider": name,
        "consecutive_errors": int(entry.get("consecutive_errors") or 0),
        "last_success_ts": float(last_ok) if last_ok else None,
        "last_failure_ts": float(last_fail) if last_fail else None,
        "backoff": bool(entry.get("circuit_open")),
        "calls_last_minute": int(entry.get("calls_last_minute") or 0),
    }


@router.get("")
async def get_public_source_status(
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    """公开数据源健康与缓存统计（只读观测面）。

    健康事实来自 ``provider_health``（tracker + fabric bridge 快照中的
    地图 provider 行），缓存统计来自 ``public_api_cache``。两者均为既有
    进程内记账 —— 本端点只读投影，零副作用。
    """
    snapshot = await health_tracker.snapshot()
    providers: List[Dict[str, Any]] = [
        _provider_row(name, snapshot) for name in sorted(PROVIDER_NAMES)
    ]
    return {
        "success": True,
        "providers": providers,
        "cache": cache_stats(),
    }
