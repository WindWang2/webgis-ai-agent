"""
图层数据 API

- GET /layers/data/{ref_id}: Fetch-on-Demand 端点，Agent 执行链路的一部分。
- GET /layers/data/{ref_id}/tiles/{z}/{x}/{y}.mvt: 大 POI 矢量瓦片端点
  （Data Plane：替代超大 GeoJSON 全量下发的显示路径）。
- GET /layer-types: 图层类型枚举。
- 图层 CRUD 已移除 — Agent 通过工具链自动创建和管理图层（"Agent is Everything"）。
- 空间分析任务端点已移除 — Agent 通过 tool calling 驱动分析，不再走 REST CRUD。
"""

from app.services.mvt import SpatialIndexEntry
import asyncio
import gzip
import hashlib
from collections import OrderedDict
import logging
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response

from app.schemas.layer_schema import (
    LayerDescriptorResponse,
    LayerTypesResponse,
    SessionFeaturePageResponse,
    SessionFeatureAggregateResponse,
)
from app.contracts.terrain_sources import MapResourceAvailabilitySummary
from app.services.auth_history_bridge import require_owned_session, verify_session_owner
from app.core.auth import get_current_user_optional, get_owner_token
from app.core.database import get_async_db
from sqlalchemy.ext.asyncio import AsyncSession
from app.lib.geojson_serializer import serialize_geojson
from app.models.db_model import Conversation
from app.services.mvt import (
    RefDataUnavailableError,
    TileFeatureBudgetExceeded,
    build_spatial_index_entry,
    encode_tile_from_index,
    single_flight,
    spatial_index_cache,
    tile_lru_cache,
)
from app.services.session_data import session_data_manager
from app.services.task_tracker import TaskTracker  # noqa: F401  (typing aid)
from app.tools._utils import async_db_session

logger = logging.getLogger(__name__)

router = APIRouter()


async def _verify_session_owner(
    session_id: str,
    user_id: Optional[str],
    owner_token: Optional[str] = None,
) -> None:
    """Back-compat wrapper delegating to verify_session_owner."""
    async with async_db_session() as db:
        await verify_session_owner(db, session_id, user_id=user_id, owner_token=owner_token)


async def _layer_data_budget(session_id: str) -> None:
    """数据面 per-session 预算（#1221/D-15）。

    /layers/data/* 在全局限流中豁免（会话恢复的瓦片/要素突发），但豁免
    必须换成作用域限制：单会话无限拉取 ≤50MB GeoJSON 会耗尽带宽/CPU。
    每会话 600 次/分钟 —— 覆盖 3-4 层图层的全瓦片视口恢复突发，超限 429。
    Redis 限流器缺席时 fail-open（与全局限流同语义）。
    """
    from app.core.rate_limiter import get_rate_limiter

    limiter = await get_rate_limiter()
    if not await limiter.is_allowed(
        f"layer_data:{session_id}", max_requests=600, window_seconds=60
    ):
        raise HTTPException(
            status_code=429,
            detail="Layer data request budget exhausted for this session; retry shortly",
        )


#: F360：``limit`` 自身的服务端上限（防止客户端借 limit 索要无界要素）。
LAYER_DATA_FEATURE_LIMIT_MAX = 50_000


@router.get("/layers/data/{ref_id}", tags=["图层数据"])
async def get_session_layer_data(
    ref_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
    request: Request = None,
    limit: Optional[int] = Query(
        None,
        ge=1,
        le=LAYER_DATA_FEATURE_LIMIT_MAX,
        description=(
            "要素数上限（F360）：在场时整包 FeatureCollection 只序列化前 N 个要素"
            "（超限截断，响应头 X-Feature-Truncated/X-Feature-Total 披露）；缺省整包。"
        ),
    ),
) -> Response:
    """通过引用 ID 或别名获取会话缓存中的大数据对象（如分析产生的 GeoJSON）。

    F360：整包端点此前对要素数/字节数没有任何上限 —— MapSpec 自报
    ``profile.featureCount`` 可伪造/省略，浏览器侧 ref 解析器会被动拉取并解析
    数十 MB 级载荷。带 ``limit`` 的请求在**序列化之前**截断要素（服务端不
    物化超限字节），并以 ``X-Feature-Truncated`` / ``X-Feature-Total`` 如实披露；
    缺省（不带 limit）保持既有整包语义 —— Agent fetch-on-demand 等全量消费方
    不受影响。
    """
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    await _layer_data_budget(session_id)

    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=owner_token)
    if not res.success:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")
    # F360：限数请求先截断再序列化（截断在 worker 线程做浅拷贝，O(1) 切片）。
    # 直接调用（非 HTTP，见 test_event_loop_offload_590_592）时 limit 是
    # fastapi.Query 默认对象而非 int —— 按缺省（不限数）处理。
    limit_n = limit if type(limit) is int else None
    disclosure: Dict[str, str] = {}
    payload = res.data
    if limit_n is not None:
        payload, total, truncated = await asyncio.to_thread(_truncate_fc_payload, res.data, limit_n)
        disclosure["X-Feature-Truncated"] = "true" if truncated else "false"
        if total is not None:
            disclosure["X-Feature-Total"] = str(total)
    # #590：数据面响应侧序列化（多 MB GeoJSON）不能由默认 JSONResponse 在
    # 事件循环上整包编码 —— 与 #427/#499 同族，走分块 + to_thread 序列化
    #（C 编码器分批持有 GIL，事件循环间隙保持毫秒级），再以 bytes 响应返回。
    # P-7（#880）：compact 序列化（pretty 对 50k 要素层放大 ~1.8x）+ 客户端
    # 声明 gzip 时端点级压缩（dev/直连 uvicorn 无 nginx gzip 兜底）。
    body = await serialize_geojson(payload, pretty=False)
    # extreme-scale v2（网络预算）：ETag（返回字节 sha256，内容寻址）+
    # If-None-Match 304 —— 与 MVT/PNG 瓦片端点同款纪律。gzip 分支必须
    # mtime=0：gzip 默认把当前时间嵌进头部，ETag 会逐秒漂移，304 在生产
    # 永不命中（同内容恒同 ETag，逐出后重算不漂移）。会话重放/重复挂载/
    # 调度器条件再验证不再整包重拉；内容变化 → ETag 失效为完整 200，
    # 绝不吞真更新。
    vary = {"Vary": "Accept-Encoding", "X-Content-Type-Options": "nosniff", **disclosure}
    if_none_match = request.headers.get("if-none-match") if request is not None else None
    if request is not None and "gzip" in (request.headers.get("accept-encoding") or ""):
        gz = await asyncio.to_thread(gzip.compress, body, 6, mtime=0)
        etag = '"%s"' % hashlib.sha256(gz).hexdigest()[:16]
        if _etag_matches(if_none_match, etag):
            return Response(status_code=304, headers={"ETag": etag, **vary})
        return Response(
            content=gz,
            media_type="application/json",
            headers={"Content-Encoding": "gzip", "ETag": etag, **vary},
        )
    etag = '"%s"' % hashlib.sha256(body).hexdigest()[:16]
    if _etag_matches(if_none_match, etag):
        return Response(status_code=304, headers={"ETag": etag, **vary})
    return Response(content=body, media_type="application/json", headers={"ETag": etag, **vary})


def _truncate_fc_payload(data: Any, limit: int) -> tuple[Any, Optional[int], bool]:
    """F360：把整包载荷中的 FeatureCollection 截断到前 ``limit`` 个要素。

    兼容三种存储形状（裸 FC / ``{"geojson": FC}`` / ``{"type":..., "geojson": FC}``，
    与 ``_extract_fc`` 同口径）；非 FC 载荷原样返回 ``(data, None, False)``。
    只做浅拷贝 + 列表切片，不复制要素对象。
    """
    fc = _extract_fc(data) if isinstance(data, dict) else None
    if fc is None or not isinstance(fc.get("features"), list):
        return data, None, False
    features = fc["features"]
    total = len(features)
    if total <= limit:
        return data, total, False
    truncated_fc = {**fc, "features": features[:limit]}
    if data is fc:
        return truncated_fc, total, True
    trimmed = dict(data)
    trimmed["geojson"] = truncated_fc
    return trimmed, total, True


