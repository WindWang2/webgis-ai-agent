"""空间查询视图工具族（GOAL-20261129-02 WP4）。

把「筛选武侯区内、学生数大于 500 的小学，保存为视图；改成 800 并另存一个
版本；用保存结果统计各街道」类需求变成**可持久、可重复执行、可物化成图**
的查询定义：

- ``webgis_query_view_inspect``：源 ref 画像（字段/计数/revision/资格面输入）
- ``webgis_query_view_plan``：编译 + 计划回执（零执行，零持久化）
- ``webgis_query_view_preview``：临时查询分页预览（有界，零持久化）
- ``webgis_query_view_save`` / ``webgis_query_view_views`` / ``webgis_query_view_delete``
- ``webgis_query_view_preview_diff``：已存视图零突变预览（stale + added/removed/changed）
- ``webgis_query_view_materialize``：物化派生 ref（幂等；源前进 typed stale 显式确认）
- ``webgis_query_view_apply``：已物化 snapshot 挂为 MapSpec 派生层

纪律：
- 解析/执行/持久化权威在 :mod:`app.services.spatial_query_views`（纯函数
  + 服务）；本模块只做 IO 壳与工具契约（view_history_tools 同款纪律）。
- 大结果不进上下文：preview 分页 ≤200 且字段投影建议；物化只回有界
  receipt + ref。
- 未确认的预览绝不落层：apply 只作用于已物化 snapshot。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool
from app.services.spatial_query_views.errors import QueryViewError, hint_for

logger = logging.getLogger(__name__)


def _error_payload(e: QueryViewError) -> Dict[str, Any]:
    out = e.to_payload()
    hint = hint_for(e.code)
    if hint:
        out["correction_hint"] = hint
    out["success"] = False
    return out


class _QueryViewBaseArgs(BaseModel):
    """公共：定义 JSON + 参数 JSON（LLM 面字符串，服务端一次解析）。"""

    definition: str = Field(
        ...,
        description=(
            "查询定义 JSON 字符串："
            '{"source_ref":"ref:...","source_revision":可选钉版,'
            '"where":{"field":"类型","op":"eq","value":"小学"} 或 and/or/not 组合,'
            '"spatial":{"kind":"within|intersects|touches|distance_within",'
            '"geometry":<GeoJSON几何>,"distance_m":米(仅distance_within),'
            '"crs":"utm_auto"(仅distance_within)},'
            '"order":"-学生数","fields":["名称"],"params":[{"name","type",...}]}'
            "。op ∈ eq|ne|in|between|contains|startswith|gte|gt|lte|lt；"
            "参数占位 {\"$param\":\"名\"}。"
        ),
    )
    param_values: Optional[str] = Field(
        None, description="参数取值 JSON 对象（如 {\"min_students\":800}）",
    )


class InspectSourceArgs(BaseModel):
    source_ref: str = Field(
        ..., json_schema_extra={"ref_cursor": True},
        description="会话数据引用（ref:xxx / 别名；按游标传参不解引用）")


class PlanArgs(_QueryViewBaseArgs):
    pass


class PreviewArgs(_QueryViewBaseArgs):
    limit: int = Field(20, ge=1, le=200, description="页大小")
    cursor: Optional[str] = Field(None, description="上一页 next_cursor")


class SaveViewArgs(BaseModel):
    definition: str = Field(..., description="查询定义 JSON（同 preview）")
    title: str = Field("", max_length=200, description="视图名称（1-200）")
    param_values: Optional[str] = Field(None, description="初始参数取值 JSON")


class ListViewsArgs(BaseModel):
    include_archived: bool = Field(False, description="是否含已归档视图")


class ViewIdArgs(BaseModel):
    view_id: str = Field(..., description="视图 id（webgis_query_view_views 返回）")


class PreviewDiffArgs(ViewIdArgs):
    param_values: Optional[str] = Field(None, description="参数取值 JSON（可选）")


class MaterializeArgs(ViewIdArgs):
    param_values: Optional[str] = Field(None, description="参数取值 JSON（可选）")
    confirm_stale: bool = Field(
        False,
        description=(
            "源已前进时必须显式 true 才允许切换版本"
            "（先 webgis_query_view_preview_diff 看差异并向用户确认）"
        ),
    )


class ApplyArgs(ViewIdArgs):
    legend_field: Optional[str] = Field(
        None, max_length=64,
        description=(
            "可选：按该字段构建类别图例（值来自实际物化数据，≤12 类；"
            "缺省为常数样式 + 条件说明"
        ),
    )


class DeleteArgs(ViewIdArgs):
    expected_revision: int = Field(
        ..., ge=1, description="视图 revision CAS 令牌（views 返回的 revision）")


def _parse_json_obj(raw: Optional[str], what: str) -> Dict[str, Any]:
    import json

    if raw is None or raw == "":
        return {}
    try:
        obj = json.loads(raw)
    except ValueError as e:
        raise QueryViewError("bad_param", f"{what} 不是合法 JSON: {e}") from e
    if not isinstance(obj, dict):
        raise QueryViewError("bad_param", f"{what} 必须是 JSON object")
    return obj


def _sample_source_fields(fc: Dict[str, Any], limit: int = 200) -> Dict[str, str]:
    from app.services.spatial_query_views.materialize import _sample_source_fields

    return _sample_source_fields(fc, limit)


async def _resolve_source(session_id: str, ref_id: str):
    from app.services.spatial_query_views.materialize import _resolve_source_fc

    return await _resolve_source_fc(session_id, ref_id)


def register_spatial_query_view_tools(registry: ToolRegistry) -> None:
    """注册空间查询视图工具族（tier-2 dataset/mapspec 域）。"""

    @tool(
        registry,
        name="webgis_query_view_inspect",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "检查源图层的字段画像与数据版本（查询视图资格面第一步）。"
            "返回字段名→粗类型、要素数、content_revision、采样值。"
            "\n何时用：构建查询定义前先 inspect（确认字段名/类型，避免"
            "unknown_field 资格拒绝）。"
        ),
        args_model=InspectSourceArgs,
        side_effect="cacheable_read",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="light",
        scale_class="large",
        tags=("查询视图", "字段画像", "源检查", "query view", "inspect"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("source_unavailable", "unsupported"),
    )
    async def webgis_query_view_inspect(
        source_ref: str,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        try:
            resolved, descriptor, fc = await _resolve_source(session_id, source_ref)
        except QueryViewError as e:
            return _error_payload(e)
        from app.services.spatial_query_views.materialize import _sample_source_fields

        return {
            "success": True,
            "source_ref": resolved,
            "content_revision": descriptor.get("content_revision"),
            "feature_count": descriptor.get("feature_count"),
            "fields": _sample_source_fields(fc),
            "field_count": len(_sample_source_fields(fc, limit=10_000)),
            "scope_note": "字段类型来自前 200 要素采样（粗类型，非全量类型推断）",
        }

    @tool(
        registry,
        name="webgis_query_view_plan",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "编译查询定义并返回**计划回执**（零执行、零持久化）：fingerprint、"
            "资格面（unknown_field/type_mismatch）、执行形态与预算、诚实警示"
            "（平面语义/UTM 距离口径）。"
            "\n何时用：执行前确认定义合法性与成本档；plan 通过后再 preview。"
        ),
        args_model=PlanArgs,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="large",
        tags=("查询视图", "计划", "编译", "query view", "plan"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("bad_definition", "bad_param", "bad_spatial",
                       "source_unavailable", "unsupported"),
    )
    async def webgis_query_view_plan(
        definition: str,
        param_values: Optional[str] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views.contract import (
            compile_receipt,
            definition_from_raw,
            resolve_definition,
        )
        from app.services.spatial_query_views.execute import explain_plan

        try:
            defn = definition_from_raw(definition)
            resolved = resolve_definition(defn, _parse_json_obj(param_values, "param_values"))
            resolved_ref, _descriptor, fc = await _resolve_source(
                session_id, resolved.source_ref)
            plan = explain_plan(resolved, feature_count=len(fc.get("features", [])))
            receipt = compile_receipt(resolved, _sample_source_fields(fc))
            return {
                "success": True,
                "source_ref": resolved_ref,
                "plan": plan,
                "compile": receipt,
                "fingerprint": resolved.fingerprint,
            }
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_preview",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "临时查询定义的分页预览（有界扫描，零持久化）：属性+空间复合谓词、"
            "排序、投影。返回页要素、total_matching（仅可证时非 null）、"
            "scanned/invalid_geometry 等证据计数。"
            "\n何时用：保存视图前看匹配样例与数量；总数只在 complete 时可宣称。"
            "\n何时不用：要看已保存视图的版本差异用 webgis_query_view_preview_diff。"
        ),
        args_model=PreviewArgs,
        side_effect="cacheable_read",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="light",
        scale_class="large",
        tags=("查询视图", "预览", "空间筛选", "query view", "preview"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("bad_definition", "bad_param", "bad_spatial",
                       "source_unavailable", "unsupported", "over_budget"),
    )
    async def webgis_query_view_preview(
        definition: str,
        param_values: Optional[str] = None,
        limit: int = 20,
        cursor: Optional[str] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views.contract import (
            compile_receipt,
            definition_from_raw,
            resolve_definition,
        )
        from app.services.spatial_query_views.execute import count_matches, page_matches

        try:
            defn = definition_from_raw(definition)
            resolved = resolve_definition(defn, _parse_json_obj(param_values, "param_values"))
            resolved_ref, descriptor, fc = await _resolve_source(
                session_id, resolved.source_ref)
            live_revision = descriptor.get("content_revision")
            # 无 content_revision 不建派生缓存键（R2 P3：防跨覆写脏排序缓存）。
            cache_key = (
                (resolved_ref, str(live_revision))
                if isinstance(live_revision, int) else None)
            page = await _to_thread_call(
                page_matches, fc, resolved, limit=limit, cursor=cursor,
                cache_key=cache_key)
            count = await _to_thread_call(count_matches, fc, resolved)
            receipt = compile_receipt(resolved, _sample_source_fields(fc))
            return {
                "success": True,
                "source_ref": resolved_ref,
                "source_revision": live_revision,
                "fingerprint": resolved.fingerprint,
                "compile": receipt,
                "features": page.features,
                "pagination": {
                    "next_cursor": page.next_cursor,
                    "returned": len(page.features),
                    "limit": limit,
                },
                "evidence": page.evidence,
                "total_matching": count.get("total_matching"),
                "total_exact": count.get("total_exact"),
                "warnings": list(resolved.warnings),
                "scope_note": "预览零持久化；未保存的定义不构成可复用视图",
            }
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_save",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "把查询定义**保存为命名视图**（持久，跨重启可复用）：定义+参数+"
            "源锚（保存时的数据版本）。保存不改变地图与数据。"
            "\n何时用：用户说『保存为视图』『把这个筛选存下来』。"
            "保存后用 preview_diff / materialize / apply 使用它。"
        ),
        args_model=SaveViewArgs,
        side_effect="state_mutation",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="light",
        scale_class="medium",
        tags=("查询视图", "保存", "持久化", "query view", "save"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("bad_definition", "bad_param", "bad_spatial",
                       "source_unavailable"),
    )
    async def webgis_query_view_save(
        definition: str,
        title: str = "",
        param_values: Optional[str] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import store as view_store

        try:
            view = await view_store.save_view(
                session_id,
                {"user_id": None, "org_id": None},
                definition,
                param_values=_parse_json_obj(param_values, "param_values")
                or None,
                title=title,
            )
            return {
                "success": True,
                "view_id": view["view_id"],
                "title": view["title"],
                "revision": view["revision"],
                "fingerprint": view["fingerprint"],
                "source_ref": view["source_ref"],
                "source_revision": view["source_revision"],
                "scope_note": "已保存命名视图；物化前不会出现在地图上",
            }
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_views",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "列出当前会话的命名查询视图（有界摘要：id/标题/revision/"
            "fingerprint/是否已物化）。"
            "\n何时用：用户问『有哪些保存的视图』或选择目标视图前。"  # noqa: COM812
        ),
        args_model=ListViewsArgs,
        side_effect="cacheable_read",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("查询视图", "列表", "query view", "list"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=(),
    )
    async def webgis_query_view_views(
        include_archived: bool = False,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import store as view_store

        views = await view_store.list_views(session_id, include_archived=include_archived)
        return {
            "success": True,
            "views": [
                {
                    "view_id": v["view_id"],
                    "title": v["title"],
                    "status": v["status"],
                    "revision": v["revision"],
                    "fingerprint": v["fingerprint"],
                    "source_ref": v["source_ref"],
                    "source_revision": v["source_revision"],
                    "materialized": bool((v.get("snapshot") or {}).get("ref_id")),
                    "snapshot_feature_count": (v.get("snapshot") or {}).get(
                        "feature_count"),
                }
                for v in views
            ],
            "count": len(views),
        }

    @tool(
        registry,
        name="webgis_query_view_preview_diff",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "已存视图的**零突变预览**：以源当前版本重跑查询并与已物化快照"
            "对比（added/removed/changed 稳定 id 计数），同时给 stale 标志。"
            "绝不物化、绝不上图。"
            "\n何时用：源数据可能变了；物化（materialize）前必须先看差异并"
            "向用户确认。"
        ),
        args_model=PreviewDiffArgs,
        side_effect="cacheable_read",
        network=False,
        deterministic=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="large",
        tags=("查询视图", "差异", "stale", "预览", "preview diff"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("bad_param", "not_found", "source_unavailable",
                       "unsupported", "over_budget"),
    )
    async def webgis_query_view_preview_diff(
        view_id: str,
        param_values: Optional[str] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import materialize as sqv_materialize

        try:
            out = await sqv_materialize.preview(
                session_id, view_id,
                param_values=_parse_json_obj(param_values, "param_values") or None,
            )
            return {"success": True, **out}
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_materialize",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "物化已存视图为**派生数据集 ref**（幂等；不改源数据）：同定义+"
            "参数+源版本 → 复用既有物化；源已前进 → typed stale（先 "
            "preview_diff，向用户确认后带 confirm_stale=true 重试）。"
            "\n何时用：用户确认差异后把查询结果固化为可复现数据版本。"
            "\n返回：snapshot_ref + 计数 + 证据（不是要素本身）。"
        ),
        args_model=MaterializeArgs,
        side_effect="artifact_creation",
        network=False,
        deterministic=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="large",
        tags=("查询视图", "物化", "派生图层", "materialize", "query view"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        produced_refs=("sqv",),
        failure_modes=("bad_param", "not_found", "stale", "source_unavailable",
                       "unsupported", "over_budget"),
    )
    async def webgis_query_view_materialize(
        view_id: str,
        param_values: Optional[str] = None,
        confirm_stale: bool = False,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import materialize as sqv_materialize

        try:
            receipt = await sqv_materialize.materialize(
                session_id, {"user_id": None, "org_id": None}, view_id,
                param_values=_parse_json_obj(param_values, "param_values") or None,
                confirm_stale=confirm_stale,
            )
            return {
                "success": True,
                "view_id": view_id,
                "snapshot_ref": receipt.get("snapshot_ref"),
                "feature_count": receipt.get("feature_count"),
                "content_digest": receipt.get("content_digest"),
                "idempotent_reuse": receipt.get("idempotent_reuse"),
                "source_revision": receipt.get("source_revision"),
                "evidence": receipt.get("evidence"),
                "warnings": receipt.get("warnings"),
                "scope_note": "物化 = 新派生 ref；源数据零改写；上图用 view_apply",
            }
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_apply",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "把已物化视图快照挂为**地图派生层**（真实 MapSpec 层，非视觉"
            "filter）：层带查询条件说明与溯源。必须先 materialize。"
            "\n何时用：用户说『把查询结果显示在地图上』。"
            "可选 legend_field 按实际数据构建类别图例。"
        ),
        args_model=ApplyArgs,
        side_effect="state_mutation",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="light",
        scale_class="medium",
        tags=("查询视图", "上图", "派生层", "apply", "query view"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=("add_layer",),
        data_mutations=(),
        failure_modes=("not_found", "conflict", "bad_param"),
    )
    async def webgis_query_view_apply(
        view_id: str,
        legend_field: Optional[str] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import materialize as sqv_materialize

        legend_spec = None
        if legend_field:
            legend_spec = await _build_categorical_legend(
                session_id, view_id, legend_field)
        try:
            result = await sqv_materialize.apply_layer(
                session_id, {"user_id": None, "org_id": None}, view_id,
                legend_spec=legend_spec, origin="agent",
            )
            if not result.get("success"):
                return {
                    "success": False,
                    "error": result.get("error"),
                    "correction_hint": "重读当前 MapSpec revision 后重试（superseded）",
                    **result.get("detail", {}),
                }
            return {
                "success": True,
                "layer_id": result.get("layer_id"),
                "condition_note": result.get("condition_note"),
                "feature_count": result.get("feature_count"),
                "snapshot_ref": result.get("snapshot_ref"),
                "legend_spec": legend_spec,
                "scope_note": "派生层已上图（MapSpec CAS）；条件说明随层披露",
            }
        except QueryViewError as e:
            return _error_payload(e)

    @tool(
        registry,
        name="webgis_query_view_delete",
        capabilities=["spatial_query_views"],
        tier=2,
        domains=["dataset", "mapspec"],
        description=(
            "删除命名查询视图（只删定义；已物化的派生 ref 不删 —— 派生数据"
            "是会话资产）。需 expected_revision（CAS：并发修改 typed 拒绝）。"
        ),
        args_model=DeleteArgs,
        side_effect="destructive",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("查询视图", "删除", "query view", "delete"),
        output_semantic_type="json",
        result_size_policy="inline_small",
        map_mutations=(),
        data_mutations=(),
        failure_modes=("not_found",),
    )
    async def webgis_query_view_delete(
        view_id: str,
        expected_revision: int,
        session_id: str = "",
    ) -> Dict[str, Any]:
        if not session_id:
            return {"error": "Missing session_id context"}
        from app.services.spatial_query_views import store as view_store

        out = await view_store.delete_view(
            view_id, session_id, expected_revision=expected_revision)
        return {"success": True, **out}


async def _to_thread_call(fn, *args, **kwargs):
    import asyncio

    return await asyncio.to_thread(fn, *args, **kwargs)


async def _build_categorical_legend(
    session_id: str, view_id: str, field: str, max_categories: int = 12
):
    """从实际物化数据构建类别 legend_spec（值来自 ref，不虚构）。"""

    from app.services.spatial_query_views import store as view_store
    from app.services.session_data import session_data_manager

    view = await view_store.get_view(view_id, session_id)
    snapshot_ref = (view.get("snapshot") or {}).get("ref_id")
    if not snapshot_ref:
        return None
    res = await session_data_manager.get_ref_data_shared(session_id, snapshot_ref)
    if not res.success:
        return None
    fc = res.data if isinstance(res.data, dict) else {}
    counts: Dict[str, int] = {}
    for f in fc.get("features", []):
        props = f.get("properties") or {}
        value = props.get(field)
        key = "（空）" if value is None else str(value)
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return None
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
               "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
               "#aec7e8", "#ffbb78"]
    entries = sorted(counts.items(), key=lambda kv: -kv[1])
    kept = entries[:max_categories]
    overflow = len(entries) - len(kept)
    legend = {
        "type": "categorical",
        "field": field,
        "entries": [
            {"key": k, "color": palette[i % len(palette)], "label": f"{k}（{c}）"}
            for i, (k, c) in enumerate(kept)
        ],
    }
    if overflow > 0:
        legend["overflow_note"] = f"另有 {overflow} 个低频类别未着色"
    return legend


__all__ = ["register_spatial_query_view_tools"]
