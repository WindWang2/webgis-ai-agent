"""Yearbook REST API —— 年鉴与本地制图工作台（ADR-0340；owner-scoped）。

- ``GET  /api/v1/yearbook/indicators``：指标目录（双数据集指标 + 年份范围
  + 单位；q 过滤）。
- ``GET  /api/v1/yearbook/query``：批量查询（复用 local_yearbook 查询面；
  空过滤按既有语义 typed 400 拒绝）。
- ``GET  /api/v1/yearbook/regions``：地区目录搜索。
- ``POST /api/v1/yearbook/batch``：多地区 × 多指标 × 模板批量出图（durable
  job，幂等键 = 规范化 spec；重复提交复用同一 job 行）。
- ``GET  /api/v1/yearbook/batch/{job_id}``：状态与结果（每图产物引用 +
  QA 结果 + 审批态投影；属主判定与 /tasks/jobs 同款，非属主 404）。
- ``POST /api/v1/yearbook/batch/{job_id}/publish``：发布版本指针（双门禁
  = 审批 published + 年鉴 QA 全过；WP5）。
- ``GET  /api/v1/yearbook/publications/{publication_id}``：版本详情 +
  审计事件时间线。
- ``POST /api/v1/yearbook/publications/{publication_id}/rollback``：回滚
  到上一发布版本（revert 建新版本行；无上一版 typed 409；WP6）。

安全：全部端点 ``Depends(get_current_user)``（auth-enforcing）；job 面
归属用 ``DurableJobStore.get_for_owner``（不成立一律 404 不泄露存在性）；
typed 400 走 ``detail={"code","message"}``。审批四动作不在此重复建面 ——
直接复用 ``/atlas/jobs/{job_id}/approvals/*``（ADR-0338 既有流）。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_async_db, get_db
from app.services.jobs.store import DurableJobStore, JobNotFound

if TYPE_CHECKING:
    from app.models.yearbook_publication import YearbookPublication

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/yearbook", tags=["年鉴工作台"])


# ── 响应模型 ─────────────────────────────────────────────────────────────


class YearbookIndicator(BaseModel):
    """指标目录条目（名称即查询 key；unit 仅乡镇卷声明）。"""

    name: str
    unit: str = ""
    dataset: str


class YearbookEventView(BaseModel):
    """发布审计事件投影（approval 事件与发布事件同形字段）。"""

    id: int
    product_id: str
    publication_id: object = None
    action: str
    actor: str = ""
    from_version: object = None
    to_version: object = None
    detail: object = None
    created_at: str = ""


class YearbookDatasetCatalog(BaseModel):
    """指标目录单数据集（动态词表来自 yearbook_catalog）。"""

    dataset: str
    label: str
    years: List[int] = Field(default_factory=list)
    rows: Optional[int] = None
    indicators: List[YearbookIndicator] = Field(default_factory=list)


class YearbookBatchPlanView(BaseModel):
    """批量出图提交回执的 plan 摘要。"""

    map_count: int = 0
    template: str = ""
    regions: int = 0
    indicators: int = 0
    year: Optional[int] = None
    region_level: str = ""


class YearbookJobView(BaseModel):
    """durable job 状态投影（progress 由任务体上报，int/float/None）。"""

    job_id: str
    status: str
    task_type: str
    display_name: object = None
    progress: object = None
    created_at: str = ""
    completed_at: str = ""


class YearbookApprovalView(BaseModel):
    """审批态投影（events 与发布事件同形）。"""

    approval_status: str = ""
    events: List[YearbookEventView] = Field(default_factory=list)


class YearbookPublicationSummary(BaseModel):
    """版本族单行摘要（状态列表用）。"""

    id: str
    version: int
    is_current: bool
    title: str = ""
    status: str = ""
    rollback_of: object = None
    published_at: str = ""


class YearbookPublicationDetailView(BaseModel):
    """发布版本详情（冻结快照 + 审计事件时间线；领域表 String(36) PK）。"""

    id: str
    product_id: str
    version: int
    is_current: bool
    batch_job_id: Optional[int] = None
    title: str = ""
    status: str = ""
    snapshot: object = None
    rollback_of: object = None
    published_by: object = None
    published_at: str = ""
    created_at: str = ""
    events: List[YearbookEventView] = Field(default_factory=list)


class YearbookIndicatorsResponse(BaseModel):
    available: bool
    datasets: List[YearbookDatasetCatalog] = Field(default_factory=list)
    total: int = 0
    q: str = ""
    note: str = ""
    error: str = ""
    correction_hint: str = ""


class YearbookQueryResponse(BaseModel):
    dataset: str
    count: int = 0
    rows: List[Dict[str, object]] = Field(default_factory=list)
    truncated: bool = False
    note: str = ""


class YearbookRegionsResponse(BaseModel):
    available: bool
    dataset: str
    count: int = 0
    regions: List[Dict[str, object]] = Field(default_factory=list)
    truncated: bool = False
    error: str = ""


class YearbookBatchSubmitResponse(BaseModel):
    success: bool = True
    job_id: str
    status: str
    idempotent_reuse: bool = False
    plan: YearbookBatchPlanView = Field(default_factory=YearbookBatchPlanView)
    message: str = ""
    poll_url: str = ""


class YearbookBatchStatusResponse(BaseModel):
    job: YearbookJobView
    result: Optional[Dict[str, object]] = None
    approval: YearbookApprovalView = Field(default_factory=YearbookApprovalView)
    publications: List[YearbookPublicationSummary] = Field(default_factory=list)
    poll_url: str = ""
    cancel_url: str = ""


class YearbookPublishRequest(BaseModel):
    """发布请求（标题可选；审批流本身走 /atlas/jobs/{id}/approvals/*）。"""

    title: str = Field(default="", max_length=300)
    detail: str = Field(default="", max_length=2000)


class YearbookPublicationView(BaseModel):
    publication: YearbookPublicationDetailView
    events: List[YearbookEventView] = Field(default_factory=list)


class YearbookRollbackRequest(BaseModel):
    detail: str = Field(default="", max_length=2000)


# ── 内部 helper ──────────────────────────────────────────────────────────


def _owner_id(user: Optional[dict]) -> Optional[str]:
    user = user or {}
    uid = user.get("user_id")
    return uid if uid not in (None, "anonymous") else None


def _typed_400(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": message})


def _publication_view(
    row: "YearbookPublication", events: Sequence[Any],
) -> YearbookPublicationDetailView:
    return YearbookPublicationDetailView(
        id=row.id,
        product_id=row.product_id,
        version=row.version,
        is_current=bool(row.is_current),
        batch_job_id=row.batch_job_id,
        title=row.title,
        status=row.status,
        snapshot=row.snapshot,
        rollback_of=row.rollback_of,
        published_by=row.published_by,
        published_at=str(row.published_at or ""),
        created_at=str(row.created_at or ""),
        events=[_event_view(e) for e in events],
    )


def _event_view(e: Any) -> YearbookEventView:
    return YearbookEventView(
        id=e.id,
        product_id=e.product_id,
        publication_id=e.publication_id,
        action=e.action,
        actor=e.actor,
        from_version=e.from_version,
        to_version=e.to_version,
        detail=e.detail,
        created_at=str(e.created_at or ""),
    )


# ── WP1：目录 / 查询 / 地区 ──────────────────────────────────────────────


@router.get("/indicators", response_model=YearbookIndicatorsResponse)
async def list_yearbook_indicators(
    q: str = Query("", max_length=120, description="指标名过滤（大小写不敏感子串）"),
    user: dict = Depends(get_current_user),
) -> YearbookIndicatorsResponse:
    """指标目录（乡镇卷 15 指标内置词表 + 县域面板动态词表 + 年份范围）。"""
    from app.services.local_yearbook import (
        INDICATOR_UNITS,
        yearbook_catalog,
    )

    catalog = yearbook_catalog()
    needle = q.strip().lower()
    datasets: List[Dict[str, object]] = []
    if catalog.get("available"):
        datasets.append({
            "dataset": "township",
            "label": "乡镇卷（乡镇级年鉴指标）",
            "years": catalog.get("township_years") or [],
            "rows": catalog.get("township_rows"),
            "indicators": [
                {"name": name, "unit": unit, "dataset": "township"}
                for name, unit in INDICATOR_UNITS.items()
                if not needle or needle in name.lower()
            ],
        })
        datasets.append({
            "dataset": "county_panel",
            "label": "县域面板（县级年度指标）",
            "years": catalog.get("panel_years") or [],
            "rows": catalog.get("panel_rows"),
            "indicators": [
                {"name": name, "unit": "", "dataset": "county_panel"}
                for name in (catalog.get("panel_indicators") or [])
                if not needle or needle in str(name).lower()
            ],
        })
    total = sum(len(d["indicators"]) for d in datasets)
    return YearbookIndicatorsResponse(
        available=bool(catalog.get("available")),
        datasets=datasets,
        total=total,
        q=q.strip(),
        note=str(catalog.get("note") or ""),
        error=str(catalog.get("error") or ""),
        correction_hint=str(catalog.get("correction_hint") or ""),
    )


@router.get("/query", response_model=YearbookQueryResponse)
async def query_yearbook(
    dataset: str = Query("county_panel", description="county_panel|township"),
    region: str = Query("", max_length=64, description="行政区名或 adcode"),
    name: str = Query("", max_length=64, description="区域名模糊过滤"),
    year: Optional[int] = Query(None, description="单年（panel: year_from=year_to；township: pub_year）"),
    year_from: Optional[int] = Query(None),
    year_to: Optional[int] = Query(None),
    indicators: str = Query("", max_length=2000, description="逗号分隔指标名"),
    limit: int = Query(200, ge=1, le=2000),
    user: dict = Depends(get_current_user),
) -> YearbookQueryResponse:
    """批量查询（空过滤按既有语义 typed 400：region/name/year 至少其一）。"""
    from app.services.local_yearbook import query_county_panel, query_township

    ds = dataset.strip().lower()
    if ds not in ("county_panel", "township"):
        raise _typed_400(
            "yearbook_dataset_invalid", f"dataset {dataset!r} 词表外（county_panel|township）")
    indicator_list = [i.strip() for i in indicators.split(",") if i.strip()]
    region_s = region.strip()
    is_code = region_s.isdigit()
    has_filter = bool(region_s or name.strip() or year is not None
                      or year_from is not None or year_to is not None)
    if not has_filter:
        raise _typed_400(
            "yearbook_query_filter_required",
            "region、name、year 至少提供一个（拒绝全表扫描）")
    adcode = region_s if is_code else ""
    name_s = name.strip()

    def _panel(adcode_: str, name_: str, province_: str,
               city_: str) -> Dict[str, object]:
        return query_county_panel(
            name=name_,
            adcode=adcode_,
            province=province_,
            city=city_,
            year_from=year if year is not None else year_from,
            year_to=year if year is not None else year_to,
            indicators=indicator_list or None,
            limit=limit,
        )

    if ds == "county_panel":
        # 非数字 region：city 语义优先（市名下钻县级面板），0 命中回退
        # province（省名下钻）—— 与工具面 region_level 双档同语义。
        result = _panel(adcode, name_s, "", region_s if not is_code else "")
        if region_s and not is_code and not int(result.get("count") or 0):
            result = _panel(adcode, name_s, region_s, "")
    else:
        result = query_township(
            name=name_s or (region_s if not is_code else ""),
            district_adcode=adcode,
            pub_year=year,
            indicators=indicator_list or None,
            limit=limit,
        )
    if isinstance(result, dict) and result.get("error"):
        raise _typed_400("yearbook_query_failed", str(result["error"]))
    return YearbookQueryResponse(
        dataset=str(result.get("dataset") or ds),
        count=int(result.get("count") or 0),
        rows=list(result.get("rows") or []),
        truncated=bool(result.get("truncated")),
        note=str(result.get("note") or ""),
    )


@router.get("/regions", response_model=YearbookRegionsResponse)
async def search_yearbook_regions(
    q: str = Query("", max_length=64, description="地区名/adcode 前缀（空 = 全量目录）"),
    dataset: str = Query("county_panel", description="county_panel|township"),
    limit: int = Query(50, ge=1, le=500),
    user: dict = Depends(get_current_user),
) -> YearbookRegionsResponse:
    """地区目录搜索（DISTINCT 去重 + adcode 序；库未生成诚实降级）。"""
    from app.services.local_yearbook import search_regions

    result = search_regions(q.strip(), dataset=dataset.strip().lower(), limit=limit)
    return YearbookRegionsResponse(
        available=bool(result.get("available")),
        dataset=str(result.get("dataset") or dataset),
        count=int(result.get("count") or 0),
        regions=list(result.get("regions") or []),
        truncated=bool(result.get("truncated")),
        error=str(result.get("error") or ""),
    )


# ── WP3：批量出图 ────────────────────────────────────────────────────────


class YearbookBatchRequest(BaseModel):
    """批量出图提交（regions × indicators × 模板；有界帽在服务层）。"""

    regions: List[str] = Field(min_length=1, max_length=50)
    indicators: List[str] = Field(min_length=1, max_length=20)
    template: str = Field(max_length=32)
    year: Optional[int] = None
    region_level: str = Field(default="province", max_length=16)
    title: str = Field(default="", max_length=300)


@router.post("/batch", response_model=YearbookBatchSubmitResponse, status_code=201)
async def submit_yearbook_batch_route(
    body: YearbookBatchRequest,
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> YearbookBatchSubmitResponse:
    """批量出图提交（durable job；幂等键 = 规范化 spec，双击/重连复用）。"""
    from app.services.local_cartography.batch import (
        YearbookBatchError,
        normalize_batch_request,
        submit_yearbook_batch,
    )

    actor = _owner_id(user)
    if actor is None:
        raise HTTPException(
            status_code=401,
            detail={"code": "yearbook_owner_required",
                    "message": "批量出图需要已认证用户"})
    try:
        spec = normalize_batch_request(body.model_dump())
        # 归属经 JobOrigin 上下文注入（submit_durable_job 消费 → creator_id/
        # owner_token 列）：同款纪律照 atlas 提交面 —— REST 提交的 job 才能
        # 被同一 user 的 /yearbook/batch/{id} 读到（get_for_owner 二元组）。
        from app.services.jobs.context import JobOrigin, use_origin

        origin = JobOrigin(session_id=None, owner_id=actor,
                           owner_token=owner_token)
        with use_origin(origin):
            result = submit_yearbook_batch(spec)
    except YearbookBatchError as ex:
        raise _typed_400(ex.code, ex.detail or ex.code) from ex
    return YearbookBatchSubmitResponse(
        success=True,
        job_id=str(result.get("job_id") or ""),
        status=str(result.get("status") or ""),
        idempotent_reuse=bool(result.get("idempotent_reuse")),
        plan={
            "map_count": len(spec["items"]),
            "template": spec["template"],
            "regions": len(spec["regions"]),
            "indicators": len(spec["indicators"]),
            "year": spec.get("year"),
            "region_level": spec["region_level"],
        },
        message=str(result.get("message") or ""),
        poll_url=f"/api/v1/yearbook/batch/{result.get('job_id')}",
    )


@router.get("/batch/{job_id}", response_model=YearbookBatchStatusResponse)
async def get_yearbook_batch(
    job_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> YearbookBatchStatusResponse:
    """批量出图状态与结果（每图产物引用 + QA + 审批态投影 + 版本族）。"""
    from app.services.atlas_batch.approvals import get_approval, list_events
    from sqlalchemy import select as _select

    from app.models.yearbook_publication import YearbookPublication

    actor = _owner_id(user)
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=actor, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="任务不存在") from None
    if record.task_type != "yearbook_batch":
        raise HTTPException(
            status_code=409,
            detail={"code": "yearbook_job_kind_mismatch",
                    "message": f"任务 {job_id} 类型 {record.task_type!r} 非年鉴批量出图"})
    result = record.result_summary if isinstance(record.result_summary, dict) else {}
    job_view = {
        "job_id": str(record.id),
        "status": record.status,
        "task_type": record.task_type,
        "display_name": record.display_name,
        "progress": record.progress,
        "created_at": str(record.created_at or ""),
        "completed_at": str(record.completed_at or ""),
    }
    approval_row = get_approval(sdb, int(record.id))
    approval = (
        {"approval_status": approval_row.approval_status,
         "events": [_event_view(e) for e in list_events(sdb, approval_row.id)]}
        if approval_row is not None
        else {"approval_status": "draft", "events": []}
    )
    publication_rows = list(sdb.execute(
        _select(YearbookPublication)
        .where(YearbookPublication.product_id == f"yb-{record.id}")
        .order_by(YearbookPublication.version.asc())
    ).scalars().all())
    publications = [{
        "id": r.id,
        "version": r.version,
        "is_current": bool(r.is_current),
        "title": r.title,
        "status": r.status,
        "rollback_of": r.rollback_of,
        "published_at": str(r.published_at or ""),
    } for r in publication_rows]
    return YearbookBatchStatusResponse(
        job=job_view,
        result=result or None,
        approval=approval,
        publications=publications,
        poll_url=f"/api/v1/tasks/jobs/{record.id}",
        cancel_url=f"/api/v1/tasks/jobs/{record.id}/cancel",
    )


# ── WP5：发布（双门禁）────────────────────────────────────────────────────


@router.post("/batch/{job_id}/publish", response_model=YearbookPublicationView, status_code=201)
async def publish_yearbook_batch(
    job_id: str,
    body: YearbookPublishRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> YearbookPublicationView:
    """发布版本指针（**双门禁**：审批 published + 年鉴 QA 全过；WP5）。"""
    from app.services.atlas_batch.approvals import get_approval
    from app.services.local_cartography.publications import (
        YearbookPublicationError,
        list_events,
        publish_from_batch,
    )

    actor = _owner_id(user)
    try:
        record = await DurableJobStore.get_for_owner(
            db, job_id, owner_id=actor, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="任务不存在") from None
    if record.task_type != "yearbook_batch":
        raise HTTPException(
            status_code=409,
            detail={"code": "yearbook_job_kind_mismatch",
                    "message": f"任务 {job_id} 类型 {record.task_type!r} 非年鉴批量出图"})
    approval = get_approval(sdb, int(record.id))
    try:
        row, event = publish_from_batch(
            sdb,
            job_id=int(record.id),
            result_summary=record.result_summary,
            actor=str(actor),
            approval_status=(approval.approval_status if approval else "draft"),
            project_id=getattr(record, "project_id", None),
            session_id=getattr(record, "session_id", None),
            owner_token=getattr(record, "owner_token", None),
            title=body.title,
            detail=body.detail,
        )
    except YearbookPublicationError as ex:
        status = 409 if ex.code in (
            "yearbook_publish_not_approved",
            "yearbook_publication_version_conflict",
        ) else 422
        raise HTTPException(
            status_code=status,
            detail={"code": ex.code, "message": ex.detail}) from ex
    return YearbookPublicationView(
        publication=_publication_view(row, list_events(sdb, product_id=row.product_id)),
    )


# ── WP6：发布版本查询与回滚 ──────────────────────────────────────────────


async def _publication_for_owner(
    db: AsyncSession, sdb: Session, publication_id: str,
    user: dict, owner_token: Optional[str],
) -> "YearbookPublication":
    """版本行 + 归属验证（经源 batch job 的 owner 三元组；404 不泄露）。"""
    from app.services.local_cartography.publications import get_publication

    row = get_publication(sdb, publication_id)
    if row is None or row.batch_job_id is None:
        raise HTTPException(status_code=404, detail="发布版本不存在")
    actor = _owner_id(user)
    try:
        await DurableJobStore.get_for_owner(
            db, row.batch_job_id, owner_id=actor, owner_token=owner_token)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="发布版本不存在") from None
    return row


@router.get("/publications/{publication_id}", response_model=YearbookPublicationView)
async def get_yearbook_publication(
    publication_id: str,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> YearbookPublicationView:
    """发布版本详情 + 审计事件时间线（经源 job 归属验证）。"""
    from app.services.local_cartography.publications import list_events

    row = await _publication_for_owner(
        db, sdb, publication_id, user, owner_token)
    return YearbookPublicationView(
        publication=_publication_view(row, list_events(sdb, product_id=row.product_id)),
    )


@router.post("/publications/{publication_id}/rollback", response_model=YearbookPublicationView, status_code=201)
async def rollback_yearbook_publication(
    publication_id: str,
    body: YearbookRollbackRequest,
    db: AsyncSession = Depends(get_async_db),
    sdb: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> YearbookPublicationView:
    """回滚到上一发布版本（revert 建新版本行；审计入账；无上一版 409）。"""
    from app.services.local_cartography.publications import (
        YearbookPublicationError,
        list_events,
        rollback_publication,
    )

    row = await _publication_for_owner(
        db, sdb, publication_id, user, owner_token)
    actor = _owner_id(user)
    try:
        new_row, event = rollback_publication(
            sdb, publication_id=row.id, actor=str(actor), detail=body.detail)
    except YearbookPublicationError as ex:
        status = 404 if ex.code == "yearbook_publication_not_found" else (
            409 if ex.code in ("yearbook_rollback_not_current",
                               "yearbook_rollback_no_previous",
                               "yearbook_publication_version_conflict") else 422)
        raise HTTPException(
            status_code=status,
            detail={"code": ex.code, "message": ex.detail}) from ex
    return YearbookPublicationView(
        publication=_publication_view(new_row, list_events(sdb, product_id=new_row.product_id)),
    )