@router.get(
    "/layers/data/{ref_id}/features",
    tags=["图层数据"],
    response_model=SessionFeaturePageResponse,
)
async def get_session_layer_features_page(
    ref_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
    limit: int = Query(200, ge=1, le=1000, description="页大小（要素数）"),
    cursor: Optional[str] = Query(None, max_length=512, description="不透明分页游标"),
    bbox: Optional[str] = Query(None, max_length=128, description="窗口 'w,s,e,n'（经纬度）"),
    fields: Optional[str] = Query(None, max_length=1024, description="properties 投影 CSV"),
    v: Optional[int] = Query(None, alias="v", description="客户端持有的 content_revision（revision guard）"),
    order: Optional[str] = Query(
        None, max_length=129, description="单字段排序：'<field>' 升序 / '-<field>' 降序（缺失值恒最后）"
    ),
    where: Optional[str] = Query(
        None, max_length=2048,
        description="typed 谓词 AST（JSON）：{field,op:eq|ne|in|between|contains|startswith,...} / {op:and|or,terms} / {op:not,term}",
    ),
):
    """会话 ref 的窗口/分页要素读（W12 数据平面 vNext）。

    浏览语义补全（ADR-0047 浏览半边）：显示走 MVT 之外，属性表/检查器/
    选择详情可按小批窗口浏览 —— 2 万～10 万要素的 inline-only ref 不再
    被迫整包拉取。稳定序 = FC 自然序（revision 内不可变）；``v`` 与服务端
    当前 content_revision 不符 → 409（绝不静默跨版拼接页）。响应携带当前
    revision 与 descriptor feature_count，供客户端续页与决策。

    Track B vNext（additive）：``order`` 排序序（v2 cursor 绑定 order 摘要）、
    ``where`` typed 谓词、``total_matching``（可证才给，超限 null）、
    ``truncated``/``is_complete``/``reason_codes`` 诚实元数据、``id_mode``
    稳定 id 披露（无链内 id 的要素投影位置 id，仅 revision 内稳定）。
    """
    import json as _json

    from app.services.feature_pages import (
        FeaturePageError,
        count_matching,
        id_mode_of,
        page_features,
        parse_bbox_param,
        parse_fields_param,
        parse_order_param,
        parse_where_param,
    )

    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    await _layer_data_budget(session_id)
    try:
        window_bbox = parse_bbox_param(bbox)
        field_list = parse_fields_param(fields)
        order_spec = parse_order_param(order)
        where_ast = parse_where_param(where)
    except FeaturePageError as e:
        raise HTTPException(status_code=400, detail=str(e))

    resolved = await session_data_manager.resolve_alias(session_id, ref_id)
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    current_revision = descriptor.get("content_revision") if descriptor else None
    # revision guard：翻页中途 ref 被覆写 → 旧 cursor 拼接页是跨版数据集，
    # 显式 409 + 当前 revision（客户端重启分页），绝不静默返回错序页。
    if v is not None and current_revision is not None and int(v) != int(current_revision):
        raise HTTPException(
            status_code=409,
            detail={"error": "revision_conflict", "current_revision": current_revision},
        )

    # 深评 2026-10-08：分页热路径走共享只读变体 —— 此前每页 get_ref_data
    # 都 Redis 整包 GET + 协程内 json.loads 整个 payload（10-50MB 级载荷
    # 100ms-1s 主循环停顿）；get_ref_data_shared 鉴权/错误语义不变，取数
    # 走 get_shared（解析缓存 + to_thread 解析 + per-ref 单飞）。
    res = await session_data_manager.get_ref_data_shared(
        session_id, resolved, owner_token=owner_token
    )
    if not res.success:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")
    fc = _extract_fc(res.data)
    if not fc:
        raise HTTPException(status_code=404, detail="要素不存在")

    cache_key = (resolved, str(current_revision))

    try:
        page = await asyncio.to_thread(
            page_features, fc, limit=limit, cursor=cursor, bbox=window_bbox,
            fields=field_list, order=order_spec, where=where_ast, cache_key=cache_key,
        )
        total_matching = None
        if where_ast is not None or window_bbox is not None:
            total_matching = await asyncio.to_thread(
                count_matching, fc.get("features", []), where=where_ast,
                bbox=window_bbox, cache_key=cache_key,
            )
        id_info = await asyncio.to_thread(id_mode_of, fc.get("features", []), cache_key)
    except FeaturePageError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # TOCTOU 收口（R4 评审修正）：响应标注的 revision = 取数前快照
    #（授权这份数据的 descriptor 版本）—— 取数后覆写不再改写标签（关闭
    # 「旧标签错钉新数据进客户端 revision 缓存键」窗口）；取数后重读 live
    # revision 仅用于 v 在场时的 409 guard。
    served_revision = current_revision
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    live_revision = descriptor.get("content_revision") if descriptor else None
    if v is not None and live_revision is not None and int(v) != int(live_revision):
        raise HTTPException(
            status_code=409,
            detail={"error": "revision_conflict", "current_revision": live_revision},
        )

    reason_codes: list[str] = []
    if window_bbox is not None:
        reason_codes.append("bbox_coarse")
    if where_ast is not None:
        reason_codes.append("filter_applied")
    if order_spec is not None:
        reason_codes.append(f"sorted:{order_spec[0]}")
    if page["truncated"]:
        reason_codes.append("scan_budget_stop")
    if total_matching is not None:
        reason_codes.append("total_exact")
    elif where_ast is not None or window_bbox is not None:
        reason_codes.append("total_unknown")
    if page["positional_ids"]:
        reason_codes.append("positional_id_projected")

    payload = {
        "type": "FeatureCollection",
        "features": page["features"],
        "pagination": {
            "next_cursor": page["next_cursor"],
            "has_more": page["has_more"],
            "limit": limit,
            "returned": page["returned"],
            "scanned": page["scanned"],
            "truncated": page["truncated"],
            "is_complete": not page["has_more"],
        },
        "revision": served_revision,
        "feature_count": descriptor.get("feature_count") if descriptor else len(fc.get("features", [])),
        "bbox_mode": "coarse" if window_bbox is not None else None,
        "total_matching": total_matching,
        "id_mode": id_info["id_mode"],
        "duplicate_id_count": id_info["duplicate_id_count"],
        "reason_codes": reason_codes,
    }
    return Response(
        content=_json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        media_type="application/json",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/layers/data/{ref_id}/aggregate", tags=["图层数据"],
             response_model=SessionFeatureAggregateResponse)
async def get_session_layer_aggregate(
    ref_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
    group_by: str = Query(..., max_length=64, description="分组字段（properties 键）"),
    agg: str = Query("count", description="count|sum|mean|min|max"),
    agg_field: Optional[str] = Query(
        None, max_length=64, description="聚合数值字段（agg≠count 必填）"
    ),
    bbox: Optional[str] = Query(None, max_length=128, description="窗口 'w,s,e,n'（经纬度，粗滤）"),
    where: Optional[str] = Query(None, max_length=2048, description="typed 谓词 AST（JSON，同 /features）"),
    max_groups: int = Query(64, ge=1, le=256, description="组数上限（溢出并入 __other__）"),
    v: Optional[int] = Query(None, alias="v", description="revision guard"),
) -> SessionFeatureAggregateResponse:
    """会话 ref 的分组聚合（Track B vNext）—— 视口/过滤统计的服务端真值。

    诚实规则：超 AGG_SCAN_LIMIT → 422（不是慢扫）；sum/mean/min/max 只吃
    数值，非数值计入 non_numeric_count；null 键计入 null_key_count；组溢出
    并入 ``__other__`` + truncated=true。响应携带 total_matching/revision，
    消费端（图表/Agent）不得把部分集聚合表述为全量。
    """
    import json as _json

    from app.services.feature_aggregate import (
        AggregateOverLimit,
        aggregate_features,
        validate_aggregate_params,
    )
    from app.services.feature_pages import (
        FeaturePageError,
        parse_bbox_param,
        parse_where_param,
    )

    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    await _layer_data_budget(session_id)
    try:
        group_by, agg, agg_field, max_groups = validate_aggregate_params(
            group_by, agg, agg_field, max_groups
        )
        window_bbox = parse_bbox_param(bbox)
        where_ast = parse_where_param(where)
    except FeaturePageError as e:
        raise HTTPException(status_code=400, detail=str(e))

    resolved = await session_data_manager.resolve_alias(session_id, ref_id)
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    current_revision = descriptor.get("content_revision") if descriptor else None
    if v is not None and current_revision is not None and int(v) != int(current_revision):
        raise HTTPException(
            status_code=409,
            detail={"error": "revision_conflict", "current_revision": current_revision},
        )

    res = await session_data_manager.get_ref_data_shared(
        session_id, resolved, owner_token=owner_token
    )
    if not res.success:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")
    fc = _extract_fc(res.data)
    if not fc:
        raise HTTPException(status_code=404, detail="要素不存在")

    try:
        result = await asyncio.to_thread(
            aggregate_features, fc, group_by=group_by, agg=agg, agg_field=agg_field,
            bbox=window_bbox, where=where_ast, max_groups=max_groups,
        )
    except AggregateOverLimit as e:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "aggregate_over_limit",
                "feature_count": e.feature_count,
                "limit": 500_000,
            },
        )
    except FeaturePageError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 同 features：响应 revision 标注 = 取数前快照（R4 评审修正）。
    served_revision = current_revision
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    live_revision = descriptor.get("content_revision") if descriptor else None
    if v is not None and live_revision is not None and int(v) != int(live_revision):
        raise HTTPException(
            status_code=409,
            detail={"error": "revision_conflict", "current_revision": live_revision},
        )

    reason_codes = ["aggregate_full_scan"]
    if window_bbox is not None:
        reason_codes.append("bbox_coarse")
    if where_ast is not None:
        reason_codes.append("filter_applied")
    if result["truncated"]:
        reason_codes.append("groups_truncated")

    payload = {
        "rows": result["rows"],
        "group_count": result["group_count"],
        "is_complete": result["is_complete"],
        "truncated": result["truncated"],
        "scanned": result["scanned"],
        "total_matching": result["total_matching"],
        "null_key_count": result["null_key_count"],
        "non_numeric_count": result["non_numeric_count"],
        "agg": agg,
        "agg_field": agg_field,
        "group_by": group_by,
        "revision": served_revision,
        "feature_count": descriptor.get("feature_count") if descriptor else None,
        "reason_codes": reason_codes,
    }
    return Response(
        content=_json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        media_type="application/json",
        headers={"X-Content-Type-Options": "nosniff"},
    )


