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
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: verify-artifact 载荷预算（出版 PDF 可达数十 MB；上限如实披露）。
MAX_ARTIFACT_BYTES = 48 * 1024 * 1024

#: format_support 行预算（层+组件 × 六格式；与投影条目预算同源）。
MAX_SUPPORT_ROWS = (128 + 32) * 6

#: verify 支持的格式词（与 export_acceptance 实测器一致）。
VERIFIABLE_FORMATS = ("png", "svg", "pdf")

#: 产物实测回执持久键（gis_chapter；GOAL-20261129-04 WP4 —— #2295 跟进项②：
#: verify 结果此前只由调用方持有，验收投影拿不到 → export 条目恒
#: artifact_not_verified。现以既有权威机制（session plan gis_chapter +
#: session lock）持久关联，用户重新打开可查产物验收状态）。
VERIFICATIONS_KEY = "export_artifact_verifications"

#: 持久预算：latest-wins per (fmt, targets) 展开 ≤16 条（有界披露）。
MAX_VERIFICATIONS = 16

#: F257：服务端导出 manifest sidecar 读取预算。
_MAX_MANIFEST_BYTES = 1024 * 1024


def _safe_export_filename(filename: Any) -> str:
    """受控导出文件名（basename 白名单；路径分隔符/越界一律拒绝）。"""
    name = str(filename or "").strip()
    if not name or len(name) > 200:
        return ""
    if name != Path(name).name or "/" in name or "\\" in name or ".." in name:
        return ""
    return name


async def _read_server_export_artifact(filename: str) -> Optional[Dict[str, Any]]:
    """从 exports 根读取服务端导出成品（含可选 manifest sidecar）。"""
    from app.services.artifact_registry import export_file_path

    name = _safe_export_filename(filename)
    if not name:
        return None
    path = export_file_path(f"ref:export/{name}")
    if path is None:
        return None

    def _read() -> Optional[Dict[str, Any]]:
        try:
            if not path.is_file():
                return None
            with open(path, "rb") as handle:
                data = handle.read(MAX_ARTIFACT_BYTES + 1)
            if not data or len(data) > MAX_ARTIFACT_BYTES:
                return None
            manifest: Optional[Dict[str, Any]] = None
            manifest_path = path.with_name(path.name + ".manifest.json")
            try:
                raw = manifest_path.read_bytes()
                if 0 < len(raw) <= _MAX_MANIFEST_BYTES:
                    parsed = json.loads(raw.decode("utf-8"))
                    if isinstance(parsed, dict):
                        manifest = parsed
            except Exception:  # noqa: BLE001 — manifest 是增值证据
                manifest = None
            return {"filename": name, "data": data, "manifest": manifest}
        except OSError:
            return None

    return await asyncio.to_thread(_read)


async def _load_export_receipts(session_id: str) -> Tuple[Dict[str, Any], ...]:
    """gis_chapter.export_receipts 读取（失败 = 无回执证据）。"""
    try:
        from app.services.session_plan import load_session_plan

        plan = await load_session_plan(session_id)
        chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
        raw = chapter.get("export_receipts") if isinstance(chapter, dict) else None
    except Exception:  # noqa: BLE001 — 读失败按无回执处理
        return ()
    if not isinstance(raw, list):
        return ()
    return tuple(entry for entry in raw[-16:] if isinstance(entry, dict))


def _receipt_matches(
    receipt: Any, fmt: str, revision: int, filename: str = "",
) -> bool:
    from app.lib.cartography.export_acceptance import normalize_export_format

    if not isinstance(receipt, dict):
        return False
    if normalize_export_format(receipt.get("format")) != normalize_export_format(fmt):
        return False
    try:
        if int(str(receipt.get("revision") or 0)) != int(revision or 0):
            return False
    except (TypeError, ValueError):
        return False
    if filename:
        r_name = str(receipt.get("filename") or "")
        if r_name and r_name != filename:
            return False
    return True


