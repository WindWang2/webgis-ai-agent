"""生成文件 detail / 资格解析（GOAL-20261130-02）。

按稳定 File ID 解析权威 → 富投影（lifecycle/evidence/provenance/
members/versions）。授权在解析路径内复核（复用各权威守卫）：
- ref:export/* → export owner ∈ {user_id, session:<sid>}（sidecar fail-closed）
- report:{id} / brief:{id} → 会话属主（verify_session_owner 404 语义）
- delivery:{job}[:{member}] → data-delivery 四链授权（DeliveryError）
- georef:{id} → 会话属主（需 session_id hint —— georef state 按会话存储）

任何解析失败/无权 → 统一 404 语义（typed FileNotFoundError），不泄漏
存在性；路径永不离开本层（detail 只投影元数据 + 有界证据）。
"""
from __future__ import annotations

import asyncio
import hmac
import os
import time
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.chat_schema import GeneratedFileItem
from app.schemas.generated_files_schema import (
    FileCapabilities,
    FileEvidence,
    FileLifecycle,
    FileProvenance,
    GeneratedFileDetail,
    GeneratedFileMember,
    GeneratedFileStatus,
)
from app.services import artifact_registry, export_storage, report_service
from app.services.data_delivery import store as delivery_store
from app.services.data_delivery.source_resolver import DeliveryActor
from app.services.generated_files import export_attempts, media_types
from app.services.generated_files.evidence import deep_verify, hmac_eq

#: detail 深度校验的默认预算（evidence.deep_verify 内部同值；此处显式传参可测）。
_VERIFY_BUDGET = 64 * 1024 * 1024


class FileResolutionError(Exception):
    """typed 404 语义（存在性/授权/畸形 id 一律同响应）。"""

    def __init__(self, reason: str = "not_found") -> None:
        super().__init__(reason)
        self.reason = reason


def parse_file_id(file_id: str) -> tuple[str, str]:
    """稳定 File ID → (kind, rest)。畸形 → FileResolutionError。"""
    if not file_id or len(file_id) > 512 or ":" not in file_id:
        raise FileResolutionError("malformed")
    kind, rest = file_id.split(":", 1)
    if kind not in ("ref", "report", "delivery", "georef", "brief",
                    "atlas", "temporal", "batch", "export-action"):
        raise FileResolutionError("unknown_kind")
    if not rest or len(rest) > 480:
        raise FileResolutionError("malformed")
    return kind, rest


# ── 不可变字节身份锚（GOAL-20261201-04 WP3 / D1）────────────────────

#: version 锚的长度帽（sha64 + @ + size20 ≪ 128；畸形一律视为无锚拒绝）。
_VERSION_ANCHOR_MAX = 128


def version_anchor_for(item_evidence: FileEvidence) -> str:
    """证据 → 票据 version 锚（铸造端专用；不做任何 IO）。

    - 权威/预算内 sha256 已知 → ``{sha256}@{size}``（兑换端：预算内
      digest 恒时比对；超预算退化为 size 相等 —— stat 级语义如实降级）。
    - 仅 stat → ``size:{n}``。
    - 无证据（如 brief CAS 面）→ ""（无锚票据 = 既有行为，不虚报）。
    """
    sha = item_evidence.sha256
    size = item_evidence.size_bytes
    if sha and len(sha) == 64:
        return f"{sha}@{size}" if size is not None else sha
    if size is not None:
        return f"size:{size}"
    return ""


def version_matches_evidence(
    version: str,
    evidence: FileEvidence,
    *,
    expected_size: Optional[int] = None,
) -> Optional[bool]:
    """兑换端锚复核。True=一致 / False=字节已变 / None=无锚（既有语义）。

    ``expected_size``：下载端点在 evidence.size 缺席时补充的真实 stat 值
    （None = 无法核对 → False，fail-closed）。
    """
    if not version:
        return None
    if len(version) > _VERSION_ANCHOR_MAX:
        return False
    actual_size = evidence.size_bytes if evidence.size_bytes is not None else expected_size
    if "@" in version:
        sha, _, size_part = version.rpartition("@")
        if evidence.sha256:
            if not hmac_eq(evidence.sha256, sha):
                return False
            if size_part and actual_size is not None and str(actual_size) != size_part:
                return False
            return True
        # 超预算/无 digest 权威 → size 相等即视为一致（诚实 stat 级，
        # 响应头仍披露期望 sha 供客户端独立对账）。
        if size_part and actual_size is not None:
            return str(actual_size) == size_part
        return False
    if version.startswith("size:"):
        if actual_size is None:
            return False
        return str(actual_size) == version[len("size:"):]
    return False