def _extract_fc(data) -> Optional[dict]:
    """Extract FeatureCollection from the three stored shapes (raw FC / {geojson: FC} / {type:..., geojson: FC})."""
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
            return nested
        if data.get("type") == "FeatureCollection":
            return data
    return None


def _find_feature_by_id(fc: dict, feature_id: str) -> Optional[dict]:
    """Lookup one feature by id property; checks feature.id and common properties keys.

    G24/P0：``properties._wfid`` 先于顶层 id（与 _chain_stable_id /
    前端 featureIdFromProperties 同序 —— G14 物化后 WFID 是权威寻址键）。
    """
    fid_str = str(feature_id)
    for feature in fc.get("features", []):
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        if isinstance(props, dict):
            wfid = props.get("_wfid")
            if wfid is not None and str(wfid) == fid_str:
                return feature
        # direct feature.id
        fid = feature.get("id")
        if fid is not None and str(fid) == fid_str:
            return feature
        if isinstance(props, dict):
            for key in ("id", "OBJECTID", "fid", "osm_id", "@id", "featureId", "feature_id"):
                if key in props and props[key] is not None and str(props[key]) == fid_str:
                    return feature
    return None


@router.get("/layers/data/{ref_id}/feature/{feature_id}", tags=["图层数据"])
async def get_session_layer_feature(
    ref_id: str,
    feature_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    id_mode: Optional[str] = Query(
        None, description="寻址模式：缺省=链内稳定 id；'positional'=位置 id（FC 自然索引+1，仅 revision 内稳定）"
    ),
    v: Optional[int] = Query(None, alias="v", description="revision guard（位置 id 仅 revision 内稳定，强烈建议携带）"),
    _conv: Conversation = Depends(require_owned_session),
):
    """Return a single GeoJSON Feature by its id property (server-side lookup, wire carries one feature).

    ``id_mode=positional``：MVT 位置 id 回查（Track B）——无链内稳定 id 的
    数据集以 FC 自然索引+1 寻址；越界/非整数 → 404/400。链内寻址语义不变。
    """
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    if not feature_id or len(feature_id) > 256:
        raise HTTPException(status_code=400, detail="非法 feature_id")
    if id_mode is not None and id_mode != "positional":
        raise HTTPException(status_code=400, detail="id_mode 仅支持 'positional'")
    await _layer_data_budget(session_id)
    resolved_ref = await session_data_manager.resolve_alias(session_id, ref_id)
    if resolved_ref:
        ref_id = resolved_ref

    if id_mode == "positional":
        from app.services.feature_pages import resolve_feature_stable_id

        try:
            pos = int(feature_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="位置 id 必须是整数")
        if pos < 1:
            raise HTTPException(status_code=400, detail="位置 id 从 1 开始")
        # 位置 id 仅 revision 内稳定（R1 评审）：携带 v 时显式 409 ——
        # 覆写后旧位置 id 会静默命中另一个要素，绝不跨版寻址。
        _pos_descriptor = await session_data_manager.get_ref_descriptor(session_id, ref_id)
        _pos_revision = _pos_descriptor.get("content_revision") if _pos_descriptor else None
        if v is not None and _pos_revision is not None and int(v) != int(_pos_revision):
            raise HTTPException(
                status_code=409,
                detail={"error": "revision_conflict", "current_revision": _pos_revision},
            )

        def _positional_lookup(features: list) -> Optional[dict]:
            idx = pos - 1
            if idx >= len(features):
                return None
            f = features[idx]
            if not isinstance(f, dict):
                return None
            # 位置寻址仅服务无链内 id 的要素 —— 有链内 id 的要素走链内寻址
            # （混合数据集里位置 id 与链内 id 是两个命名空间，不混淆）。
            if resolve_feature_stable_id(f) is not None:
                return None
            out = dict(f)
            out.setdefault("id", pos)
            return out

        from app.services.mvt import spatial_index_cache

        index_entry = spatial_index_cache.get((session_id, ref_id))
        if index_entry is not None:
            feature = await asyncio.to_thread(_positional_lookup, index_entry.source_features)
        else:
            res = await session_data_manager.get_ref_data(
                session_id, ref_id, owner_token=owner_token
            )
            if not res.success:
                status_code = 403 if res.error_type == "PermissionDenied" else 404
                raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")
            fc = _extract_fc(res.data)
            if not fc:
                raise HTTPException(status_code=404, detail="要素不存在")
            feature = await asyncio.to_thread(_positional_lookup, fc.get("features", []))
        if not feature:
            raise HTTPException(
                status_code=404,
                detail="位置 id 越界或该要素存在链内稳定 id（请用默认寻址）",
            )
        body = await serialize_geojson(feature, pretty=False)
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "X-Content-Type-Options": "nosniff",
                **({"X-Content-Revision": str(_pos_revision)} if _pos_revision is not None else {}),
            },
        )

    # P-2（#875）：MVT 瓦片路径的进程内空间索引常驻同一 ref 的 features
    # 列表 —— 命中时零 Redis 流量、零 json.loads；链内 id 寻址走懒构建的
    # id→自然索引（O(1)，重复 id 首中即返，与线性扫语义一致），把 50k-200k
    # 要素下每次点击 O(n) 扫描的尾延迟消掉。
    from app.services.mvt import spatial_index_cache
    index_entry = spatial_index_cache.get((session_id, ref_id))
    if index_entry is not None:
        def _indexed_lookup(entry: SpatialIndexEntry) -> Optional[dict]:
            idx = entry.feature_id_index().get(str(feature_id))
            return entry.features[idx] if idx is not None else None

        feature = await asyncio.to_thread(_indexed_lookup, index_entry)
        if not feature:
            raise HTTPException(status_code=404, detail="要素不存在")
        body = await serialize_geojson(feature, pretty=False)
        return Response(
            content=body,
            media_type="application/json",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=owner_token)
    if not res.success:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")

    fc = _extract_fc(res.data)
    if not fc:
        raise HTTPException(status_code=404, detail="要素不存在")

    feature = await asyncio.to_thread(_find_feature_by_id, fc, feature_id)
    if not feature:
        raise HTTPException(status_code=404, detail="要素不存在")

    body = await serialize_geojson(feature, pretty=False)
    return Response(
            content=body,
            media_type="application/json",
            headers={"X-Content-Type-Options": "nosniff"},
        )


def _extract_points(data) -> list[tuple[tuple[float, float], dict]]:
    """从会话引用数据中提取 Point 要素 [(lon, lat), properties]。

    兼容三种形状：裸 FeatureCollection、{"geojson": FC}、{"type":"poi_query", "geojson": FC}。
    非 Point 要素被跳过（MVT 编码器目前仅支持 Point）。
    """
    fc = data
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict):
            fc = nested
    if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection":
        return []
    points = []
    for feature in fc.get("features", []):
        geometry = feature.get("geometry")
        if not geometry or geometry.get("type") != "Point":
            continue
        coords = geometry.get("coordinates")
        if isinstance(coords, (list, tuple)) and len(coords) >= 2 and coords[0] is not None and coords[1] is not None:
            points.append(((coords[0], coords[1]), feature.get("properties") or {}))
    return points


async def _fetch_ref_data(
    session_id: str, ref_id: str, owner_token: Optional[str]
) -> Optional[Union[Dict[str, Any], List[Any], str, int, float, bool]]:
    """Fetch + authorize ref data (same semantics as the data endpoint).

    返回类型镜像 ``SessionRefDataResult.data``（ref 载荷是任意 JSON 值：
    FC dict / 信封 dict / list / 标量；success=True 时 data 理论上非 None，
    但字段无互斥约束，注解保留 None 与存储契约一致）。
    """
    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=owner_token)
    if not res.success:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")
    return res.data


