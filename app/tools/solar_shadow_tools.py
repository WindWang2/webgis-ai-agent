"""3D 建筑逐小时日照阴影推演工具（Open-20 场景通用能力）。

- ``building_solar_shadow``：输入 OSM 建筑轮廓（query_osm_buildings 产出，
  height/building:levels 已萃取），按指定日期+起止小时逐时计算地表阴影
  多边形（天文算法 NOAA 级数 + 逐边投影并集 − 建筑本体），合成带 epoch
  时间字段的多帧 FeatureCollection 授权填充层——配 temporal_view_bind
  即得时间滑块逐时推演。逐时覆盖率/太阳高度/方位角统计随结果披露。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, MutableMapping

from app.tools.layer_authoring import author_layers, fly_to_command, view_for_bbox
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]


def register_solar_shadow_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="building_solar_shadow",
        description=(
            "建筑日照阴影逐时推演：输入建筑轮廓 FC（ref:xxx 或内联，height 字段米；"
            "缺省 12m 并披露估算占比），按日期+起止小时（UTC 小时序列）计算逐时"
            "地表阴影多边形，授权半透明填充层（time 字段 epoch ms）。"
            "随后必须 temporal_view_bind 绑定时间字段即得滑块逐时回放。"
            "\n何时不用：非建筑尺度（地形/山体阴影用 hillshade）；光照能量分析"
            "（本工具是几何投影非辐射传输）。"
        ),
        tier=2,
        domains=["cartography", "statistics"],
        side_effect="state_mutation",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="json",
        result_size_policy="bounded",
        param_descriptions={
            "buildings": "建筑轮廓（ref:xxx 或 FC）——height 字段米；building:levels 可替代（×3.2m）",
            "date": "日期 YYYY-MM-DD（如冬至 2025-12-21）",
            "hour_start_utc": "起始 UTC 小时（含，0-23）",
            "hour_end_utc": "结束 UTC 小时（含，0-23）",
            "height_field": "高度字段名（默认 height；levels 字段则自动 ×3.2 估算）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "冬至日 08-17 时逐时阴影：building_solar_shadow(buildings=bref, date='2025-12-21', hour_start_utc=0, hour_end_utc=9)",
        ],
        anti_examples=["山体地形阴影（用 hillshade/terrain）"],
        failure_modes=("invalid_args", "missing_data", "authoring_failed"),
        tags=("阴影", "日照", "shadow", "solar", "3d", "建筑", "太阳"),
    )
    async def building_solar_shadow(
        buildings: Any,
        date: str,
        hour_start_utc: int = 0,
        hour_end_utc: int = 9,
        height_field: str = "height",
        session_id: str = "",
    ) -> dict:
        from app.lib.geo_processor.core import safe_parse
        from app.lib.gis.shadow import compute_shadows_fc

        try:
            data = safe_parse(buildings)
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "code": "missing_data", "message": f"建筑输入无法解析：{exc}"[:300]}
        feats_in = (data or {}).get("features") if isinstance(data, dict) else None
        if not isinstance(feats_in, list) or not feats_in:
            return {"success": False, "code": "missing_data", "message": "建筑输入无要素"}
        # levels 字段fallback：height 缺失时按 building:levels×3.2m 估算（OSM 惯例）
        estimated = 0
        for f in feats_in:
            props = (f or {}).get("properties") or {}
            hv = props.get(height_field)
            try:
                ok = hv is not None and float(hv) > 0
            except (TypeError, ValueError):
                ok = False
            if not ok:
                lv = props.get("building:levels") or props.get("levels")
                try:
                    if lv is not None and float(lv) > 0:
                        props["height"] = round(float(lv) * 3.2, 1)
                        estimated += 1
                        continue
                except (TypeError, ValueError):
                    pass
                props["height"] = 12.0
                estimated += 1
            elif height_field != "height":
                props["height"] = float(hv)
        try:
            y, m, d = (int(x) for x in str(date).strip().split("-"))
            if not (1 <= m <= 12 and 1 <= d <= 31):
                raise ValueError("month/day range")
        except (ValueError, TypeError):
            return {"success": False, "code": "invalid_args", "message": f"date 需 YYYY-MM-DD：{date!r}"}
        hs, he = int(hour_start_utc), int(hour_end_utc)
        if not (0 <= hs <= 23 and 0 <= he <= 23 and hs <= he):
            return {"success": False, "code": "invalid_args", "message": "hour_start/end_utc 需 0-23 且 start<=end"}
        hours = [datetime(y, m, d, h, 0, tzinfo=timezone.utc) for h in range(hs, he + 1)]

        fc, stats = compute_shadows_fc(
            {"type": "FeatureCollection", "features": feats_in}, hours)
        n_feat = len(fc["features"])
        if not n_feat:
            return {"success": False, "code": "missing_data",
                    "message": "逐时序列无有效阴影（全时段太阳在地平线下或几何无效）——检查日期/小时窗与纬度"}
        est_ratio = round(estimated / max(1, len(feats_in)), 3)
        cov = [h["shadow_coverage_ratio"] for h in stats["hours"]]
        result: JsonDict = {
            "success": True,
            # summary 占位——绑定完成后按真实状态覆写（防误导 agent 重复调用）
            "summary": "",
            "shadow_feature_count": n_feat,
            "hour_stats": stats["hours"],
            "estimated_height_ratio": est_ratio,
            "bbox": stats["bbox"],
            "building_count": len(feats_in),
            "time_field": "time",
            "time_representation": "epoch_ms",
            "granularity": "hour",
        }
        if not session_id:
            result["warnings"] = ["缺少 session_id：未授权图层"]
            return result
        layer_id = "solar-shadows"
        source_id = f"{layer_id}-source"
        legend = {
            "type": "categorical",
            "field": "time",
            "title": f"建筑地表阴影（{date} 逐时）",
            "categories": [],
        }
        # 组合件：先授权阴影层（垫底）再授权 3D 建筑白模层（居上）——
        # source-order 后绘者在上：楼体遮挡落入其 footprint 的阴影
        # （AC4：阴影严格落于地表，不得盖屋顶/糊楼面）。
        buildings_fc = {"type": "FeatureCollection", "features": feats_in}
        authored = await author_layers(session_id, [
            {
                "role": "solar_shadow",
                "layer": {
                    "id": layer_id,
                    "source": source_id,
                    "type": "fill",
                    "paint": {
                        "fill-color": "#1a1a40",
                        "fill-opacity": 0.42,
                    },
                },
                "source_data": {
                    "geojson": fc,
                    "type_hint": "solar_shadow",
                    "legend_spec": legend,
                    "algorithm": "building_solar_shadow",
                },
            },
            {
                "role": "buildings_3d",
                "layer": {
                    "id": "buildings-3d",
                    "source": "buildings-3d-source",
                    "type": "fill-extrusion",
                    "paint": {
                        "color": "#d8d5cf",
                        "opacity": 0.92,
                        "height": {"method": "field", "field": "height"},
                        "base": 0,
                    },
                },
                "source_data": {
                    "geojson": buildings_fc,
                    "type_hint": "building_footprint",
                    "algorithm": "query_osm_buildings",
                },
            },
        ])
        result.update({
            "layer_ids": authored["layer_ids"],
            "layers": authored["layers"],
            "commands": list(authored["commands"]),
            "mapspec": authored["mapspec"],
            "layer_id": authored["layer_id"],
            "authoring_failures": authored["failures"],
        })
        # 组合件闭环：阴影 ref 在本工具内直接绑定 temporal 视图——agent 不必
        # 猜 ref 身份（r1 四次 bind 全因误传 layer id 被拒的教训）。失败仅披露
        # 不翻转 success（图层已授权，滑块缺失降级而非全灭）。
        shadow_ref = next(
            (entry.get("result_ref") for entry in authored["layers"]
             if isinstance(entry, dict) and entry.get("role") == "solar_shadow"),
            None,
        )
        if shadow_ref:
            try:
                # 必须经 registry dispatch：服务直调绕过 mutation 事件管线，
                # temporal 契约不向前端传播（r3 实证——committed spec 滞留 revision 1，
                # 滑块永不挂载）。author_layers 同款先例。
                from app.agent_pi_bridge import try_get_tool_registry
                registry = try_get_tool_registry()
                if registry is None or not registry.has("temporal_view_bind"):
                    raise RuntimeError("registry/temporal_view_bind 不可用")
                bind_res = await registry.dispatch(
                    "temporal_view_bind",
                    {
                        "ref_id": shadow_ref,
                        "layer_id": layer_id,
                        "time_field": "time",
                        "granularity": "hour",
                        # 幂等语义：重复调用本工具会重授权同 id 图层（数据换新），
                        # force 重绑到新 ref 保持层/帧一致（防 r2 式多层堆积失真）。
                        "force": True,
                    },
                    session_id=session_id,
                )
                result["temporal_bind"] = {
                    "status": bind_res.get("status") or ("bound" if bind_res.get("success") else "unknown"),
                    "ref_id": shadow_ref,
                    "frame_count": len((bind_res.get("frames") or [])) or (bind_res.get("frame_count") or 0),
                    "detail": str(bind_res.get("message") or "")[:160],
                }
            except Exception as exc:  # noqa: BLE001 — 降级披露不吞层授权
                result["temporal_bind"] = {"status": "error", "ref_id": shadow_ref, "detail": str(exc)[:160]}
        else:
            result["temporal_bind"] = {"status": "no_ref", "detail": "阴影层未产出 result_ref"}
        bind_state = (result.get("temporal_bind") or {}).get("status")
        if bind_state == "bound":
            n_frames = (result.get("temporal_bind") or {}).get("frame_count") or 0
            bind_txt = f"逐时滑块已自动绑定（{n_frames} 帧）——时间轴已就绪，不要再调 temporal_view_bind 或重复调用本工具。"
        else:
            bind_txt = "time 字段 epoch ms 已就绪，需配 temporal_view_bind 得逐时滑块。"
        result["summary"] = (
            f"{date} UTC {hs:02d}:00–{he:02d}:00 逐时阴影：{n_feat} 个阴影多边形"
            f"（{len(feats_in)} 栋建筑 × {len(hours)} 时次）；地面覆盖率 "
            f"{min(cov):.1%}–{max(cov):.1%}。高度估算占比 {est_ratio:.0%}"
            f"（levels×3.2m 或缺省 12m）。{bind_txt}"
        )
        if authored["layers"] and stats.get("bbox"):
            view = view_for_bbox(stats["bbox"], min_zoom=14.0, max_zoom=17.0)
            cam = await fly_to_command(session_id, view, pitch=45.0)
            if cam:
                result["commands"].append(cam)
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
        return result