async def _bind_result_to_server_export(
    session_id: str,
    *,
    fmt: str,
    result: Dict[str, Any],
    filename: str,
    revision: int,
    fingerprint: str,
    receipts: Tuple[Dict[str, Any], ...],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """将实测结果绑定到真实服务端导出（F257）。

    只有 exports 文件字节 + 同代 receipt/manifest 对账全部通过才标
    ``server_export``；否则一律 ``caller_asserted``（不得升 verified）。
    传入受控 filename 时以服务端文件字节为准（客户端字节不参与信任）。
    """
    from app.lib.cartography.export_acceptance import (
        TRUST_CALLER_ASSERTED,
        TRUST_SERVER_EXPORT,
        normalize_export_format,
        reconcile_export_artifact_receipt,
        verify_export_artifact,
    )

    name = _safe_export_filename(filename)
    caller_binding = {
        "trust": TRUST_CALLER_ASSERTED,
        "binding_ok": False,
        "checks": [],
        "receipt_ref": "",
        "filename": name,
    }
    candidates = [
        receipt for receipt in receipts
        if _receipt_matches(receipt, fmt, revision, name)
    ]
    if not candidates:
        return {**result, "evidence_trust": TRUST_CALLER_ASSERTED}, caller_binding

    first_failure: Optional[Dict[str, Any]] = None
    seen_names: set[str] = set()
    client_cs = str(result.get("checksum") or "")[:80]
    for receipt in reversed(candidates):
        receipt_name = _safe_export_filename(receipt.get("filename"))
        target_name = name or receipt_name
        if not target_name or target_name in seen_names:
            continue
        seen_names.add(target_name)
        server = await _read_server_export_artifact(target_name)
        if server is None:
            continue
        server_data = server["data"]
        server_cs = "sha256:" + hashlib.sha256(server_data).hexdigest()
        if name:
            # 受控 filename：以服务端文件为准重新实测（忽略调用方字节）。
            server_verification = await asyncio.to_thread(
                verify_export_artifact, normalize_export_format(fmt), server_data)
            artifact_for_binding: Any = server_verification
            merged = {**result, **server_verification.to_dict()}
            if client_cs and client_cs != server_cs:
                merged["client_checksum"] = client_cs
        else:
            # REST 客户端字节路径：必须与真实导出字节逐字节一致才可绑定。
            if not client_cs or client_cs != server_cs:
                continue
            artifact_for_binding = result
            merged = {**result}
        binding = reconcile_export_artifact_receipt(
            artifact_for_binding,
            format_=fmt,
            revision=revision,
            fingerprint=fingerprint,
            receipt=receipt,
            manifest=server.get("manifest"),
            filename=target_name,
            server_checksum=server_cs,
        )
        if binding.get("trust") != TRUST_SERVER_EXPORT:
            if first_failure is None:
                first_failure = binding
            if name:
                # 服务端文件已实测但回执绑定失败：保留真实字节实测结果，
                # 但信任标记如实降级为 caller_asserted（不升 verified）。
                merged = {
                    **merged,
                    "evidence_trust": TRUST_CALLER_ASSERTED,
                    "receipt_ref": binding.get("receipt_ref") or "",
                    "artifact_filename": target_name,
                    "receipt_checks": binding.get("checks"),
                }
                return merged, binding
            continue
        merged = {
            **merged,
            "format": normalize_export_format(fmt),
            "checksum": server_cs,
            "size_bytes": len(server_data),
            "evidence_trust": TRUST_SERVER_EXPORT,
            "receipt_ref": binding.get("receipt_ref") or "",
            "artifact_filename": target_name,
            "receipt_checks": binding.get("checks"),
        }
        return merged, binding

    failure = first_failure or caller_binding
    return (
        {
            **result,
            "evidence_trust": TRUST_CALLER_ASSERTED,
            "receipt_ref": failure.get("receipt_ref") or "",
            **({"receipt_checks": failure.get("checks")}
               if failure.get("checks") else {}),
        },
        failure,
    )


class AcceptanceServiceError(Exception):
    """typed 服务错误（code / message / status_code；REST 与 Pi 共用）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 422,
                 details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


#: lineage receipt 的 format 词 + 链身份 → 投影格式条目映射（R1-P2-6）。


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


def _normalize_verifications(raw: Any) -> Tuple[Dict[str, Any], ...]:
    """持久产物实测 → 投影 ``artifact_verifications`` 输入行。

    每条持久记录（{fmt, vector, targets, ok, checksum, size_bytes, rows,
    revision, ...}）按 ``targets`` 展开为投影格式条目行（投影按
    ``format`` 词匹配 fmt 条目）；无 targets / 形状漂移的记录如实跳过。
    """
    if not isinstance(raw, list):
        return ()
    out: List[Dict[str, Any]] = []
    for entry in raw[-MAX_VERIFICATIONS:]:
        if not isinstance(entry, dict):
            continue
        targets = entry.get("targets")
        if not isinstance(targets, (list, tuple)) or not targets:
            continue
        rows = entry.get("rows")
        base = {
            "ok": entry.get("ok") is True,
            "checksum": str(entry.get("checksum") or "")[:80],
            "size_bytes": entry.get("size_bytes"),
            "rows": rows if isinstance(rows, list) else [],
            "revision": entry.get("revision"),
            "fingerprint": str(entry.get("fingerprint") or "")[:96],
            "filename": str(entry.get("filename") or "")[:96],
            # F257：旧记录无信任标记 → 默认 caller_asserted（不得升 verified）。
            "evidence_trust": str(
                entry.get("evidence_trust") or "caller_asserted"
            )[:32],
            **({"receipt_ref": str(entry.get("receipt_ref") or "")[:200]}
               if entry.get("receipt_ref") else {}),
        }
        for target in targets:
            if isinstance(target, str) and target:
                out.append({**base, "format": target})
    return tuple(out)


async def _load_verifications(session_id: str) -> Tuple[Dict[str, Any], ...]:
    """gis_chapter 持久实测读取（读失败 = 无实测证据，不阻塞验收）。"""
    try:
        from app.services.session_plan import load_session_plan

        plan = await load_session_plan(session_id)
        chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
        raw = chapter.get(VERIFICATIONS_KEY) if isinstance(chapter, dict) else None
        return _normalize_verifications(raw)
    except Exception:  # noqa: BLE001 — 读失败按无实测处理
        logger.info("[acceptance] verifications read failed session=%s",
                    session_id, exc_info=True)
        return ()


async def persist_artifact_verification(
    session_id: str,
    *,
    fmt: str,
    vector: bool,
    verification: Dict[str, Any],
    revision: int,
    fingerprint: str,
    filename: str = "",
) -> Tuple[bool, Tuple[str, ...]]:
    """产物实测回执 → gis_chapter 持久关联（session lock；≤16 latest-wins）。

    返回 ``(persisted, targets)``；targets 是按链身份展开的投影条目词。
    持久失败不掩盖 verify 结果本身（调用方回执仍真实）。
    """
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_plan import load_session_plan, save_session_plan

    import time

    targets = _receipt_target_formats(fmt, vector)
    if not targets:
        # canvas 位图 PDF 等：无对应投影条目词（不升，诚实 unknown）——
        # 但仍持久原始记录（审计面可查），targets 空让投影跳过。
        targets = ()
    entry = {
        "fmt": str(fmt)[:8],
        "vector": vector is True,
        "targets": list(targets),
        "ok": verification.get("ok") is True,
        "checksum": str(verification.get("checksum") or "")[:80],
        "size_bytes": verification.get("size_bytes"),
        "rows": verification.get("rows") if isinstance(
            verification.get("rows"), list) else [],
        "revision": int(revision or 0),
        "fingerprint": str(fingerprint or "")[:96],
        "filename": str(filename or "")[:96],
        "evidence_trust": str(
            verification.get("evidence_trust") or "caller_asserted"
        )[:32],
        **({"receipt_ref": str(verification.get("receipt_ref") or "")[:200]}
           if verification.get("receipt_ref") else {}),
        "verified_at": time.time(),
    }
    persisted = False
    try:
        async with session_lock_registry.lock(
                session_id, fail_on_degraded=True) as lock:
            if not lock.lost:
                fresh = await load_session_plan(session_id)
                if fresh is not None:
                    # 信封在而章节缺席（空会话）→ 初始化空容器承载实测回执
                    # （加性容器，不虚构任何业务内容）。
                    if not isinstance(fresh.gis_chapter, dict):
                        fresh.gis_chapter = {}
                    raw = fresh.gis_chapter.get(VERIFICATIONS_KEY)
                    entries = [v for v in raw if isinstance(v, dict)] \
                        if isinstance(raw, list) else []
                    key = (entry["fmt"], tuple(entry["targets"]))
                    entries = [v for v in entries
                               if (str(v.get("fmt")),
                                   tuple(v.get("targets") or ())) != key]
                    entries.append(entry)
                    fresh.gis_chapter[VERIFICATIONS_KEY] = entries[-MAX_VERIFICATIONS:]
                    await save_session_plan(fresh)
                    persisted = True
    except Exception:  # noqa: BLE001 — 持久失败下一 verify 重试
        logger.warning("[acceptance] verification persist failed session=%s",
                       session_id, exc_info=True)
    return persisted, targets


async def _chain_vector_for(session_id: str, fmt: str, revision: int) -> bool:
    """同 revision 同格式的最新 lineage receipt 链身份（无 receipt → False）。

    fail-closed：svg 只升 browser_svg，pdf 不升 vector_pdf —— 不冒充真矢量。
    """
    receipts_raw = None
    try:
        from app.services.session_plan import load_session_plan

        plan = await load_session_plan(session_id)
        chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
        receipts_raw = chapter.get("export_receipts") \
            if isinstance(chapter, dict) else None
    except Exception:  # noqa: BLE001 — receipt 读失败按无链身份
        receipts_raw = None
    if not isinstance(receipts_raw, list):
        return False
    for entry in reversed(receipts_raw[-16:]):
        if not isinstance(entry, dict):
            continue
        if str(entry.get("format") or "").lower() != fmt:
            continue
        try:
            entry_rev = int(str(entry.get("revision") or 0))
        except (TypeError, ValueError):
            continue
        if entry_rev == revision:
            return entry.get("vector") is True
    return False


async def _attach_and_persist(
    session_id: str, *, fmt: str, result: Dict[str, Any], filename: str,
    revision: int, fingerprint: str, persist: bool,
) -> Dict[str, Any]:
    """服务端绑定 + 链身份查找 + （默认）持久关联 —— verify 与 REST 面共用。"""
    from app.lib.cartography.export_acceptance import TRUST_CALLER_ASSERTED

    receipts = await _load_export_receipts(session_id)
    result, _binding = await _bind_result_to_server_export(
        session_id, fmt=fmt, result=result, filename=filename,
        revision=revision, fingerprint=fingerprint, receipts=receipts)
    vector = await _chain_vector_for(session_id, fmt, revision)
    persisted, targets = (False, ())
    if persist:
        persisted, targets = await persist_artifact_verification(
            session_id, fmt=fmt, vector=vector, verification=result,
            revision=revision, fingerprint=fingerprint, filename=filename)
    return {
        **result,
        "expected_revision": revision,
        "expected_fingerprint": fingerprint,
        "vector_chain": vector,
        "targets": list(targets),
        "persisted": persisted,
        "evidence_trust": result.get("evidence_trust", TRUST_CALLER_ASSERTED),
    }


async def verify_and_persist_artifact(
    session_id: str,
    *,
    format_: str,
    data: bytes,
    filename: str = "",
    persist: bool = True,
    revision: Optional[int] = None,
    fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    """实测 + 冻结代次对账 + （默认）持久关联 —— WP4 闭环面。

    R1-P1（review）：``revision``/``fingerprint`` 可由导出面显式传入
    （导出 CAS 冻结的那个代次）—— 实测在字节解析之后才盖章，若事后重读
    current revision，导出与盖章之间的并发 mutation 会把旧字节记到新代
    名下。显式传入时**一次性贯穿** verify→persist；缺席时回退当前冻结代次
    （REST 调用方路径，窗口与既有调用方持有语义一致）。
    """
    result = verify_artifact_bytes(
        session_id, revision=0, fingerprint="", format_=format_, data=data)
    if revision is not None:
        rev = int(revision)
        fp = str(fingerprint or "")[:96]
    else:
        rev, _doc, fp = await _frozen_session(session_id)
    return await _attach_and_persist(
        session_id, fmt=format_, result=result, filename=filename,
        revision=rev, fingerprint=fp, persist=persist)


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
    verifications = await _load_verifications(session_id)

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
        artifact_verifications=verifications,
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

    verification = verify_export_artifact(fmt, bytes(data), require_nonblank=True)
    return {
        "session_id": session_id,
        "expected_revision": int(revision or 0),
        "expected_fingerprint": str(fingerprint or "")[:96],
        # F257：纯调用方字节只做结构实测；是否绑定服务端导出由
        # _attach_and_persist 对账后改写。
        "evidence_trust": "caller_asserted",
        **verification.to_dict(),
    }


async def verify_server_export_artifact(
    session_id: str,
    *,
    filename: str,
    format_: str = "",
    persist: bool = True,
    revision: Optional[int] = None,
    fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    """服务端导出成品实测 + receipt/manifest 对账（F257，受控 filename）。

    与客户端 ``data_b64`` 路径不同：字节只从 exports 目录读取，且必须
    命中同会话同代导出 receipt（format/revision/fingerprint/checksum 与
    manifest 交叉核对），对账失败 typed 拒绝而非降级盖章。
    """
    from app.lib.cartography.export_acceptance import (
        TRUST_SERVER_EXPORT,
        normalize_export_format,
        reconcile_export_artifact_receipt,
        verify_export_artifact,
    )

    name = _safe_export_filename(filename)
    if not name:
        raise AcceptanceServiceError(
            "ARTIFACT_INVALID", "invalid export filename",
            status_code=422, details={"filename": str(filename)[:64]})
    fmt = normalize_export_format(format_ or Path(name).suffix)
    if fmt not in VERIFIABLE_FORMATS:
        raise AcceptanceServiceError(
            "FORMAT_UNSUPPORTED",
            f"format must be one of {VERIFIABLE_FORMATS}",
            status_code=422, details={"format": fmt[:32]})
    server = await _read_server_export_artifact(name)
    if server is None:
        raise AcceptanceServiceError(
            "ARTIFACT_NOT_FOUND", "server export artifact not found",
            status_code=404, details={"filename": name})
    if revision is not None:
        rev = int(revision)
        fp = str(fingerprint or "")[:96]
    else:
        rev, _doc, fp = await _frozen_session(session_id)
    receipts = await _load_export_receipts(session_id)
    receipt = next(
        (r for r in reversed(receipts)
         if _receipt_matches(r, fmt, rev, name)),
        None,
    )
    if receipt is None:
        raise AcceptanceServiceError(
            "RECEIPT_MISSING", "no matching server export receipt",
            status_code=409,
            details={"filename": name, "format": fmt, "revision": rev})
    verification = await asyncio.to_thread(
        verify_export_artifact, fmt, server["data"], require_nonblank=True)
    server_cs = "sha256:" + hashlib.sha256(server["data"]).hexdigest()
    binding = reconcile_export_artifact_receipt(
        verification, format_=fmt, revision=rev, fingerprint=fp,
        receipt=receipt, manifest=server.get("manifest"), filename=name,
        server_checksum=server_cs)
    if binding.get("trust") != TRUST_SERVER_EXPORT:
        raise AcceptanceServiceError(
            "RECEIPT_MISMATCH",
            "server export artifact does not match receipt",
            status_code=409,
            details={"filename": name,
                     "checks": binding.get("checks", [])[:8]})
    result = {
        **verification.to_dict(),
        "evidence_trust": TRUST_SERVER_EXPORT,
        "receipt_ref": binding.get("receipt_ref") or "",
        "artifact_filename": name,
        "receipt_checks": binding.get("checks"),
    }
    return await _attach_and_persist(
        session_id, fmt=fmt, result=result, filename=name,
        revision=rev, fingerprint=fp, persist=persist)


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
    "VERIFICATIONS_KEY",
    "build_acceptance_report",
    "verify_artifact_bytes",
    "verify_and_persist_artifact",
    "verify_server_export_artifact",
    "persist_artifact_verification",
    "preview_session_exports",
]
