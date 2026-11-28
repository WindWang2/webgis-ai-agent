"""CartographyAcceptance 服务面（GOAL-20261128-03 WP1/WP3 聚合）。

职责（也即边界）：

- **只读聚合**：把既有权威面（MapSpec + revision/fingerprint、最新
  render observation（内含 render_apply_ack.v1）、export receipts、
  render_work.v1 信封重投影）喂给纯投影
  :func:`app.lib.cartography.acceptance_projection.project_acceptance_report`，
  再叠加 WP3 的跨格式支持对账行 —— 不落库、不重算语义、不触发渲染。
  报告是派生物：即查即算，永远反映**当前**权威状态（无第二 truth）。
- **产物实测**：对调用方提供的真实导出字节做结构验证并与冻结代次对账
  （revision drift → typed 拒绝）。验证结果只回给调用方/验收查询注入，
  不替用户虚构「已交付」。
- **所有权**：会话归属校验在 REST 层（require_owned_session）完成；
  本服务层假设调用方已过鉴权（Pi 工具走 dispatcher 注入 session_id）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: verify-artifact 载荷预算（出版 PDF 可达数十 MB；上限如实披露）。
MAX_ARTIFACT_BYTES = 48 * 1024 * 1024

#: format_support 行预算（层+组件 × 六格式；与投影条目预算同源）。
MAX_SUPPORT_ROWS = (128 + 32) * 6

#: verify 支持的格式词（与 export_acceptance 实测器一致）。
VERIFIABLE_FORMATS = ("png", "svg", "pdf")


class AcceptanceServiceError(Exception):
    """typed 服务错误（code / message / status_code；REST 与 Pi 共用）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 422,
                 details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


async def _frozen_session(session_id: str) -> Tuple[int, Dict[str, Any], str]:
    """会话权威代次：revision + MapSpec 文档 + 服务端指纹（单次读）。

    指纹必须用 ``cartographic_fingerprint``（``carto-sha256:`` 前缀的
    **投影哈希**）—— 与观察接受门（chat.py）、quality_loop、render_work
    信封（render_work_supply）同一函数。裸全文档 sha256（store 的 no-op
    快比较用途）与前端上报的 mapspec_fingerprint **不同语义**，混用会让
    一切真实观察恒判 stale（R1-P0 指纹语义分裂教训）。
    """
    from app.lib.cartography.quality_loop import cartographic_fingerprint
    from app.services.mapspec_store import mapspec_store
    from app.services.raster_authoring.service import current_revision

    revision = await current_revision(session_id)
    doc = await mapspec_store.get_mapspec(session_id)
    if not isinstance(doc, dict) or not doc:
        raise AcceptanceServiceError(
            "SOURCE_UNAVAILABLE", "session has no authoritative MapSpec",
            status_code=404)
    fingerprint = await asyncio.to_thread(cartographic_fingerprint, doc)
    return int(revision or 0), doc, fingerprint


#: lineage receipt 的 format 词 + 链身份 → 投影格式条目映射（R1-P2-6）。
#: receipt 自带 ``vector`` 链身份键（record_export_lineage 加性写入）：
#: 真矢量链（vector-pdf / mixed publication）= True，浏览器 canvas 位图链
#: = False。映射只能把条目升到 degraded（回执在场、产物未复验）——
#: verified 永远需要 verify-artifact 的产物实测；canvas 位图 PDF 无对应
#: 条目词（不升，诚实 unknown）。
def _receipt_target_formats(fmt: str, vector: bool) -> Tuple[str, ...]:
    """receipt 词 → 投影条目映射。

    ``mixed`` 无独立 receipt 词（R2-P3-13 裁决接受）：混合交付的实际验收
    由 vector_pdf / canvas_png 条目承载（mixed 条目恒 honest unknown，
    不虚构混合链回执语义）。
    """
    if fmt in ("png", "jpeg", "jpg"):
        return ("canvas_png",)
    if fmt == "svg":
        return ("vector_svg", "browser_svg") if vector else ("browser_svg",)
    if fmt == "pdf":
        return ("vector_pdf",) if vector else ()
    return ()


def _normalize_receipts(raw: Any) -> Tuple[Dict[str, Any], ...]:
    """gis_chapter.export_receipts → 投影输入形状（revision str→int、补 ref）。"""
    if not isinstance(raw, list):
        return ()
    out: List[Dict[str, Any]] = []
    for entry in raw[-16:]:
        if not isinstance(entry, dict):
            continue
        try:
            revision = int(str(entry.get("revision") or 0))
        except (TypeError, ValueError):
            revision = 0
        filename = str(entry.get("filename") or "")[:96]
        fmt = str(entry.get("format") or "").strip().lower()
        vector = entry.get("vector") is True
        out.append({
            # 投影格式条目词（服务层按链身份算好目标条目集）。
            "format": fmt,
            "target_formats": _receipt_target_formats(fmt, vector),
            "revision": revision,
            "filename": filename,
            "ref": f"ref:export/{filename}" if filename else "",
        })
    return tuple(out)


