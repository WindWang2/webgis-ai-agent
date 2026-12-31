"""跨生产者成果目录 adapter（GOAL-20261201-04 WP1/WP2）。

把 #2311 五类 producer 之外的三类真实权威接入同一目录投影：
- atlas（图册）：durable job ``atlas_export`` → ``result_summary.artifacts``
  里的 PDF / ``atlas_*.manifest.json``（点号 stem —— 因此不入
  ``ref:export`` 台账，本模块以 ``atlas:{job}:manifest`` 成员身份投影；
  PDF 已有台账行 → 组内 ``alias_of`` 声明，不重复列表/配额）。
- temporal（时序动画）：文件系统 state store
  （``temporal_media.store.list_jobs/load_state``）→ 发布到 exports 根的
  animation/manifest/evidence（带 ``sha256:`` checksum —— producer_receipt
  级证据；无台账行 → 本模块唯一目录入口）。
- batch（参数化批量分析）：durable job ``batch_production`` →
  ``result_summary.batch.summary_ref``（全量 receipts）→ child
  ``output_refs``（有界 ≤8/receipt）磁盘解析（ref:raster / ref:export）。

纪律（延续 #2311）：
- **只读投影**：不发明第二状态机/不回写权威；状态一律从权威推导。
- **稳定 File ID**：成员身份 = ``{kind}:{job_id}[:{key}]``，key 来自
  权威结构（artifact key / 有序 receipts 下标），**绝不用 filename 当身份**
  （点号 stem / 同名不同版在此边界消化）。
- **授权**：目录端点已过会话守卫；detail 走 job 三链归属
  （``DurableJobStore.get_for_owner``）或会话属主（temporal，同 georef）。
- **有界**：job 行 / 成员 / bytes 全部有帽，超帽如实披露截断。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_model import AnalysisTask
from app.schemas.chat_schema import GeneratedFileItem
from app.schemas.generated_files_schema import (
    FileEvidence,
    FileProvenance,
    GeneratedFileDetail,
    GeneratedFileMember,
    GeneratedFileStatus,
)
from app.services.generated_files import media_types

#: 会话内单类 job 行读取帽（与 catalog._MAX_PER_SOURCE 同级；超帽披露）。
JOBS_PER_SOURCE_CAP = 2000

#: 单批次可下载成员投影帽（全量 receipts 在 summary ref；此处有界）。
BATCH_MEMBERS_CAP = 200

#: temporal 权威的 artifacts 键序（发布顺序固定，成员身份稳定）。
TEMPORAL_ARTIFACT_KEYS = ("animation", "manifest", "evidence")

#: job 行状态 → 目录生命周期（权威 JobStatus 词汇，catalog.py 同款映射风格）。
_JOB_STATUS_MAP = {
    "pending": GeneratedFileStatus.PENDING,
    "queued": GeneratedFileStatus.PENDING,
    "running": GeneratedFileStatus.PENDING,
    "cancelling": GeneratedFileStatus.PENDING,
    "cancelled": GeneratedFileStatus.CANCELLED,
    "failed": GeneratedFileStatus.FAILED,
    "stale": GeneratedFileStatus.EXPIRED,
    "completed": GeneratedFileStatus.READY,
}

_ATLAS_TASK_TYPE = "atlas_export"
_BATCH_TASK_TYPE = "batch_production"


def project_job_status(raw: Any) -> GeneratedFileStatus:
    return _JOB_STATUS_MAP.get(str(raw or "").lower(), GeneratedFileStatus.UNKNOWN)


# ── 共享：job 行读取（单 AsyncSession 串行纪律） ─────────────────────


async def _session_job_rows(task_type: str, session_id: str) -> list[AnalysisTask]:
    from app.core.database import SessionLocal

    def _query() -> list[AnalysisTask]:
        with SessionLocal() as sync_db:
            rows = sync_db.execute(
                sa_select(AnalysisTask).where(
                    AnalysisTask.task_type == task_type,
                    AnalysisTask.session_id == session_id,
                ).order_by(AnalysisTask.created_at.desc()).limit(JOBS_PER_SOURCE_CAP + 1),
            ).scalars().all()
            return list(rows)

    return await asyncio.to_thread(_query)


def _job_epoch(row: AnalysisTask) -> Optional[float]:
    created = getattr(row, "created_at", None)
    if created is None:
        return None
    from datetime import datetime, timezone

    if isinstance(created, datetime):
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return created.timestamp()
    return None


def _exports_root() -> Path:
    from app.services.export_paths import ensure_exports_root

    return ensure_exports_root()


def _stat_evidence(path: Path, expected_sha256: Optional[str] = None) -> FileEvidence:
    """stat 级物化证据（列表路径零 hash 纪律；sha 缺席 = stat_only）。"""
    try:
        if not path.is_file() or path.is_symlink():
            return FileEvidence(attestation="none")
        size = path.stat().st_size
    except OSError:
        return FileEvidence(attestation="none")
    return FileEvidence(
        attestation="producer_receipt" if expected_sha256 else "stat_only",
        size_bytes=size, sha256=expected_sha256,
    )


#: detail 路径的字节证据预算（与 export detail / evidence.deep_verify 同值）。
_DETAIL_VERIFY_BUDGET = 64 * 1024 * 1024


def _detail_evidence(path: Path, expected_sha256: Optional[str] = None) -> FileEvidence:
    """detail 路径证据：预算内 deep_verify 计算/复核 digest（与 export
    detail 同纪律 —— 票据版本锚因此可锚到 sha 而非仅 size）；超预算 →
    生产者 sha 或 stat_only 诚实降级。调用方须经 asyncio.to_thread。"""
    import time as _time

    try:
        if not path.is_file() or path.is_symlink():
            return FileEvidence(attestation="none")
        size = path.stat().st_size
    except OSError:
        return FileEvidence(attestation="none")
    from app.services.generated_files.evidence import deep_verify

    if size > _DETAIL_VERIFY_BUDGET:
        return FileEvidence(
            attestation="producer_receipt" if expected_sha256 else "stat_only",
            size_bytes=size, sha256=expected_sha256,
        )
    outcome, digest = deep_verify(path, expected_sha256,
                                  budget_bytes=_DETAIL_VERIFY_BUDGET)
    if outcome == "missing":
        return FileEvidence(attestation="none")
    if outcome == "error":  # pragma: no cover — IO 错误分支
        return FileEvidence(attestation="stat_only", size_bytes=size)
    return FileEvidence(
        attestation="producer_receipt" if expected_sha256 else "stat_only",
        size_bytes=size, sha256=digest,
        verified_at=_time.time(),
        # R3 P2：权威期望 sha 与磁盘 digest 不一致必须**显式** mismatch
        # （此前丢失该结论 → mint 端会把事先损坏的字节当锚定对象）。
        verified_outcome=("match" if outcome == "match"
                          else ("mismatch" if outcome == "mismatch" else None)),
    )


def _safe_filename(name: Any) -> Optional[str]:
    """权威给的展示 filename → 可下钻物理名（拒绝分隔符/穿越）。"""
    value = str(name or "")
    if not (0 < len(value) <= 255) or value in (".", ".."):
        return None
    if any(part in value for part in ("/", "\\", "..", ":", "\0")):
        return None
    return value


def _member_entry(
    member_id: str, name: str, *, role: str = "data", size: Optional[int] = None,
    sha256: Optional[str] = None, media_type: Optional[str] = None,
    download_url: Optional[str] = None, status: str = GeneratedFileStatus.READY.value,
    error_code: Optional[str] = None, alias_of: Optional[str] = None,
) -> GeneratedFileMember:
    return GeneratedFileMember(
        id=member_id, name=name, role=role, size_bytes=size, sha256=sha256,
        media_type=media_type, download_url=download_url,
        status=status, error_code=error_code, alias_of=alias_of,
    )


# ── Atlas（图册）─────────────────────────────────────────────────────


async def atlas_rows(session_id: str) -> tuple[list[AnalysisTask], bool]:
    rows = await _session_job_rows(_ATLAS_TASK_TYPE, session_id)
    return rows[:JOBS_PER_SOURCE_CAP], len(rows) > JOBS_PER_SOURCE_CAP


def _export_url_for(path: Path, owner: Optional[str]) -> Optional[str]:
    """既有 export 下载面（signed for session: / bearer for user-owned）。"""
    from app.services import export_storage

    if not (path.is_file() and not path.is_symlink()):
        return None
    return export_storage.export_download_url(path.name, owner)


def _owner_allowed_for_caller(
    owner: Optional[str], session_id: Optional[str], user_id: Optional[str],
) -> bool:
    """URL 铸造的 owner 口径（与 catalog._export_items 同款，R1 P2）：

    仅当 owner == 当前会话（session:{sid}）或 owner == 当前用户时铸币；
    其余（他人 user / series: 等异形语法）→ 不铸 URL（fail-closed）。
    """
    if not owner:
        return False
    if session_id and owner == f"session:{session_id}":
        return True
    return bool(user_id) and owner == user_id


def _atlas_member_defs(row: AnalysisTask) -> list[tuple[str, str]]:
    """completed atlas job → [(artifact_key, filename)]（权威 result_summary）。

    P3 ADR-0330：``index_map``（独立索引图，PNG/SVG/PDF 任一，最近一次
    导出）加入成员投影 —— generated_files 目录/详情把索引图作为图册的
    一等成员行（role=metadata）。
    """
    summary = row.result_summary if isinstance(row.result_summary, dict) else {}
    artifacts = summary.get("artifacts") if isinstance(summary.get("artifacts"), dict) else {}
    out: list[tuple[str, str]] = []
    for key in ("pdf", "manifest", "index_map", "qa_report"):
        filename = _safe_filename(artifacts.get(key))
        if filename:
            out.append((key, filename))
    return out


def atlas_list_items(
    rows: list[AnalysisTask], session_id: Optional[str], user_id: Optional[str],
) -> list[GeneratedFileItem]:
    """目录行：completed → manifest 成员行（PDF 走既有 ref:export 行，不重发）；
    非 completed → 组行（pending/failed/cancelled 可见性，同 delivery 先例）。"""
    items: list[GeneratedFileItem] = []
    for row in rows:
        job_id = str(row.id)
        status = project_job_status(row.status)
        created = _job_epoch(row)
        if status is GeneratedFileStatus.READY:
            for key, filename in _atlas_member_defs(row):
                if key == "pdf":
                    continue  # PDF 行由 ref:export 台账投影（alias 去重）
                path = _exports_root() / filename
                evidence = _stat_evidence(path)
                url = None
                if evidence.attestation != "none":
                    owner = _export_owner_of(filename)
                    if _owner_allowed_for_caller(owner, session_id, user_id):
                        url = _export_url_for(path, owner)
                items.append(GeneratedFileItem(
                    id=f"atlas:{job_id}:{key}",
                    name=filename,
                    format=media_types.file_ext(filename),
                    source="atlas", created_at=created,
                    download_url=url, status=(
                        GeneratedFileStatus.READY.value if url
                        else GeneratedFileStatus.UNAVAILABLE.value),
                    size_bytes=evidence.size_bytes,
                    media_type=media_types.export_media_type(path.suffix),
                ))
        else:
            summary = row.result_summary if isinstance(row.result_summary, dict) else {}
            name = str(summary.get("title") or f"atlas_{job_id}")
            items.append(GeneratedFileItem(
                id=f"atlas:{job_id}", name=name, format="pdf", source="atlas",
                created_at=created, download_url=None, status=status.value,
                progress=int(row.progress or 0) or None,
                media_type="application/pdf",
            ))
    return items


def _export_owner_of(filename: str) -> Optional[str]:
    from app.services import export_storage

    try:
        return export_storage.get_export_owner(filename)
    except Exception:  # noqa: BLE001 — sidecar 不可读 → 无 URL（fail-closed）
        return None


async def atlas_detail(
    db: AsyncSession, rest: str, user: dict, owner_token: Optional[str],
    session_hint: Optional[str], *, authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    """``atlas:{job}``（组/未完成）与 ``atlas:{job}:{member}``（聚焦成员）。"""
    job_id, _, member = rest.partition(":")
    row = await _owned_job_row(
        db, job_id, user, owner_token,
        session_hint=session_hint, authorized_session=authorized_session)
    status = project_job_status(row.status)
    created = _job_epoch(row)
    session_id = str(row.session_id) if row.session_id else session_hint
    summary = row.result_summary if isinstance(row.result_summary, dict) else {}
    base_id = f"atlas:{job_id}"
    name = str(summary.get("title") or f"atlas_{job_id}")
    if status is not GeneratedFileStatus.READY:
        return GeneratedFileDetail(
            id=base_id, name=name, format="pdf", source="atlas",
            media_type="application/pdf", created_at=created,
            download_url=None,
            lifecycle=_lifecycle(status, progress=int(row.progress or 0) or None),
            evidence=FileEvidence(attestation="none"),
            capabilities=_caps(False),
            provenance=FileProvenance(
                kind="atlas", authority_id=job_id,
                producer_tool="atlas_batch", session_id=session_id,
                data_refs=[str(ref) for ref in (summary.get("input_refs") or [])[:8]]
                if isinstance(summary.get("input_refs"), list) else [],
            ),
        )
    members: list[GeneratedFileMember] = []
    paths: dict[str, Path] = {}
    ready_by_key: dict[str, bool] = {}
    member_evidence: dict[str, FileEvidence] = {}
    for key, filename in _atlas_member_defs(row):
        path = _exports_root() / filename
        paths[key] = path
        evidence = await asyncio.to_thread(_detail_evidence, path)
        member_evidence[key] = evidence
        owner = _export_owner_of(filename)
        url = (_export_url_for(path, owner)
               if evidence.attestation != "none"
               and _owner_allowed_for_caller(owner, session_id,
                                             user.get("user_id") or None) else None)
        ready = evidence.attestation != "none"
        ready_by_key[key] = ready
        members.append(_member_entry(
            f"atlas:{job_id}:{key}", filename,
            role="data" if key == "pdf" else "metadata",
            size=evidence.size_bytes, sha256=evidence.sha256,
            media_type=media_types.export_media_type(path.suffix),
            download_url=url,
            status=(GeneratedFileStatus.READY.value if ready
                    else GeneratedFileStatus.UNAVAILABLE.value),
            error_code=None if ready else "bytes_missing",
            alias_of=f"ref:export/{filename}" if key == "pdf" else None,
        ))
    if member:
        focused = next((m for m in members if m.id == f"atlas:{job_id}:{member}"), None)
        if focused is None:
            raise FileResolutionErrorLocal("member_not_found")
        detail = _focused_member_detail(base_id, focused.id, focused, members,
                                        created, session_id,
                                        job_producer="atlas_batch",
                                        authority_id=job_id)
        if member in member_evidence:
            detail.evidence = member_evidence[member]
        focus_path = paths.get(member)
        detail.path = str(focus_path) if (
            focus_path and ready_by_key.get(member)) else None
        return detail
    # 组 detail 的物理通道 = 主产物 PDF（票据按组 id 兑换时流式交付主件）。
    primary_path = paths.get("pdf") if ready_by_key.get("pdf") else next(
        (paths[k] for k in paths if ready_by_key.get(k)), None)
    pages = summary.get("pages") if isinstance(summary.get("pages"), list) else []
    primary = next((m for m in members if m.role == "data"), None)
    return GeneratedFileDetail(
        id=base_id, name=name, format="pdf", source="atlas",
        media_type="application/pdf", created_at=created,
        download_url=primary.download_url if primary else None,
        lifecycle=_lifecycle(
            GeneratedFileStatus.READY if primary else GeneratedFileStatus.UNAVAILABLE),
        evidence=FileEvidence(
            attestation="producer_receipt" if (primary and primary.sha256) else "stat_only",
            size_bytes=primary.size_bytes if primary else None,
            sha256=primary.sha256 if primary else None,
        ),
        capabilities=_caps(bool(primary)),
        provenance=FileProvenance(
            kind="atlas", authority_id=job_id, producer_tool="atlas_batch",
            session_id=session_id,
            revision=_safe_int(getattr(row, "attempt", None)),
            acceptance={
                "page_count_pdf": summary.get("page_count_pdf"),
                "page_count_expected": summary.get("page_count_expected"),
                "lineage_recorded": bool(summary.get("lineage_recorded")),
                "simulated_data": bool(summary.get("simulated_data")),
                "pages": [
                    {k: p.get(k) for k in ("page_id", "title", "page_number",
                                           "status", "error", "feature_count")}
                    for p in pages[:50] if isinstance(p, dict)
                ],
            },
        ),
        members=members,
        path=str(primary_path) if primary_path else None,
    )


# ── Temporal（时序动画）──────────────────────────────────────────────


def _temporal_principal(session_id: str) -> str:
    return f"session:{session_id}"


# #qa25（D3）：store.list_jobs 内部帽（last 50）。显式截断标志的裁决基数。
_TEMPORAL_LIST_CAP = 50


def _temporal_total_job_count(store: Any, principal: str, fallback_len: int) -> int:
    """可读 job 状态精确计数（store 公开导出面：media_root/owner_key/read_json
    均在 ``temporal_media.store.__all__``）。

    store 自身不输出截断标志（temporal 线边界，ops 文档已知边界注记），
    本计数即显式探针：``total > cap`` 才 truncated——恰好 50 个 job 不再
    假阳性（len>=50 启发式的缺陷）。探针失败（fs 异常）→ 退回窗口长度
    （不因探针故障谎报截断）。
    """
    try:
        root = store.media_root() / store.owner_key(principal)
        total = 0
        for state_path in root.glob("*/state.json"):
            try:
                store.read_json(state_path)
            except Exception:  # noqa: BLE001 — 不可读状态与 list_jobs 同口径跳过
                continue
            total += 1
        return total
    except Exception:  # noqa: BLE001 — 探针失败退窗口长度（诚实保守）
        return fallback_len


def temporal_list_items(session_id: str) -> tuple[list[GeneratedFileItem], bool]:
    """文件系统权威 → (目录行, 命中内部 50-job 帽)。completed → 成员行；
    其余 → 组行。"""
    from app.services.temporal_media import store as temporal_store

    principal = _temporal_principal(session_id)
    try:
        jobs = temporal_store.list_jobs(principal)
    except Exception:  # noqa: BLE001 — store 不可用 = 目录降级，不冒充空
        return [], False
    # #qa25（D3）：显式截断标志（精确计数 > 帽）替代 len>=50 启发式——
    # 恰好 50 个 job 不再假阳性；经 meta.truncated_sources 如实披露。
    capped = (
        _temporal_total_job_count(temporal_store, principal, len(jobs))
        > _TEMPORAL_LIST_CAP
    )
    items: list[GeneratedFileItem] = []
    for job in jobs:
        job_id = str(job.get("job_id") or "")
        if not job_id or job_id.startswith("preview_"):
            continue  # preview 目录与真任务同 glob（24h TTL）——不冒充成果
        status = _temporal_status(str(job.get("status") or ""))
        created = _safe_float(job.get("created_at"))
        if status is GeneratedFileStatus.READY:
            try:
                state = temporal_store.load_state(principal, job_id)
            except Exception:  # noqa: BLE001
                state = {}
            artifacts = state.get("artifacts") if isinstance(state.get("artifacts"), dict) else {}
            for key in TEMPORAL_ARTIFACT_KEYS:
                artifact = artifacts.get(key)
                if not isinstance(artifact, dict):
                    continue
                item = _temporal_member_item(job_id, key, artifact, created,
                                             session_id=session_id)
                if item is not None:
                    items.append(item)
        else:
            items.append(GeneratedFileItem(
                id=f"temporal:{job_id}", name=f"temporal_{job_id}",
                format=str(job.get("phase") or ""), source="temporal",
                created_at=created, download_url=None, status=status.value,
                progress=_safe_int(job.get("progress")),
                media_type=None,
            ))
    return items, capped


def _temporal_status(raw: str) -> GeneratedFileStatus:
    return {
        "pending": GeneratedFileStatus.PENDING,
        "running": GeneratedFileStatus.PENDING,
        "completed": GeneratedFileStatus.READY,
        "cancelled": GeneratedFileStatus.CANCELLED,
        "failed": GeneratedFileStatus.FAILED,
    }.get(raw.lower(), GeneratedFileStatus.UNKNOWN)


def _temporal_member_item(
    job_id: str, key: str, artifact: dict, created: Optional[float],
    *, session_id: Optional[str] = None,
) -> Optional[GeneratedFileItem]:
    filename = _safe_filename(artifact.get("filename"))
    if not filename:
        return None
    path = _exports_root() / filename
    sha = _sha_from_checksum(artifact.get("checksum"))
    evidence = _stat_evidence(path, expected_sha256=sha)
    url = None
    if evidence.attestation != "none":
        owner = _export_owner_of(filename)
        if _owner_allowed_for_caller(owner, session_id, None):
            url = _export_url_for(path, owner)
    return GeneratedFileItem(
        id=f"temporal:{job_id}:{key}",
        name=filename,
        format=media_types.file_ext(filename),
        source="temporal", created_at=created,
        download_url=url, status=(
            GeneratedFileStatus.READY.value if url
            else GeneratedFileStatus.UNAVAILABLE.value),
        size_bytes=evidence.size_bytes,
        media_type=str(artifact.get("media_type")
                       or media_types.export_media_type(path.suffix)),
    )


def _sha_from_checksum(value: Any) -> Optional[str]:
    """``sha256:<hex>`` → hex（其他形态 = 无 digest，诚实 stat_only）。"""
    text = str(value or "")
    if text.startswith("sha256:") and len(text) == 7 + 64:
        return text[7:]
    return None


async def temporal_detail(
    db: AsyncSession, rest: str, user: dict, owner_token: Optional[str],
    session_hint: Optional[str], *, authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    """``temporal:{job}`` / ``temporal:{job}:{key}`` —— 会话锚权威
    （同 georef：需 session hint；票据路径 hint=票据会话）。"""
    if authorized_session is not None:
        session_hint = authorized_session
    if not session_hint:
        raise FileResolutionErrorLocal("session_required")
    # 会话属主（常规路径；票据路径的归属断言已在 resolver 入口完成）。
    if authorized_session is None:
        from app.services.auth_history_bridge import verify_session_owner

        try:
            await verify_session_owner(db, session_hint, user_id=user.get("user_id"),
                                       owner_token=owner_token)
        except Exception as exc:  # noqa: BLE001 — typed 404
            raise FileResolutionErrorLocal("forbidden_session") from exc

    from app.services.temporal_media import store as temporal_store

    job_id, _, member = rest.partition(":")
    principal = _temporal_principal(session_hint)
    try:
        state = temporal_store.load_state(principal, job_id)
    except Exception as exc:  # noqa: BLE001 — 不可读 = 不存在（404 不泄漏）
        raise FileResolutionErrorLocal("not_found") from exc
    status = _temporal_status(str(state.get("status") or ""))
    created = _safe_float(state.get("created_at"))
    base_id = f"temporal:{job_id}"
    if status is not GeneratedFileStatus.READY:
        return GeneratedFileDetail(
            id=base_id, name=f"temporal_{job_id}", format="", source="temporal",
            created_at=created, download_url=None,
            lifecycle=_lifecycle(status, progress=_safe_int(state.get("progress")),
                                 message=str(state.get("message") or "") or None),
            evidence=FileEvidence(attestation="none"),
            capabilities=_caps(False),
            provenance=FileProvenance(
                kind="temporal", authority_id=job_id,
                producer_tool="temporal_media", session_id=session_hint,
                revision=_safe_int(state.get("attempt")),
                data_refs=[f"temporal-plan:{state.get('plan_hash', '')[:32]}"] if state.get("plan_hash") else [],
                acceptance={"phase": state.get("phase"),
                            "total_frames": _safe_int(state.get("total_frames"))},
            ),
        )
    artifacts = state.get("artifacts") if isinstance(state.get("artifacts"), dict) else {}
    members: list[GeneratedFileMember] = []
    member_evidence: dict[str, FileEvidence] = {}
    focused_path: Optional[Path] = None
    primary_path: Optional[Path] = None
    for key in TEMPORAL_ARTIFACT_KEYS:
        artifact = artifacts.get(key)
        if not isinstance(artifact, dict):
            continue
        filename = _safe_filename(artifact.get("filename"))
        if not filename:
            continue
        path = _exports_root() / filename
        sha = _sha_from_checksum(artifact.get("checksum"))
        evidence = await asyncio.to_thread(_detail_evidence, path, sha)
        member_evidence[key] = evidence
        owner = _export_owner_of(filename)
        url = (_export_url_for(path, owner)
               if evidence.attestation != "none"
               and _owner_allowed_for_caller(owner, session_hint, None) else None)
        ready = evidence.attestation != "none"
        members.append(_member_entry(
            f"temporal:{job_id}:{key}", filename,
            role="data" if key == "animation" else "metadata",
            size=evidence.size_bytes, sha256=evidence.sha256,
            media_type=str(artifact.get("media_type")
                           or media_types.export_media_type(path.suffix)),
            download_url=url,
            status=(GeneratedFileStatus.READY.value if ready
                    else GeneratedFileStatus.UNAVAILABLE.value),
            error_code=None if ready else "bytes_missing",
        ))
        if key == "animation" and ready:
            primary_path = path
        if member and key == member:
            focused_path = path if ready else None
    if member:
        focused = next((m for m in members if m.id == f"temporal:{job_id}:{member}"), None)
        if focused is None:
            raise FileResolutionErrorLocal("member_not_found")
        detail = _focused_member_detail(base_id, focused.id, focused, members,
                                        created, session_hint,
                                        job_producer="temporal_media",
                                        authority_id=job_id)
        if member in member_evidence:
            detail.evidence = member_evidence[member]
        detail.path = str(focused_path) if focused_path else None
        return detail
    download_url = next((m.download_url for m in members
                         if m.role == "data" and m.download_url), None)
    primary = next((m for m in members if m.role == "data"), None)
    verification = state.get("verification") if isinstance(state.get("verification"), dict) else {}
    return GeneratedFileDetail(
        id=base_id, name=(primary.name if primary else f"temporal_{job_id}"),
        format=(media_types.file_ext(primary.name) if primary else ""),
        source="temporal", media_type=(primary.media_type if primary else None),
        created_at=created, download_url=download_url,
        lifecycle=_lifecycle(
            GeneratedFileStatus.READY if primary else GeneratedFileStatus.UNAVAILABLE),
        evidence=FileEvidence(
            attestation="producer_receipt" if (primary and primary.sha256) else "stat_only",
            size_bytes=primary.size_bytes if primary else None,
            sha256=primary.sha256 if primary else None,
        ),
        capabilities=_caps(bool(primary)),
        provenance=FileProvenance(
            kind="temporal", authority_id=job_id,
            producer_tool="temporal_media", session_id=session_hint,
            revision=_safe_int(state.get("attempt")),
            mapspec_revision=_safe_int(state.get("mapspec_revision")),
            data_refs=[f"temporal-plan:{str(state.get('plan_hash'))[:32]}"] if state.get("plan_hash") else [],
            acceptance={
                "phase": state.get("phase"),
                "total_frames": _safe_int(state.get("total_frames")),
                "verification_passed": bool(verification.get("passed")),
                "decoded_frames": _safe_int(verification.get("decoded_frames")),
            },
        ),
        members=members,
        path=str(primary_path) if primary_path else None,
    )


# ── Batch（参数化批量分析）───────────────────────────────────────────


async def batch_rows(session_id: str) -> tuple[list[AnalysisTask], bool]:
    rows = await _session_job_rows(_BATCH_TASK_TYPE, session_id)
    return rows[:JOBS_PER_SOURCE_CAP], len(rows) > JOBS_PER_SOURCE_CAP


async def _batch_member_pairs(
    row: AnalysisTask,
) -> list[tuple[GeneratedFileMember, Path, FileEvidence]]:
    """completed 批次 → 有界可下载 (member, path) 对（child output_refs
    磁盘解析）。

    身份 = ``batch:{job}:{idx}``（receipts 按 child_key 排序后的全局下标
    —— 权威有序、同 receipt 集内稳定；filename 永不作身份）。
    """
    from app.services.session_data import session_data_manager

    summary = row.result_summary if isinstance(row.result_summary, dict) else {}
    batch_info = summary.get("batch") if isinstance(summary.get("batch"), dict) else {}
    summary_ref = str(batch_info.get("summary_ref") or "")
    if not summary_ref:
        return []
    session_id = str(row.session_id or "")
    try:
        payload = await session_data_manager.get(session_id, summary_ref)
    except Exception:  # noqa: BLE001 — ref 过期/不可读 → 成员空（诚实）
        payload = None
    receipts = payload.get("receipts") if isinstance(payload, dict) else None
    if not isinstance(receipts, list):
        return []
    receipts = sorted(
        [r for r in receipts if isinstance(r, dict)],
        key=lambda r: str(r.get("child_key") or ""),
    )
    pairs: list[tuple[GeneratedFileMember, Path]] = []
    for receipt in receipts:
        if str(receipt.get("status") or "").lower() != "succeeded":
            continue  # 失败/取消 child 无可下载成员（组详情披露 counts）
        child_session = str(receipt.get("child_session") or "")
        refs = receipt.get("output_refs") if isinstance(receipt.get("output_refs"), dict) else {}
        for ref in list(refs.values())[:8]:
            resolved = _resolve_child_ref(child_session, str(ref))
            if resolved is None:
                continue
            path, media_type, url = resolved
            evidence = await asyncio.to_thread(_detail_evidence, path)
            if evidence.attestation == "none":
                continue
            member_id = f"batch:{row.id}:{len(pairs)}"
            pairs.append((_member_entry(
                member_id, path.name,
                role="data", size=evidence.size_bytes, sha256=evidence.sha256,
                media_type=media_type, download_url=url,
                status=GeneratedFileStatus.READY.value,
            ), path, evidence))
            if len(pairs) >= BATCH_MEMBERS_CAP:
                return pairs
    return pairs


async def _batch_members(row: AnalysisTask) -> list[GeneratedFileMember]:
    return [m for m, _path, _evidence in await _batch_member_pairs(row)]


def _resolve_child_ref(
    child_session: str, ref: str,
) -> Optional[tuple[Path, Optional[str], Optional[str]]]:
    """child output_ref → (path, media_type, download_url)；不可解析 → None。

    现支持两类磁盘态 ref：``ref:raster/<id>``（会话栅格 PNG）与
    ``ref:export/<name>``（exports 根 + sidecar owner）。其余（cube /
    fabric-parquet 等）如实不投影（detail acceptance 披露 unsupported）。
    """
    from app.services import artifact_registry

    if artifact_registry.is_export_ref(ref):
        name = ref[len("ref:export/"):]
        filename = _safe_filename(name)
        if not filename:
            return None
        path = _exports_root() / filename
        if not (path.is_file() and not path.is_symlink()):
            return None
        # 子产物 owner 是**合成 child 会话**（bpx-…），既非当前会话也非
        # 调用用户 —— 按 owner 口径不铸 legacy URL（R2 P2）；字节仍可经
        # 票据通道（detail.path）由批次属主下载。
        return path, media_types.export_media_type(path.suffix), None
    if artifact_registry.is_raster_ref(ref):
        path = artifact_registry.raster_png_path(child_session, ref)
        if path is None or not (path.is_file() and not path.is_symlink()):
            return None
        # raster 无既有下载面 → 票据通道（detail.path）；列表不给假 URL。
        return path, "image/png", None
    return None


def batch_list_items(rows: list[AnalysisTask]) -> list[GeneratedFileItem]:
    """目录行：批次 = 单组行（成员经 detail 展开 —— 批次成员可达数百，
    列表行级展开会淹没目录；同 #2311 delivery 组语义）。"""
    items: list[GeneratedFileItem] = []
    for row in rows:
        job_id = str(row.id)
        status = project_job_status(row.status)
        summary = row.result_summary if isinstance(row.result_summary, dict) else {}
        batch_info = summary.get("batch") if isinstance(summary.get("batch"), dict) else {}
        name = str(batch_info.get("model_slug") or f"batch_{job_id}")
        items.append(GeneratedFileItem(
            id=f"batch:{job_id}", name=name, format="", source="batch",
            created_at=_job_epoch(row), download_url=None,
            status=status.value,
            progress=int(row.progress or 0) or None,
            media_type=None,
        ))
    return items