def _encode_tile_cached(session_id: str, ref_id: str, z: int, x: int, y: int, data) -> bytes:
    """Sync tile pipeline: spatial-index lookup → encode → gzip → tile LRU store.

    Runs inside asyncio.to_thread. Raises RefDataUnavailableError when the
    index was evicted between the route's presence check and this build (the
    route then refetches the ref data once and retries). Encoding reuses the
    index's pre-built geometries (no per-tile GeoJSON→Shapely reconstruction).
    """
    key = (session_id, ref_id)
    # P1-1: capture the payload generation BEFORE building/encoding — an
    # overwrite/rollback that lands mid-pipeline bumps it, and both the index
    # insert (inside get_or_build) and the byte cache below refuse stale
    # generations by raising, which sends the route through its
    # refetch-and-retry path with the NEW payload.
    tile_epoch = tile_lru_cache.get_epoch(session_id, ref_id)
    entry = spatial_index_cache.get_or_build(key, lambda: build_spatial_index_entry(key, data))
    raw = encode_tile_from_index(entry, z, x, y)
    # mtime=0: the ETag is sha256 of these gzip bytes — an embedded timestamp
    # would change the ETag on every post-eviction recomputation of IDENTICAL
    # content, degrading browser revalidation from 304 to full 200 refetches.
    body = gzip.compress(raw, mtime=0)
    if not tile_lru_cache.put_if_current((session_id, ref_id, z, x, y), body, tile_epoch):
        raise RefDataUnavailableError(
            f"tile build staled by concurrent invalidation: {key}"
        )
    return body


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """RFC 7232 ``If-None-Match`` 弱比较（unit 级契约见
    ``tests/perf/test_data_plane_fc_budget.py::test_etag_matches_rfc7232_semantics``）。

    - 缺失或空的 ``If-None-Match`` 永不匹配 —— 304 必须由客户端显式发起，
      空头不得退化为「无条件命中」；
    - ``*`` 匹配任何当前表示；
    - 其余按逗号分隔的候选列表逐项比较，忽略弱前缀 ``W/`` 与引号
      （RFC 7232 允许客户端在一次请求里携带多个候选）。

    早前此逻辑在 ``_tile_response`` / ``_png_tile_response`` 各内联一份且
    不支持列表形式；抽成单一 seam 后两处行为一致且可被单测钉住。
    """
    if not if_none_match:
        return False
    header = if_none_match.strip()
    if not header:
        return False
    if header == "*":
        return True

    def _normalise(token: str) -> str:
        token = token.strip()
        if token.startswith("W/"):
            token = token[2:]
        return token.strip().strip('"')

    target = _normalise(etag)
    for raw in header.split(","):
        token = _normalise(raw)
        if token and token == target:
            return True
    return False


def _tile_response(body: bytes, if_none_match: Optional[str]) -> Response:
    """MVT response with ETag (sha256 of gzip bytes) and 304 support."""
    etag = '"%s"' % hashlib.sha256(body).hexdigest()[:16]
    if _etag_matches(if_none_match, etag):
            return Response(
                status_code=304,
                headers={
                    "ETag": etag,
                    "Cache-Control": "private, max-age=30",
                    "X-Content-Type-Options": "nosniff",
                },
            )
    return Response(
        content=body,
        media_type="application/vnd.mapbox-vector-tile",
        headers={
            "Content-Encoding": "gzip",
            "Cache-Control": "private, max-age=30",  # short TTL: overwrite/rollback mutates same ref_id (#1112)
            "ETag": etag,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/layers/data/{ref_id}/tiles/{z}/{x}/{y}.mvt", tags=["图层数据"])
async def get_mvt_tile(
    ref_id: str,
    z: int,
    x: int,
    y: int,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
    if_none_match: Optional[str] = Header(None, alias="If-None-Match"),
):
    """以 MVT 瓦片形式返回会话引用数据（Data Plane 显示路径，全几何类型）。

    权限语义与 /layers/data/{ref_id} 完全一致（require_owned_session +
    owner_token）。性能路径：tile LRU 命中直接返回；未命中走 single-flight
    去重后，在 asyncio.to_thread 中完成索引查询 + 编码 + gzip。空瓦片返回
    合法的空 MVT message（无 layer）。响应 gzip 压缩并携带 ETag，
    支持 If-None-Match 条件请求（304）。
    """
    await _layer_data_budget(session_id)
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    if not (0 <= z <= 20) or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
        raise HTTPException(status_code=400, detail="非法瓦片坐标")

    cache_key = (session_id, ref_id, z, x, y)

    # 1) tile LRU cache first — 命中时不做任何 ref-store 工作。
    #    缓存以 session_id 为 key 隔离，且 require_owned_session 已校验会话归属。
    cached = tile_lru_cache.get(cache_key)
    if cached is not None:
        return _tile_response(cached, if_none_match)

    # 2) single-flight：同一 (session, ref, z, x, y) 的并发请求共享一次计算。
    async def _compute() -> bytes:
        # ref 数据仅在空间索引尚未构建时拉取（含 owner_token 鉴权）。
        # 索引构建一次后即按 (session_id, ref_id) 常驻 LRU，不再重复读大 JSON。
        data = None
        if spatial_index_cache.get((session_id, ref_id)) is None:
            # R4c（audit 07 §6.1）：冷 ref 去重 —— N 个不同瓦片的首建请求共享
            # **一次**授权 ref 拉取（此前每瓦片各拉一次 11MB 级 payload）。
            # 索引构建本体另有 per-(session, ref) singleflight（mvt
            # SpatialIndexCache R4a），冷 ref 不再可能经不同瓦片并发竞跑 N 次
            # 索引构建 —— 路由层只需收口拉取缝。
            data = await single_flight.run(
                ("ref_fetch", session_id, ref_id),
                lambda: _fetch_ref_data(session_id, ref_id, owner_token),
            )
        try:
            return await asyncio.to_thread(_encode_tile_cached, session_id, ref_id, z, x, y, data)
        except RefDataUnavailableError:
            # 索引在检查后被 LRU 逐出的竞态：重新拉取一次并重试
            data = await _fetch_ref_data(session_id, ref_id, owner_token)
            return await asyncio.to_thread(_encode_tile_cached, session_id, ref_id, z, x, y, data)

    try:
        body = await single_flight.run(cache_key, _compute)
    except TileFeatureBudgetExceeded as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return _tile_response(body, if_none_match)


def _compute_descriptor_fallback(data) -> dict:
    """同步计算 descriptor 回退字段（pre-V3 ref / descriptor 键缺失时）。

    全要素扫描在 50k 特征量级可达数百 ms —— 与存储侧 compute_descriptor 的
    to_thread 对称（#590），必须在 worker 线程执行，不能占用事件循环。
    使用与 compute_descriptor 相同的轻量启发式预估字节数，绝不物化全量字符串。
    """
    points = _extract_points(data)
    # 与 compute_descriptor 完全对齐的 FC 抽取（裸 FC / {"geojson": FC} / {"type":..., "geojson": FC}）
    fc = data
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict):
            fc = nested
    features = fc.get("features", []) if isinstance(fc, dict) else []

    geom_types = set()
    for f in features:
        if isinstance(f, dict) and "geometry" in f and isinstance(f["geometry"], dict):
            geom_types.add(f["geometry"].get("type", "Unknown"))

    # Bbox via shared helper — also the patch target for #590 off-loop regression test.
    from app.schemas.ref_descriptor import estimate_bytes
    from app.tools._utils import _feature_collection_bbox

    # Keep a direct hook for the test's monkeypatch (the helper is the slow site).
    bbox = None
    try:
        # The test patches _feature_collection_bbox to sleep + record thread.
        maybe = _feature_collection_bbox(fc if isinstance(fc, dict) else {}, max_features=5000)
        if maybe is not None:
            bbox = maybe
    except Exception:
        bbox = None
    # GeometryCollection / beyond-5000 fallback: helper caps at 5000 and skips GC geometries.
    if bbox is None:
        from app.schemas.ref_descriptor import iter_leaf_coords as _iter

        coords: list[tuple[float, float]] = []
        for f in features:
            geom = f.get("geometry") if isinstance(f, dict) else None
            if not isinstance(geom, dict):
                continue
            gtype = geom.get("type")
            if gtype == "GeometryCollection":
                for sub in (geom.get("geometries") or []):
                    if isinstance(sub, dict):
                        for lon, lat in _iter(sub.get("coordinates")):
                            coords.append((lon, lat))
            else:
                for lon, lat in _iter(geom.get("coordinates")):
                    coords.append((lon, lat))
        if coords:
            lons = [c[0] for c in coords]
            lats = [c[1] for c in coords]
            bbox = [min(lons), min(lats), max(lons), max(lats)]
    if bbox is None and isinstance(fc, dict) and isinstance(fc.get("bbox"), list) and len(fc.get("bbox", [])) == 4:
        bbox = fc["bbox"]

    # 轻量预估：与 compute_descriptor 的 estimate_bytes 一致，永不物化全量字符串
    # 非 FC / 空 FC → 固定开销（与 compute_descriptor 分支一致）
    if isinstance(fc, dict) and fc.get("type") == "FeatureCollection" and isinstance(features, list) and len(features) > 0:
        estimated = estimate_bytes(len(features))
    else:
        estimated = estimate_bytes(0)

    # #668: attribute whitelist via shared helper (same as store-time descriptor)
    try:
        from app.schemas.ref_descriptor import collect_filterable_fields
        filterable_fields = collect_filterable_fields(features)
    except Exception:
        filterable_fields = None

    # 与 store 侧 compute_descriptor 同款有界字段 schema（旧 ref 回退路径
    # 与新路径的证据面保持一致）
    try:
        from app.schemas.ref_descriptor import collect_field_schema
        field_schema, field_schema_complete = collect_field_schema(features)
    except Exception:
        field_schema, field_schema_complete = None, True

    # B4: shared raster detection (same as compute_descriptor / is_raster_capable)
    try:
        from app.schemas.ref_descriptor import is_raster_capable
        raster_capable = is_raster_capable(data)
    except Exception:
        raster_capable = isinstance(data, dict) and ("file_path" in data or "path" in data)

    # V4（ADR-0104 #4，additive）：与存储侧 compute_descriptor 同源的证据面
    # —— 载荷显式声明的 CRS（未声明 → None，诚实缺省）。
    crs: Optional[str] = None
    try:
        from app.services.spatial_meta_profiler import _declared_crs as _extract_crs

        for crs_source in (fc, data):
            if not isinstance(crs_source, dict):
                continue
            extracted, status = _extract_crs(crs_source)
            if extracted and status == "explicit":
                crs = str(extracted)[:64]
                break
    except Exception:
        crs = None

    return {
        "points": points,
        "features": features,
        "geom_types": list(geom_types),
        "bbox": bbox,
        "raster_capable": raster_capable,
        "estimated_bytes": estimated,
        "filterable_fields": filterable_fields,
        "field_schema": field_schema,
        "field_schema_complete": field_schema_complete,
        "crs": crs,
    }


@router.get("/layers/descriptor/{ref_id}", tags=["图层数据"], response_model=LayerDescriptorResponse)
async def get_layer_descriptor(
    ref_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
) -> LayerDescriptorResponse:
    """返回轻量级图层元数据描述符 (Count, Bounds, Geometry Types, MVT Capability, Est Bytes).
    
    V3 Performance: reads pre-computed descriptor from storage (computed once at
    ref creation), eliminating 100k-feature scans on every descriptor request.
    Falls back to on-the-fly compute for refs stored before V3.
    """
    await _layer_data_budget(session_id)
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")

    # V3: metadata-only auth + descriptor read — never hydrates the full payload.
    res = await session_data_manager.get_ref_descriptor_authorized(
        session_id, ref_id, owner_token=owner_token
    )
    if res.success:
        descriptor = res.data
        return {
            "ref_id": descriptor["ref_id"],
            "session_id": session_id,
            "feature_count": descriptor["feature_count"],
            "point_count": descriptor["point_count"],
            "geometry_types": descriptor["geometry_types"],
            "bbox": descriptor["bbox"],
            "mvt_capable": descriptor["mvt_capable"],
            "raster_capable": descriptor.get("raster_capable", False),
            "estimated_bytes": descriptor["estimated_bytes"],
            "filterable_fields": descriptor.get("filterable_fields"),
            "field_schema": descriptor.get("field_schema"),
            "field_schema_complete": descriptor.get("field_schema_complete", True),
        }
    if res.error_type == "PermissionDenied":
        raise HTTPException(status_code=403, detail=res.error or "数据不可用")
    # NotFound: pre-V3 ref without descriptor, or payload evicted — 走现有 fallback
    # （fallback 里 get_ref_data 会对 pre-V3 ref 现算 descriptor、对已 evicted ref
    #   返回 404，语义与现状一致）

    # Fallback: compute on-the-fly for refs without stored descriptor (pre-V3 refs)
    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=owner_token)
    if not res.success or not res.data:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "数据不可用")

    # #590：回退计算整块移入 worker 线程（与 compute_descriptor 对称，永不物化大字符串）。
    computed = await asyncio.to_thread(_compute_descriptor_fallback, res.data)
    points = computed["points"]
    features = computed["features"]
    geom_types = computed["geom_types"]
    bbox = computed["bbox"]
    raster_capable = computed["raster_capable"]
    estimated_bytes = computed["estimated_bytes"]

    from app.schemas.ref_descriptor import is_mvt_capable

    return {
        "ref_id": ref_id,
        "session_id": session_id,
        "feature_count": len(features),
        "point_count": len(points),
        "geometry_types": list(geom_types),
        "bbox": bbox,
        "mvt_capable": is_mvt_capable(geom_types, len(features)),
        "raster_capable": raster_capable,
        "estimated_bytes": estimated_bytes,
        "filterable_fields": computed.get("filterable_fields"),
        "field_schema": computed.get("field_schema"),
        "field_schema_complete": computed.get("field_schema_complete", True),
    }


