"""cube 活窗口 Pi 工具族（GOAL-20261129-05 WP5, ADR-0312）。

多维栅格活图层的 Agent 面：describe / open / series / compare / freeze。
纪律：

- 与 UI 共享同一服务层（``lakehouse.cube_window/cube_compare/cube_freeze``）
  —— 双入口同契约，无并行事实源；
- 全部 ``result_size_policy="inline_small"`` + bounded summary + ref：
  LLM 只收窗口摘要/比较统计/序列点（≤64 步 × ≤4 变量），数据网格永
  不进上下文（大网格经 ref:cube 既有 cursor 已在会话侧）；
- freeze 是唯一 state_mutation（MapSpec 突变经 G20 单事务既有通道），
  其余只读；deferred/native 资格由既有 pi_tool_spec 预算面判定。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Annotated

from app.lib.runtime.context import current_runtime_context
from app.tools.registry import ToolRegistry, tool

from pydantic import BaseModel, Field, WithJsonSchema


class _CubeRefArgs(BaseModel):
    """ref_cursor 声明：``ref:cube/…`` 是 disk-cursor（artifact registry
    派生路径），不是 session-store 别名 —— dispatch 的透明解引用必须跳过
    （json_schema_extra={"ref_cursor": True} 的既有声明式通道）。"""

    ref: str = Field(min_length=1, max_length=256,
                     json_schema_extra={"ref_cursor": True})
    session_id: Optional[str] = Field(default=None, max_length=128)


class CubeDescribeArgs(_CubeRefArgs):
    pass



# ADR-0325（strict 投影 WP2）：Optional[List[...]] 的 anyOf 含结构化数组变体
# 被上游 strict 谓词拒绝；Field 的 min/max_items 约束必须随 WithJsonSchema
# 搬运（P5 教训：投影不得丢失约束，否则公告契约被放宽）。
_OptStrList = Annotated[Optional[List[str]], WithJsonSchema(
    {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 4})]
_OptIntPair = Annotated[Optional[List[int]], WithJsonSchema(
    {"type": ["array", "null"], "items": {"type": "integer"},
     "minItems": 2, "maxItems": 2})]

class CubeOpenArgs(_CubeRefArgs):
    bbox: List[float] = Field(min_items=4, max_items=4)
    time_labels: Annotated[Optional[List[str]], WithJsonSchema(
        {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 64})] = Field(default=None, max_items=64)
    time_index_range: _OptIntPair = Field(default=None, min_items=2, max_items=2)
    variables: Annotated[Optional[List[str]], WithJsonSchema(
        {"type": ["array", "null"], "items": {"type": "string"}, "maxItems": 16})] = Field(default=None, max_items=16)
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)
    # 降采样是显式声明（缺省 = 源分辨率读；绝不静默 decimate）。
    decimate: bool = False
    decimate_method: str = Field(default="nearest", pattern="^(nearest|mean)$")
    decimate_out_size: int = Field(default=768, ge=16, le=2048)
    max_cells: int = Field(default=1_000_000, ge=1, le=8_000_000)


class CubeSeriesArgs(_CubeRefArgs):
    lon: float
    lat: float
    variables: _OptStrList = Field(default=None, max_items=4)
    crs: str = Field(default="EPSG:4326", max_length=64)


class CubeCompareArgs(_CubeRefArgs):
    time_a: str = Field(min_length=1, max_length=64)
    time_b: str = Field(min_length=1, max_length=64)
    bbox: List[float] = Field(min_items=4, max_items=4)
    variables: _OptStrList = Field(default=None, max_items=4)
    operation: str = Field(default="difference",
                           pattern="^(difference|relative_change|ratio)$")
    assume_compatible: bool = False
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)
    max_cells: int = Field(default=1_000_000, ge=1, le=8_000_000)
    ref_b: Optional[str] = Field(default=None, max_length=256,
                                 json_schema_extra={"ref_cursor": True})


class CubeFreezeArgs(_CubeRefArgs):
    time_a: str = Field(min_length=1, max_length=64)
    time_b: str = Field(min_length=1, max_length=64)
    bbox: List[float] = Field(min_items=4, max_items=4)
    variables: _OptStrList = Field(default=None, max_items=4)
    operation: str = Field(default="difference",
                           pattern="^(difference|relative_change|ratio)$")
    layer_id: Optional[str] = Field(default=None, max_length=128)
    mutation_id: Optional[str] = Field(default=None, max_length=128)
    colormap: str = Field(default="viridis", max_length=64)
    expected_revision: Optional[int] = Field(default=None, ge=0)
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)




def _resolve_session_id(provided: Optional[str]) -> Optional[str]:
    """调用方实际被授权的 session id（与 upload_tools 同纪律）。

    LLM 传入的 ``session_id`` 不可信（提示注入可诱导模型指认他人会话）；
    runtime context 携带本 turn 绑定的已校验 id —— 不一致即拒
    （fail-closed），绝不跨会话读/冻。
    """
    ctx = current_runtime_context()
    verified = getattr(ctx, "session_id", None)
    if verified:
        return verified if provided in (None, verified) else None
    return None


def _sid(session_id: Optional[str]) -> str:
    return _resolve_session_id(session_id) or ""


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"success": False, "code": code, "message": message[:300]}
    out.update(extra)
    return out


def register_cube_window_tools(registry: ToolRegistry) -> None:
    """注册 5 个 cube 活窗口工具（UI 与 Pi 同服务层）。"""

    @tool(
        registry,
        args_model=CubeDescribeArgs,
        name="webgis_cube_window_describe",
        description=(
            "检视多维 cube（ref:cube/…）的活视口元数据：维度/形状/CRS/"
            "transform/分辨率/边界（WGS84 可换算时附）/变量（nodata/units "
            "声明态）/时相标签/chunk 布局。元数据级零 chunk 读。"
            "\n何时用：开活窗口前的字段核对（变量名、时相标签、CRS、分辨率）。"
            "\n何时不用：读窗口数据 — webgis_cube_window_open。"
        ),
        tier=2,
        domains=["raster", "lakehouse"],
        cost="light",
        side_effect="pure",
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("多维cube", "活窗口", "元数据"),
        output_semantic_type="cube_viewport_summary",
        result_size_policy="inline_small",
        crs_semantics="crs_aware",
        failure_modes=("invalid_args", "missing_data"),
        capabilities=['rs_cube_window'],
    )
    async def describe(ref: str, session_id: Optional[str] = None) -> Dict[str, Any]:
        from app.services.lakehouse.cube_window import (
            CubeWindowError,
            describe_cube_viewport,
        )

        sid = _sid(session_id)
        if not sid:
            return _err("MISSING_SESSION", "session_id is required")
        try:
            d = await describe_cube_viewport(sid, ref)
        except CubeWindowError as e:
            return e.to_dict()
        return {
            "success": True,
            "ref": d["ref"],
            "dims": d["dims"],
            "shape": d["shape"],
            "crs": d["crs"],
            "resolution": d["resolution"],
            "bounds_wgs84": d["bounds_wgs84"],
            "bounds_cube_crs": d["bounds_cube_crs"],
            "variables": {k: {"dtype": v.get("dtype"),
                              "nodata": v.get("nodata"),
                              "units": v.get("units"),
                              "units_declared": v.get("units_declared")}
                          for k, v in (d.get("variables") or {}).items()},
            "time_labels": d.get("time_labels") or [],
            "chunks": d.get("chunks"),
            "data_object_id": d.get("data_object_id"),
        }

    @tool(
        registry,
        args_model=CubeOpenArgs,
        name="webgis_cube_window_open",
        description=(
            "打开 cube 活窗口：地理 bbox（声明 CRS）→ 有界窗口读（缺省源分辨率；"
            "decimate=true 时声明式降采样）→ typed 回执。LLM 收到窗口摘要（形状/分辨率/"
            "nodata/触达块数/字节），数据网格留在会话侧。"
            "\n何时用：用户要看某区域某时相的栅格面（配合 UI 活窗口挂图）。"
            "\n何时不用：像元级查值 — webgis_cube_window_series；"
            "跨时相差值 — webgis_cube_window_compare。"
            "\n关键约束：bbox 不跨 ±180（typed 拒绝）；max_cells ≤ 8M；"
            "整型/分类变量降采样只允许 nearest。"
        ),
        tier=2,
        domains=["raster", "lakehouse"],
        cost="medium",
        side_effect="cacheable_read",
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("多维cube", "活窗口", "视口"),
        output_semantic_type="cube_window_receipt",
        result_size_policy="inline_small",
        crs_semantics="crs_aware",
        failure_modes=("invalid_args", "missing_data", "budget", "no_intersection"),
        capabilities=['rs_cube_window'],
    )
    async def open_window(
        ref: str,
        bbox: List[float],
        time_labels: Optional[List[str]] = None,
        time_index_range: Optional[List[int]] = None,
        variables: Optional[List[str]] = None,
        bbox_crs: str = "EPSG:4326",
        decimate: bool = False,
        decimate_method: str = "nearest",
        decimate_out_size: int = 768,
        max_cells: int = 1_000_000,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.services.lakehouse.cube_window import (
            CubeWindowError,
            open_cube_viewport,
        )

        sid = _sid(session_id)
        if not sid:
            return _err("MISSING_SESSION", "session_id is required")
        try:
            r = await open_cube_viewport(
                sid, ref,
                bbox=[float(v) for v in bbox], bbox_crs=str(bbox_crs),
                time_labels=time_labels, time_index_range=time_index_range,
                variables=variables,
                # 显式 decimate=True 才降采样（缺省源分辨率 —— 工具描述
                # 与能力一致，review P1-5）。
                decimate=({"method": str(decimate_method),
                           "out_size": int(decimate_out_size)}
                          if decimate else None),
                max_cells=int(max_cells),
            )
        except CubeWindowError as e:
            return e.to_dict()
        # bounded summary：数值网格绝不入上下文（数据留在 ref/会话侧）
        grid_meta = r.get("grid") or {}
        return {
            "success": True,
            "ref": r["ref"],
            "bbox": r["request"]["bbox"],
            "bbox_crs": r["request"]["bbox_crs"],
            "grid": {
                "crs": grid_meta.get("crs"),
                "bbox_cube_crs": grid_meta.get("bbox_cube_crs"),
                "shape": grid_meta.get("shape"),
                "source_shape": grid_meta.get("source_shape"),
                "resolution": grid_meta.get("resolution"),
                "decimated": grid_meta.get("decimated"),
                "times": grid_meta.get("times"),
                "bbox_match": grid_meta.get("bbox_match"),
            },
            "variables": {
                k: {"shape": v.get("shape"), "dtype": v.get("dtype"),
                    "nodata": v.get("nodata"), "units": v.get("units"),
                    "units_declared": v.get("units_declared")}
                for k, v in (r.get("variables") or {}).items()
            },
            "selection": {
                "cells_returned": (r.get("selection") or {}).get("cells_returned"),
                "touched_chunks": (r.get("selection") or {}).get("touched_chunks"),
                "total_chunks": (r.get("selection") or {}).get("total_chunks"),
                "approx_bytes": (r.get("selection") or {}).get("approx_bytes"),
            },
            "warnings": r.get("warnings") or [],
            "cache": r.get("cache"),
            "note": ("window grid stays session-side; UI live window or "
                     "webgis_cube_window_series/compare consume it"),
        }

    @tool(
        registry,
        args_model=CubeSeriesArgs,
        name="webgis_cube_window_series",
        description=(
            "锚点全时相序列：单像元（最近邻源像元）在全部时相上的值序列。"
            "缺步如实 null（不补值不插值）。≤4 变量。"
            "\n何时用：点击/指定位置的时间曲线（『这里几年来如何变化』）。"
            "\n何时不用：区域统计 — 采样工具族（webgis_raster_sampling_*）。"
        ),
        tier=2,
        domains=["raster", "lakehouse"],
        cost="light",
        side_effect="cacheable_read",
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("多维cube", "时序", "像元曲线"),
        output_semantic_type="cube_point_series",
        result_size_policy="inline_small",
        crs_semantics="crs_aware",
        failure_modes=("invalid_args", "missing_data"),
        capabilities=['rs_cube_window'],
    )
    async def point_series(
        ref: str,
        lon: float,
        lat: float,
        variables: Optional[List[str]] = None,
        crs: str = "EPSG:4326",
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.services.lakehouse.cube_compare import cube_point_series
        from app.services.lakehouse.cube_window import CubeWindowError

        sid = _sid(session_id)
        if not sid:
            return _err("MISSING_SESSION", "session_id is required")
        try:
            r = await cube_point_series(
                sid, ref, lon=float(lon), lat=float(lat),
                crs=str(crs), variables=variables,
            )
        except CubeWindowError as e:
            return e.to_dict()
        return {
            "success": True,
            "ref": r["ref"],
            "point": r["point"],
            "cell": r["cell"],
            "grid": r["grid"],
            "times": r["times"],
            "variables": r["variables"],
            "warnings": r.get("warnings") or [],
        }

    @tool(
        registry,
        args_model=CubeCompareArgs,
        name="webgis_cube_window_compare",
        description=(
            "跨时相定量比较：同 cube 两个时相在同一地理窗上做差值/相对变化/"
            "比值（源分辨率，绝不显示重采样）。nodata 联合掩膜；除零/无效基"
            "诚实 NaN；单位未声明时如实披露。LLM 收到统计（valid/nan/missing/"
            "单位），差值网格留在会话侧可冻结。"
            "\n何时用：『两期差多少』『变化率』类定量问题。"
            "\n何时不用：只需并排看两期图 — 开两次活窗口即可。"
            "\n关键约束：time_a/b 必须是 describe 的时相标签（typed 拒绝猜测）；"
            "跨 cube 比较需 labeled 对齐对（V6 对 typed 拒绝）。"
        ),
        tier=2,
        domains=["raster", "lakehouse"],
        cost="medium",
        side_effect="cacheable_read",
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("多维cube", "跨时相", "定量比较"),
        output_semantic_type="cube_compare_receipt",
        result_size_policy="inline_small",
        crs_semantics="crs_aware",
        failure_modes=("invalid_args", "missing_data", "budget", "grid_mismatch"),
        capabilities=['rs_cube_window'],
    )
    async def compare(
        ref: str,
        time_a: str,
        time_b: str,
        bbox: List[float],
        variables: Optional[List[str]] = None,
        operation: str = "difference",
        assume_compatible: bool = False,
        bbox_crs: str = "EPSG:4326",
        max_cells: int = 1_000_000,
        ref_b: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.services.lakehouse.cube_compare import compare_cube_times
        from app.services.lakehouse.cube_window import CubeWindowError

        sid = _sid(session_id)
        if not sid:
            return _err("MISSING_SESSION", "session_id is required")
        try:
            r = await compare_cube_times(
                sid, ref,
                time_a=str(time_a), time_b=str(time_b),
                bbox=[float(v) for v in bbox], bbox_crs=str(bbox_crs),
                variables=variables, operation=str(operation),
                assume_compatible=bool(assume_compatible),
                max_cells=int(max_cells),
                ref_b=(str(ref_b) if ref_b else None),
            )
        except CubeWindowError as e:
            return e.to_dict()
        grid_meta = r.get("grid") or {}
        return {
            "success": True,
            "ref": r["ref"],
            "operation": r["operation"],
            "request": r["request"],
            "grid": {
                "crs": grid_meta.get("crs"),
                "bbox_cube_crs": grid_meta.get("bbox_cube_crs"),
                "shape": grid_meta.get("shape"),
                "comparison_scale": grid_meta.get("comparison_scale"),
            },
            "variables": r.get("variables"),
            "selection": {
                "touched_chunks": (r.get("selection") or {}).get("touched_chunks"),
                "total_chunks": (r.get("selection") or {}).get("total_chunks"),
                "approx_bytes": (r.get("selection") or {}).get("approx_bytes"),
            },
            "warnings": r.get("warnings") or [],
            "note": ("difference grid stays session-side; freeze it as a "
                     "thematic layer via webgis_cube_window_freeze"),
        }

    @tool(
        registry,
        args_model=CubeFreezeArgs,
        name="webgis_cube_window_freeze",
        description=(
            "冻结比较成果为可复现专题图层：物化 numeric_raster ref + MapSpec "
            "表达层（单事务；图例/瓦片/导出继承既有栅格表达管线）。幂等键 "
            "mutation_id。"
            "\n何时用：用户确认了比较结论后要求『固化成图/导出』。"
            "\n何时不用：还在探索比较参数时（先 webgis_cube_window_compare）。"
            "\n关键约束：expected_revision 缺省取当前 MapSpec revision；"
            "CAS 冲突 typed 返回（重读再提交）。"
        ),
        tier=2,
        domains=["raster", "lakehouse"],
        cost="medium",
        side_effect="artifact_creation",
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("多维cube", "冻结", "专题图层"),
        output_semantic_type="cube_freeze_receipt",
        result_size_policy="inline_small",
        crs_semantics="crs_aware",
        failure_modes=("invalid_args", "missing_data", "cas_superseded"),
        capabilities=['rs_cube_window'],
    )
    async def freeze(
        ref: str,
        time_a: str,
        time_b: str,
        bbox: List[float],
        variables: Optional[List[str]] = None,
        operation: str = "difference",
        layer_id: Optional[str] = None,
        mutation_id: Optional[str] = None,
        colormap: str = "viridis",
        expected_revision: Optional[int] = None,
        bbox_crs: str = "EPSG:4326",
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.schemas.raster_spec import RasterExpressionError
        from app.services.lakehouse.cube_freeze import freeze_cube_comparison
        from app.services.lakehouse.cube_window import CubeWindowError

        sid = _sid(session_id)
        if not sid:
            return _err("MISSING_SESSION", "session_id is required")
        try:
            r = await freeze_cube_comparison(
                sid, ref,
                time_a=str(time_a), time_b=str(time_b),
                bbox=[float(v) for v in bbox], bbox_crs=str(bbox_crs),
                variables=variables, operation=str(operation),
                layer_id=layer_id, mutation_id=mutation_id,
                colormap=str(colormap),
                expected_revision=(int(expected_revision)
                                   if expected_revision is not None else None),
            )
        except CubeWindowError as e:
            return e.to_dict()
        except RasterExpressionError as e:
            # G20 既有 typed 错误 → Pi 词表（CAS_SUPERSEDED → 重读再提交）
            code = str(getattr(e, "code", "") or "FREEZE_FAILED")
            if "SUPERSEDED" in code.upper() or "superseded" in str(e).lower():
                code = "CAS_SUPERSEDED"
            return _err(code, str(getattr(e, "message", e)),
                        correction_hint=getattr(e, "correction_hint", None))
        fr = r.get("freeze") or {}
        return {
            "success": True,
            "committed": r.get("committed"),
            "layer_id": fr.get("layer_id"),
            "mutation_id": fr.get("mutation_id"),
            "derived_ref": fr.get("derived_ref"),
            "source_ref": fr.get("source_ref"),
            "operation": fr.get("operation"),
            "times": fr.get("times"),
            "comparison_scale": fr.get("comparison_scale"),
            "mapspec_revision": r.get("mapspec_revision"),
            "legend": r.get("legend"),
            "warnings": r.get("warnings") or [],
        }