def capabilities_for(item: GeneratedFileItem, *, preview: list[str] | None = None) -> FileCapabilities:
    from app.services.generated_files.catalog import downloadable

    can_download = downloadable(item)
    return FileCapabilities(
        download=can_download,
        # FileResponse 字节语义（starlette 1.10：Accept-Ranges/ETag/206/416）。
        range_requests=can_download,
        native_ticket=can_download,
        preview=list(preview or []),
        local_only=False,
    )


def _lifecycle(
    status: GeneratedFileStatus,
    *,
    progress: Optional[int] = None,
    message: Optional[str] = None,
    error_code: Optional[str] = None,
    superseded_by: Optional[str] = None,
) -> FileLifecycle:
    return FileLifecycle(
        status=status, progress=progress, progress_message=message,
        error_code=error_code, superseded_by=superseded_by,
    )


async def _own_session(
    db: AsyncSession, session_id: str, user_id: Optional[str], owner_token: Optional[str],
) -> None:
    # 惰性导入（调用点解析）：测试可以 patch 源模块属性，与本仓库
    # 跨层调用的 lazy-import 纪律一致（避免模块级绑定固化）。
    from app.services.auth_history_bridge import verify_session_owner

    try:
        await verify_session_owner(db, session_id, user_id=user_id, owner_token=owner_token)
    except Exception as exc:  # noqa: BLE001 — 404/403/DB 瞬态统一 typed 404
        raise FileResolutionError("forbidden_session") from exc


async def _assert_ticket_session_authority(
    db: AsyncSession, session_id: str, expected_digest: Optional[str],
) -> None:
    """s: 绑定兑换的**当前权威复核**（GOAL-20261201-04 WP4 / D2）。

    票据只证明"发过"；兑换时必须以 DB 当前权威再裁一次：
    - 会话行不存在 → 失败（删除即失效）；
    - ``user_id`` 已绑定（匿名→登录已认领）→ 失败（匿名票据对已认领
      会话无权限 —— 与 history._authorize 的 user 优先语义对齐）；
    - ``owner_token`` digest 与票据内嵌 digest 不一致（owner rotate /
      凭据更新）→ 失败（#2311 披露残留在本线闭环）。
    全部失败统一 FileResolutionError（typed 404，不泄漏区分）。
    """
    if not expected_digest:
        # 无 digest 的 s: 声明不可核验 → fail-closed（不冒充旧宽语义）。
        raise FileResolutionError("forbidden_session")

    from sqlalchemy import select as sa_select

    from app.models.db_model import Conversation

    # 列加载值 = OwnerTokenDigest（sha256 hex verifier，非 raw）。票据内嵌
    # digest 同为 sha256 hex（铸票时 owner_token_digest(raw) 产物）——
    # **不可**经 owner_token_digest 二次哈希（str() 已抹掉 marker 类型，
    # 会当 raw 再摘要）。两侧恒时比较 hex 原文即可。
    row = (await db.execute(
        sa_select(Conversation.user_id, Conversation.owner_token).where(
            Conversation.id == session_id,
        ),
    )).first()
    if row is None:
        raise FileResolutionError("forbidden_session")
    user_id = row[0]
    stored_digest = row[1]
    if user_id is not None:
        raise FileResolutionError("forbidden_session")
    if not stored_digest:
        raise FileResolutionError("forbidden_session")
    if not hmac.compare_digest(
        str(stored_digest).encode("utf-8"),
        str(expected_digest).encode("utf-8"),
    ):
        raise FileResolutionError("forbidden_session")


def _evidence_from_path(
    path: Path,
    expected_sha256: Optional[str] = None,
    *,
    stat_only_size: Optional[int] = None,
    budget: int = _VERIFY_BUDGET,
    stat_only: bool = False,
) -> FileEvidence:
    """stat + 预算内 hash 复核 → FileEvidence（不抛异常；缺失=unavailable）。

    ``stat_only=True``：只做 stat 级证据（批量收取解析阶段用——先过大小
    预算/信号量，再在需要时调用 ``deep_evidence_for_path`` 补全摘要，F235）。
    """
    try:
        stat = path.stat()
    except OSError:
        return FileEvidence(attestation="none", size_bytes=None, verified_outcome="missing")
    size = stat.st_size
    if stat_only:
        return FileEvidence(
            attestation="producer_receipt" if expected_sha256 else "stat_only",
            size_bytes=size, sha256=expected_sha256,
        )
    if size > budget:
        return FileEvidence(
            attestation="producer_receipt" if expected_sha256 else "stat_only",
            size_bytes=size, sha256=None, verified_at=None, verified_outcome=None,
        )
    outcome, digest = deep_verify(path, expected_sha256, budget_bytes=budget)
    if outcome == "missing":
        return FileEvidence(attestation="none", size_bytes=None, verified_outcome="missing")
    if outcome == "error":
        return FileEvidence(attestation="stat_only", size_bytes=size, verified_outcome="error")
    if outcome == "too_large":  # pragma: no cover — budget 分支已在上方处理
        return FileEvidence(attestation="stat_only", size_bytes=size)
    return FileEvidence(
        attestation="producer_receipt" if expected_sha256 else "stat_only",
        size_bytes=size, sha256=digest,
        verified_at=time.time(),
        verified_outcome="match" if outcome == "match" else None,
    )