from app.services.raster_tile_service import render_raster_tile


@router.get("/layers/data/{ref_id}/raster-tiles/{z}/{x}/{y}.png", tags=["图层数据"])
async def get_raster_tile(
    ref_id: str,
    z: int,
    x: int,
    y: int,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    cmap: Optional[str] = Query(None, description="单波段着色（matplotlib 合法名，如 viridis；缺省灰度）"),
    bands: Optional[str] = Query(None, description="波段组合（1-based CSV，如 '1' 或 '3,2,1'；缺省前 3 波段）"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(require_owned_session),
    if_none_match: Optional[str] = Header(None, alias="If-None-Match"),
) -> Response:
    """以 Web Mercator XYZ PNG 瓦片形式返回栅格图层数据（Data Plane 路径）。

    P-5（#878）：与 MVT 路由同构的性能路径 —— PNG LRU 命中零 ref-store IO；
    single-flight 去重并发同瓦片；(session, ref) → safe_path 短 TTL 缓存
    免去每瓦片的 Redis 拉取 + 路径校验；响应带 ETag 支持 304。
    """
    await _layer_data_budget(session_id)
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    if not (0 <= z <= 20) or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
        raise HTTPException(status_code=400, detail="非法瓦片坐标")

    from app.services.mvt import tile_lru_cache

    # C5：样式进缓存键（换样式 = 新缓存条目，不重算遥感产物）
    band_tuple = None
    if bands:
        try:
            band_tuple = tuple(int(b) for b in bands.split(",") if b.strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="bands 必须是 1-based 波段 CSV，如 '1' 或 '3,2,1'")
        if len(band_tuple) not in (1, 3) or any(b < 1 for b in band_tuple):
            raise HTTPException(status_code=400, detail="bands 必须是 1-based 波段 CSV，如 '1' 或 '3,2,1'")

    cache_key = (session_id, ref_id, z, x, y, cmap or "", band_tuple or ())
    cached_png = tile_lru_cache.get(cache_key)
    if cached_png is not None:
        return _png_tile_response(cached_png, if_none_match)

    async def _compute_png() -> bytes:
        safe_path = await _resolve_raster_tile_path(session_id, ref_id, owner_token)
        png_epoch = tile_lru_cache.get_epoch(session_id, ref_id)
        png = await asyncio.to_thread(render_raster_tile, safe_path, z, x, y, 256, cmap, band_tuple)
        # P1-1: never cache bytes rendered concurrently with an invalidation of
        # this ref — serving them once is bounded by the request itself, but a
        # cached copy would resurrect ghost raster tiles indefinitely.
        tile_lru_cache.put_if_current(cache_key, png, png_epoch)
        return png

    png_bytes = await single_flight.run(cache_key, _compute_png)
    return _png_tile_response(png_bytes, if_none_match)


async def _require_owned_session_qtoken(
    request: Request,
    session_id: str = Query(..., min_length=8, max_length=128),
    token: Optional[str] = Query(None, max_length=128, description="匿名会话 owner token（MapLibre 瓦片请求无法带自定义头；与 /sessions/{sid}/raster?token= 同语义）"),
    owner_token: Optional[str] = Depends(get_owner_token),
    exp: Optional[int] = Query(None),
    sig: Optional[str] = Query(None, max_length=128),
    db: AsyncSession = Depends(get_async_db),
    _user: dict = Depends(get_current_user_optional),
) -> Conversation:
    """terrain 数据面专用守卫：X-Session-Token 头之外接受 ``?token=`` query。

    MapLibre 的 raster-dem 瓦片取数走 <img>/fetch，无法附带自定义请求头 ——
    匿名会话此前完全无法消费 terrain 瓦片。语义与 SEC-08 既有先例
    （/sessions/{sid}/raster/{id}.png?token=，tool_dispatch_service）一致：
    头优先，query 兜底；ref_id+session_id+token 共同构成能力令牌。
    """
    if exp is not None and sig:
        from app.core.signing import terrain_capability_path, verify_signature
        ref = str(request.path_params.get("ref_id") or "")
        presented = owner_token or token
        conv = None
        if ref and presented:
            # 调用方呈交了 live 凭证：以该凭证摘要做 binding 直接验签（与
            # 签名侧 signed_terrain_query(owner_token=...) 同源入参）。验签
            # 失败即落入下方活凭证重检（verify_session_owner 是权威）——
            # 此路径零 Conversation 读（#2123 基线残余）。
            if verify_signature(
                terrain_capability_path(session_id, ref, owner_token=presented),
                exp,
                sig,
            ):
                try:
                    from sqlalchemy import select
                    result = await db.execute(select(Conversation).where(Conversation.id == session_id))
                    conv = result.scalar_one_or_none()
                except Exception:  # noqa: BLE001 — 快速路径 best-effort，失败即落入活凭证重检
                    conv = None
        elif ref:
            # 纯签名 URL（MapLibre 瓦片取数无法附带 token/自定义头）：binding
            # 取库内会话能力主体（匿名 owner_token 或认证 user:id:ver，#2384）。
            # 快速路径 best-effort：读取或验签的任何失败都落入下方活凭证重检
            # （authoritative，fail-closed），绝不因快速路径故障改变裁决。
            try:
                from sqlalchemy import select
                from app.core.signing import capability_principal_for_conversation as _cap_principal
                result = await db.execute(select(Conversation).where(Conversation.id == session_id))
                stored = result.scalar_one_or_none()
            except Exception:  # noqa: BLE001 — 同上：快速路径故障 ≠ 授权/拒绝裁决
                stored = None
                _cap_principal = None  # type: ignore[assignment]
            if (
                stored is not None
                and _cap_principal is not None
                and verify_signature(
                    terrain_capability_path(
                        session_id, ref,
                        owner_token=_cap_principal(stored),
                    ),
                    exp,
                    sig,
                )
            ):
                conv = stored
        if conv is not None:
            try:
                request.state.terrain_capability_exp = int(exp)
            except (TypeError, ValueError):
                request.state.terrain_capability_exp = None
            return conv
        # A persistent MapLibre source can outlive its short signed URL. An
        # expired capability grants nothing, but does not invalidate a caller's
        # independently supplied live user/session credential.
    user_id = _user.get("user_id") if isinstance(_user, dict) else None
    from app.core.owner_token_query import coalesce_owner_token
    effective_token = coalesce_owner_token(
        header_token=owner_token, query_token=token,
    )
    return await verify_session_owner(
        db, session_id=session_id, user_id=user_id, owner_token=effective_token
    )


@router.get("/layers/data/{ref_id}/terrain-tiles/{z}/{x}/{y}.png", tags=["图层数据"])
async def get_terrain_tile(
    ref_id: str,
    z: int,
    x: int,
    y: int,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    token: Optional[str] = Query(None, max_length=128, description="匿名会话 owner token（同 terrain-tiles.json）"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(_require_owned_session_qtoken),
    if_none_match: Optional[str] = Header(None, alias="If-None-Match"),
) -> Response:
    """terrarium 编码的地形瓦片（ADR-0199：MapLibre raster-dem 数据面）。

    与 ``raster-tiles``（可视化着色）本质不同：本路由输出**高程数据瓦片**
    （R/G/B = 海拔三通道）。fail-closed：非单波段 / 无 CRS 的 ref 拒绝渲染
    （422 结构化错误码，不伪造地形）；nodata → 透明像素。

    安全：与 sibling raster-tiles 路由同款 ``require_owned_session`` 依赖 ——
    DB 层校验 session_id 归属当前用户/owner token（跨租户 DEM 读取在此
    拒绝；review P0-1 修复）。

    缓存：走 raster_tile_service 内部 LRU（8 元组键空间与 color 隔离）+
    single-flight 去重；错误响应不缓存。
    """
    await _layer_data_budget(session_id)
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")
    if not (0 <= z <= 20) or x < 0 or y < 0 or x >= (1 << z) or y >= (1 << z):
        raise HTTPException(status_code=400, detail="非法瓦片坐标")

    # A5（#1771 D11 清偿）：会话+ref 级请求率限制 —— 鉴权依赖已过、路径解析
    # 与缓存/渲染之前；超限 429 + Retry-After（绝不静默渲染无限瓦片）。
    from app.services.data_fabric.tile_rate_limiter import (
        enforce_tile_rate,
        session_terrain_tile_rpm,
    )

    enforce_tile_rate(
        f"session:terrain:{session_id}:{ref_id}",
        session_terrain_tile_rpm(),
        scope="session_terrain_tile",
    )

    from app.services.raster_tile_service import TerrainTileError, render_terrarium_tile

    cache_key = (session_id, ref_id, "terrain", z, x, y)
    cached = tile_lru_cache.get(cache_key)
    if cached is not None:
        return _png_tile_response(cached, if_none_match)
    epoch = tile_lru_cache.get_epoch(session_id, ref_id)
    safe_path = await _resolve_raster_tile_path(session_id, ref_id, _conv.owner_token)

    async def _compute() -> bytes:
        image = await asyncio.to_thread(render_terrarium_tile, safe_path, z, x, y, 256)
        tile_lru_cache.put_if_current(cache_key, image, epoch)
        return image
    try:
        png_bytes = await single_flight.run(cache_key, _compute)
    except TerrainTileError as e:
        # 数据形状拒绝（422 可操作）与基础设施失败（503 可重试）语义分离
        #（review P3-1）：前者 = 该 ref 不适合作为高程源；后者 = 渲染器故障。
        if e.code == "TERRAIN_RENDER_FAILED":
            raise HTTPException(status_code=503, detail={"code": e.code, "message": e.message})
        raise HTTPException(status_code=422, detail={"code": e.code, "message": e.message})
    return _png_tile_response(png_bytes, if_none_match)


@router.get("/layers/data/{ref_id}/terrain-tiles.json", tags=["图层数据"])
async def get_terrain_tilejson(
    request: Request,
    ref_id: str,
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    # A8（评审）：与 terrain-tiles 瓦片路由的 token Query 边界对齐（超长串
    # 不进常量时间比较）。
    token: Optional[str] = Query(None, max_length=128, description="匿名会话 owner token（仅用于本次校验；返回瓦片 URL 使用短时签名）"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(_require_owned_session_qtoken),
    if_none_match: Optional[str] = Header(None, alias="If-None-Match"),
):
    """会话 terrain 源的 TileJSON（G3D-V2-A A4）。

    TileJSON 3.0.0 核心字段（tiles/bounds/minzoom/maxzoom/attribution）+
    ``terrain`` 扩展块（encoding/垂直单位/垂直基准/资格 receipt 摘要）——
    MapLibre ``raster-dem`` source 的机器可读入口，消费者不再手拼瓦片 URL。

    - 鉴权先于任何计算（与瓦片路由同款守卫；匿名 ?token= 支持）；
    - bounds 来自摄入 receipt（EPSG:4326）；非摄入路径（无 receipt 的
      raster ref）现场开文件头推导，CRS 缺失 → 422 fail-closed（与瓦片
      路由语义对齐，绝不给无 CRS 的"地形"发 TileJSON）；
    - qualification=unavailable 的源在摄入期已不注册 —— 本端点服务的都
      是可渲染源；receipt 的 display_only 因素原样透传（消费者自行拒绝
      科学用途）。
    """
    await _layer_data_budget(session_id)
    if not ref_id or len(ref_id) > 128 or any(c.isspace() for c in ref_id):
        raise HTTPException(status_code=400, detail="非法 ref_id")

    effective_token = _conv.owner_token
    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=effective_token)
    if not res.success or not res.data:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "栅格数据不可用")
    payload = res.data if isinstance(res.data, dict) else {}
    raster_path = payload.get("file_path") or payload.get("path")
    if not isinstance(raster_path, str) or not raster_path:
        raise HTTPException(status_code=400, detail="栅格数据缺少有效路径")

    from app.services.scoped_raster_paths import resolve_scoped_raster_path

    try:
        safe_path = await asyncio.to_thread(resolve_scoped_raster_path, raster_path, session_id=session_id)
    except ValueError as e:
        logger.warning(f"[layer] terrain tilejson path rejected: {e}")
        raise HTTPException(status_code=400, detail="非法栅格路径")

    receipt_data = payload.get("receipt") if payload.get("kind") == "terrain_dem" else None

    # bounds/zoom：receipt 优先；无 receipt（非摄入路径）现场开文件头推导。
    receipt_bounds: Optional[list] = None
    if isinstance(receipt_data, dict) and receipt_data.get("bbox_epsg4326"):
        # receipt 是存储态客户端数据：畸形/非数值 bbox 不能让端点裸 500，
        # 按「无 receipt」降级到文件头推导（同 list_terrain_sources 的
        # model_validate 降级纪律）。
        try:
            candidate = [float(v) for v in receipt_data["bbox_epsg4326"]]
        except (TypeError, ValueError):
            candidate = []
        if len(candidate) == 4:
            receipt_bounds = candidate
    if receipt_bounds is not None:
        bounds = receipt_bounds
        gsd_m = receipt_data.get("ground_sample_distance_m")
        from app.services.terrain_ingest import native_zoom_for_gsd

        maxzoom = native_zoom_for_gsd(gsd_m, tuple(bounds))
    else:
        derived = await asyncio.to_thread(_derive_terrain_header, safe_path)
        if derived is None or derived[0] is None:
            # 按失败原因分码（评审 P2：多波段/旋转网格不该错报 CRS 缺失）。
            code = (derived[1] if derived is not None else None) or "HEADER_UNREADABLE"
            _code_messages = {
                "TERRAIN_REQUIRES_CRS": "elevation source has no CRS; refusing to publish TileJSON",
                "TERRAIN_REQUIRES_SINGLE_BAND": "elevation source must be single-band; refusing to guess which band is elevation",
                "ROTATED_GRID_UNSUPPORTED": "rotated/non-north-up grid unsupported for terrain windowing",
                "HEADER_UNREADABLE": "elevation source header could not be read",
            }
            raise HTTPException(status_code=422, detail={
                "code": code,
                "message": _code_messages.get(code, "elevation source unsuitable for terrain"),
            })
        bounds, gsd_m = derived
        from app.services.terrain_ingest import native_zoom_for_gsd

        maxzoom = native_zoom_for_gsd(gsd_m, tuple(bounds))

    from app.core.signing import (
        capability_principal_for_conversation,
        signed_terrain_query,
    )
    # 用签名 capability 进来的请求不能把 exp 续到原 URL 之后，否则泄露的
    # tiles URL 可以每 10 分钟自我续期。活的用户/owner_token 认证不受此限。
    cap_exp = getattr(getattr(request, "state", None), "terrain_capability_exp", None)
    tiles_url = (f"/api/v1/layers/data/{ref_id}/terrain-tiles/{{z}}/{{x}}/{{y}}.png"
                 + signed_terrain_query(
                     session_id, ref_id,
                     owner_token=capability_principal_for_conversation(_conv),
                     max_exp=cap_exp,
                 ))

    synthetic = bool(receipt_data.get("synthetic")) if isinstance(receipt_data, dict) else False
    attribution = "User-provided elevation data (session-owned)"
    if synthetic:
        attribution += " — SYNTHETIC DEM, display only"

    terrain_block: Dict[str, Any] = {
        "encoding": "terrarium",
        "qualification": (
            receipt_data.get("qualification", "unknown")
            if isinstance(receipt_data, dict) else "unknown"
        ),
        "vertical_unit": "m",
        "vertical_datum": receipt_data.get("vertical_datum") if isinstance(receipt_data, dict) else None,
        "vertical_datum_source": receipt_data.get("vertical_datum_source") if isinstance(receipt_data, dict) else "unavailable",
        "synthetic": synthetic,
        "ground_sample_distance_m": gsd_m,
        "nodata": receipt_data.get("nodata") if isinstance(receipt_data, dict) else None,
        "nodata_hole_fraction": receipt_data.get("nodata_hole_fraction") if isinstance(receipt_data, dict) else None,
        "unit_conversion": receipt_data.get("unit_conversion") if isinstance(receipt_data, dict) else None,
        "reasons": [
            {"code": r.get("code"), "detail": r.get("detail")}
            for r in (receipt_data.get("reasons") or [])
        ] if isinstance(receipt_data, dict) else [],
        "elevation_min_m": receipt_data.get("elevation_min_m") if isinstance(receipt_data, dict) else None,
        "elevation_max_m": receipt_data.get("elevation_max_m") if isinstance(receipt_data, dict) else None,
    }

    tile_bounds = bounds
    if len(bounds) == 4 and bounds[0] > bounds[2]:
        # MapLibre TileBounds requires west <= east and would discard every
        # tile for a wrapped scientific bbox. Publish a conservative envelope;
        # retain the precise wrapped coverage and its rendering caveat below.
        tile_bounds = [-180.0, bounds[1], 180.0, bounds[3]]
        terrain_block["coverage_bbox_epsg4326"] = bounds
        terrain_block["tile_bounds_policy"] = "antimeridian_envelope"

    body = {
        "tilejson": "3.0.0",
        "name": f"session-dem:{ref_id}",
        "description": "Session-registered terrain source (terrarium-encoded XYZ)",
        "version": "1.0.0",
        "attribution": attribution,
        "tiles": [tiles_url],
        "bounds": tile_bounds,
        "minzoom": 0,
        "maxzoom": maxzoom,
        # 扩展块（非 TileJSON 标准字段；消费者按扩展命名空间理解）
        "terrain": terrain_block,
    }
    import json as _json

    body_bytes = _json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    etag = '"%s"' % hashlib.sha256(body_bytes).hexdigest()[:16]
    headers = {
        "Cache-Control": "private, max-age=30",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
    }
    if _etag_matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body_bytes, media_type="application/json", headers=headers)