async def batch_detail(
    db: AsyncSession, rest: str, user: dict, owner_token: Optional[str],
    session_hint: Optional[str], *, authorized_session: Optional[str] = None,
) -> GeneratedFileDetail:
    job_id, _, member_idx = rest.partition(":")
    row = await _owned_job_row(
        db, job_id, user, owner_token,
        session_hint=session_hint, authorized_session=authorized_session)
    status = project_job_status(row.status)
    created = _job_epoch(row)
    session_id = str(row.session_id) if row.session_id else session_hint
    summary = row.result_summary if isinstance(row.result_summary, dict) else {}
    batch_info = summary.get("batch") if isinstance(summary.get("batch"), dict) else {}
    counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
    base_id = f"batch:{job_id}"
    name = str(batch_info.get("model_slug") or f"batch_{job_id}")
    if status is not GeneratedFileStatus.READY:
        return GeneratedFileDetail(
            id=base_id, name=name, format="", source="batch",
            created_at=created, download_url=None,
            lifecycle=_lifecycle(status, progress=int(row.progress or 0) or None),
            evidence=FileEvidence(attestation="none"),
            capabilities=_caps(False),
            provenance=FileProvenance(
                kind="batch", authority_id=job_id,
                producer_tool="batch_production", session_id=session_id,
                data_refs=[str(batch_info.get("plan_fingerprint") or "")[:48]]
                if batch_info.get("plan_fingerprint") else [],
                acceptance={"counts": counts},
            ),
        )
    pairs = await _batch_member_pairs(row)
    members = [m for m, _path, _evidence in pairs]
    if member_idx:
        try:
            index = int(member_idx)
        except ValueError:
            raise FileResolutionErrorLocal("member_not_found") from None
        if not (0 <= index < len(pairs)):
            raise FileResolutionErrorLocal("member_not_found")
        focused, focus_path, focus_evidence = pairs[index]
        detail = _focused_member_detail(base_id, focused.id, focused, members,
                                        created, session_id,
                                        job_producer="batch_production",
                                        authority_id=job_id)
        detail.evidence = focus_evidence
        detail.path = str(focus_path)
        return detail
    return GeneratedFileDetail(
        id=base_id, name=name, format="", source="batch",
        created_at=created, download_url=None,
        lifecycle=_lifecycle(
            GeneratedFileStatus.READY if members else GeneratedFileStatus.UNAVAILABLE),
        evidence=FileEvidence(attestation="stat_only"),
        # 组本身无物理通道（成员各自成票）；组铸票必须 409 而非死票（R2 P2）。
        capabilities=_caps(False),
        provenance=FileProvenance(
            kind="batch", authority_id=job_id,
            producer_tool="batch_production", session_id=session_id,
            revision=_safe_int(getattr(row, "attempt", None)),
            data_refs=[str(batch_info.get("plan_fingerprint") or "")[:48]]
            if batch_info.get("plan_fingerprint") else [],
            acceptance={
                "counts": counts,
                "children_total": summary.get("children_total"),
                "children_omitted": summary.get("children_omitted"),
                "member_cap": BATCH_MEMBERS_CAP,
            },
        ),
        members=members,
    )


