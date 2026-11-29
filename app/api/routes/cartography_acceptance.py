"""CartographyAcceptance REST 端点（GOAL-20261128-03 WP1/WP3/WP5）。

三个只读面（与 display_confirmation / visual_repairs 同族：/chat 前缀 +
require_owned_session 属主门；本文件**无任何写路径**）：

- ``GET  /chat/sessions/{sid}/cartography-acceptance`` —— 当前冻结代次的
  验收投影（分层四态 + 跨格式支持行 + 摘要）。
- ``POST /chat/sessions/{sid}/cartography-acceptance/preview-check`` ——
  只读预检（每格式将包含/省略计划；**不产文件、不虚构交付存在**）。
- ``POST /chat/sessions/{sid}/cartography-acceptance/verify-artifact`` ——
  对调用方提供的**真实导出字节**做结构实测（PNG/SVG/PDF）+ 冻结代次
  对账。返回实测行 + checksum；不落库（调用方拿回执/验收查询注入）。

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


def _service_error(exc: AcceptanceServiceError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": exc.message,
                **({"details": exc.details} if exc.details else {})},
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
    """产物实测请求（真实导出字节；base64；≤48MB 预算）。"""

    format: str = Field(max_length=8)
    data_b64: str = Field(max_length=(MAX_ARTIFACT_BYTES // 3 + 4) * 4)
    expected_revision: Optional[int] = Field(default=None, ge=0)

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
    """真实产物字节实测 + 冻结代次对账（revizing drift → typed 409）。"""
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
            data = base64.b64decode(req.data_b64, validate=True)
        except Exception as exc:  # noqa: BLE001 — base64 非法 → typed 422
            raise AcceptanceServiceError(
                "PAYLOAD_INVALID", f"invalid base64 payload: {exc}",
                status_code=422) from exc
        # pypdf/字节解析在事件循环外执行（大 PDF 实测可到数百 ms ——
        # 同步执行会停顿整个进程的并发面）；并发闸限重实测内存放大。
        async with _VERIFY_SEMAPHORE:
            return await asyncio.to_thread(
                verify_artifact_bytes,
                session_id, revision=revision, fingerprint=fingerprint,
                format_=req.format, data=data)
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


__all__ = ["router"]
