"""CartographyAcceptance REST 端点（GOAL-20261128-03 WP1/WP3/WP5）。

三个只读面（与 display_confirmation / visual_repairs 同族：/chat 前缀 +
require_owned_session 属主门；本文件**无任何写路径**）：

- ``GET  /chat/sessions/{sid}/cartography-acceptance`` —— 当前冻结代次的
  验收投影（分层四态 + 跨格式支持行 + 摘要）。
- ``POST /chat/sessions/{sid}/cartography-acceptance/preview-check`` ——
  只读预检（每格式将包含/省略计划；**不产文件、不虚构交付存在**）。
- ``POST /chat/sessions/{sid}/cartography-acceptance/verify-artifact`` ——
  对调用方提供的**真实导出字节**做结构实测（PNG/SVG/PDF）+ 冻结代次
  对账；默认把实测回执持久关联到会话 lineage（``persist=false`` 恢复
  旧调用方持有行为），验收查询可注入产物实测证据。

- ``POST /chat/sessions/{sid}/cartography-remediation/{plan,preview,
  apply,reject}`` —— GOAL-20261129-04 修复事务面（finding→候选→预览→
  CAS 应用/否决；详见 app/services/cartography_remediation.py）。

诚实纪律：无 MapSpec → 404 typed；产物字节超预算 → 413 typed；格式词
表外 → 422 typed；无证据条目恒 unknown，绝不虚构 verified。
"""
from __future__ import annotations

import asyncio
import base64
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.core.rate_limiter import get_rate_limiter
from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session
from app.services.cartography_acceptance import (
    AcceptanceServiceError,
    MAX_ARTIFACT_BYTES,
    build_acceptance_report,
    preview_session_exports,
    verify_artifact_bytes,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["AI对话"])

_RATE_LIMIT_MAX = 60
_RATE_LIMIT_WINDOW = 60
_VERIFY_BUDGET = 30
#: verify 实测并发闸（R1-P2-9）：大 PDF 解析内存放大 ~3x/请求 —— 进程级
#: 信号量串行化重实测，属主门内并发多请求不再放大到 OOM 面。
_VERIFY_SEMAPHORE = asyncio.Semaphore(2)


def _service_error(exc: Exception) -> HTTPException:
    """Acceptance/Remediation typed 错误 → HTTP（同形状 detail）。"""
    return HTTPException(
        status_code=getattr(exc, "status_code", 422),
        detail={"error": getattr(exc, "code", "INTERNAL"),
                "message": str(getattr(exc, "message", exc)),
                **({"details": exc.details} if getattr(exc, "details", None) else {})},
    )


class PreviewCheckRequest(BaseModel):
    """只读预检请求（格式词 = 交付格式六项的子集）。"""

    formats: List[str] = Field(default_factory=list, max_length=8)
    frame_id: str = Field(default="", max_length=64)

    @field_validator("formats")
    @classmethod
    def _bounded_formats(cls, value: List[str]) -> List[str]:
        return [str(f or "").strip().lower()[:32] for f in value if str(f or "").strip()]