# ── 共享：detail 组装 ────────────────────────────────────────────────


class FileResolutionErrorLocal(Exception):
    """与 detail.FileResolutionError 同语义（避免反向 import 环）。"""

    def __init__(self, reason: str = "not_found") -> None:
        super().__init__(reason)
        self.reason = reason


def _lifecycle(
    status: GeneratedFileStatus, *,
    progress: Optional[int] = None, message: Optional[str] = None,
    error_code: Optional[str] = None,
):
    from app.schemas.generated_files_schema import FileLifecycle

    return FileLifecycle(status=status, progress=progress,
                         progress_message=message, error_code=error_code)


def _caps(downloadable: bool):
    from app.schemas.generated_files_schema import FileCapabilities

    return FileCapabilities(
        download=downloadable, range_requests=downloadable,
        native_ticket=downloadable,
    )


def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def _owned_job_row(
    db: AsyncSession, job_id: str, user: dict, owner_token: Optional[str],
    *, session_hint: Optional[str], authorized_session: Optional[str],
) -> AnalysisTask:
    """job 三链归属（JobStore.get_for_owner；统一 typed 404）。"""
    from app.services.jobs.store import DurableJobStore, JobNotFound

    if authorized_session is not None:
        session_ids: Optional[list[str]] = [authorized_session]
        owner_id: Optional[str] = None
        token: Optional[str] = None
    else:
        owner_id = user.get("user_id") or None
        token = owner_token
        session_ids = None
        if session_hint:
            # R1 P0 修复：session_id 查询参数**不是**归属证明（#1109 IDOR
            # 纪律）。先按会话权威复核属主，再把它作为 job 归属链之一 ——
            # 否则知道他人 session id 即可读其 atlas/batch 作业元数据。
            from app.services.generated_files.detail import _own_session

            try:
                await _own_session(db, session_hint, owner_id, token)
            except Exception as exc:  # noqa: BLE001 — typed 404
                raise FileResolutionErrorLocal("forbidden_session") from exc
            session_ids = [session_hint]
    try:
        return await DurableJobStore.get_for_owner(
            db, job_id, owner_id=owner_id, owner_token=token,
            session_ids=session_ids)
    except JobNotFound as exc:
        raise FileResolutionErrorLocal("not_found") from exc