def deep_evidence_for_path(path: Path) -> FileEvidence:
    """预算内深校验证据（F235：批量收取在大小预算/信号量内按需补全）。"""
    return _evidence_from_path(path)


# ── ref:export/* ─────────────────────────────────────────────────────

async def _detail_export(
    db: AsyncSession, rest: str, user_id: Optional[str], owner_token: Optional[str],
    session_hint: Optional[str], *,
    authorized_session: Optional[str] = None,
    stat_only: bool = False,
) -> GeneratedFileDetail:
    ref = f"ref:export/{rest}"
    path = artifact_registry.export_file_path(ref)
    if path is None:
        raise FileResolutionError("invalid_ref")
    owner = export_storage.get_export_owner(path.name)
    if not owner:
        raise FileResolutionError("no_owner")  # fail-closed（下载端点同语义）
    session_id: Optional[str] = None
    if authorized_session is not None:
        # 票据能力路径：资源 owner 会话必须与票据声明一致。
        if owner != f"session:{authorized_session}":
            raise FileResolutionError("forbidden")
        session_id = authorized_session
    elif owner.startswith("session:"):
        session_id = owner[len("session:"):]
        await _own_session(db, session_id, user_id, owner_token)
    elif user_id and owner == user_id:
        pass  # 用户自有导出：任意会话上下文可读
    else:
        raise FileResolutionError("forbidden")
    exists = path.is_file() and not path.is_symlink()
    record: Optional[artifact_registry.ArtifactRecord] = None
    # R2 F-3：元数据 probe 只用**授权链派生**的会话（owner sidecar 或票据
    # 断言），忽略外来 hint —— 防"猜中他者会话 id + 同名 ref"的窄探测面。
    probe_session = session_id
    if probe_session:
        try:
            record = await artifact_registry.get_artifact(probe_session, ref)
        except Exception:  # noqa: BLE001 — 台账降级不影响 detail 字节面
            record = None
    status = GeneratedFileStatus.READY if exists else GeneratedFileStatus.UNAVAILABLE
    if record is not None:
        status = catalog_export_status(record.status, exists)
    evidence = (
        await asyncio.to_thread(_evidence_from_path, path, stat_only=stat_only)
        if exists else FileEvidence(attestation="none")
    )
    download_url = export_storage.export_download_url(path.name, owner) if exists else None
    return GeneratedFileDetail(
        id=ref, name=path.name, format=media_types.file_ext(path.name),
        source="export", media_type=media_types.export_media_type(path.suffix),
        created_at=(record.created_at if record else None) or None,
        download_url=download_url,
        path=str(path) if exists else None,
        lifecycle=_lifecycle(status, superseded_by=(record.replaces if record else None)),
        evidence=evidence,
        capabilities=FileCapabilities(
            download=bool(download_url), range_requests=bool(download_url),
            native_ticket=bool(download_url),
            preview=_preview_kinds(path.name),
        ),
        provenance=FileProvenance(
            kind="export", authority_id=ref,
            producer_tool=(record.producer_tool if record else "map_export_route"),
            session_id=(record.session_id if record else session_id),
            revision=(record.revision if record else None),
            mapspec_revision=_safe_int((record.metadata or {}).get("mapspec_revision") if record else None),
            data_refs=list(record.inputs[:8]) if record else [],
            acceptance={"vector": bool((record.metadata or {}).get("vector"))} if record else None,
        ),
    )