def _derive_terrain_header(safe_path: str):
    """无 receipt 的 raster ref：开文件头推导 ((bounds4326, gsd_m) | (None, code))。

    纯 header 读取（不碰像素），在 worker 线程执行。失败按因分码：无 CRS /
    多波段 / 旋转网格（评审 P2：与摄入车道同一结构门，不给旋转网格发
    TileJSON —— from_bounds 窗口推导对旋转网格会取错窗、伪造高程）。
    """
    try:
        import rasterio
        from rasterio.warp import transform_bounds

        with rasterio.open(safe_path) as src:
            if src.crs is None:
                return None, "TERRAIN_REQUIRES_CRS"
            if src.count != 1:
                return None, "TERRAIN_REQUIRES_SINGLE_BAND"
            from app.services.terrain_ingest import _gsd_meters, _north_up

            if not _north_up(src.transform):
                return None, "ROTATED_GRID_UNSUPPORTED"
            b = src.bounds
            bounds = [float(v) for v in transform_bounds(src.crs, "EPSG:4326", b.left, b.bottom, b.right, b.top, densify_pts=21)]
            return bounds, _gsd_meters(src, tuple(bounds))
    except Exception:  # noqa: BLE001 — 推导失败按不可发布处理
        return None, "HEADER_UNREADABLE"