def _focused_member_detail(
    base_id: str, member_id: str, focused: GeneratedFileMember,
    members: list[GeneratedFileMember], created: Optional[float],
    session_id: Optional[str], *, job_producer: str, authority_id: str,
) -> GeneratedFileDetail:
    """成员聚焦 detail（delivery 同款：id/name/bytes 换成员，组员保留）。"""
    return GeneratedFileDetail(
        id=member_id,
        name=focused.name,
        format=media_types.file_ext(focused.name),
        source=base_id.split(":", 1)[0],
        media_type=focused.media_type,
        created_at=created,
        download_url=focused.download_url,
        lifecycle=_lifecycle(
            GeneratedFileStatus.READY
            if focused.status == GeneratedFileStatus.READY.value
            else GeneratedFileStatus.UNAVAILABLE,
            error_code=focused.error_code,
        ),
        evidence=FileEvidence(
            attestation="producer_receipt" if focused.sha256 else "stat_only",
            size_bytes=focused.size_bytes, sha256=focused.sha256,
        ),
        capabilities=_caps(focused.status == GeneratedFileStatus.READY.value),
        provenance=FileProvenance(
            kind=base_id.split(":", 1)[0], authority_id=authority_id,
            producer_tool=job_producer, session_id=session_id,
        ),
        members=members,
        path=None,
    )


__all__ = [
    "BATCH_MEMBERS_CAP",
    "JOBS_PER_SOURCE_CAP",
    "TEMPORAL_ARTIFACT_KEYS",
    "FileResolutionErrorLocal",
    "atlas_detail",
    "atlas_list_items",
    "atlas_rows",
    "batch_detail",
    "batch_list_items",
    "batch_rows",
    "project_job_status",
    "temporal_detail",
    "temporal_list_items",
]
