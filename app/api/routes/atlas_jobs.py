"""Atlas batch jobs API —— 批量图册任务提交与详情（owner-scoped）。

- ``POST /api/v1/atlas/jobs``：验证会话归属 → committed spec 存在性 +
  dry-run 规划（typed 400，提交即知策略是否成立）→ durable job（幂等）。
- ``GET /api/v1/atlas/jobs/{job_id}``：JobView + 页级状态 + 产物下载 URL
  （属主判定与 /tasks/jobs 同款：user/owner_token 三元组，非属主 404）。
- 取消/重试复用 ``/tasks/jobs/{id}/cancel|retry``（既有端点，不改）。

安全：与 jobs.py 同纪律 —— 归属不成立一律 404（不泄露存在性）；提交
必须通过 ``verify_session_owner``（会话是权威 spec 与数据的归属域）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.auth import actor_ids, get_current_user, get_current_user_optional, get_owner_token
from app.core.database import get_async_db, get_db
from app.core.scopes import exempt_from_declared_write_scopes
from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.services.auth_history_bridge import verify_session_owner
from app.services.jobs.store import DurableJobStore, JobNotFound
from app.services.jobs.views import job_from_record

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atlas/jobs", tags=["地图制图"])

#: 图集模板面（ADR-0336 WP1）：与 jobs router 分前缀注册，端点语义是
#: 「提交预设库」而非单次任务；main.py 以独立 include 行挂载。
templates_router = APIRouter(prefix="/atlas/templates", tags=["地图制图"])


class AtlasSubmitRequest(BaseModel):
    """提交请求（atlas 策略字段复用既有 AtlasRequestPolicy 形状）。"""

    session_id: str = Field(min_length=1, max_length=255)
    atlas: Dict[str, Any] = Field(default_factory=dict)
    """AtlasPolicy 投影：driver/layerId/categoryProperty/featuresPerPage/
    pageBudget/includeCover/includeIndex/atlasTitle（camelCase 与 vector-pdf
    请求一致）；grid_sheeting / corridor_sheeting 为 snake_case 请求块。"""
    classification_scope: str = Field(default="shared", pattern="^(shared|local)$")
    target_dpi: int = Field(default=300, ge=72, le=600)
    title: str = Field(default="", max_length=160)
    simulated_data: bool = False


class AtlasSubmitResponse(BaseModel):
    success: bool = True
    job_id: str
    status: str
    idempotent_reuse: bool = False
    message: str = ""
    plan: Optional[Dict[str, Any]] = None
    poll_url: str = ""
    grid_summary: Optional[Dict[str, Any]] = None
    """分幅计划摘要（mode/rows/cols/sheet_count/projection/scale；走廊附
    total_length_m；ADR-0327/0330）。

    仅请求 ``grid_sheeting`` / ``corridor_sheeting`` 时回显（加性字段，
    None = 非分幅提交，既有响应形状零变化）。"""


class AtlasJobDetailResponse(BaseModel):
    job: Dict[str, Any]
    pages: list = Field(default_factory=list)
    artifacts: Dict[str, Any] = Field(default_factory=dict)
    index_map_source: Optional[Dict[str, Any]] = None
    """分幅计划快照（ADR-0336 WP4 交互式索引图数据源；additive，None =
    非分幅提交 / 旧 job —— 与 result_summary 落账键同名投影）。"""


class AtlasGridPreviewRequest(BaseModel):
    """网格分幅只读预览请求（ADR-0327：纯几何规划，无会话/无数据访问）。

    ``grid_sheeting`` 形状 = ``GridSheetingRequest`` 的 dict 投影（与提交
    请求块同词表）；预算帽固定 ``MAX_ATLAS_PAGES``（预览面无 pageBudget
    语义 —— 表单级提前拒绝超预算，提交面再按 ``min(pageBudget, 20)`` 复判）。
    """

    grid_sheeting: Dict[str, Any] = Field(default_factory=dict)


class AtlasGridPreviewResponse(BaseModel):
    """网格分幅预览（rows/cols + 逐幅 WGS84 边界与邻接；前端叠加层直接消费）。"""

    rows: int
    cols: int
    sheet_count: int
    projection: str
    scale: int
    coverage_ok: bool
    disclosures: list = Field(default_factory=list)
    sheets: list = Field(default_factory=list)


_ALLOWED_POLICY_KEYS = {
    "driver", "layerId", "categoryProperty", "featuresPerPage",
    "pageBudget", "includeCover", "includeIndex", "atlasTitle",
    "grid_sheeting", "grid_edits", "corridor_sheeting", "label_overrides",
}
"""ADR-0327：``grid_sheeting`` 放行（snake_case，与 AtlasPolicy 字段名 /
agent 工具 ``export_atlas`` 参数名一致 —— 单一词表，不引入 camelCase 别名）。
ADR-0330：``includeIndex`` 放行（camelCase 与既有键一致，映射 AtlasPolicy
``include_index``）—— 成员页 ≥3 才生成索引页，<3 沿既有口径不生成并披露
（QA ``index_page_skipped_few_members``），REST 与 agent 工具同一生成判据；
``grid_edits`` 放行（snake_case 请求块，编辑操作序列，规划期依序重放）；
``corridor_sheeting`` 放行（走廊分幅请求块，与 grid_sheeting 互斥）；
ADR-0333：``label_overrides`` 放行（frame 级标注覆写请求块，规划期语义
校验 + QA 第 7 门执行期复算）。"""


def _label_overrides_from_request(raw: Dict[str, object]) -> Optional[Dict[str, object]]:
    """REST ``label_overrides`` 请求块 typed 校验（ADR-0333）。

    形状：对象；键 = 图幅 id（2–16 字符）；条目 ≤ ``MAX_ATLAS_PAGES``；
    值 = 对象且键闭合于 {title, subtitle, note}，值域 title ≤200 /
    subtitle ≤160 / note ≤400 且至少一键非空。非法 → 400
    ``label_overrides_invalid``；语义校验（图幅存在/禁用格/标题非空）由
    dry-run 规划沿 planner ``_resolve_label_overrides`` typed 400。
    """
    lo = raw.get("label_overrides")
    if lo is None:
        return None
    from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES

    if not isinstance(lo, dict) or not lo or len(lo) > MAX_ATLAS_PAGES:
        raise HTTPException(
            status_code=400,
            detail={"code": "label_overrides_invalid",
                    "message": f"label_overrides 必须是 1–{MAX_ATLAS_PAGES} "
                               "项的对象（键 = 图幅 id）"})
    bounds = {"title": 200, "subtitle": 160, "note": 400}
    out: Dict[str, object] = {}
    for sheet_id, ov in lo.items():
        if not isinstance(sheet_id, str) or not (2 <= len(sheet_id) <= 16):
            raise HTTPException(
                status_code=400,
                detail={"code": "label_overrides_invalid",
                        "message": f"label_overrides 键必须是 2–16 字符的"
                                   f"图幅 id: {sheet_id!r}"[:200]})
        if not isinstance(ov, dict):
            raise HTTPException(
                status_code=400,
                detail={"code": "label_overrides_invalid",
                        "message": f"label_overrides[{sheet_id}] 必须为对象"})
        unknown = set(ov) - set(bounds)
        if unknown:
            raise HTTPException(
                status_code=400,
                detail={"code": "label_overrides_invalid",
                        "message": f"label_overrides[{sheet_id}] 含未知键: "
                                   f"{', '.join(sorted(unknown))}"
                                   f"（允许: title, subtitle, note）"})
        norm: Dict[str, object] = {}
        for key, limit in bounds.items():
            val = ov.get(key)
            if val is None:
                continue
            if not isinstance(val, str) or not val.strip():
                continue
            if len(val) > limit:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "label_overrides_invalid",
                            "message": f"label_overrides[{sheet_id}].{key} "
                                       f"超长（≤{limit} 字符）"})
            norm[key] = val
        if norm:
            out[sheet_id] = norm
    return out or None


def _grid_sheeting_from_request(raw: Dict[str, object]) -> Optional[Dict[str, object]]:
    """REST ``grid_sheeting`` 请求块 typed 校验（ADR-0327）。

    形状非法（非对象 / 未知键 / 值域越界 / 边距吃光可用幅面）→ 400
    ``grid_sheeting_invalid``（沿 ADR-0323 码表，与 planner 规划期同一词表）；
    合法 → ``model_dump()`` 归一化（缺省填充 margin_mm/overlap_ratio）进
    AtlasPolicy。几何不可分幅（跨 180° / 极区 / 超预算附建议比例尺）不在
    此层判定 —— 由 dry-run 规划（planner 内 ``plan_grid_sheets``）沿既有
    ``MapSpecSchemaError → 400`` 透传，REST 与 agent 工具消费同一拒绝面。
    """
    gs = raw.get("grid_sheeting")
    if gs is None:
        return None
    from pydantic import ValidationError

    from app.services.atlas_batch.grid_sheeting import GridSheetingRequest

    try:
        req = GridSheetingRequest.model_validate(gs)
    except ValidationError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": "grid_sheeting_invalid",
                    "message": f"grid_sheeting 请求非法: {str(ex)[:200]}"})
    # mode='json'：JSON 原生形态（bbox 元组 → list）—— 与 corridor 块同
    # 纪律（pydantic 元组经 Dict[str, Any] 边界不产生伪影；DB 往返同形态）。
    return req.model_dump(mode="json")


def _grid_edits_from_request(raw: Dict[str, object]) -> Optional[List[Dict[str, object]]]:
    """REST ``grid_edits`` 请求块 typed 校验（ADR-0330）。

    形状非法（非列表 / 成员非对象 / kind 不在闭合词表 / 必需字段缺失）→
    400 ``grid_edits_invalid``；合法 → 原样透传进 AtlasPolicy（语义校验
    —— 未知图幅 id / 非相邻合并 / 拆分超帽 —— 由 dry-run 规划沿 planner
    的 ``edit_grid_plan`` typed 400，REST 与 agent 工具同一拒绝面）。
    """
    edits = raw.get("grid_edits")
    if edits is None:
        return None
    if not isinstance(edits, list) or len(edits) > 32:
        raise HTTPException(
            status_code=400,
            detail={"code": "grid_edits_invalid",
                    "message": "grid_edits 必须是 ≤32 项的操作列表"})
    allowed_kinds = {"merge_cells", "split_cell", "rename_sheet", "disable_cell"}
    for op in edits:
        if not isinstance(op, dict):
            raise HTTPException(
                status_code=400,
                detail={"code": "grid_edits_invalid",
                        "message": f"grid_edits 成员必须是对象: {op!r}"[:200]})
        kind = op.get("kind")
        if kind not in allowed_kinds:
            raise HTTPException(
                status_code=400,
                detail={"code": "grid_edits_invalid",
                        "message": f"grid_edits kind 非法: {kind!r}"
                                   f"（允许: {', '.join(sorted(allowed_kinds))}）"})
        if kind == "merge_cells":
            ids = op.get("ids")
            if not isinstance(ids, list) or len(ids) < 2 \
                    or not all(isinstance(v, str) for v in ids):
                raise HTTPException(
                    status_code=400,
                    detail={"code": "grid_edits_invalid",
                            "message": "merge_cells 需要 ids（≥2 个字符串）"})
        elif not isinstance(op.get("id"), str) or not op.get("id"):
            raise HTTPException(
                status_code=400,
                detail={"code": "grid_edits_invalid",
                        "message": f"{kind} 需要目标图幅 id（字符串）"})
        if kind == "split_cell" and op.get("direction") not in ("x", "y"):
            raise HTTPException(
                status_code=400,
                detail={"code": "grid_edits_invalid",
                        "message": "split_cell 需要 direction（x|y）"})
        if kind == "rename_sheet":
            new_id = op.get("new_id")
            if not isinstance(new_id, str) or not (2 <= len(new_id) <= 16):
                raise HTTPException(
                    status_code=400,
                    detail={"code": "grid_edits_invalid",
                            "message": "rename_sheet 需要 new_id（2–16 字符）"})
    return [dict(op) for op in edits]


def _corridor_sheeting_from_request(raw: Dict[str, object]) -> Optional[Dict[str, object]]:
    """REST ``corridor_sheeting`` 请求块 typed 校验（ADR-0330）。

    形状非法 → 400 ``corridor_sheeting_invalid``（planner 规划期同词表）；
    几何拒绝（非法线 / 过短 / 超预算）由 dry-run ``plan_corridor_sheets``
    typed 透传 —— 与提交面同一拒绝面。"""
    corridor = raw.get("corridor_sheeting")
    if corridor is None:
        return None
    from pydantic import ValidationError

    from app.services.atlas_batch.corridor_sheeting import CorridorSheetingRequest

    try:
        req = CorridorSheetingRequest.model_validate(corridor)
    except ValidationError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": "corridor_sheeting_invalid",
                    "message": f"corridor_sheeting 请求非法: {str(ex)[:200]}"})
    # mode='json'：JSON 原生形态（坐标对 → list，非 tuple）—— 策略 dict
    # 跨 AtlasPolicy(Dict[str, Any]) 边界与 DB 往返不产生 pydantic 元组
    # 伪影，且与 agent 工具的 JSON-native 输入同形态。
    return req.model_dump(mode="json")


def _grid_summary_for_response(atlas_policy: Dict[str, object]) -> Optional[Dict[str, object]]:
    """提交响应的分幅计划摘要（mode/rows/cols/sheet_count/projection/scale）。

    调用时机在 dry-run 成功之后：planner 已用同参跑过同一次纯函数规划
    （确定性、毫秒级），此处重放只取摘要 —— 拒绝码不可达（同类请求已在
    dry-run typed 400），不吞异常面。走廊摘要附加 total_length_m。
    **编辑重放**（ADR-0330 review P2-1）：``grid_edits`` 在场时摘要反映
    编辑后计划（与 planner 同一 ``apply_grid_edits`` —— 单一事实源，
    dry-run 已 typed 验证过同序列，此处不可达拒绝）。
    """
    gs = atlas_policy.get("grid_sheeting")
    corridor = atlas_policy.get("corridor_sheeting")
    if not gs and not corridor:
        return None
    from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
    cap = min(int(atlas_policy.get("page_budget") or 20), MAX_ATLAS_PAGES)
    if corridor:
        from app.services.atlas_batch.corridor_sheeting import (
            CorridorSheetingRequest,
            plan_corridor_sheets,
        )

        req = CorridorSheetingRequest.model_validate(corridor)
        plan = plan_corridor_sheets(req, max_sheets=cap)
        return {
            "mode": "corridor",
            "rows": plan.rows,
            "cols": plan.cols,
            "sheet_count": plan.sheet_count,
            "projection": plan.projection,
            "scale": plan.scale,
            "total_length_m": plan.total_length_m,
        }
    from app.services.atlas_batch.grid_sheeting import GridSheetingRequest
    from app.services.atlas_batch.grid_sheeting import enabled_sheet_count
    from app.services.atlas_batch.planner import apply_grid_edits
    from app.services.atlas_batch.grid_sheeting import plan_grid_sheets

    req = GridSheetingRequest.model_validate(gs)
    plan = apply_grid_edits(
        plan_grid_sheets(req, max_sheets=cap),
        atlas_policy.get("grid_edits"), cap=cap)
    return {
        "mode": "grid",
        "rows": plan.rows,
        "cols": plan.cols,
        # 生效口径：sheet_count = 启用格数（未编辑计划 == len(sheets)；编辑
        # 后计划剔除禁用格 —— 与成员页数一致，review P2-1）。
        "sheet_count": enabled_sheet_count(plan),
        "projection": plan.projection,
        "scale": plan.scale,
    }


def _policy_from_request(raw: Dict[str, object]) -> Dict[str, object]:
    """camelCase 请求投影 → AtlasPolicy 构造键（严格转换；缺省与 vector-pdf 同值）。

    R1-P2：类型强转/未知键/伪布尔一律 typed 400（``atlas_policy_invalid``），
    不静默吞也不 500。
    """
    if not isinstance(raw, dict):
        raise HTTPException(
            status_code=400,
            detail={"code": "atlas_policy_invalid", "message": "atlas 必须是对象"})
    unknown = set(raw.keys()) - _ALLOWED_POLICY_KEYS
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={"code": "atlas_policy_invalid",
                    "message": f"atlas 含未知键: {', '.join(sorted(unknown))}"})
    _grid_raw = raw.get("grid_sheeting")
    _corridor_raw = raw.get("corridor_sheeting")
    if _grid_raw is not None and _corridor_raw is not None:
        raise HTTPException(
            status_code=400,
            detail={"code": "atlas_sheeting_conflict",
                    "message": "grid_sheeting 与 corridor_sheeting 互斥："
                               "成员页来源二选一"})
    def _strict_int(key: str, default: int) -> int:
        """R2-B：仅接受真 int（bool/float/数字串一律 400；键缺席用默认）。"""
        if key not in raw:
            return default
        val = raw.get(key)
        if isinstance(val, bool) or not isinstance(val, int):
            raise HTTPException(
                status_code=400,
                detail={"code": "atlas_policy_invalid",
                        "message": f"{key} 必须是整数"})
        return val

    features_per_page = _strict_int("featuresPerPage", 50)
    page_budget = _strict_int("pageBudget", 20)
    include_cover_raw = raw.get("includeCover")
    if include_cover_raw is not None and not isinstance(include_cover_raw, bool):
        raise HTTPException(
            status_code=400,
            detail={"code": "atlas_policy_invalid",
                    "message": "includeCover 必须是布尔值"})
    # ADR-0330：includeIndex 同 includeCover 口径（缺席/null=False；伪布尔
    # typed 400）。生成判据（成员页 ≥3）在规划期沿 publication_ir 既有
    # 口径，REST 不另设阈值。
    include_index_raw = raw.get("includeIndex")
    if include_index_raw is not None and not isinstance(include_index_raw, bool):
        raise HTTPException(
            status_code=400,
            detail={"code": "atlas_policy_invalid",
                    "message": "includeIndex 必须是布尔值"})
    return {
        "driver": str(raw.get("driver") or "frames"),
        "layer_id": str(raw.get("layerId") or ""),
        "category_property": str(raw.get("categoryProperty") or ""),
        "features_per_page": features_per_page,
        "page_budget": page_budget,
        "include_cover": bool(include_cover_raw),
        "include_index": bool(include_index_raw),
        "atlas_title": str(raw.get("atlasTitle") or ""),
        "grid_sheeting": _grid_sheeting_from_request(raw),
        "grid_edits": _grid_edits_from_request(raw),
        "corridor_sheeting": _corridor_sheeting_from_request(raw),
        "label_overrides": _label_overrides_from_request(raw),
    }


@router.post("", response_model=AtlasSubmitResponse)
async def submit_atlas_export_job(
    body: AtlasSubmitRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasSubmitResponse:
    """提交批量图册 durable job（幂等；重复提交复用同一 job 行）。"""
    user_id = (user or {}).get("user_id") if (user or {}).get("user_id") not in (None, "anonymous") else None
    # R1-P2：产物下载走属主（user_id）通道 —— 匿名提交会产出无人可下载的
    # PDF，诚实拒绝（401 typed）而不是静默半成品。
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "批量图册导出需要已认证用户（产物下载走属主通道）"})
    await verify_session_owner(
        db, body.session_id, user_id=user_id, owner_token=owner_token)

    from app.services.atlas_batch.submit import (
        build_atlas_job_spec,
        dry_run_plan,
        submit_atlas_job,
    )

    try:
        atlas_policy = _policy_from_request(body.atlas)
        spec = build_atlas_job_spec(
            session_id=body.session_id,
            atlas_policy=atlas_policy,
            classification_scope=body.classification_scope,
            target_dpi=body.target_dpi,
            title=body.title,
            simulated_data=body.simulated_data,
        )
    except MapSpecSchemaError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_policy_invalid"),
                    "message": str(ex)})

    # committed spec 存在性 + dry-run 规划（纯规划无渲染；R1-P2：与执行面
    # 同口径先水合 ref: 载体源，否则 ref 形态 spec 会被误判无页/页数失真。
    # R2-A：async 路由直接 await async 水合本体 —— run_sync 桥在运行 loop
    # 内会 RuntimeError→500）
    from app.services.mapspec_store import mapspec_store
    from app.services.publication_export import hydrate_ref_sources

    document = await mapspec_store.get_mapspec(body.session_id)
    if not isinstance(document, dict):
        raise HTTPException(
            status_code=404,
            detail={"code": "atlas_spec_missing",
                    "message": f"会话 {body.session_id} 无已提交的权威 MapSpec"})
    hydrated_document = await hydrate_ref_sources(document, body.session_id)
    try:
        plan_summary = await asyncio.to_thread(
            dry_run_plan, spec, hydrated_document)
    except MapSpecSchemaError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_plan_invalid"),
                    "message": str(ex)})

    # 归属经 JobOrigin 上下文注入（submit_durable_job 消费 → creator_id/
    # owner_token 列）：REST 提交的 job 才能被同一 user/owner_token 的
    # /atlas/jobs/{id} 与任务中心读到（get_for_owner 只认这两元组）。
    from app.services.jobs.context import JobOrigin, use_origin

    origin = JobOrigin(
        session_id=body.session_id,
        owner_id=user_id,
        owner_token=owner_token,
    )
    with use_origin(origin):
        result = await asyncio.to_thread(
            submit_atlas_job, spec, origin_session_id=body.session_id)
    return AtlasSubmitResponse(
        job_id=str(result.get("job_id") or ""),
        status=str(result.get("status") or "submitted"),
        idempotent_reuse=bool(result.get("idempotent_reuse")),
        message=str(result.get("message") or ""),
        plan=plan_summary,
        poll_url=f"/api/v1/tasks/jobs/{result.get('job_id')}",
        grid_summary=_grid_summary_for_response(atlas_policy),
    )


@router.post("/preview-grid", response_model=AtlasGridPreviewResponse)
@exempt_from_declared_write_scopes(
    "stateless pure-function grid preview; no session or owned-resource access"
)
async def preview_atlas_grid(
    body: AtlasGridPreviewRequest,
) -> AtlasGridPreviewResponse:
    """网格分幅只读预览（ADR-0327；纯函数毫秒级，无 durable job / 无渲染）。

    与提交同一拒绝词表（``grid_sheeting_invalid`` 形状错误在此层 typed 400；
    跨 180° / 极区 / 超预算附建议比例尺由 ``plan_grid_sheets`` typed 抛出）。
    无会话数据访问 → 无属主面（不挂 verify_session_owner；提交面守卫不变）。
    """
    from pydantic import ValidationError

    from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
    from app.services.atlas_batch.grid_sheeting import (
        GridSheetingRequest,
        plan_grid_sheets,
    )

    try:
        req = GridSheetingRequest.model_validate(body.grid_sheeting)
    except ValidationError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": "grid_sheeting_invalid",
                    "message": f"grid_sheeting 请求非法: {str(ex)[:200]}"})
    try:
        plan = plan_grid_sheets(req, max_sheets=MAX_ATLAS_PAGES)
    except MapSpecSchemaError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "grid_extent_invalid"),
                    "message": str(ex)})
    return AtlasGridPreviewResponse(
        rows=plan.rows,
        cols=plan.cols,
        sheet_count=plan.sheet_count,
        projection=plan.projection,
        scale=plan.scale,
        coverage_ok=plan.coverage_ok,
        disclosures=plan.disclosures,
        sheets=[s.model_dump() for s in plan.sheets],
    )


@router.post("/preview-corridor", response_model=AtlasGridPreviewResponse)
@exempt_from_declared_write_scopes(
    "stateless pure-function corridor preview; no session or owned-resource access"
)
async def preview_atlas_corridor(
    body: AtlasGridPreviewRequest,
) -> AtlasGridPreviewResponse:
    """走廊分幅只读预览（ADR-0330；纯函数毫秒级，无 durable job / 无渲染）。

    响应形状与 ``preview-grid`` 同构（前端叠加层直接消费）；逐幅额外携带
    ``bearing_deg``（轴线方位角）。与提交同一拒绝词表（形状 400
    ``corridor_sheeting_invalid``；非法线 / 过短 / 超预算附建议比例尺由
    ``plan_corridor_sheets`` typed 抛出）。无会话数据访问 → 无属主面。
    """
    from pydantic import ValidationError

    from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
    from app.services.atlas_batch.corridor_sheeting import (
        CorridorSheetingRequest,
        plan_corridor_sheets,
    )

    try:
        req = CorridorSheetingRequest.model_validate(body.grid_sheeting)
    except ValidationError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": "corridor_sheeting_invalid",
                    "message": f"corridor_sheeting 请求非法: {str(ex)[:200]}"})
    try:
        plan = plan_corridor_sheets(req, max_sheets=MAX_ATLAS_PAGES)
    except MapSpecSchemaError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "corridor_invalid_line"),
                    "message": str(ex)})
    return AtlasGridPreviewResponse(
        rows=plan.rows,
        cols=plan.cols,
        sheet_count=plan.sheet_count,
        projection=plan.projection,
        scale=plan.scale,
        coverage_ok=plan.coverage_ok,
        disclosures=plan.disclosures,
        sheets=[s.model_dump() for s in plan.sheets],
    )


class AtlasIndexMapRequest(BaseModel):
    """索引图独立导出请求（ADR-0330 WP4）。"""

    fmt: str = Field(default="pdf", pattern="^(png|svg|pdf)$")


class AtlasIndexMapResponse(BaseModel):
    success: bool = True
    job_id: str
    fmt: str
    filename: str
    url: str
    lineage_recorded: bool = False


@router.post("/{job_id}/index-map", response_model=AtlasIndexMapResponse)
async def export_atlas_index_map(
    job_id: str,
    body: AtlasIndexMapRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasIndexMapResponse:
    """索引图独立导出（ADR-0330 WP4；PNG/SVG/PDF 经 publication_export 链）。

    渲染源 = job 完成时落定的 ``result_summary.index_map_source`` 计划
    快照（稳定历史；含禁用格灰显与走廊方位角）。血缘 ``record_export_lineage``
    进 ``ref:export`` 台账 + ``result_summary.artifacts["index_map"]`` 回填
    （generated_files atlas 适配器成员行投影）。非属主 404；无快照 /
    光栅化失败 typed 409 / 400（``IndexMapExportError`` 码表）。
    """
    user_id = (user or {}).get("user_id") if (user or {}).get("user_id") not in (None, "anonymous") else None
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "索引图导出需要已认证用户（产物走属主通道）"})
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    summary = record.result_summary if isinstance(record.result_summary, dict) else {}
    session_id = str(record.session_id or "")
    from app.services.atlas_batch.index_map import IndexMapExportError, export_index_map

    try:
        info = await asyncio.to_thread(
            export_index_map,
            job_id=int(record.id),
            summary=summary,
            fmt=body.fmt,
            owner_id=user_id,
            title=str(summary.get("title") or ""),
        )
    except IndexMapExportError as ex:
        raise HTTPException(
            status_code=409 if ex.code == "atlas_index_map_source_missing" else 400,
            detail={"code": ex.code, "message": ex.message})

    # 血缘（ref:export 台账；失败不阻断交付）+ artifacts 回填（generated_files
    # atlas 适配器的成员行投影源）。
    lineage_recorded = False
    if session_id:
        try:
            from app.services.export_lineage import record_export_lineage

            ext = "." + info["filename"].rsplit(".", 1)[-1]
            lineage_info = await record_export_lineage(
                session_id,
                filename=info["filename"], ext=ext,
                user_id=user_id, db=db, owner_token=owner_token,
                title=str(summary.get("title") or "")[:80],
                vector=(body.fmt == "pdf"), pages=1,
            )
            lineage_recorded = bool(lineage_info and lineage_info.get("artifact_recorded"))
        except Exception as ex:  # noqa: BLE001 — 增值披露，不阻断交付
            logger.warning("[atlas-index] lineage record failed job=%s: %s",
                           job_id, ex)
    try:
        from sqlalchemy import update

        from app.models.db_model import AnalysisTask

        artifacts = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
        new_summary = {
            **summary,
            "artifacts": {**artifacts, "index_map": info["filename"]},
        }
        await db.execute(
            update(AnalysisTask)
            .where(AnalysisTask.id == int(record.id))
            .values(result_summary=new_summary)
        )
        await db.commit()
    except Exception as ex:  # noqa: BLE001 — 回填失败不阻断交付（文件已落盘）
        logger.warning("[atlas-index] artifacts backfill failed job=%s: %s",
                       job_id, ex)

    return AtlasIndexMapResponse(
        job_id=str(record.id),
        fmt=info["fmt"],
        filename=info["filename"],
        url=info["url"],
        lineage_recorded=lineage_recorded,
    )


class PreflightCheckView(BaseModel):
    """预检单项（id 闭合词表见 PREFLIGHT_CHECK_IDS；status 三态）。"""

    id: str
    status: str
    detail: str = ""


class AtlasPreflightResponse(BaseModel):
    """出版预检响应（``ok`` = 无阻断项；200 恒 —— 失败在 checks 里）。"""

    success: bool = True
    ok: bool
    checks: List[PreflightCheckView] = Field(default_factory=list)


@router.post("/preflight", response_model=AtlasPreflightResponse)
async def preflight_atlas_export_job(
    body: AtlasSubmitRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasPreflightResponse:
    """出版预检（ADR-0333 WP4；只读结构化结论，无 durable job / 无渲染）。

    与提交同请求形状、同策略校验面（形状非法 typed 400 沿既有码表）；
    会话归属同提交守卫（预检读 committed spec 的水合文档）。200 恒：
    可行性失败以 ``ok=false`` + 逐项 checks 结构化返回（一次看到全部
    阻断项），HTTP 层只有形状/归属错误。executor 第 8 门
    ``preflight_passed`` 消费同一 ``run_preflight``（单一事实源）。
    """
    user_id = (user or {}).get("user_id") if (user or {}).get("user_id") not in (None, "anonymous") else None
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "出版预检需要已认证用户（会话归属域）"})
    await verify_session_owner(
        db, body.session_id, user_id=user_id, owner_token=owner_token)

    from app.services.atlas_batch.preflight import run_preflight
    from app.services.atlas_batch.submit import build_atlas_job_spec

    try:
        atlas_policy = _policy_from_request(body.atlas)
        spec = build_atlas_job_spec(
            session_id=body.session_id,
            atlas_policy=atlas_policy,
            classification_scope=body.classification_scope,
            target_dpi=body.target_dpi,
            title=body.title,
            simulated_data=body.simulated_data,
        )
    except MapSpecSchemaError as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_policy_invalid"),
                    "message": str(ex)})

    from app.services.mapspec_store import mapspec_store
    from app.services.publication_export import hydrate_ref_sources

    document = await mapspec_store.get_mapspec(body.session_id)
    if not isinstance(document, dict):
        raise HTTPException(
            status_code=404,
            detail={"code": "atlas_spec_missing",
                    "message": f"会话 {body.session_id} 无已提交的权威 MapSpec"})
    hydrated_document = await hydrate_ref_sources(document, body.session_id)
    report = await asyncio.to_thread(run_preflight, spec, hydrated_document)
    return AtlasPreflightResponse(
        ok=report.ok,
        checks=[PreflightCheckView(**c.model_dump()) for c in report.checks],
    )


@router.get("/{job_id}", response_model=AtlasJobDetailResponse)
async def get_atlas_export_job(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasJobDetailResponse:
    """图册 job 详情（页级状态 + 产物链接；非属主 404 不泄露存在性）。"""
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    view = job_from_record(record)
    summary = record.result_summary if isinstance(record.result_summary, dict) else {}
    artifacts = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
    pdf = artifacts.get("pdf")
    manifest = artifacts.get("manifest")
    index_map = artifacts.get("index_map")
    return AtlasJobDetailResponse(
        job=view.model_dump(),
        pages=view.page_status or [],
        artifacts={
            "pdf": pdf,
            "manifest": manifest,
            "pdf_url": f"/api/v1/export/download/{pdf}" if pdf else None,
            "manifest_url": f"/api/v1/export/download/{manifest}" if manifest else None,
            # P3 ADR-0330：独立索引图（最近一次导出；加性键，None = 未导出）
            "index_map": index_map,
            "index_map_url": (
                f"/api/v1/export/download/{index_map}" if index_map else None),
            "lineage_recorded": bool(summary.get("lineage_recorded")),
        },
        # ADR-0336 WP4：计划快照加性投影（前端交互式索引图直接消费）
        index_map_source=(
            summary["index_map_source"]
            if isinstance(summary.get("index_map_source"), dict) else None),
    )


# ── 图集模板（ADR-0336 WP1：可复用提交预设 + 参数 schema）──────────────


class AtlasTemplateCreateRequest(BaseModel):
    """保存模板：policy 投影（词表同提交请求块 + 提交级预设）+ 参数 schema。

    v5：``project_id`` 可选（ADR-0338 WP2）——项目域模板（共享前提），
    缺省 NULL = legacy 个人模板。"""

    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    policy: Dict[str, Any] = Field(default_factory=dict)
    param_schema: Optional[Dict[str, Any]] = None
    project_id: Optional[str] = Field(default=None, max_length=255)


class AtlasTemplateView(BaseModel):
    id: str
    name: str
    description: str = ""
    policy: Dict[str, Any] = Field(default_factory=dict)
    param_schema: Optional[Dict[str, Any]] = None
    created_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
    # ── v5（ADR-0338 WP1/WP2）additive 版本化与共享投影 ──────────────
    lineage_id: Optional[str] = None
    version: Optional[int] = None
    is_latest: Optional[bool] = None
    change_note: str = ""
    visibility: str = "private"
    status: str = "draft"
    project_id: Optional[str] = None


class AtlasTemplateVersionsResponse(BaseModel):
    """版本族列表（version 升序；只读历史版与最新版同投影）。"""

    success: bool = True
    lineage_id: str = ""
    versions: List[AtlasTemplateView] = Field(default_factory=list)


class AtlasTemplatePublishRequest(BaseModel):
    """发布模板：可见域（project/org；private 不进市场 → 422）。"""

    visibility: str = Field(min_length=1, max_length=16)
    project_id: Optional[str] = Field(default=None, max_length=255)


class AtlasTemplateSubscribeRequest(BaseModel):
    """订阅（跨项目实例化）：目标项目 + 可选版本（缺省最新发布版）。"""

    target_project_id: str = Field(min_length=1, max_length=255)
    version: Optional[int] = None
    name: Optional[str] = Field(default=None, max_length=160)


class AtlasTemplateMarketListResponse(BaseModel):
    """市场列表（published；project 域 + org 域并集，每族最新版）。"""

    success: bool = True
    project_id: str = ""
    templates: List[AtlasTemplateView] = Field(default_factory=list)


class AtlasTemplateMutationResponse(BaseModel):
    success: bool = True
    template: AtlasTemplateView


class AtlasTemplateListResponse(BaseModel):
    success: bool = True
    templates: List[AtlasTemplateView] = Field(default_factory=list)


class AtlasTemplateApplyRequest(BaseModel):
    """从模板产出计划草稿（不建 job）：参数校验 → 标记替换 → dry-run。

    v5：``template_version`` 可选（ADR-0338 WP1）——族内指定版本实例化，
    缺省 = 最新版。"""

    session_id: str = Field(min_length=1, max_length=255)
    param_values: Dict[str, Any] = Field(default_factory=dict)
    template_version: Optional[int] = None


class AtlasTemplateApplyResponse(BaseModel):
    success: bool = True
    template_id: str
    policy_resolved: Dict[str, Any] = Field(default_factory=dict)
    plan: Optional[Dict[str, Any]] = None
    grid_summary: Optional[Dict[str, Any]] = None


def _template_view(row: Any) -> AtlasTemplateView:
    return AtlasTemplateView(
        id=str(row.id),
        name=str(row.name),
        description=str(row.description or ""),
        policy=row.policy if isinstance(row.policy, dict) else {},
        param_schema=row.param_schema if isinstance(row.param_schema, dict) else None,
        created_by=row.created_by,
        created_at=str(row.created_at or ""),
        updated_at=str(row.updated_at or ""),
        # v5 additive（ADR-0338）：旧行 / create_all 缺列时诚实缺省。
        lineage_id=str(row.lineage_id) if getattr(row, "lineage_id", None) else None,
        version=int(row.version) if getattr(row, "version", None) is not None else None,
        is_latest=(
            bool(row.is_latest) if getattr(row, "is_latest", None) is not None else None),
        change_note=str(getattr(row, "change_note", None) or ""),
        visibility=str(getattr(row, "visibility", None) or "private"),
        status=str(getattr(row, "status", None) or "draft"),
        project_id=getattr(row, "project_id", None) or None,
    )


def _template_owner(
    user: Optional[dict], owner_token: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """模板归属三元组的 user/owner_token 两元（与提交面同纪律）。"""
    uid = (user or {}).get("user_id")
    user_id = uid if uid not in (None, "anonymous") else None
    return user_id, owner_token


@templates_router.post("", response_model=AtlasTemplateMutationResponse, status_code=201)
def create_atlas_template(
    body: AtlasTemplateCreateRequest,
    db: Session = Depends(get_db),
    # 守卫回归修复（12-12 P1 WP1）：模板落库是 mutating 面，与 apply 同纪律
    # 要求已认证用户（归属谓词仍按 #2406 的 user_id/owner_token OR 链）。
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateMutationResponse:
    """保存图集模板（保存期校验 typed 422；创建者归属 = 调用者）。

    同步端点（workflow_schedules.py 同款：FastAPI 线程池承载 Session）。
    """
    from app.services.atlas_batch.atlas_templates import (
        AtlasTemplateError,
        save_template,
    )

    user_id, token = _template_owner(user, owner_token)
    if user_id is None:
        # review P3：与 apply 同语义——get_current_user 已在依赖层拒绝匿名；
        # 此分支是 bypass/兜底面的 fail-closed 双保险（正常流不可达）。
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "模板保存需要认证用户或 owner_token"})
    project_org_id = None
    if body.project_id:
        # v5：项目域模板——需要该项目写权限（域守卫，404 不泄露存在性）。
        from app.services.project_service import ProjectService

        proj_user_id, proj_org_id = actor_ids(user)
        project = ProjectService.get_project_for_write(
            db, body.project_id, proj_user_id, proj_org_id)
        if project is None:
            raise HTTPException(
                status_code=404, detail=f"Project {body.project_id} not found")
        project_org_id = getattr(project, "org_id", None)
    try:
        row = save_template(
            db,
            name=body.name,
            policy=body.policy,
            description=body.description,
            param_schema=body.param_schema,
            user_id=user_id,
            owner_token=token,
            project_id=body.project_id,
            org_id=project_org_id,
        )
    except AtlasTemplateError as ex:
        raise HTTPException(
            status_code=422,
            detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.get("", response_model=AtlasTemplateListResponse)
def list_atlas_templates(
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateListResponse:
    """归属模板列表（created_at 倒序；无归属证明返回空列表）。"""
    from app.services.atlas_batch.atlas_templates import list_templates

    user_id, token = _template_owner(user, owner_token)
    rows = list_templates(db, user_id=user_id, owner_token=token)
    return AtlasTemplateListResponse(templates=[_template_view(r) for r in rows])


@templates_router.get("/marketplace", response_model=AtlasTemplateMarketListResponse)
def list_atlas_marketplace(
    project_id: str = Query(..., min_length=1, max_length=255),
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
) -> AtlasTemplateMarketListResponse:
    """模板市场（ADR-0338 WP2）：订阅方项目视角的 published 模板列表。

    两域并集：``visibility=project``（同项目）+ ``visibility=org``
    （同 org）；每族只陈列最新版（版本选择走
    ``GET /atlas/templates/{id}/versions``）。订阅项目读权限守卫
    （404 不泄露存在性）。声明在 ``/{template_id}`` 之前（静态段优先）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        marketplace_list,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = marketplace_list(db, project_id=project_id, user_id=user_id, org_id=org_id)
    except AtlasTemplateError as ex:
        raise HTTPException(
            status_code=404, detail=f"Project {project_id} not found") from ex
    return AtlasTemplateMarketListResponse(
        project_id=project_id, templates=[_template_view(r) for r in rows])


