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

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, get_current_user_optional, get_owner_token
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
    """保存模板：policy 投影（词表同提交请求块 + 提交级预设）+ 参数 schema。"""

    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    policy: Dict[str, Any] = Field(default_factory=dict)
    param_schema: Optional[Dict[str, Any]] = None


class AtlasTemplateView(BaseModel):
    id: str
    name: str
    description: str = ""
    policy: Dict[str, Any] = Field(default_factory=dict)
    param_schema: Optional[Dict[str, Any]] = None
    created_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class AtlasTemplateMutationResponse(BaseModel):
    success: bool = True
    template: AtlasTemplateView


class AtlasTemplateListResponse(BaseModel):
    success: bool = True
    templates: List[AtlasTemplateView] = Field(default_factory=list)


class AtlasTemplateApplyRequest(BaseModel):
    """从模板产出计划草稿（不建 job）：参数校验 → 标记替换 → dry-run。"""

    session_id: str = Field(min_length=1, max_length=255)
    param_values: Dict[str, Any] = Field(default_factory=dict)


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
    try:
        row = save_template(
            db,
            name=body.name,
            policy=body.policy,
            description=body.description,
            param_schema=body.param_schema,
            user_id=user_id,
            owner_token=token,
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
    """删除模板（非属主 404）。"""
    from app.services.atlas_batch.atlas_templates import delete_template, get_template

    user_id, token = _template_owner(user, owner_token)
    row = get_template(db, template_id, user_id=user_id, owner_token=token)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Template {template_id} not found")
    view = _template_view(row)
    delete_template(db, row)
    return AtlasTemplateMutationResponse(template=view)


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
    row = (
        (await db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.id == template_id,
                owner_predicate(uid, owner_token),
            )
        )).scalars().one_or_none()
    )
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