class VerifyArtifactRequest(BaseModel):
    """产物实测请求（真实导出字节；base64；≤48MB 预算）。

    F257：优先接受受控 ``filename`` 让服务端从 exports 目录读取真实成品并与
    receipt/manifest 对账；``data_b64`` 仅作为调用方自证字节（caller_asserted）。
    """

    format: str = Field(max_length=8)
    data_b64: str = Field(default="", max_length=(MAX_ARTIFACT_BYTES // 3 + 4) * 4)
    filename: str = Field(default="", max_length=200)
    expected_revision: Optional[int] = Field(default=None, ge=0)
    # WP4：默认把实测回执持久关联到会话 lineage（用户重开可查验收状态）。
    # 响应新增 persisted/targets/vector_chain 加性字段；显式 false 恢复
    # 旧「调用方持回执」行为。
    persist: bool = Field(default=True)

    @field_validator("format")
    @classmethod
    def _norm_format(cls, value: str) -> str:
        return str(value or "").strip().lower()


@router.get(
    "/sessions/{session_id}/cartography-acceptance",
)
async def get_cartography_acceptance(
    session_id: str,
    frame_id: str = "",
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """当前冻结代次的成图验收投影（分层四态 + 跨格式支持行）。"""
    try:
        return await build_acceptance_report(session_id, frame_id=frame_id)
    except AcceptanceServiceError as exc:
        raise _service_error(exc) from exc


@router.post(
    "/sessions/{session_id}/cartography-acceptance/preview-check",
)
async def post_preview_check(
    session_id: str,
    req: PreviewCheckRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """只读预检（不产文件）：每格式将包含/省略的可计算计划。"""
    try:
        plan = await preview_session_exports(session_id, req.formats)
    except AcceptanceServiceError as exc:
        raise _service_error(exc) from exc
    return {"session_id": session_id, "frame_id": req.frame_id, **plan}


@router.post(
    "/sessions/{session_id}/cartography-acceptance/verify-artifact",
)
async def post_verify_artifact(
    session_id: str,
    req: VerifyArtifactRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """真实产物字节实测 + 冻结代次对账（revision drift → typed 409）。"""
    from app.services.cartography_acceptance import _frozen_session

    try:
        revision, _doc, fingerprint = await _frozen_session(session_id)
        if req.expected_revision is not None and \
                int(req.expected_revision) != revision:
            raise AcceptanceServiceError(
                "CAS_SUPERSEDED",
                f"expected revision {req.expected_revision} != current {revision}",
                status_code=409,
                details={"expected": req.expected_revision,
                         "current": revision})
        limiter = await get_rate_limiter()
        # verify 走 CPU 实测，预算更紧（防 DoS）。
        if not await limiter.is_allowed(
                f"acceptance_verify:{session_id}", _VERIFY_BUDGET, _RATE_LIMIT_WINDOW):
            raise HTTPException(status_code=429, detail="Too many verify calls")
        try:
            if req.filename.strip():
                from app.services.cartography_acceptance import (
                    verify_server_export_artifact,
                )

                async with _VERIFY_SEMAPHORE:
                    return await verify_server_export_artifact(
                        session_id,
                        filename=req.filename,
                        format_=req.format,
                        persist=req.persist,
                        revision=revision,
                        fingerprint=fingerprint,
                    )
            if not req.data_b64:
                raise AcceptanceServiceError(
                    "ARTIFACT_EMPTY", "data_b64 or filename is required",
                    status_code=422)
            data = base64.b64decode(req.data_b64, validate=True)
        except AcceptanceServiceError:
            raise
        except Exception as exc:  # noqa: BLE001 — base64 非法 → typed 422
            raise AcceptanceServiceError(
                "PAYLOAD_INVALID", f"invalid base64 payload: {exc}",
                status_code=422) from exc
        # pypdf/字节解析在事件循环外执行（大 PDF 实测可到数百 ms ——
        # 同步执行会停顿整个进程的并发面）；并发闸限重实测内存放大。
        async with _VERIFY_SEMAPHORE:
            result = await asyncio.to_thread(
                verify_artifact_bytes,
                session_id, revision=revision, fingerprint=fingerprint,
                format_=req.format, data=data)
        if req.persist:
            from app.services.cartography_acceptance import (
                _attach_and_persist,
            )

            result = await _attach_and_persist(
                session_id, fmt=req.format, result=result, filename="",
                revision=revision, fingerprint=fingerprint, persist=True)
        return result
    except AcceptanceServiceError as exc:
        raise _service_error(exc) from exc


class DiffReportsRequest(BaseModel):
    """修复前后验收对照请求（两份 report dict；identity 必须一致）。"""

    before: dict = Field(...)
    after: dict = Field(...)


@router.post(
    "/sessions/{session_id}/cartography-acceptance/diff",
)
async def post_acceptance_diff(
    session_id: str,
    req: DiffReportsRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """修复前后同一冻结范围的验收对照（解决/新开/未验证/回归）。

    identity 漂移（revision/fingerprint 不一致）→ ``comparable=false``
    （跨代对比无意义 —— 与 user-wins/并发纪律一致）。
    """
    from app.lib.cartography.acceptance_projection import (
        diff_acceptance_reports,
    )

    # R1-P3-12：报告身份必须属于路径会话（A 会话路径不得 diff 外来报告）。
    for side, payload in (("before", req.before), ("after", req.after)):
        sid = str(payload.get("session_id") or "")
        if sid and sid != session_id:
            raise HTTPException(
                status_code=403,
                detail={"error": "SESSION_MISMATCH",
                        "message": f"{side} report belongs to session {sid}"},
            )

    diff = diff_acceptance_reports(req.before, req.after)
    return {"session_id": session_id, **diff}


# ═════════════════════════════════════════════════════════════════════
# Remediation 事务面（GOAL-20261129-04 WP3/WP4：plan → preview → apply /
# reject；与 visual-repairs 同族决策语义，写路径经既有 lifecycle 事务）
# ═════════════════════════════════════════════════════════════════════


class RemediationPlanRequest(BaseModel):
    """修复计划请求（可选按 finding 定向）。"""

    finding_ids: List[str] = Field(default_factory=list, max_length=16)

    @field_validator("finding_ids")
    @classmethod
    def _bounded_ids(cls, value: List[str]) -> List[str]:
        return [str(x or "")[:120] for x in value if str(x or "").strip()]


class RemediationPreviewRequest(BaseModel):
    """只读 before/after 预览请求。"""

    plan_id: str = Field(min_length=1, max_length=96)
    candidate_ids: List[str] = Field(default_factory=list, max_length=16)


class RemediationApplyRequest(BaseModel):
    """修复事务请求（requires_user 候选必须显式 approved=true）。"""

    plan_id: str = Field(min_length=1, max_length=96)
    approved: bool = Field(default=False)
    candidate_ids: List[str] = Field(default_factory=list, max_length=16)
    expected_revision: Optional[int] = Field(default=None, ge=0)


class RemediationRejectRequest(BaseModel):
    """用户否决请求（决策入账；下一轮 plan 如实标注）。"""

    plan_id: str = Field(min_length=1, max_length=96)
    reason: str = Field(default="", max_length=200)


@router.post("/sessions/{session_id}/cartography-remediation/plan")
async def post_remediation_plan(
    session_id: str,
    req: RemediationPlanRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """验收 finding → 有界修复计划（提案持久化；零 mutation）。"""
    from app.services.cartography_remediation import (
        RemediationServiceError,
        plan_remediation,
    )

    try:
        return await plan_remediation(session_id, finding_ids=req.finding_ids)
    except RemediationServiceError as exc:
        raise _service_error(exc) from exc
    except AcceptanceServiceError as exc:
        raise _service_error(exc) from exc


@router.post("/sessions/{session_id}/cartography-remediation/preview")
async def post_remediation_preview(
    session_id: str,
    req: RemediationPreviewRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """只读 before/after 预览（不改持久 MapSpec）。"""
    from app.services.cartography_remediation import (
        RemediationServiceError,
        preview_remediation,
    )

    try:
        return await preview_remediation(
            session_id, req.plan_id, candidate_ids=req.candidate_ids)
    except RemediationServiceError as exc:
        raise _service_error(exc) from exc


@router.post("/sessions/{session_id}/cartography-remediation/apply")
async def post_remediation_apply(
    session_id: str,
    req: RemediationApplyRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """修复事务执行（显式 approved 门 + CAS + 部分状态如实披露）。"""
    from app.services.cartography_remediation import (
        RemediationServiceError,
        apply_remediation,
    )

    try:
        return await apply_remediation(
            session_id, req.plan_id, approved=req.approved,
            candidate_ids=req.candidate_ids,
            expected_revision=req.expected_revision,
            owner_id=str(getattr(_conv, "user_id", "") or "") or None,
            owner_token=None)
    except RemediationServiceError as exc:
        raise _service_error(exc) from exc


@router.post("/sessions/{session_id}/cartography-remediation/reject")
async def post_remediation_reject(
    session_id: str,
    req: RemediationRejectRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> dict:
    """用户否决提案（决策入账）。"""
    from app.services.cartography_remediation import (
        RemediationServiceError,
        reject_remediation,
    )

    try:
        return await reject_remediation(
            session_id, req.plan_id, reason=req.reason)
    except RemediationServiceError as exc:
        raise _service_error(exc) from exc


__all__ = ["router"]