@templates_router.get("/{template_id}/versions", response_model=AtlasTemplateVersionsResponse)
def list_atlas_template_versions(
    template_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateVersionsResponse:
    """版本族列表（ADR-0338 WP1；version 升序；归属守卫下全族可见）。"""
    from app.services.atlas_batch.template_market import lineage_versions

    user_id, token = _template_owner(user, owner_token)
    rows = lineage_versions(
        db, template_id, user_id=user_id, owner_token=token)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    lineage_id = str(rows[0].lineage_id or rows[0].id)
    return AtlasTemplateVersionsResponse(
        lineage_id=lineage_id, versions=[_template_view(r) for r in rows])


@templates_router.get("/{template_id}", response_model=AtlasTemplateMutationResponse)
def get_atlas_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateMutationResponse:
    """单模板（非属主 404 不泄露存在性）。"""
    from app.services.atlas_batch.atlas_templates import get_template

    user_id, token = _template_owner(user, owner_token)
    row = get_template(db, template_id, user_id=user_id, owner_token=token)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.delete("/{template_id}", response_model=AtlasTemplateMutationResponse)
def delete_atlas_template(
    template_id: str,
    db: Session = Depends(get_db),
    # 守卫回归修复（12-12 P1 WP1）：删除是 mutating 面，要求已认证用户；
    # 非属主仍走 owner-scoped 404（存在性不泄漏）。
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateMutationResponse:
    """删除模板（非属主 404；v5 只读历史版本 409 不删证据；多版本族
    的最新版 = 族管理柄，删除即整族原子移除——ADR-0338 review P2-5）。"""
    from app.services.atlas_batch.atlas_templates import (
        AtlasTemplateError,
        delete_template,
        get_template,
    )

    user_id, token = _template_owner(user, owner_token)
    row = get_template(db, template_id, user_id=user_id, owner_token=token)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    view = _template_view(row)
    try:
        delete_template(db, row)
    except AtlasTemplateError as ex:
        # v5：非 is_latest 历史版本只读（atlas_template_version_read_only）。
        raise HTTPException(
            status_code=409, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=view)


# ── v5（ADR-0338 WP1/WP2）：版本化 / 发布 / 弃用 / 订阅 ─────────────────


class AtlasTemplateVersionRequest(BaseModel):
    """新版本：policy 投影（词表同 create）+ 继承性元数据覆盖。"""

    policy: Dict[str, Any] = Field(default_factory=dict)
    name: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = Field(default=None, max_length=2000)
    param_schema: Optional[Dict[str, Any]] = None
    change_note: str = Field(default="", max_length=2000)


@templates_router.post("/{template_id}/versions", response_model=AtlasTemplateMutationResponse, status_code=201)
def create_atlas_template_version(
    template_id: str,
    body: AtlasTemplateVersionRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateMutationResponse:
    """追加版本（ADR-0338 WP1）：族内 version=max+1 新行，旧版只读保留。

    归属：owner OR 链或项目写权限；非属主 404。族上界 64 版
    （``atlas_template_version_limit`` 422）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        create_template_version,
    )

    user_id, token = _template_owner(user, owner_token)
    _, org_id = actor_ids(user)
    try:
        row = create_template_version(
            db,
            base_template_id=template_id,
            policy=body.policy,
            name=body.name,
            description=body.description,
            param_schema=body.param_schema,
            change_note=body.change_note,
            user_id=user_id,
            owner_token=token,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


def _ensure_atlas_template_publish_role(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str],
    org_id: Optional[int] = None,
    action: str,
) -> None:
    """图集模板发布域动作角色闸（ADR-0341 WP3；仅项目域行）。

    超集 = **v5 归属面不变**（creator ∨ 项目写权限，_owned_row 同源
    语义）；v5 无权者中「有授权行的项目读成员」进入角色判定（缺角色
    → typed 403 ``approval_role_required``）；仍无关者保持 404（不泄露
    存在性）。个人域行（无 project_id）语义零变化。"""
    from app.models.atlas_template import AtlasTemplate
    from app.services.project_service import ProjectService
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        ensure_approval_role,
        granted_roles,
    )

    row = db.execute(
        select(AtlasTemplate).where(AtlasTemplate.id == template_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    project_id = str(getattr(row, "project_id", "") or "")
    if not project_id:
        return
    is_creator = str(getattr(row, "created_by", "") or "") == str(user_id or "")
    if is_creator or ProjectService.get_project_for_write(
            db, project_id, user_id, org_id):
        return
    # v5 不泄露纪律：无任何授权的无关者保持 404（不区分存在性与权限）；
    # 有授权行的项目成员进入角色判定（缺角色 → 403）。
    if not granted_roles(db, project_id, user_id):
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    try:
        ensure_approval_role(db, project_id=project_id, user_id=user_id,
                             action=action, is_owner=False)
    except ApprovalRbacError as exc:
        if exc.code == "approval_role_required":
            raise HTTPException(
                status_code=403,
                detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    # review P1-1：授权 publisher 但无 v5 归属（_owned_row = creator ∨ 项目
    # 写权限，服务层非本波所有权）——放行必是服务层 404 死路，此处直接按
    # v5 不泄露面给 404（ADR-0341 披露：图集模板行的授权发布不在本波）。
    raise HTTPException(status_code=404, detail=f"Template {template_id} not found")


def _raise_subscription_error(exc: Exception) -> None:
    """订阅面错误映射（ADR-0341 WP1：NOT_FOUND→404；其余 422；兼容性
    typed 拒绝 = 422 ``template_upgrade_incompatible``）。"""
    from app.services.atlas_batch.template_market import AtlasTemplateError
    from app.services.workflow_runtime.template_subscriptions import SubscriptionError
    from app.services.workflow_runtime.templates import TemplateError

    if isinstance(exc, SubscriptionError):
        status = 404 if exc.code in (
            "PROJECT_NOT_WRITABLE", "SUBSCRIPTION_NOT_FOUND") else 422
        raise HTTPException(
            status_code=status, detail={"code": exc.code, "message": exc.detail}) from exc
    if isinstance(exc, (TemplateError, AtlasTemplateError)):
        if exc.code in ("TEMPLATE_NOT_FOUND", "SUBSCRIPTION_NOT_FOUND",
                        "atlas_template_not_found"):
            raise HTTPException(
                status_code=404, detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": exc.detail}) from exc
    raise exc


class AtlasSubscriptionUpdateRequest(BaseModel):
    tracking: Optional[str] = Field(default=None, max_length=16)
    auto_upgrade: Optional[bool] = None


class AtlasSubscriptionView(BaseModel):
    id: str
    domain: str
    source_template_id: str
    source_lineage_id: str
    subscriber_project_id: str
    subscriber_template_id: str
    tracking: str
    auto_upgrade: bool
    last_seen_version: int
    upstream_version: Optional[int] = None
    version_available: bool = False
    created_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class AtlasSubscriptionListResponse(BaseModel):
    success: bool = True
    project_id: str
    subscriptions: List[AtlasSubscriptionView] = Field(default_factory=list)


class AtlasSubscriptionUpgradeResponse(BaseModel):
    success: bool = True
    domain: str = "atlas"
    status: str
    version: Optional[int] = None
    copy_id: Optional[str] = None


@templates_router.get("/subscriptions", response_model=AtlasSubscriptionListResponse)
def list_atlas_template_subscriptions(
    project_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionListResponse:
    """图集订阅清单（ADR-0341 WP1；含上游版本快照与可用新版判定）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        list_subscriptions,
        subscription_view,
    )

    user_id, org_id = actor_ids(user)
    try:
        rows = list_subscriptions(
            db, project_id=project_id, domain="atlas",
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_subscription_error(exc)
    return AtlasSubscriptionListResponse(
        project_id=project_id,
        subscriptions=[AtlasSubscriptionView(**subscription_view(db, r)) for r in rows],
    )


@templates_router.put("/subscriptions/{subscription_id}", response_model=AtlasSubscriptionView)
def update_atlas_template_subscription(
    subscription_id: str,
    body: AtlasSubscriptionUpdateRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionView:
    """图集订阅跟踪开关（ADR-0341 WP1）：tracking latest/pinned +
    opt-in 自动升级草稿。"""
    from app.services.workflow_runtime.template_subscriptions import (
        subscription_view,
        update_subscription,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = update_subscription(
            db, subscription_id, tracking=body.tracking,
            auto_upgrade=body.auto_upgrade,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        _raise_subscription_error(exc)
    return AtlasSubscriptionView(**subscription_view(db, row))


@templates_router.post("/subscriptions/{subscription_id}/upgrade",
                       response_model=AtlasSubscriptionUpgradeResponse)
def upgrade_atlas_template_subscription(
    subscription_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasSubscriptionUpgradeResponse:
    """图集订阅手动升级（ADR-0341 WP1）：不兼容 typed 422
    ``template_upgrade_incompatible``（字段级原因）。"""
    from app.services.workflow_runtime.template_subscriptions import (
        upgrade_subscription,
    )

    user_id, org_id = actor_ids(user)
    try:
        result = upgrade_subscription(
            db, subscription_id,
            user_id=user_id, org_id=org_id if isinstance(org_id, int) else None)
    except Exception as exc:
        from app.services.workflow_runtime.templates import TemplateError
        if isinstance(exc, TemplateError)                 and exc.code == "TEMPLATE_UPGRADE_INCOMPATIBLE":
            raise HTTPException(
                status_code=422,
                detail={"code": "template_upgrade_incompatible",
                        "message": exc.detail}) from exc
        _raise_subscription_error(exc)
    return AtlasSubscriptionUpgradeResponse(domain="atlas", **result)


@templates_router.post("/{template_id}/publish", response_model=AtlasTemplateMutationResponse)
def publish_atlas_template(
    template_id: str,
    body: AtlasTemplatePublishRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateMutationResponse:
    """发布模板（ADR-0338 WP2）：draft→published，可见域 project/org。

    private 发布 typed 422（``atlas_template_visibility_invalid``）；
    域缺失 422（``atlas_template_scope_missing``）；deprecated 末态
    不可复活（``atlas_template_status_invalid``）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        publish_template,
    )

    user_id, org_id = actor_ids(user)
    _ensure_atlas_template_publish_role(db, template_id, user_id=user_id,
                                        org_id=org_id if isinstance(org_id, int) else None,
                                        action="publish")
    try:
        row = publish_template(
            db, template_id,
            visibility=body.visibility,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
            project_id=body.project_id,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.post("/{template_id}/deprecate", response_model=AtlasTemplateListResponse)
def deprecate_atlas_template(
    template_id: str,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateListResponse:
    """弃用模板（ADR-0338 WP2）：published→deprecated（整族生效）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        deprecate_template,
    )

    user_id, org_id = actor_ids(user)
    _ensure_atlas_template_publish_role(db, template_id, user_id=user_id,
                                        org_id=org_id if isinstance(org_id, int) else None,
                                        action="deprecate")
    try:
        rows = deprecate_template(
            db, template_id,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code == "atlas_template_not_found" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateListResponse(templates=[_template_view(r) for r in rows])


@templates_router.post("/{template_id}/subscribe", response_model=AtlasTemplateMutationResponse, status_code=201)
def subscribe_atlas_template(
    template_id: str,
    body: AtlasTemplateSubscribeRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
) -> AtlasTemplateMutationResponse:
    """订阅市场模板（ADR-0338 WP2/D-8）：复制为订阅项目私有新族 v1。

    源必须 published 且对订阅方可见（project/org 域判定同市场列表）；
    不可见/未发布一律 404（不泄露存在性）；版本未发布 404
    （``atlas_template_version_not_found``）。"""
    from app.services.atlas_batch.template_market import (
        AtlasTemplateError,
        subscribe_template,
    )

    user_id, org_id = actor_ids(user)
    try:
        row = subscribe_template(
            db,
            template_id=template_id,
            target_project_id=body.target_project_id,
            version=body.version,
            name=body.name,
            user_id=user_id,
            org_id=org_id if isinstance(org_id, int) else None,
        )
    except AtlasTemplateError as ex:
        status = 404 if ex.code in (
            "atlas_template_not_found", "atlas_template_version_not_found",
            "atlas_market_project_forbidden") else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasTemplateMutationResponse(template=_template_view(row))


@templates_router.post("/{template_id}/apply", response_model=AtlasTemplateApplyResponse)
async def apply_atlas_template(
    template_id: str,
    body: AtlasTemplateApplyRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasTemplateApplyResponse:
    """从模板产出计划草稿（ADR-0336 WP1：纯规划无渲染、不建 job）。

    与提交面同纪律：会话归属校验 → committed spec 存在性 → dry-run
    （typed 400 同词表）；模板归属 404；参数字段级错误 422
    （``atlas_template_params_invalid`` + ``fields``）。
    v5（ADR-0338 WP1）：``template_version`` 指定族内版本（缺省最新；
    版本不存在 404 ``atlas_template_version_not_found``）。
    """
    from app.models.atlas_template import AtlasTemplate
    from app.services.atlas_batch.atlas_templates import (
        AtlasTemplateError,
        owner_predicate,
        resolve_template,
    )

    user = user or {}
    uid = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    if uid is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "模板应用需要已认证用户（数据访问走会话归属通道）"})
    # 归属判定恒以「族内任一可及行」为准（AsyncSession 面复用同一谓词）。
    base = (
        (await db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.id == template_id,
                owner_predicate(uid, owner_token),
            )
        )).scalars().one_or_none()
    )
    if base is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    if body.template_version is None:
        row = base
    else:
        if not isinstance(body.template_version, int) or body.template_version < 1:
            raise HTTPException(
                status_code=422,
                detail={"code": "atlas_template_version_invalid",
                        "message": f"template_version 非法: {body.template_version!r}"})
        lineage_id = base.lineage_id or base.id
        row = (
            (await db.execute(
                select(AtlasTemplate).where(
                    AtlasTemplate.lineage_id == lineage_id,
                    AtlasTemplate.version == body.template_version,
                )
            )).scalars().one_or_none()
        )
        if row is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "atlas_template_version_not_found",
                        "message": f"版本 {body.template_version} 不在族 "
                                   f"{lineage_id} 中"})
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")

    try:
        policy, spec_kwargs = resolve_template(row, body.param_values)
    except AtlasTemplateError as ex:
        status = 422
        detail: Dict[str, Any] = {"code": ex.code, "message": ex.detail}
        fields = getattr(ex, "fields", None)
        if isinstance(fields, dict):
            detail["fields"] = fields
        raise HTTPException(status_code=status, detail=detail)

    await verify_session_owner(db, body.session_id, user_id=uid, owner_token=owner_token)

    from app.services.atlas_batch.submit import build_atlas_job_spec
    from app.services.mapspec_store import mapspec_store
    from app.services.publication_export import hydrate_ref_sources

    document = await mapspec_store.get_mapspec(body.session_id)
    if not isinstance(document, dict):
        raise HTTPException(
            status_code=404,
            detail={"code": "atlas_spec_missing",
                    "message": f"会话 {body.session_id} 无已提交的权威 MapSpec"})

    # 模板存「请求形状」policy（camelCase 请求块，与前端提交体同词表）——
    # apply 走与提交面相同的 _policy_from_request 归一化（未知键/伪布尔/
    # 类型不符 typed 400），单一转换路径。
    atlas_policy = _policy_from_request(policy)

    from app.lib.cartography.mapspec_schema import MapSpecSchemaError as _MSPE

    try:
        spec = build_atlas_job_spec(
            session_id=body.session_id,
            atlas_policy=atlas_policy,
            **spec_kwargs,
        )
    except _MSPE as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_policy_invalid"),
                    "message": str(ex)})

    hydrated_document = await hydrate_ref_sources(document, body.session_id)
    from app.services.atlas_batch.submit import dry_run_plan

    try:
        plan_summary = await asyncio.to_thread(dry_run_plan, spec, hydrated_document)
    except _MSPE as ex:
        raise HTTPException(
            status_code=400,
            detail={"code": getattr(ex, "code", "atlas_plan_invalid"),
                    "message": str(ex)})

    return AtlasTemplateApplyResponse(
        template_id=str(row.id),
        policy_resolved=policy,
        plan=plan_summary,
        grid_summary=_grid_summary_for_response(atlas_policy),
    )


# ── 版本对比（ADR-0336 WP2：两版计划的 diff）──────────────────────────


class AtlasPlanDiffResponse(BaseModel):
    """两版计划差异（compare.diff_runs 同风格的 typed 投影）。"""

    success: bool = True
    diff: Dict[str, Any] = Field(default_factory=dict)


@router.get("/{job_id}/plan-diff", response_model=AtlasPlanDiffResponse)
async def diff_atlas_job_plans(
    job_id: str,
    peer_job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasPlanDiffResponse:
    """两版图册计划的差异（图幅集合 / 标注覆写 / 页码 / QA 结果）。

    双侧属主校验（非属主 404 不泄露存在性）；任一侧未完成（无 QA
    落账）→ 409 ``ATLAS_JOB_NOT_COMPLETED``；同 job 自比 → 422。
    diff 本体为纯函数投影（app/services/atlas_batch/plan_diff.py）。
    """
    if peer_job_id == job_id:
        raise HTTPException(
            status_code=422,
            detail={"code": "atlas_plan_diff_same_job",
                    "message": "peer_job_id 不能与 job_id 相同（自比无差异语义）"})
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    try:
        record_a = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        record_b = await DurableJobStore.get_for_owner(
            db, peer_job_id, owner_id=owner_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    for record in (record_a, record_b):
        summary = record.result_summary if isinstance(record.result_summary, dict) else {}
        if not isinstance(summary.get("qa"), dict):
            raise HTTPException(
                status_code=409,
                detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                        "message": f"Job {record.id} 尚无 QA 结果（仅已完成图册可对比）"})

    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    diff = diff_atlas_plans(record_a, record_b)
    return AtlasPlanDiffResponse(diff=diff.model_dump())


# ── QA 报告产品（ADR-0336 WP3：8 门结果 + 预检 → JSON/PDF）────────────


class AtlasQaReportExportRequest(BaseModel):
    """QA 报告导出请求（json=结构化证据；pdf=整饰报告页）。"""

    fmt: str = Field(default="json", pattern="^(json|pdf)$")


class AtlasQaReportExportResponse(BaseModel):
    job_id: str
    fmt: str
    filename: str
    url: str
    qa_passed: Optional[bool] = None
    preflight_ok: Optional[bool] = None
    lineage_recorded: bool = False


@router.post("/{job_id}/qa-report", response_model=AtlasQaReportExportResponse)
async def export_atlas_qa_report(
    job_id: str,
    body: AtlasQaReportExportRequest,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasQaReportExportResponse:
    """导出图册 QA 报告（ADR-0336 WP3：8 门 + 预检逐项 → JSON/PDF）。

    报告体来自执行期落账的 ``result_summary.qa``（8 门证据）+ 现场重跑
    ``run_preflight``（committed spec 仍在时逐项呈现；不在时 ``unavailable``
    诚实降级）。产物落 exports 根 → ``record_export_lineage`` 进
    ``ref:export`` 台账 + ``result_summary.artifacts["qa_report"]`` 回填
    （generated_files atlas 适配器成员行投影）。非属主 404；未完成 409。
    """
    user_id = (user or {}).get("user_id") if (user or {}).get("user_id") not in (None, "anonymous") else None
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "atlas_owner_required",
                    "message": "QA 报告导出需要已认证用户（产物走属主通道）"})
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=user_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    summary = record.result_summary if isinstance(record.result_summary, dict) else {}
    params = record.parameters if isinstance(record.parameters, dict) else {}
    if not isinstance(summary.get("qa"), dict):
        raise HTTPException(
            status_code=409,
            detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                    "message": "本图册尚无 QA 落账（仅已完成任务可导出 QA 报告）"})
    session_id = str(record.session_id or params.get("session_id") or "")

    # 现场重跑预检（单一事实源；committed spec 缺失 → unavailable 降级）。
    preflight_dump: Optional[Dict[str, Any]] = None
    preflight_unavailable = ""
    spec = None
    from app.lib.cartography.atlas_job_spec import AtlasJobSpec
    from app.lib.cartography.publication_ir import AtlasPolicy

    try:
        spec = AtlasJobSpec(
            spec_version=params.get("spec_version") or "atlas_job.v1",
            session_id=str(params.get("session_id") or session_id),
            atlas=AtlasPolicy.model_validate(params.get("atlas") or {}),
            classification_scope=params.get("classification_scope") or "shared",
            target_dpi=int(params.get("target_dpi") or 300),
            title=str(params.get("title") or ""),
            simulated_data=bool(params.get("simulated_data")),
        )
    except Exception as ex:  # noqa: BLE001 — 旧行参数不可重建 → 降级不阻断
        preflight_unavailable = f"spec 参数不可重建：{str(ex)[:120]}"
    if spec is not None:
        from app.services.mapspec_store import mapspec_store
        from app.services.publication_export import hydrate_ref_sources

        document = await mapspec_store.get_mapspec(session_id)
        if isinstance(document, dict):
            hydrated_document = await hydrate_ref_sources(document, session_id)
            from app.services.atlas_batch.preflight import run_preflight

            preflight_report = await asyncio.to_thread(run_preflight, spec, hydrated_document)
            preflight_dump = preflight_report.model_dump()
        else:
            preflight_unavailable = "会话无已提交的权威 MapSpec（committed spec 已不在）"

    from app.services.atlas_batch.qa_report import (
        QaReportExportError,
        build_qa_report,
        export_qa_report,
    )

    report = build_qa_report(
        job_id=int(record.id),
        parameters=params,
        summary=summary,
        preflight=preflight_dump,
        preflight_unavailable_reason=preflight_unavailable,
    )
    try:
        info = await asyncio.to_thread(
            export_qa_report,
            job_id=int(record.id),
            report=report,
            fmt=body.fmt,
            owner_id=user_id,
        )
    except QaReportExportError as ex:
        raise HTTPException(
            status_code=400 if ex.code == "atlas_qa_report_fmt_invalid" else 409,
            detail={"code": ex.code, "message": ex.message})

    # 血缘（ref:export 台账）+ artifacts 回填（generated_files atlas 适配器
    # 成员行投影源）——失败不阻断交付（index-map 端点同款纪律）。
    lineage_recorded = False
    if session_id:
        try:
            from app.services.export_lineage import record_export_lineage

            lineage_info = await record_export_lineage(
                session_id,
                filename=info["filename"],
                ext="." + info["filename"].rsplit(".", 1)[-1],
                user_id=user_id, db=db, owner_token=owner_token,
                title=str(report.get("atlas_title") or "")[:80],
                vector=(body.fmt == "pdf"),
                pages=int(info.get("pages") or 0),
            )
            lineage_recorded = bool(lineage_info and lineage_info.get("artifact_recorded"))
        except Exception as ex:  # noqa: BLE001 — 增值披露，不阻断交付
            logger.warning("[atlas-qa-report] lineage record failed job=%s: %s",
                           job_id, ex)
    try:
        from sqlalchemy import update

        from app.models.db_model import AnalysisTask

        artifacts = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
        new_summary = {
            **summary,
            "artifacts": {**artifacts, "qa_report": info["filename"]},
        }
        await db.execute(
            update(AnalysisTask)
            .where(AnalysisTask.id == int(record.id))
            .values(result_summary=new_summary)
        )
        await db.commit()
    except Exception as ex:  # noqa: BLE001 — 回填失败不阻断交付（文件已落盘）
        logger.warning("[atlas-qa-report] artifacts backfill failed job=%s: %s",
                       job_id, ex)

    return AtlasQaReportExportResponse(
        job_id=str(record.id),
        fmt=info["fmt"],
        filename=info["filename"],
        url=info["url"],
        qa_passed=report.get("qa", {}).get("passed"),
        preflight_ok=preflight_dump.get("ok") if preflight_dump else None,
        lineage_recorded=lineage_recorded,
    )


