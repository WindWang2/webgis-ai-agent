"""空间语义工具接线辅助（GOAL-20261201-02 WP03）。

从 `advanced_spatial.py` 提取的薄接线件（god-module 棘轮纪律）：
- 拓扑类工具（overlay/spatial_join）的双层 preflight 统一入口；
- zonal 栅格侧有界元数据探测。

判定权威仍在 `app/services/gis_harness/spatial_semantics/`；本模块只做
调用适配与有界披露，不复制任何 CRS/单位判定。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


def preflight_topology_pair(
    data_a: Any, data_b: Any, *, operation: str,
) -> Any:
    """拓扑类工具双层 preflight（blocked → ValueError；返回 A 侧证据）。

    与 spatial_join/overlay 既有纪律一致：未声明 CRS 的投影样坐标 typed
    拒绝（SSC_CRS_UNDECLARED_NON_DEGREE），绝不默认 4326。
    """
    from app.services.gis_harness.spatial_semantics import (
        SpatialSemanticBlocked,
        preflight_tool_input,
    )

    try:
        pf_a = preflight_tool_input(
            data_a, operation=operation, purpose="topology")
        preflight_tool_input(data_b, operation=operation, purpose="topology")
    except SpatialSemanticBlocked as exc:
        raise ValueError(str(exc)) from None
    return pf_a


def bounded_raster_side_facts(path: str, zones: Any) -> Dict[str, Any]:
    """zonal 栅格侧有界元数据（WP03：CRS/分辨率/nodata/对齐关系披露）。

    只读栅格元数据（rasterio open，不读像素）；失败如实 error，绝不
    虚构栅格事实。对齐关系用 pyproj CRS 等价判定；zones 未声明 CRS →
    unknown（不猜）。
    """
    facts: Dict[str, Any] = {}
    try:
        import rasterio

        with rasterio.open(path) as ds:
            raster_crs = ds.crs.to_string() if ds.crs else ""
            facts = {
                "crs": raster_crs[:64],
                "resolution": [abs(float(ds.res[0])), abs(float(ds.res[1]))],
                "nodata": ds.nodata,
                "band_count": int(ds.count),
                "evidence_tier": "metadata",
            }
            zones_crs = ""
            if isinstance(zones, dict) and isinstance(zones.get("crs"), dict):
                props = zones["crs"].get("properties") or {}
                zones_crs = str(props.get("name") or props.get("code") or "")
            if raster_crs and zones_crs:
                try:
                    from pyproj import CRS

                    same = CRS.from_user_input(raster_crs).equals(
                        CRS.from_user_input(zones_crs))
                    facts["zones_crs_relation"] = "same" if same else "different"
                    if not same:
                        facts["note"] = (
                            "zones 与栅格 CRS 不同——分析器会重投影，但面积/"
                            "像元语义以栅格网格为准，跨 CRS 统计需复核")
                except Exception:
                    facts["zones_crs_relation"] = "unknown"
            else:
                facts["zones_crs_relation"] = "unknown"
            facts["pixel_aggregation"] = "pixel-mean-over-covered-cells"
            facts["area_weighting"] = (
                "not_area_weighted — 部分覆盖像元按像元中心/相交规则计入，"
                "边界像元不按面积加权（需面积加权请先重采样到规则网格）")
    except Exception as exc:  # noqa: BLE001 — 元数据不可读如实披露
        facts = {"error": str(exc)[:160], "evidence_tier": "metadata"}
    return facts


__all__ = ["preflight_topology_pair", "bounded_raster_side_facts"]
