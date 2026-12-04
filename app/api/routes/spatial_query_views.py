"""空间查询视图 REST 端点（GOAL-20261129-02 WP4b）。

端点（全部 ``require_owned_session`` owner 门 —— view-history 同族，不属主
404 不泄存在性）：

- ``POST   /chat/sessions/{sid}/query-views/preview``          临时查询预览（零持久化）
- ``POST   /chat/sessions/{sid}/query-views``                  保存命名视图
- ``GET    /chat/sessions/{sid}/query-views``                  列表
- ``GET    /chat/sessions/{sid}/query-views/{view_id}``        详情（含定义）
- ``PUT    /chat/sessions/{sid}/query-views/{view_id}``        更新（revision CAS）
- ``POST   /chat/sessions/{sid}/query-views/{view_id}/status`` 归档/恢复（CAS）
- ``DELETE /chat/sessions/{sid}/query-views/{view_id}``        删除（派生 ref 不删）
- ``POST   /chat/sessions/{sid}/query-views/{view_id}/preview-diff``   零突变差异
- ``POST   /chat/sessions/{sid}/query-views/{view_id}/materialize``    物化（stale 需显式确认）
- ``POST   /chat/sessions/{sid}/query-views/{view_id}/apply-layer``    上图（user CAS）

红线：解析/执行/持久化权威在 app.services.spatial_query_views（与 Pi 工具
同一服务面 —— 双入口单真相）；本文件只做 IO 壳、鉴权与有界投影；
响应面无全量 GeoJSON（预览分页 ≤200 + 字段投影建议）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from app.models.db_model import Conversation
from app.schemas.spatial_query_views_schema import (
    QueryViewApplyLayerRequest,
    QueryViewInspectRequest,
    QueryViewTemplateBuildRequest,
    QueryViewMaterializeRequest,
    QueryViewPreviewDiffRequest,
    QueryViewPreviewRequest,
    QueryViewSaveRequest,
    QueryViewStatusRequest,
    QueryViewUpdateRequest,
)
from app.services.auth_history_bridge import require_owned_session
from app.services.spatial_query_views.errors import QueryViewError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["AI对话"])

#: typed 错误 → HTTP 状态映射（封闭词表）。
_STATUS_MAP = {
    "bad_definition": 422,
    "bad_param": 422,
    "bad_spatial": 422,
    "unsupported": 422,
    "not_found": 404,
    "stale": 409,
    "conflict": 409,
    "source_unavailable": 410,
    "over_budget": 413,
}


def _http_status(e: QueryViewError) -> int:
    return _STATUS_MAP.get(e.code, 422)


def _actor_of(conversation: Conversation) -> Dict[str, Any]:
    """会话行 → actor（org_id/project_id 只接受标量，防宿主对象泄漏入库）。"""
    org_id = getattr(conversation, "org_id", None)
    project_id = getattr(conversation, "project_id", None)
    user_id = getattr(conversation, "user_id", None)
    return {
        "user_id": str(user_id) if isinstance(user_id, (str, int)) else None,
        "org_id": org_id if isinstance(org_id, int) else None,
        "project_id": project_id if isinstance(project_id, str) else None,
    }


def _error_response(e: QueryViewError) -> JSONResponse:
    from app.services.spatial_query_views.errors import hint_for

    payload = e.to_payload()
    payload["success"] = False
    hint = hint_for(e.code)
    if hint:
        payload["correction_hint"] = hint
    return JSONResponse(status_code=_http_status(e), content=payload)


# ─── 临时预览（零持久化） ───────────────────────────────────────────────────


@router.post("/sessions/{session_id}/query-views/preview")
async def preview_adhoc_query(
    session_id: str,
    request: QueryViewPreviewRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """临时查询定义分页预览（有界扫描；不入库、不上图）。"""
    from app.services.spatial_query_views.contract import (
        compile_receipt,
        definition_from_raw,
        resolve_definition,
    )
    from app.services.spatial_query_views.execute import count_matches, page_matches
    from app.services.spatial_query_views.materialize import (
        _resolve_source_fc,
        _sample_source_fields,
    )

    try:
        definition = definition_from_raw(request.definition)
        resolved = resolve_definition(definition, request.param_values or None)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    try:
        resolved_ref, descriptor, fc = await _resolve_source_fc(
            session_id, resolved.source_ref)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    live_revision = descriptor.get("content_revision")
    import asyncio

    cache_key = (
        (resolved_ref, str(live_revision))
        if isinstance(live_revision, int) else None)
    page = await asyncio.to_thread(
        page_matches, fc, resolved,
        limit=request.limit, cursor=request.cursor, cache_key=cache_key)
    count = await asyncio.to_thread(count_matches, fc, resolved)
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
            "limit": request.limit,
        },
        "evidence": page.evidence,
        "total_matching": count.get("total_matching"),
        "total_exact": count.get("total_exact"),
        "warnings": list(resolved.warnings),
        "scope_note": "预览零持久化；保存为视图后才能物化/上图",
    }


@router.post("/sessions/{session_id}/query-views/inspect")
async def inspect_source_for_query(
    session_id: str,
    request: QueryViewInspectRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """源字段画像（构建器资格面输入；有界采样，零持久化）。"""
    from app.services.spatial_query_views.materialize import (
        _resolve_source_fc,
        _sample_source_fields,
    )

    try:
        resolved, descriptor, fc = await _resolve_source_fc(session_id, request.source_ref)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {
        "success": True,
        "source_ref": resolved,
        "content_revision": descriptor.get("content_revision"),
        "feature_count": descriptor.get("feature_count"),
        "fields": _sample_source_fields(fc),
        "scope_note": "字段类型来自前 200 要素采样（粗类型）",
    }


@router.get("/sessions/{session_id}/query-views-templates")
async def list_query_view_templates(
    session_id: str,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """可用模板清单（id + 说明；实例化走 build）。"""
    from app.services.spatial_query_views.templates import (
        TEMPLATE_FACTORIES, TEMPLATE_IDS,
    )

    return {
        "success": True,
        "templates": [
            {"id": tid, "factory": TEMPLATE_FACTORIES[tid].__name__}
            for tid in TEMPLATE_IDS
        ],
    }


@router.post("/sessions/{session_id}/query-views-templates/{template_id}/build")
async def build_query_view_template(
    session_id: str,
    template_id: str,
    request: QueryViewTemplateBuildRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """模板实例化（definition JSON；**不落库**——保存走 POST /query-views）。"""
    from app.services.spatial_query_views.errors import QueryViewError
    from app.services.spatial_query_views.templates import build_template

    kwargs = dict(request.kwargs or {})
    kwargs.setdefault("source_ref", request.source_ref)
    try:
        definition = build_template(template_id, **kwargs)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    except TypeError as e:
        raise HTTPException(status_code=422, detail={
            "error": "bad_param", "message": f"模板参数不匹配: {e}"}) from e
    return {
        "success": True,
        "template_id": template_id,
        "definition": definition.model_dump(mode="json"),
        "params": [p.model_dump(mode="json") for p in definition.params],
        "scope_note": "实例化未落库；确认后以该 definition 调 POST /query-views 保存",
    }


# ─── 视图 CRUD ──────────────────────────────────────────────────────────────


@router.post("/sessions/{session_id}/query-views")
async def save_query_view(
    session_id: str,
    request: QueryViewSaveRequest,
    conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    actor = _actor_of(conversation)
    try:
        view = await view_store.save_view(
            session_id, actor,
            request.definition,
            param_values=request.param_values,
            title=request.title,
            project_id=actor["project_id"],
        )
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **view}


@router.get("/sessions/{session_id}/query-views")
async def list_query_views(
    session_id: str,
    include_archived: bool = False,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    views = await view_store.list_views(session_id, include_archived=include_archived)
    return {"success": True, "views": views, "count": len(views)}


@router.get("/sessions/{session_id}/query-views/{view_id}")
async def get_query_view(
    session_id: str,
    view_id: str,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    try:
        view = await view_store.get_view(view_id, session_id)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **view}


@router.put("/sessions/{session_id}/query-views/{view_id}")
async def update_query_view(
    session_id: str,
    view_id: str,
    request: QueryViewUpdateRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    try:
        view = await view_store.update_view(
            view_id, session_id,
            expected_revision=request.expected_revision,
            definition_raw=request.definition,
            param_values=request.param_values,
            title=request.title,
        )
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **view}


@router.post("/sessions/{session_id}/query-views/{view_id}/status")
async def set_query_view_status(
    session_id: str,
    view_id: str,
    request: QueryViewStatusRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    try:
        view = await view_store.set_view_status(
            view_id, session_id,
            status=request.status,
            expected_revision=request.expected_revision,
        )
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **view}


@router.delete("/sessions/{session_id}/query-views/{view_id}")
async def delete_query_view(
    session_id: str,
    view_id: str,
    expected_revision: int,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import store as view_store

    try:
        out = await view_store.delete_view(
            view_id, session_id, expected_revision=expected_revision)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **out}


# ─── 预览差异 / 物化 / 上图 ─────────────────────────────────────────────────


@router.post("/sessions/{session_id}/query-views/{view_id}/preview-diff")
async def preview_query_view_diff(
    session_id: str,
    view_id: str,
    request: QueryViewPreviewDiffRequest,
    _conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import materialize as sqv_materialize

    try:
        out = await sqv_materialize.preview(
            session_id, view_id, param_values=request.param_values)
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **out}


@router.post("/sessions/{session_id}/query-views/{view_id}/materialize")
async def materialize_query_view(
    session_id: str,
    view_id: str,
    request: QueryViewMaterializeRequest,
    conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import materialize as sqv_materialize

    try:
        receipt = await sqv_materialize.materialize(
            session_id, _actor_of(conversation), view_id,
            param_values=request.param_values,
            confirm_stale=request.confirm_stale,
        )
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    return {"success": True, **receipt}


@router.post("/sessions/{session_id}/query-views/{view_id}/apply-layer")
async def apply_query_view_layer(
    session_id: str,
    view_id: str,
    request: QueryViewApplyLayerRequest,
    conversation: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    from app.services.spatial_query_views import materialize as sqv_materialize

    legend_spec = None
    if request.legend_field:
        from app.tools.spatial_query_view_tools import _build_categorical_legend

        legend_spec = await _build_categorical_legend(
            session_id, view_id, request.legend_field)
    try:
        out = await sqv_materialize.apply_layer(
            session_id, _actor_of(conversation), view_id,
            expected_mapspec_revision=request.expected_mapspec_revision,
            legend_spec=legend_spec,
            origin="user",
        )
    except QueryViewError as e:
        raise HTTPException(status_code=_http_status(e), detail=e.to_payload()) from e
    if not out.get("success"):
        # MapSpec superseded 等业务失败 → 409（CAS 冲突面）。
        raise HTTPException(status_code=409, detail={
            "error": out.get("error") or "mapspec_apply_failed",
            **(out.get("detail") or {}),
        })
    return {"success": True, **out}


__all__ = ["router"]