# ── v5（ADR-0338 WP3）：审批状态机（draft→review→approved→published）────


class AtlasApprovalView(BaseModel):
    """审批态投影（含审计时间线）。"""

    job_id: str
    approval_status: str = "draft"
    submitted_by: Optional[str] = None
    submitted_at: str = ""
    reviewed_by: Optional[str] = None
    reviewed_at: str = ""
    published_by: Optional[str] = None
    published_at: str = ""
    rejected_by: Optional[str] = None
    rejected_at: str = ""
    reject_reason: str = ""
    events: List[Dict[str, Any]] = Field(default_factory=list)


class AtlasApprovalResponse(BaseModel):
    success: bool = True
    approval: AtlasApprovalView


def _approval_view(row: Any, events: Any) -> AtlasApprovalView:
    return AtlasApprovalView(
        job_id=str(row.job_id),
        approval_status=str(row.approval_status or "draft"),
        submitted_by=row.submitted_by,
        submitted_at=str(row.submitted_at or ""),
        reviewed_by=row.reviewed_by,
        reviewed_at=str(row.reviewed_at or ""),
        published_by=row.published_by,
        published_at=str(row.published_at or ""),
        rejected_by=row.rejected_by,
        rejected_at=str(row.rejected_at or ""),
        reject_reason=str(row.reject_reason or ""),
        events=[
            {
                "action": str(e.action),
                "actor": e.actor,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "detail": str(e.detail or ""),
                "created_at": str(e.created_at or ""),
            }
            for e in events
        ],
    )