async def build_acceptance_report(
    session_id: str,
    *,
    frame_id: str = "",
) -> Dict[str, Any]:
    """当前冻结代次的完整验收投影（含跨格式支持行；只读）。"""
    from app.lib.cartography.acceptance_projection import (
        project_acceptance_report,
    )
    from app.lib.cartography.export_acceptance import format_support_rows
    from app.lib.cartography.render_work_envelope import (
        project_render_work_envelope,
    )
    from app.services.gis_harness.render_observation import (
        load_render_observation,
    )
    from app.services.session_plan import load_session_plan

    revision, doc, fingerprint = await _frozen_session(session_id)

    observation = await load_render_observation(session_id)
    if not isinstance(observation, dict):
        observation = None
    apply_ack = observation.get("apply_ack") if observation else None

    # J7 多画幅：请求 frame_id 时从观察 frames 块提取该帧真实观察
    # （identity 由投影侧统一对账 —— 词表外 mode/非法形状已被 DTO 归 None）。
    frame_observation: Optional[Dict[str, Any]] = None
    if frame_id and isinstance(observation, dict):
        for entry in observation.get("frames") or []:
            if isinstance(entry, dict) and entry.get("frame_id") == frame_id:
                frame_observation = entry
                break

    receipts_raw: Any = None
    try:
        plan = await load_session_plan(session_id)
        chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
        receipts_raw = chapter.get("export_receipts") if isinstance(chapter, dict) else None
    except Exception:  # noqa: BLE001 — 回执读失败 = 无回执证据（不阻塞验收）
        logger.info("[acceptance] receipts read failed session=%s", session_id,
                    exc_info=True)
    receipts = _normalize_receipts(receipts_raw)

    envelope = project_render_work_envelope(
        doc, session_id=session_id, revision=revision, fingerprint=fingerprint)
    envelope_dict = {
        "invalidation": {
            "style_only": envelope.invalidation.style_only,
            "data_changed": list(envelope.invalidation.data_changed),
            "layers_added": list(envelope.invalidation.layers_added),
            "layers_removed": list(envelope.invalidation.layers_removed),
            "components_changed": list(envelope.invalidation.components_changed),
        },
    }

    report = project_acceptance_report(
        doc,
        session_id=session_id,
        revision=revision,
        fingerprint=fingerprint,
        frame_id=frame_id,
        work_envelope=envelope_dict,
        apply_ack=apply_ack if isinstance(apply_ack, dict) else None,
        observation=observation,
        export_receipts=receipts,
        frame_observation=frame_observation,
    )
    return {
        "report": report.to_dict(),
        "format_support": [r.to_dict()
                           for r in format_support_rows(doc)[:MAX_SUPPORT_ROWS]],
        "work_id": envelope.work_id,
        "work_fingerprint": envelope.work_fingerprint,
    }



def verify_artifact_bytes(
    session_id: str,
    *,
    revision: int,
    fingerprint: str,
    format_: str,
    data: bytes,
) -> Dict[str, Any]:
    """真实产物字节 → 结构实测 + 冻结代次对账（纯同步，CPU 有界）。"""
    from app.lib.cartography.export_acceptance import verify_export_artifact

    fmt = str(format_ or "").strip().lower()
    if fmt not in VERIFIABLE_FORMATS:
        raise AcceptanceServiceError(
            "FORMAT_UNSUPPORTED",
            f"format must be one of {VERIFIABLE_FORMATS}",
            status_code=422, details={"format": fmt[:32]})
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise AcceptanceServiceError(
            "ARTIFACT_EMPTY", "artifact payload is empty",
            status_code=422)
    if len(data) > MAX_ARTIFACT_BYTES:
        raise AcceptanceServiceError(
            "ARTIFACT_TOO_LARGE",
            f"artifact exceeds {MAX_ARTIFACT_BYTES} bytes budget",
            status_code=413, details={"size": len(data)})

    verification = verify_export_artifact(fmt, bytes(data))
    return {
        "session_id": session_id,
        "expected_revision": int(revision or 0),
        "expected_fingerprint": str(fingerprint or "")[:96],
        **verification.to_dict(),
    }


async def preview_session_exports(
    session_id: str,
    formats: List[str],
) -> Dict[str, Any]:
    """只读预检（不产文件）：每格式的将包含/省略计划。"""
    from app.lib.cartography.export_acceptance import preview_export_checks

    _, doc, _ = await _frozen_session(session_id)
    return preview_export_checks(doc, formats=formats)


__all__ = [
    "AcceptanceServiceError",
    "MAX_ARTIFACT_BYTES",
    "VERIFIABLE_FORMATS",
    "build_acceptance_report",
    "verify_artifact_bytes",
    "preview_session_exports",
]
