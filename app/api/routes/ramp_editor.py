"""色带与分级编辑器路由（ADR-0346 WP3）—— 分级计算 / 色带校验 /
预览 / 样式模板。

全部端点认证强制（``get_current_user``——本文件零 PUBLIC_MUTATING
新增）；预览为**零突变**面：候选 MapSpec 文档只进既有解析 + SVG 编译
链（``compile_mapspec_to_svg_detailed``），产物写 exports 目录（与导出
面同一持久化纪律），不触会话存储。模板面归属守卫：同 project_id 或同
owner_token 可见；写面记录创建者。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_db
from app.models.ramp_editor import CartographyRampTemplate
from app.schemas.ramp_editor_schema import (
    ClassifyRequest,
    ClassifyResponse,
    ClassificationResultModel,
    PreviewRequest,
    RampEditorPreviewResponse,
    RampCatalogResponse,
    RampTemplateCreateRequest,
    RampTemplateCreateResponse,
    RampTemplateListResponse,
    RampTemplateModel,
    RampValidationModel,
    ValidateRequest,
    ValidateResponse,
)
from app.services.cartography_ramp_editor.classify import (
    ClassificationError,
    compute_classification,
)
from app.services.cartography_ramp_editor.ramps import (
    RampValidationError,
    catalog as ramp_catalog,
    resolve_class_colors,
    validate_ramp,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cartography/ramp-editor", tags=["Ramp Editor"])


def _principal(user: Optional[dict]) -> str:
    return str((user or {}).get("user_id") or "anonymous")


def _to_validation_model(validation: Dict[str, Any]) -> RampValidationModel:
    """服务校验面 dict → 响应模型（errors/warnings 同形状投影）。"""
    from app.schemas.ramp_editor_schema import RampIssueModel

    return RampValidationModel(
        valid=bool(validation["valid"]),
        source=str(validation["source"]),
        palette=validation.get("palette"),
        kind=str(validation.get("kind") or "sequential"),
        colorblind_safe=bool(validation.get("colorblind_safe")),
        class_count=int(validation.get("class_count") or 0),
        colors=[str(c) for c in validation.get("colors") or []],
        interpolation=str(validation.get("interpolation") or "none"),
        errors=[RampIssueModel(**{k: v for k, v in e.items()
                                  if k in ("code", "message", "index", "min_delta_e")})
                for e in validation.get("errors") or []],
        warnings=[RampIssueModel(**{k: v for k, v in w.items()
                                    if k in ("code", "message", "index", "min_delta_e")})
                  for w in validation.get("warnings") or []],
    )


# ── 分类 / 校验 / 目录（纯计算面）────────────────────────────────────


@router.post("/classify", response_model=ClassifyResponse)
def classify_values_endpoint(
    req: ClassifyRequest,
    _user: dict = Depends(get_current_user),
) -> ClassifyResponse:
    """分级计算（ADR-0346 WP1）：五方法，breaks + 各级计数 + 空级披露。

    确定性：同输入两次调用输出逐项相等（自然断点/标准差去重时以
    ``k_effective`` 如实披露）。typed 422：``classify_*`` 词表。"""
    try:
        result = compute_classification(
            req.values, method=req.method, k=req.k,
            manual_breaks=req.manual_breaks)
    except ClassificationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    return ClassifyResponse(result=ClassificationResultModel(**result))


@router.post("/validate", response_model=ValidateResponse)
def validate_ramp_endpoint(
    req: ValidateRequest,
    _user: dict = Depends(get_current_user),
) -> ValidateResponse:
    """色带校验（ADR-0346 WP2）：目录名存在性 / 自定义格式与数量 /
    可辨性告警（不阻断）。``valid=false`` 走 200 校验面（错误列表
    一等响应体，前端逐条定位）；结构性请求错误 pydantic 422。"""
    try:
        validation = validate_ramp(
            palette=req.palette, custom_colors=req.custom_colors,
            k=req.k, breaks=req.breaks)
    except RampValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    return ValidateResponse(validation=_to_validation_model(validation))


@router.get("/catalog", response_model=RampCatalogResponse)
def ramp_catalog_endpoint(
    _user: dict = Depends(get_current_user),
) -> RampCatalogResponse:
    """内置色带目录（只读权威投影：COLOR_PALETTES + PALETTE_KINDS）。"""
    return RampCatalogResponse(catalog=ramp_catalog())


# ── 预览（零突变）────────────────────────────────────────────────────


@router.post("/preview", response_model=RampEditorPreviewResponse)
async def preview_ramp_endpoint(
    req: PreviewRequest,
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> RampEditorPreviewResponse:
    """预览（ADR-0346 WP3）：图例投影 + 可选候选 MapSpec 编译产物引用。

    - 图例投影 = ``build_graduated_spec_from_breaks``（既有权威写回
      形状，method=manual 口径）；
    - ``mapspec`` 候选文档在场 → ``parse_mapspec`` 校验 →
      ``compile_mapspec_to_svg_detailed`` 编译 → exports 落盘（零会话
      突变）；编译器缺席/失败 = typed 披露不伪装（``preview_unavailable``）。
    """
    try:
        validation = validate_ramp(
            palette=req.palette, custom_colors=req.custom_colors,
            breaks=req.breaks)
    except RampValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    colors = resolve_class_colors(
        palette=req.palette, custom_colors=req.custom_colors,
        k=len(req.breaks) - 1)
    from app.lib.cartography.thematic_spec import (
        build_graduated_spec_from_breaks,
    )

    legend_spec = build_graduated_spec_from_breaks(
        req.field, [float(b) for b in req.breaks],
        req.palette or "YlOrRd", class_colors=colors or None,
        method="manual",
        why="ramp-editor preview（零突变候选预览）") or {}
    preview_info: Dict[str, Any] = {
        "compiled": False, "zero_mutation": True,
        "disclosures": ["candidate_mapspec_absent"],
    }
    if not validation["valid"]:
        # 校验失败不编译（诚实面：errors 已在响应体）。
        return RampEditorPreviewResponse(
            legend_spec={}, colors=[],
            validation=_to_validation_model(validation),
            preview={**preview_info,
                     "disclosures": [*preview_info["disclosures"],
                                     "validation_failed"]})
    if isinstance(req.mapspec, dict) and req.mapspec:
        from app.lib.cartography.mapspec_schema import parse_mapspec
        from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed

        try:
            parsed_ms = await asyncio.to_thread(parse_mapspec, req.mapspec)
        except Exception:  # noqa: BLE001 — 解析失败不进入编译
            preview_info["disclosures"].append("mapspec_invalid")
            return RampEditorPreviewResponse(
                legend_spec=legend_spec, colors=[str(c) for c in colors],
                validation=_to_validation_model(validation),
                preview=preview_info)
        if not getattr(parsed_ms, "valid", True):
            preview_info["disclosures"].append("mapspec_invalid")
            return RampEditorPreviewResponse(
                legend_spec=legend_spec, colors=[str(c) for c in colors],
                validation=_to_validation_model(validation),
                preview=preview_info)

        try:
            compilation = await asyncio.to_thread(
                compile_mapspec_to_svg_detailed, parsed_ms.document,
                96, int(req.width), int(req.height), 24,
                None, None, True, None, None, None, None, None, "", None, None)
            svg_text = getattr(compilation, "svg", "") or ""
            diags = list(getattr(compilation, "diagnostics", None) or [])
            degraded_codes = [
                str(d.get("code") or "render_degraded")
                for d in diags
                if isinstance(d, dict) and (
                    d.get("severity") == "error" or d.get("code") == "layer_render_failed")
            ]
            if getattr(compilation, "timed_out", False):
                degraded_codes.append("export_timeout_partial")
            root_tag = svg_text.split(">", 1)[0] if svg_text else ""
            if 'data-export-degraded="true"' in root_tag and not degraded_codes:
                degraded_codes.append("export_degraded")
            if svg_text and degraded_codes:
                # 单层异常/超时导致缺层或降级产物：拒绝判为 compiled=True 完整预览
                preview_info["disclosures"] = [
                    *preview_info["disclosures"],
                    "layer_render_degraded",
                    *[f"diagnostic:{c}" for c in dict.fromkeys(degraded_codes)][:8],
                ]
            elif svg_text:
                from app.services import export_storage

                filename = f"ramp-preview-{uuid.uuid4().hex[:12]}.svg"
                await asyncio.to_thread(
                    export_storage.persist_export_file,
                    filename, svg_text.encode("utf-8"), ".svg")
                principal = _principal(user) or owner_token or "anonymous"
                preview_info.update({
                    "compiled": True,
                    "filename": filename,
                    "url": export_storage.export_download_url(
                        filename, principal),
                    "disclosures": [],
                })
            else:
                preview_info["disclosures"].append("empty_compilation")
        except Exception as exc:  # noqa: BLE001 — 编译不可用诚实披露
            logger.warning("[ramp-editor] preview compile failed: %s", exc)
            preview_info["disclosures"].append("preview_unavailable")
    return RampEditorPreviewResponse(
        legend_spec=legend_spec, colors=[str(c) for c in colors],
        validation=_to_validation_model(validation),
        preview=preview_info)


# ── 模板（归属守卫）──────────────────────────────────────────────────


def _template_view(row: CartographyRampTemplate) -> RampTemplateModel:
    return RampTemplateModel(
        id=str(row.id),
        name=str(row.name),
        method=str(row.method),
        class_count=int(row.class_count),
        palette_name=row.palette_name,
        custom_colors=list(row.custom_colors or []) or None,
        breaks=[float(b) for b in (row.breaks or [])],
        created_by=row.created_by,
        created_at=str(row.created_at or ""),
        updated_at=str(row.updated_at or ""),
    )


def _owned_templates(
    db: Session,
    user: Optional[dict],
    owner_token: Optional[str],
) -> List[CartographyRampTemplate]:
    """归属守卫：同 project 域或同 owner_token 域（至少一域命中）。"""
    user_id = (user or {}).get("user_id")
    if user_id not in (None, "anonymous"):
        user_id = str(user_id)
    else:
        user_id = None
    predicates = []
    if owner_token:
        predicates.append(CartographyRampTemplate.owner_token == str(owner_token))
    if user_id:
        predicates.append(CartographyRampTemplate.created_by == user_id)
    if not predicates:
        return []
    return list(db.execute(
        select(CartographyRampTemplate)
        .where(or_(*predicates))
        .order_by(CartographyRampTemplate.created_at.desc())
        .limit(200)
    ).scalars().all())


@router.get("/templates", response_model=RampTemplateListResponse)
def list_ramp_templates(
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> RampTemplateListResponse:
    """模板清单（归属守卫：本人创建或同 owner_token；project 域读面）。"""
    rows = _owned_templates(db, user, owner_token)
    return RampTemplateListResponse(
        templates=[_template_view(r) for r in rows])


@router.post("/templates", response_model=RampTemplateCreateResponse,
             status_code=201)
def create_ramp_template(
    req: RampTemplateCreateRequest,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> RampTemplateCreateResponse:
    """保存模板（ADR-0346 WP3）：色带 + 分级方法 + breaks 一组一模板。

    写前校验（WP2 同源）：breaks 严格递增 + 条数 = 分级数 + 1；色带
    词表/格式校验失败 typed 422（不落半非法模板）。"""
    from app.lib.cartography.thematic_spec import (
        build_graduated_spec_from_breaks,
    )

    try:
        validation = validate_ramp(
            palette=req.palette, custom_colors=req.custom_colors,
            breaks=req.breaks)
    except RampValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.detail}) from exc
    if not validation["valid"]:
        raise HTTPException(
            status_code=422,
            detail={"code": "ramp_template_validation_failed",
                    "message": "; ".join(
                        e["code"] for e in validation["errors"][:4])})
    if any(b <= a for a, b in zip(req.breaks, req.breaks[1:])):
        raise HTTPException(
            status_code=422,
            detail={"code": "classify_breaks_not_ascending",
                    "message": "breaks 必须严格递增"})
    # 图例投影成功 = breaks/色带组合可被渲染链采纳（写面同一裁决）。
    spec = build_graduated_spec_from_breaks(
        "field", [float(b) for b in req.breaks], req.palette or "YlOrRd",
        class_colors=[str(c) for c in validation["colors"]] or None,
        method="manual", why="ramp-editor template")
    if spec is None:
        raise HTTPException(
            status_code=422,
            detail={"code": "ramp_template_spec_unbuildable",
                    "message": "breaks/色带组合无法构建分级图例（服务端裁决拒绝）"})
    user_id = (user or {}).get("user_id")
    created_by = str(user_id) if user_id not in (None, "anonymous") else None
    row = CartographyRampTemplate(
        id=uuid.uuid4().hex,
        name=str(req.name),
        method=str(req.method),
        class_count=len(req.breaks) - 1,
        palette_name=req.palette,
        custom_colors=[str(c) for c in req.custom_colors] if req.custom_colors else None,
        breaks=[float(b) for b in req.breaks],
        owner_token=str(owner_token) if owner_token else None,
        created_by=created_by,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return RampTemplateCreateResponse(template=_template_view(row))


__all__ = ["router"]