async def _approval_target(
    db: AsyncSession,
    sdb: Session,
    job_id: str,
    user: Optional[dict],
    owner_token: Optional[str],
) -> tuple[Any, Any, bool]:
    """job 归属解析（owner ∨ 授权成员；无关者 404 不泄露存在性）。

    双会话（ADR-0338 review D-2）：job 归属走 async 会话（get_for_owner
    同源），审批行读写走 sync 会话（approvals 服务为 sync Session 面）。

    ADR-0341 WP3：非属主经**审批角色授权**可达（job.project_id 上有
    任一授权行）；无授权非属主仍 404（不泄露存在性）。owner 判定 =
    creator_id 命中（get_for_owner 同源语义）。

    返回 (record, approval_row_or_None, is_owner)。"""
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    is_owner = False
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        # 归属证明成功（creator_id 或 owner_token 任一命中，_ownership_predicate
        # 同源）= v5 owner 语义恒真——review P1-2：creator_id 可为 NULL
        # （FK ondelete=SET NULL）而 token 证明仍有效，不得只认 creator。
        is_owner = True
    except JobNotFound:
        # 非属主但有授权行的项目成员可达（WP3 RBAC 面）。
        if owner_id:
            from app.services.workflow_runtime.approval_rbac import granted_roles

            record = DurableJobStore.get_sync(sdb, job_id)
            if record is not None and getattr(record, "project_id", None):
                if granted_roles(sdb, str(record.project_id), owner_id):
                    is_owner = False
                else:
                    raise HTTPException(
                        status_code=404, detail=f"Job {job_id} not found") from None
            else:
                raise HTTPException(
                    status_code=404, detail=f"Job {job_id} not found") from None
        else:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found") from None
    from app.services.atlas_batch.approvals import get_approval

    approval = get_approval(sdb, int(record.id))
    return record, approval, is_owner