def catalog_export_status(ref_status: str, exists: bool) -> GeneratedFileStatus:
    mapped = {
        "valid": GeneratedFileStatus.READY,
        "stale": GeneratedFileStatus.STALE,
        "expired": GeneratedFileStatus.EXPIRED,
        "superseded": GeneratedFileStatus.SUPERSEDED,
        "failed": GeneratedFileStatus.FAILED,
    }.get(str(ref_status or "").lower())
    if not exists:
        return GeneratedFileStatus.UNAVAILABLE
    return mapped or GeneratedFileStatus.UNKNOWN


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _preview_kinds(name: str) -> list[str]:
    ext = media_types.file_ext(name)
    return {
        "png": ["image"], "jpg": ["image"], "jpeg": ["image"],
        "gif": ["image"], "apng": ["image"],
        "pdf": ["pdf"],
        "csv": ["text"], "json": ["text"], "geojson": ["text", "geo"],
        "tif": ["geo"], "tiff": ["geo"],
    }.get(ext, [])


# ── report:{id} ──────────────────────────────────────────────────────

async def _detail_report(
    db: AsyncSession, report_id: str, user_id: Optional[str], owner_token: Optional[str],
    *,
    authorized_session: Optional[str] = None,
    stat_only: bool = False,
) -> GeneratedFileDetail:
    from app.models.report import Report

    row = await db.get(Report, report_id)
    if row is None:
        raise FileResolutionError("not_found")
    if authorized_session is not None:
        if str(row.session_id) != authorized_session:
            raise FileResolutionError("forbidden")
    else:
        await _own_session(db, row.session_id, user_id, owner_token)
    ext = report_service.file_ext(row.format)
    name = row.title or f"report_{row.id[:8]}"
    if not name.lower().endswith(f".{ext}"):
        name = f"{name}.{ext}"
    status_map = {
        "pending": GeneratedFileStatus.PENDING,
        "processing": GeneratedFileStatus.PENDING,
        "failed": GeneratedFileStatus.FAILED,
        "cancelled": GeneratedFileStatus.CANCELLED,
    }
    path_ok = bool(
        row.status == "completed" and row.file_path
        and report_service.validate_report_path(row.file_path, report_service.REPORT_DIR)
        and os.path.isfile(row.file_path)
    )
    status = status_map.get(str(row.status or "").lower())
    if status is None:
        status = GeneratedFileStatus.READY if path_ok else GeneratedFileStatus.UNAVAILABLE
    evidence = (
        await asyncio.to_thread(_evidence_from_path, Path(row.file_path), stat_only=stat_only)
        if path_ok else FileEvidence(attestation="none")
    )
    url = report_service.report_download_url(row.id) if path_ok else None
    return GeneratedFileDetail(
        id=f"report:{row.id}", name=name, format=ext, source="report",
        media_type=media_types.report_media_type(row.format),
        created_at=_dt_epoch(row.created_at),
        download_url=url,
        path=str(row.file_path) if path_ok else None,
        lifecycle=_lifecycle(
            status,
            message=(row.error_message or None) if status == GeneratedFileStatus.FAILED else None,
        ),
        evidence=evidence,
        capabilities=FileCapabilities(
            download=bool(url), range_requests=bool(url), native_ticket=bool(url),
            preview=_preview_kinds(name),
        ),
        provenance=FileProvenance(
            kind="report", authority_id=str(row.id), session_id=row.session_id,
        ),
    )


# ── delivery:{job}[:{member}] ────────────────────────────────────────