@router.get("/layers/terrain-sources", tags=["图层数据"], response_model=MapResourceAvailabilitySummary)
async def list_terrain_sources(
    session_id: str = Query(..., min_length=8, max_length=128, description="会话 ID"),
    token: Optional[str] = Query(None, max_length=128, description="匿名会话 owner token"),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    _conv: Conversation = Depends(_require_owned_session_qtoken),
) -> MapResourceAvailabilitySummary:
    """地图资源可用性 typed 摘要（G3D-V2-A A6 —— Agent/前端发现面）。

    三腿合成单一真相：
    - 静态高程画像（ELEVATION_SOURCE_PROFILES × evaluate_elevation_availability
      的部署期投影 —— 与前端生成镜像同一权威目录，不建第二真相）；
    - 本会话已注册 DEM ref（摄入 receipt 透传：资格/垂直基准/合成标记）；
    - 3D 地形总判（对接 get_3d_capabilities 语义；本端点只发布 schema，
      不实现 C 方向的消费端）。

    会话 DEM 在场 → available；无会话源但有部署可用的远端兜底 →
    available_with_limits（披露兜底为 display_only/混合基准）；否则
    unavailable + 解释（air_gapped 等场景 3D 明确不可用，绝不伪造地形）。
    """
    import os as _os

    from app.core.config import settings as _settings
    from app.lib.cartography.basemap_profiles import (
        ELEVATION_SOURCE_PROFILES,
        evaluate_elevation_availability,
    )
    from app.contracts.terrain_sources import (
        ElevationProfileAvailability,
        QualificationReason,
        SessionTerrainSourceEntry,
        TerrainSourceReceipt,
    )

    deployment = "air_gapped" if _settings.DEPLOYMENT_PROFILE == "air_gapped" else "cloud"
    env_map = _os.environ
    profile_entries: list[ElevationProfileAvailability] = []
    fallback_available = False
    fallback_id: Optional[str] = None
    for profile in ELEVATION_SOURCE_PROFILES:
        avail = evaluate_elevation_availability(profile, env_map, deployment)
        available = avail.state == "available"
        if available and profile.kind != "synthetic_local":
            fallback_available = True
            fallback_id = profile.source_id
        profile_entries.append(ElevationProfileAvailability(
            source_id=profile.source_id,
            kind=profile.kind,
            encoding=profile.encoding,
            qualification=profile.qualification,
            synthetic=profile.synthetic,
            vertical_datum=profile.vertical_datum,
            attribution=profile.attribution,
            deployment_available=available,
            unavailable_reason=None if available else (avail.reason_code or "unavailable"),
        ))

    session_entries: list[SessionTerrainSourceEntry] = []
    try:
        refs = await session_data_manager.list_refs(session_id)
    except Exception:  # noqa: BLE001 — 列举失败按空集披露（诚实降级）
        refs = {}
    for ref_id in [r for r in refs if r.startswith("ref:terrain-")]:
        try:
            payload = await session_data_manager.get(session_id, ref_id)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(payload, dict) or payload.get("kind") != "terrain_dem":
            continue
        receipt_raw = payload.get("receipt")
        try:
            receipt = TerrainSourceReceipt.model_validate(receipt_raw)
        except Exception:  # noqa: BLE001 — receipt 损坏按 display_only 降级披露
            receipt = TerrainSourceReceipt(
                qualification="display_only",
                reasons=(
                    # typed reason（评审 P3）：消费方可区分"真 display_only"
                    # 与"receipt 损坏降级"，不是同一语义。
                    QualificationReason(
                        code="RECEIPT_UNREADABLE",
                        detail="stored receipt failed validation; degraded to display_only",
                    ),
                ),
                content_sha256=str(payload.get("content_sha256") or ""),
            )
        # Publish a short-lived, ref-bound capability; never embed the owner credential.
        from app.core.signing import (
            capability_principal_for_conversation,
            signed_terrain_query,
        )
        _auth_qs = signed_terrain_query(
            session_id, ref_id,
            owner_token=capability_principal_for_conversation(_conv),
        )
        session_entries.append(SessionTerrainSourceEntry(
            ref_id=ref_id,
            name=str(payload.get("name") or ref_id),
            receipt=receipt,
            tiles_url_template=(
                f"/api/v1/layers/data/{ref_id}/terrain-tiles/{{z}}/{{x}}/{{y}}.png{_auth_qs}"
            ),
            tilejson_url=f"/api/v1/layers/data/{ref_id}/terrain-tiles.json{_auth_qs}",
        ))

    if session_entries:
        terrain_status = "available"
        terrain_reason = "SESSION_TERRAIN_SOURCE"
        terrain_detail = (
            f"{len(session_entries)} 个会话 DEM 已注册（资格："
            + ", ".join(sorted({e.receipt.qualification for e in session_entries}))
            + "）；tiles/TileJSON URL 见 session_terrain_sources"
        )
        terrain_available = True
    elif fallback_available:
        terrain_status = "available_with_limits"
        terrain_reason = "REMOTE_FALLBACK_ONLY"
        terrain_detail = (
            f"无会话 DEM；远端兜底 {fallback_id} 可用（display_only，垂直基准"
            "混合）—— 科学分析需上传并声明垂直基准的 DEM"
        )
        terrain_available = True
    else:
        terrain_status = "unavailable"
        terrain_reason = "NO_TERRAIN_SOURCE"
        terrain_detail = (
            "无会话 DEM 且部署不允许远端兜底（air_gapped 或兜底源不可用）；"
            "3D 地形明确不可用 —— 上传合法 DEM（POST /upload + register_ref）后重试"
        )
        terrain_available = False

    return MapResourceAvailabilitySummary(
        session_id=session_id,
        elevation_profiles=tuple(profile_entries),
        session_terrain_sources=tuple(session_entries),
        terrain_3d_available=terrain_available,
        terrain_3d_status=terrain_status,
        terrain_3d_reason_code=terrain_reason,
        terrain_3d_detail=terrain_detail,
    )