def _ensure_approval_rbac(
    sdb: Session,
    record: Any,
    user: Optional[dict],
    is_owner: bool,
    action: str,
) -> None:
    """审批动作角色闸（ADR-0341 WP3）：owner 恒超集；非 owner 按授权行。

    非法角色动作 typed 403 ``approval_role_required``；job 无项目域时
    非属主已在 _approval_target 被 404 拦截（无授权面可判）。"""
    from app.services.workflow_runtime.approval_rbac import (
        ApprovalRbacError,
        ensure_approval_role,
    )

    project_id = str(getattr(record, "project_id", "") or "")
    user_id = (user or {}).get("user_id")         if (user or {}).get("user_id") not in (None, "anonymous") else None
    try:
        ensure_approval_role(sdb, project_id=project_id, user_id=user_id,
                             action=action, is_owner=is_owner)
    except ApprovalRbacError as exc:
        if exc.code == "approval_role_required":
            raise HTTPException(
                status_code=403,
                detail={"code": exc.code, "message": exc.detail}) from exc
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc


class AtlasApprovalActionRequest(BaseModel):
    """审批动作：驳回需 reason；发布可选 detail 备注。"""

    reason: str = Field(default="", max_length=2000)
    detail: str = Field(default="", max_length=2000)


@router.post("/{job_id}/approvals/submit", response_model=AtlasApprovalResponse, status_code=201)
async def submit_atlas_approval(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """提交评审（draft→review；actor = 提交者；事件入账）。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        submit_for_review,
    )

    record, approval, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "submit")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = submit_for_review(
            sdb, job_id=int(record.id), actor=str(actor),
            project_id=getattr(record, "project_id", None),
            session_id=getattr(record, "session_id", None),
            owner_token=getattr(record, "owner_token", None),
            detail="",
        )
    except AtlasApprovalError as ex:
        status = 409 if ex.code == "atlas_approval_invalid_transition" else 422
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.post("/{job_id}/approvals/approve", response_model=AtlasApprovalResponse)
async def approve_atlas_job(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """批准（review→approved；评审面 = 认证用户；事件入账）。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        approve as do_approve,
        list_events,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "approve")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_approve(sdb, job_id=int(record.id), actor=str(actor))
    except AtlasApprovalError as ex:
        status = 404 if ex.code == "atlas_approval_not_found" else (
            409 if ex.code == "atlas_approval_invalid_transition" else 422)
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.post("/{job_id}/approvals/reject", response_model=AtlasApprovalResponse)
async def reject_atlas_job(
    job_id: str,
    body: AtlasApprovalActionRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """驳回（review→draft；reason 入事件账与审批行）。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        reject as do_reject,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "reject")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_reject(sdb, job_id=int(record.id), actor=str(actor),
                             reason=body.reason)
    except AtlasApprovalError as ex:
        status = 404 if ex.code == "atlas_approval_not_found" else (
            409 if ex.code == "atlas_approval_invalid_transition" else 422)
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.post("/{job_id}/approvals/publish", response_model=AtlasApprovalResponse)
async def publish_atlas_job(
    job_id: str,
    body: AtlasApprovalActionRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """发布（approved→published；**门禁** = QA 1–8 全过；证据入事件账）。

    门禁失败 422 ``atlas_approval_publish_gate_failed``（列缺席门）；
    非法转移 409。"""
    from app.services.atlas_batch.approvals import (
        AtlasApprovalError,
        list_events,
        publish as do_publish,
    )

    record, _, is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    _ensure_approval_rbac(sdb, record, user, is_owner, "publish")
    actor = (user or {}).get("user_id") or ""
    try:
        approval = do_publish(
            sdb, job_id=int(record.id), actor=str(actor),
            result_summary=record.result_summary, detail=body.detail)
    except AtlasApprovalError as ex:
        status = 404 if ex.code == "atlas_approval_not_found" else (
            409 if ex.code == "atlas_approval_invalid_transition" else 422)
        raise HTTPException(
            status_code=status, detail={"code": ex.code, "message": ex.detail})
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


@router.get("/{job_id}/approvals", response_model=AtlasApprovalResponse)
async def get_atlas_approval(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasApprovalResponse:
    """审批态时间线（无审批行 = draft 空时间线诚实投影）。

    读面纯投影零写入（ADR-0338 review P2-3）：无审批行直接投影 draft
    空时间线，不惰性建行——建行只发生在首个写动作（submit）。"""
    from app.services.atlas_batch.approvals import list_events

    record, approval, _is_owner = await _approval_target(db, sdb, job_id, user, owner_token)
    if approval is None:
        return AtlasApprovalResponse(
            approval=AtlasApprovalView(
                job_id=str(record.id), approval_status="draft", events=[]))
    return AtlasApprovalResponse(
        approval=_approval_view(approval, list_events(sdb, approval.id)))


# ── v5（ADR-0338 WP4）：QA 报告对比 ─────────────────────────────────────


class AtlasQaReportDiffResponse(BaseModel):
    """两版 QA 报告差异（门结果 / 预检 / 图幅集合三维）。"""

    success: bool = True
    diff: Dict[str, Any] = Field(default_factory=dict)


@router.get("/{job_id}/qa-report-diff", response_model=AtlasQaReportDiffResponse)
async def diff_atlas_qa_reports(
    job_id: str,
    peer_job_id: str,
    db: AsyncSession = Depends(get_async_db),
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> AtlasQaReportDiffResponse:
    """两版图集 QA 报告 diff（ADR-0338 WP4，纯函数投影）。

    双侧属主 404；自比 422；任一侧无 QA 落账 409（与 plan-diff 同纪律）。
    """
    if peer_job_id == job_id:
        raise HTTPException(
            status_code=422,
            detail={"code": "atlas_qa_diff_same_job",
                    "message": "peer_job_id 不能与 job_id 相同（自比无差异语义）"})
    user = user or {}
    owner_id = user.get("user_id") if user.get("user_id") not in (None, "anonymous") else None
    try:
        record_a = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=owner_token)
        record_b = await DurableJobStore.get_for_owner(
            db, peer_job_id, owner_id=owner_id, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    from app.services.atlas_batch.qa_report import build_qa_report

    def _report(record: Any) -> Dict[str, Any]:
        summary = record.result_summary if isinstance(record.result_summary, dict) else {}
        if not isinstance(summary.get("qa"), dict):
            raise HTTPException(
                status_code=409,
                detail={"code": "ATLAS_JOB_NOT_COMPLETED",
                        "message": f"Job {record.id} 尚无 QA 结果（仅已完成图册可对比）"})
        return build_qa_report(
            job_id=int(record.id),
            parameters=record.parameters,
            summary=summary,
            preflight=None,
            preflight_unavailable_reason="qa-report-diff 不重跑预检（用落账门证据）",
        )

    from app.services.atlas_batch.qa_report_diff import qa_report_diff

    diff = qa_report_diff(_report(record_a), _report(record_b))
    return AtlasQaReportDiffResponse(diff=diff.model_dump())