async def _detail_delivery(
    actor: DeliveryActor, rest: str, *,
    authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    from app.services.data_delivery import get_delivery_job
    from app.services.data_delivery.service import DeliveryError

    job_id, _, member = rest.partition(":")
    if authorized_session is not None:
        # R1-B F-1（P1）：票据 s: 绑定兑换必须跳过四链（空 actor 必 404
        # 于 creator/session/project 任一支）——归属断言本身就是授权。
        job_session = await _delivery_job_session(job_id)
        if job_session != authorized_session:
            raise FileResolutionError("forbidden")
        view = await _delivery_view_by_row(job_id)
    else:
        try:
            view = await get_delivery_job(job_id, actor)
        except DeliveryError as exc:
            raise FileResolutionError(exc.error_code or "not_found") from exc
    status_map = {
        "pending": GeneratedFileStatus.PENDING,
        "queued": GeneratedFileStatus.PENDING,
        "running": GeneratedFileStatus.PENDING,
        "cancelling": GeneratedFileStatus.PENDING,
        "cancelled": GeneratedFileStatus.CANCELLED,
        "failed": GeneratedFileStatus.FAILED,
        "stale": GeneratedFileStatus.EXPIRED,
        "completed": GeneratedFileStatus.READY,
    }
    status = status_map.get(str(view.status or "").lower(), GeneratedFileStatus.UNKNOWN)
    receipt = view.receipt
    members: list[GeneratedFileMember] = []
    focused: Optional[GeneratedFileMember] = None
    member_path: Optional[str] = None
    if receipt is not None:
        directory = delivery_store.final_dir(receipt.delivery_id)
        for m in receipt.members:
            entry = GeneratedFileMember(
                id=f"delivery:{job_id}:{m.path}", name=m.path, role=m.role,
                size_bytes=m.bytes or None, sha256=m.sha256,
                media_type=media_types.delivery_member_media_type(
                    media_types.file_ext(m.path), view.format),
                download_url=(
                    view.download_url if m is receipt.members[0]
                    else f"{view.download_url}?member={_quote_member(m.path)}"
                ) if view.download_url else None,
            )
            members.append(entry)
            if member and m.path == member:
                focused = entry
        # 票据兑换的物理通道：receipt 成员白名单内的路径，且无符号链接
        # （与目录投影/既有下载端点同款纪律；未命中白名单 → None）。
        target = member or (receipt.members[0].path if receipt.members else None)
        if target and _safe_member_name(target):
            candidate = directory / target
            try:
                if (candidate.is_file() and not candidate.is_symlink()
                        and not directory.is_symlink()):
                    member_path = str(candidate)
            except OSError:
                member_path = None
    lifecycle = _lifecycle(
        status,
        progress=view.progress or None,
        message=view.progress_message or view.error,
        error_code=view.error_code,
    )
    evidence = FileEvidence(
        attestation="producer_receipt" if (receipt and receipt.content_sha256) else "stat_only",
        size_bytes=receipt.bytes_total if receipt else None,
        sha256=receipt.content_sha256 if receipt else None,
    )
    base = GeneratedFileDetail(
        id=f"delivery:{job_id}",
        name=view.filename or f"delivery_{job_id}",
        format=str(view.format or ""),
        source="delivery",
        media_type=media_types.delivery_media_type(view.format),
        created_at=_iso_epoch(view.created_at),
        download_url=view.download_url,
        lifecycle=lifecycle,
        evidence=evidence,
        capabilities=FileCapabilities(
            download=bool(view.download_url), range_requests=bool(view.download_url),
            native_ticket=bool(view.download_url),
            preview=_preview_kinds(view.filename or "") if view.filename else [],
        ),
        provenance=FileProvenance(
            kind="delivery", authority_id=str(job_id),
            producer_tool="data_delivery",
            revision=None,
        ),
        members=members,
        path=member_path,
    )
    if member and focused is not None:
        focused_path = member_path if member else None
        return GeneratedFileDetail(
            **{
                **base.model_dump(exclude={"id", "name", "format", "media_type",
                                           "download_url", "evidence", "members"}),
                "id": focused.id, "name": focused.name,
                "format": media_types.file_ext(focused.name),
                "media_type": focused.media_type,
                "download_url": focused.download_url,
                "path": focused_path,
                "evidence": FileEvidence(
                    attestation="producer_receipt" if focused.sha256 else "stat_only",
                    size_bytes=focused.size_bytes, sha256=focused.sha256,
                ),
                "members": members,
            }
        )
    if member:
        raise FileResolutionError("member_not_found")
    return base


async def _delivery_view_by_row(job_id: str) -> Any:
    """票据 s: 兑换专用：行 + receipt 直接构造视图（无四链）。

    调用方已完成 `_delivery_job_session == 票据会话` 归属断言 —— 该断言
    即授权（tickets.py 设计声明）。仅投影只读面，download_url 不铸
    （票据兑换走 member_path，不依赖此 URL）。
    """
    from sqlalchemy import select as sa_select

    from app.core.database import SessionLocal
    from app.models.db_model import AnalysisTask
    from app.schemas.data_delivery_schema import DeliveryJobView, DeliveryReceipt
    from app.services.data_delivery import contracts as dl_contracts
    from app.services.data_delivery import store as dl_store

    def _build() -> Any:
        with SessionLocal() as sync_db:
            record = sync_db.execute(
                sa_select(AnalysisTask).where(
                    AnalysisTask.id == job_id,
                    AnalysisTask.task_type == "data_delivery",
                )
            ).scalar_one_or_none()
            if record is None:
                return None
            params = record.parameters if isinstance(record.parameters, dict) else {}
            receipt = None
            if record.status == "completed":
                delivery_id = params.get("delivery_id") or (
                    (record.result_summary or {}).get("delivery_id"))
                receipt_data = dl_store.read_receipt(str(delivery_id)) if delivery_id else None
                if receipt_data is not None:
                    try:
                        receipt = DeliveryReceipt(**receipt_data)
                    except Exception:  # noqa: BLE001 — 损坏回执 → 诚实 UNKNOWN
                        receipt = None
            error_trace = record.error_trace
            return DeliveryJobView(
                job_id=str(record.id), status=record.status,
                progress=record.progress or 0,
                progress_message=record.progress_message,
                stage=record.progress_message[:64] if record.progress_message else record.status,
                created_at=record.created_at.isoformat() if record.created_at else None,
                completed_at=record.completed_at.isoformat() if record.completed_at else None,
                spec_fingerprint=params.get("spec_fingerprint"),
                format=params.get("format"), filename=params.get("filename"),
                receipt=receipt, download_url=None,
                error_code=dl_contracts.ERR_SOURCE_NOT_FOUND if error_trace else None,
                error=error_trace[:500] if error_trace else None,
            )

    import asyncio

    view = await asyncio.to_thread(_build)
    if view is None:
        raise FileResolutionError("not_found")
    return view


async def _user_org_id(user_id: Optional[str]) -> Optional[int]:
    """u: 绑定兑换时回填调用方 org_id（delivery 项目 org 链需要；
    DB 实时取值 —— 与 _live_identity 同源，不信任票据载荷）。"""
    if not user_id:
        return None
    from sqlalchemy import select as sa_select

    from app.core.database import SessionLocal
    from app.models.db_model import User

    def _query() -> Optional[int]:
        with SessionLocal() as sync_db:
            row = sync_db.execute(
                sa_select(User.org_id).where(User.id == str(user_id))
            ).first()
            return int(row[0]) if row and row[0] is not None else None

    import asyncio

    try:
        return await asyncio.to_thread(_query)
    except Exception:  # noqa: BLE001 — org 缺席 = 链收窄（方向安全）
        return None


async def _delivery_job_session(job_id: str) -> Optional[str]:
    """job → session（票据兑换路径的归属断言用；单行有界查询）。"""
    from sqlalchemy import select as sa_select

    from app.core.database import SessionLocal
    from app.models.db_model import AnalysisTask

    def _query() -> Optional[str]:
        with SessionLocal() as sync_db:
            row = sync_db.execute(
                sa_select(AnalysisTask.session_id).where(
                    AnalysisTask.id == job_id,
                    AnalysisTask.task_type == "data_delivery",
                )
            ).first()
            return str(row[0]) if row and row[0] is not None else None

    import asyncio

    return await asyncio.to_thread(_query)


def _safe_member_name(name: str) -> bool:
    """成员名边界（与目录投影同款）：拒绝分隔符/穿越/空名。"""
    return 0 < len(name) <= 255 and name != "." and all(
        part not in name for part in ("/", "\\", "..", ":", "\0")
    )


def _quote_member(name: str) -> str:
    from urllib.parse import quote

    return quote(name, safe="")


def _iso_epoch(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    from datetime import datetime, timezone

    try:
        parsed = datetime.fromisoformat(str(value))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def _dt_epoch(value: Any) -> Optional[float]:
    """DB DateTime（naive=UTC 约定，同 session_generated_files._epoch）。"""
    if value is None:
        return None
    from datetime import datetime, timezone

    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    return _iso_epoch(str(value))


# ── georef:{id}（需 session hint）────────────────────────────────────

async def _detail_georef(
    db: AsyncSession, artifact_id: str, user_id: Optional[str],
    owner_token: Optional[str], session_hint: Optional[str], *,
    authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    if not session_hint:
        raise FileResolutionError("session_required")
    if authorized_session is not None:
        if session_hint != authorized_session:
            raise FileResolutionError("forbidden")
    else:
        await _own_session(db, session_hint, user_id, owner_token)
    try:
        from app.services.georeferencing import store as georef_store

        plans = georef_store.list_plans(session_hint)
    except Exception as exc:  # noqa: BLE001 — store 不可用按 404（不泄漏内部）
        raise FileResolutionError("not_found") from exc
    for plan in plans:
        artifact = plan.latest_artifact
        if artifact is not None and artifact.artifact_id == artifact_id:
            artifact_path = Path(artifact.file_path)
            exists = artifact_path.is_file() and not artifact_path.is_symlink()
            evidence = (
                FileEvidence(
                    attestation="state_sha256",
                    size_bytes=artifact.byte_size or None,
                    sha256=artifact.sha256,
                ) if exists else FileEvidence(attestation="none")
            )
            url = (
                f"/api/v1/georeferencing/artifacts/{artifact_id}/download"
                f"?session_id={session_hint}" if exists else None
            )
            versions = [a.artifact_id for a in plan.superseded_artifacts[-8:]]
            return GeneratedFileDetail(
                id=f"georef:{artifact_id}",
                name=f"{artifact.plan_id}_{artifact_id}.tif",
                format="tif", source="georef", media_type="image/tiff",
                created_at=_iso_epoch(artifact.created_at),
                download_url=url,
                path=str(artifact_path) if exists else None,
                lifecycle=_lifecycle(
                    GeneratedFileStatus.READY if exists else GeneratedFileStatus.UNAVAILABLE,
                    superseded_by=f"georef:{plan.plan_id}" if plan.active_job_id else None,
                ),
                evidence=evidence,
                capabilities=FileCapabilities(
                    download=bool(url), range_requests=bool(url),
                    native_ticket=bool(url), preview=["geo"],
                ),
                provenance=FileProvenance(
                    kind="georef", authority_id=artifact_id,
                    producer_tool="webgis_georef_execute",
                    session_id=session_hint,
                    revision=_safe_int(plan.revision),
                    mapspec_revision=_safe_int(artifact.mapspec_revision),
                    acceptance={
                        "cog_requested": artifact.cog_requested,
                        "cog_verified": artifact.cog_verified,
                        "target_crs": artifact.target_crs,
                    },
                ),
                versions=[f"georef:{a}" for a in versions],
            )
    raise FileResolutionError("not_found")


# ── brief:{id}[:facts] ───────────────────────────────────────────────

async def _detail_brief(
    db: AsyncSession, rest: str, user_id: Optional[str], owner_token: Optional[str],
    *,
    authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    from app.models.map_brief import MapBriefRelease

    release_id, _, facts = rest.partition(":")
    row = await db.get(MapBriefRelease, release_id)
    if row is None or row.conversation_id is None:
        raise FileResolutionError("not_found")
    if authorized_session is not None:
        if str(row.conversation_id) != authorized_session:
            raise FileResolutionError("forbidden")
    else:
        await _own_session(db, str(row.conversation_id), user_id, owner_token)
    status = GeneratedFileStatus.READY
    if str(row.status or "").lower() in ("pending", "processing", "generating"):
        status = GeneratedFileStatus.PENDING
    elif str(row.status or "").lower() == "failed":
        status = GeneratedFileStatus.FAILED
    session_id = str(row.conversation_id)
    if facts:
        return GeneratedFileDetail(
            id=f"brief:{release_id}:facts", name=f"brief-facts-{release_id}.csv",
            format="csv", source="brief", media_type="text/csv; charset=utf-8",
            created_at=_dt_epoch(row.created_at),
            download_url=f"/api/v1/chat/sessions/{session_id}/releases/{release_id}/facts.csv",
            lifecycle=_lifecycle(status),
            # CAS blob 面：无本地文件路径可 stat → 诚实 none（大小未知≠0）。
            evidence=FileEvidence(attestation="none"),
            capabilities=FileCapabilities(
                download=status == GeneratedFileStatus.READY,
                range_requests=False, native_ticket=status == GeneratedFileStatus.READY,
                preview=["text"],
            ),
            provenance=FileProvenance(
                kind="brief", authority_id=f"{release_id}:facts",
                session_id=session_id,
            ),
        )
    return GeneratedFileDetail(
        id=f"brief:{release_id}", name=f"brief-release-v{row.release_no}.html",
        format="html", source="brief", media_type="text/html; charset=utf-8",
        created_at=_dt_epoch(row.created_at),
        download_url=f"/api/v1/chat/sessions/{session_id}/releases/{release_id}/download",
        lifecycle=_lifecycle(status),
        evidence=FileEvidence(attestation="none"),
        capabilities=FileCapabilities(
            download=status == GeneratedFileStatus.READY,
            range_requests=False, native_ticket=status == GeneratedFileStatus.READY,
            preview=["text"],
        ),
        provenance=FileProvenance(
            kind="brief", authority_id=release_id, session_id=session_id,
        ),
    )


# ── export-action:{action_id}（浏览器导出非成功终态，D02）─────────────

async def _detail_export_action(
    db: AsyncSession, action_id: str, user_id: Optional[str],
    owner_token: Optional[str], session_hint: Optional[str], *,
    authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    """导出尝试 detail：无字节产物（download 恒不可用），生命周期携带
    ACK 权威中的具体失败原因。授权语义与 georef 一致 —— 需 session hint
    （或票据 s: 绑定派生的 authorized_session）。"""
    if not session_hint:
        raise FileResolutionError("session_required")
    if authorized_session is not None:
        if session_hint != authorized_session:
            raise FileResolutionError("forbidden")
    else:
        await _own_session(db, session_hint, user_id, owner_token)
    # Resolve at call time（与 catalog/ACK 路由同纪律）：替换 session-store
    # adapter 的部署/测试读取同一事实源。
    from app.services.session_data import session_data_manager as action_store

    try:
        events = await action_store.get_map_action_events(session_hint)
    except Exception as exc:  # noqa: BLE001 — store 降级按 404（不泄漏内部）
        raise FileResolutionError("not_found") from exc
    projection = None
    for event in events:
        candidate = export_attempts.project_export_attempt(event)
        if candidate is not None and candidate.action_id == action_id:
            projection = candidate
            break
    if projection is None:
        raise FileResolutionError("not_found")
    return GeneratedFileDetail(
        id=f"export-action:{action_id}",
        name=projection.name, format=projection.format, source="export",
        media_type=(
            media_types.export_media_type(projection.format)
            if projection.format else None
        ),
        created_at=projection.created_at,
        download_url=None,
        path=None,
        lifecycle=_lifecycle(
            projection.status,
            message=projection.error or None,
        ),
        # 无字节产物：证据诚实 none（不是缺失 —— 从来就没有字节）。
        evidence=FileEvidence(attestation="none"),
        capabilities=FileCapabilities(
            download=False, range_requests=False, native_ticket=False,
            preview=[], local_only=False,
        ),
        provenance=FileProvenance(
            kind="export", authority_id=action_id,
            producer_tool=projection.command,
            session_id=session_hint,
        ),
    )


# ── 统一入口 ─────────────────────────────────────────────────────────

async def resolve_file_detail(
    db: AsyncSession,
    file_id: str,
    user: dict,
    owner_token: str | None,
    *,
    session_hint: Optional[str] = None,
    authorized_session: Optional[str] = None,
    authorized_digest: Optional[str] = None,
    stat_only: bool = False,
) -> GeneratedFileDetail:
    """票据能力路径（authorized_session）与常规授权互斥：

    authorized_session 非 None 时（仅由已验签票据的 s: 绑定派生），解析器
    跳过 raw-token 复核、改为「资源归属 == 票据会话」断言 + **当前权威
    复核**（D2：owner digest 恒时比对 + 已认领会话拒绝 —— owner rotate /
    匿名转登录后旧票立即失效）；任何不一致仍 404。签名只证明"发过"，
    资源归属每次兑换都复检。
    """
    kind, rest = parse_file_id(file_id)
    if authorized_session is not None:
        # D2：票据会话的**当前**权威必须与票据内嵌 digest 一致（先于
        # 任何资源解析 —— 会话维度失效即整体失效）。
        await _assert_ticket_session_authority(db, authorized_session, authorized_digest)
    actor = DeliveryActor.from_user_dict(user)
    actor.owner_token = owner_token
    user_id = actor.user_id
    if kind == "ref":
        if not rest.startswith("export/"):
            raise FileResolutionError("unknown_kind")
        return await _detail_export(db, rest[len("export/"):], user_id, owner_token,
                                    session_hint, authorized_session=authorized_session,
                                    stat_only=stat_only)
    if kind == "report":
        return await _detail_report(db, rest, user_id, owner_token,
                                    authorized_session=authorized_session,
                                    stat_only=stat_only)
    if kind == "delivery":
        return await _detail_delivery(actor, rest, authorized_session=authorized_session)
    if kind == "georef":
        if authorized_session is not None:
            session_hint = authorized_session
        return await _detail_georef(db, rest, user_id, owner_token, session_hint,
                                    authorized_session=authorized_session)
    if kind == "export-action":
        if authorized_session is not None:
            session_hint = authorized_session
        return await _detail_export_action(db, rest, user_id, owner_token, session_hint,
                                           authorized_session=authorized_session)
    if kind in ("atlas", "temporal", "batch"):
        # GOAL-20261201-04：新 producer adapter（producers.py 内聚各自
        # 权威与归属；typed 异常映射回统一 404 语义）。
        from app.services.generated_files import producers
        from app.services.generated_files.producers import FileResolutionErrorLocal

        resolver = {
            "atlas": producers.atlas_detail,
            "temporal": producers.temporal_detail,
            "batch": producers.batch_detail,
        }[kind]
        try:
            return await resolver(db, rest, user, owner_token,
                                  session_hint,
                                  authorized_session=authorized_session)
        except FileResolutionErrorLocal as exc:
            raise FileResolutionError(exc.reason) from exc
    return await _detail_brief(db, rest, user_id, owner_token,
                               authorized_session=authorized_session)