# P-5（#878）：(session, ref) → 已校验 safe_path 的短 TTL 缓存。
# 栅格 ref 的 payload 只是 file_path dict，但每次读取协议昂贵（metadata +
# payload GET + WATCH/MULTI）；瓦片风暴时一屏 20-40 瓦片全部重复付费。
# 失效：TTL 5s + tile_lru_cache.invalidate_ref 联动清 PNG（ref 失效时路径
# 缓存最迟 5s 后自然过期）。
_RASTER_PATH_TTL_S = 5.0
_raster_path_cache: "OrderedDict[tuple, tuple[str, float]]" = OrderedDict()
_RASTER_PATH_CACHE_MAX = 256


async def _resolve_raster_tile_path(session_id: str, ref_id: str, owner_token: Optional[str]) -> str:
    """Resolve + validate a raster ref's file path with a short process cache."""
    import time as _time

    key = (session_id, ref_id)
    hit = _raster_path_cache.get(key)
    if hit is not None:
        path, expire_at = hit
        if _time.monotonic() <= expire_at:
            _raster_path_cache.move_to_end(key)
            return path
        _raster_path_cache.pop(key, None)

    res = await session_data_manager.get_ref_data(session_id, ref_id, owner_token=owner_token)
    if not res.success or not res.data:
        status_code = 403 if res.error_type == "PermissionDenied" else 404
        raise HTTPException(status_code=status_code, detail=res.error or "栅格数据不可用")

    raster_path = res.data.get("file_path") or res.data.get("path") if isinstance(res.data, dict) else str(res.data)
    if not isinstance(raster_path, str) or not raster_path:
        raise HTTPException(status_code=400, detail="栅格数据缺少有效路径")

    # SEC-08 (deep-audit round 2): raster_path comes from session ref data that
    # a user can populate via materialize_dataset / skill results. Validate it
    # resolves inside the allowed data roots before rasterio.open — previously a
    # ref could point at any GeoTIFF the process can read (another session's
    # upload, cached artifacts), crossing the per-session isolation boundary.
    from app.services.scoped_raster_paths import resolve_scoped_raster_path

    try:
        safe_path = await asyncio.to_thread(resolve_scoped_raster_path, raster_path, session_id=session_id)
    except ValueError as e:
        logger.warning(f"[layer] raster tile path rejected: {e}")
        raise HTTPException(status_code=400, detail="非法栅格路径")

    # R6（audit 07 §6.1）：登记 (session, ref) → raster_path 关联 —— 瓦片/
    # stats 缓存键是路径，ref_lifecycle 无法从 (session, ref) 反推；登记后
    # overwrite/rollback 经 additive hook 按路径主动清除（未登记 = 本进程
    # 从未出瓦片，无物可清；TTL/LRU 仍兜底）。
    from app.services.raster_tile_service import register_raster_ref

    register_raster_ref(session_id, ref_id, safe_path)

    _raster_path_cache[key] = (safe_path, _time.monotonic() + _RASTER_PATH_TTL_S)
    _raster_path_cache.move_to_end(key)
    while len(_raster_path_cache) > _RASTER_PATH_CACHE_MAX:
        _raster_path_cache.popitem(last=False)
    return safe_path


def _png_tile_response(png_bytes: bytes, if_none_match: Optional[str]) -> Response:
    """PNG 瓦片响应：ETag（sha256 前 16 位）+ If-None-Match 304（对齐 MVT）。"""
    etag = '"%s"' % hashlib.sha256(png_bytes).hexdigest()[:16]
    if _etag_matches(if_none_match, etag):
            return Response(
                status_code=304,
                headers={
                    "ETag": etag,
                    "Cache-Control": "private, max-age=30",
                    "X-Content-Type-Options": "nosniff",
                },
            )
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, max-age=30",  # short TTL: overwrite/rollback mutates same ref_id (#1112)
            "ETag": etag,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/layer-types", tags=["元数据"], response_model=LayerTypesResponse)
def get_layer_types() -> LayerTypesResponse:
    """获取支持的图层类型列表"""
    return LayerTypesResponse(
        layer_types=[
            {"type": "vector", "description": "矢量图层", "formats": ["shapefile", "geojson", "gpx", "kml"]},
            {"type": "raster", "description": "栅格图层", "formats": ["tiff", "jpg", "png", "dem"]},
            {"type": "tile", "description": "瓦片图层", "formats": ["xyz", "wmts", "tms"]}
        ],
        analysis_types=[
            {"type": "buffer", "description": "缓冲区分析"},
            {"type": "clip", "description": "裁剪分析"},
            {"type": "intersect", "description": "相交分析"},
            {"type": "dissolve", "description": "融合分析"},
            {"type": "union", "description": "联合分析"},
            {"type": "spatial_join", "description": "空间连接"}
        ],
    )
