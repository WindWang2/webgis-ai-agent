"""会话生成文件目录（read-only aggregation，GOAL-20261130-02）。

单一投影层：producer 权威（delivery receipt / reports 表 / artifact
ledger / georef state / brief release / map-action ACK 导出终态）
→ ``GeneratedFileItem``。

纪律（承接 #2289 read-only 语义）：
- **稳定 File ID**：沿用 #2289 既有格式（``delivery:{job}:{member}`` /
  ``ref:export/{filename}`` / ``report:{id}``），新 kind 用显式前缀
  （``georef:{artifact_id}`` / ``brief:{release_id}``）。filename /
  签名 URL 永不作为身份。
- **生命周期投影**：状态一律从权威推导（derive_lifecycle），本模块
  不持久化、不发明第二状态机。pending/failed/cancelled 作业同榜可见
  （此前只有 completed 成员可见 —— 生成中不可见的漏点修复）。
- **物化证明**：列表只做 stat 级检查 + 权威自带 sha/size 投影；
  全量 hash 复核只在 detail/下载路径按预算执行。
- **授权**：沿用各权威的 owner 裁决（export owner ∈ {session, user}、
  report 完成态 + 路径校验、delivery 成员白名单、georef/brief 走
  require_owned_session 语义 —— 目录端点本身已过同一守卫）。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_model import AnalysisTask
from app.models.report import Report
from app.schemas.chat_schema import GeneratedFileItem
from app.schemas.data_delivery_schema import DeliveryJobView
from app.schemas.generated_files_schema import (
    DOWNLOADABLE_STATUSES,
    GeneratedFileStatus,
)
from app.services import artifact_registry, export_storage, report_service
from app.services.data_delivery import store as delivery_store
from app.services.data_delivery.service import list_completed_session_deliveries
from app.services.data_delivery.source_resolver import DeliveryActor
from app.services.generated_files import export_attempts, media_types

#: 会话目录单次聚合的投影子帽（权威列表本身已有界；防御未来上限放宽）。
_MAX_PER_SOURCE = 2000

_DELIVERY_TASK_TYPE = "data_delivery"

#: 非 completed 作业的单帽（进行中/失败的交付目录可见性）。
_MAX_PENDING_DELIVERIES = 100


@dataclass
class CatalogPage:
    """目录页（items 与 #2289 契约同形 + additive 字段）。"""

    items: list[GeneratedFileItem]
    total_estimate: int = 0
    next_cursor: str | None = None


@dataclass
class SessionCatalog:
    """会话目录聚合结果（GOAL-20261201-04）：items + 子帽截断披露（D4）。

    ``truncated_sources``：命中单源行帽的来源名（atlas/batch/temporal…）。
    total_estimate 只统计可见条目；被帽截掉的条目由此显式披露，
    避免"可见总数"误导（不无界全量加载 —— 保持 #2311 预算）。
    """

    items: list[GeneratedFileItem]
    truncated_sources: list[str]


# ── 排序 / cursor ─────────────────────────────────────────────────────

def _sort_key(item: GeneratedFileItem) -> tuple[int, float, str]:
    created = item.created_at
    return (0 if created is not None else 1, -(created or 0.0), item.id)


def encode_cursor(item: GeneratedFileItem) -> str:
    payload = json.dumps(
        {"c": item.created_at, "i": item.id},
        ensure_ascii=True, separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(payload.encode()).decode()


def decode_cursor(cursor: str) -> Optional[tuple[int, float, str]]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        payload = json.loads(raw)
        created = payload.get("c")
        item_id = payload.get("i")
        if not isinstance(item_id, str) or len(item_id) > 512:
            return None
        if created is not None and not isinstance(created, (int, float)):
            return None
        none_flag = 1 if created is None else 0
        return (none_flag, -(float(created) if created is not None else 0.0), item_id)
    except Exception:  # noqa: BLE001 — 畸形 cursor 按无 cursor 处理
        return None


def paginate(
    items: list[GeneratedFileItem],
    *,
    limit: Optional[int] = None,
    cursor: Optional[str] = None,
) -> CatalogPage:
    """稳定排序 + keyset cursor 分页（响应有界；聚合本身幂等）。"""
    ordered = sorted(items, key=_sort_key)
    total = len(ordered)
    start = 0
    if cursor:
        anchor = decode_cursor(cursor)
        if anchor is not None:
            # keyset：严格排在 anchor 之后（排序键元组比较）。
            start = 0
            for index, item in enumerate(ordered):
                if _sort_key(item) > anchor:
                    start = index
                    break
            else:
                start = total
    if limit is None:
        return CatalogPage(items=ordered[start:], total_estimate=total)
    window = ordered[start:start + max(1, min(int(limit), 500))]
    next_cursor = encode_cursor(window[-1]) if start + len(window) < total else None
    return CatalogPage(items=window, total_estimate=total, next_cursor=next_cursor)


def apply_filters(
    items: list[GeneratedFileItem],
    *,
    source: Optional[str] = None,
    status: Optional[str] = None,
    fmt: Optional[str] = None,
    since: Optional[float] = None,
    until: Optional[float] = None,
) -> list[GeneratedFileItem]:
    wanted_source = (source or "").strip().lower() or None
    wanted_status = (status or "").strip().lower() or None
    wanted_fmt = (fmt or "").strip().lstrip(".").lower() or None
    out = []
    for item in items:
        if wanted_source and item.source != wanted_source:
            continue
        if wanted_status and (item.status or GeneratedFileStatus.UNKNOWN.value) != wanted_status:
            continue
        if wanted_fmt and item.format.lower() != wanted_fmt:
            continue
        # R1-A P3：时间过滤对无时间戳条目 = 不匹配（诚实过滤，不放行）。
        if since is not None and (item.created_at is None or item.created_at < since):
            continue
        if until is not None and (item.created_at is None or item.created_at > until):
            continue
        out.append(item)
    return out


# ── 生命周期推导 ──────────────────────────────────────────────────────

def _status_of(item: GeneratedFileItem) -> GeneratedFileStatus:
    raw = (item.status or "").strip().lower()
    try:
        return GeneratedFileStatus(raw)
    except ValueError:
        return GeneratedFileStatus.UNKNOWN


def downloadable(item: GeneratedFileItem) -> bool:
    """下载资格 = 声明状态可下载 + 实际 URL + 授权（URL 铸币时已裁）。"""
    return bool(item.download_url) and _status_of(item) in DOWNLOADABLE_STATUSES


# ── 既有三类 producer 投影（#2289 行为保持 + additive 字段） ──────────

def _epoch(created: datetime | None) -> float | None:
    if created is None:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created.timestamp()


def _parse_dt(value: Any) -> float | None:
    """宽容 ISO 解析（权威脏数据 → None，绝不 500 整个目录）。"""
    if not value:
        return None
    try:
        return _epoch(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


def _safe_delivery_name(name: str) -> bool:
    return 0 < len(name) <= 255 and name != "." and all(
        part not in name for part in ("/", "\\", "..", ":", "\0")
    )


def _delivery_files(jobs: Sequence[DeliveryJobView]) -> list[GeneratedFileItem]:
    items = []
    for job in jobs:
        receipt = job.receipt
        if not receipt or receipt.job_id != job.job_id or not job.download_url:
            continue
        if not _safe_delivery_name(receipt.delivery_id):
            continue
        directory = delivery_store.final_dir(receipt.delivery_id)
        if not receipt.members:
            continue
        primary = next((m for m in receipt.members if m.role == "data"), receipt.members[0])
        created = _parse_dt(job.created_at)
        for member in receipt.members:
            name = member.path
            if not _safe_delivery_name(name):
                continue
            path = directory / name
            url = None
            if path.is_file() and not path.is_symlink() and not directory.is_symlink():
                url = job.download_url
                if member is not primary:
                    url += "?" + urlencode_member(name)
            # 证据：回执携带 sha/size → producer_receipt 级；stat 复核
            # 存在性（真实字节仍在下载端点再验）。
            stat_size = member.bytes or None
            if path.is_file() and not path.is_symlink():
                try:
                    stat_size = path.stat().st_size
                except OSError:
                    pass
            items.append(GeneratedFileItem(
                id=f"delivery:{job.job_id}:{name}", name=name,
                format=media_types.file_ext(name), source="delivery",
                created_at=created, download_url=url,
                status=GeneratedFileStatus.READY.value if url else GeneratedFileStatus.UNAVAILABLE.value,
                size_bytes=stat_size,
                media_type=media_types.delivery_member_media_type(
                    media_types.file_ext(name), job.format),
            ))
    return items


def urlencode_member(name: str) -> str:
    from urllib.parse import quote

    return f"member={quote(name, safe='')}"


def _pending_delivery_items(rows: Sequence[AnalysisTask]) -> list[GeneratedFileItem]:
    """非 completed 交付作业的目录可见性（此前生成中/失败完全不可见）。"""
    items: list[GeneratedFileItem] = []
    for row in rows[:_MAX_PENDING_DELIVERIES]:
        params = row.parameters if isinstance(row.parameters, dict) else {}
        job_name = str(params.get("filename") or params.get("delivery_id") or f"delivery_{row.id}")
        fmt = params.get("format")
        status_map = {
            "pending": GeneratedFileStatus.PENDING,
            "queued": GeneratedFileStatus.PENDING,
            "running": GeneratedFileStatus.PENDING,
            "cancelling": GeneratedFileStatus.PENDING,
            "cancelled": GeneratedFileStatus.CANCELLED,
            "failed": GeneratedFileStatus.FAILED,
            "stale": GeneratedFileStatus.EXPIRED,
        }
        projected = status_map.get(str(row.status or "").lower(), GeneratedFileStatus.UNKNOWN)
        items.append(GeneratedFileItem(
            id=f"delivery:{row.id}", name=job_name,
            format=media_types.file_ext(str(fmt or "")) or "",
            source="delivery",
            created_at=_epoch(row.created_at),
            download_url=None,  # 未完成永不铸币（晚到 success 不能复活下载）
            status=projected.value,
            size_bytes=None,
            media_type=media_types.delivery_media_type(str(fmt) if fmt else None),
            progress=int(row.progress or 0) or None,
        ))
    return items


def _export_items(
    records: Sequence[artifact_registry.ArtifactRecord],
    session_id: str,
    user_id: str | None,
) -> list[GeneratedFileItem]:
    session_owner = f"session:{session_id}"
    items = []
    for record in records[:_MAX_PER_SOURCE]:
        ref = record.artifact_id
        if record.session_id != session_id or not artifact_registry.is_export_ref(ref):
            continue
        path = artifact_registry.export_file_path(ref)
        if path is None:
            continue
        # Ledger membership is provenance, not download authority. Only mint a
        # bearer URL after checking the receipt against this exact session.
        owner = export_storage.get_export_owner(path.name)
        if not owner or owner not in (session_owner, user_id):
            continue
        url = None
        exists = False
        size: Optional[int] = None
        if path.is_file() and not path.is_symlink():
            exists = True
            url = export_storage.export_download_url(path.name, owner)
            try:
                size = path.stat().st_size
            except OSError:
                size = None
        # ref 生命周期（valid/stale/expired/superseded/failed）如实投影；
        # 字节缺失 → unavailable（旧行为 = url None，additive 不改语义）。
        ref_status = _export_status(record.status, exists)
        items.append(GeneratedFileItem(
            id=ref, name=path.name, format=media_types.file_ext(path.name),
            source="export",
            created_at=record.created_at or None, download_url=url,
            status=ref_status.value,
            size_bytes=size,
            media_type=media_types.export_media_type(path.suffix),
        ))
    return items


def _export_status(ref_status: str, exists: bool) -> GeneratedFileStatus:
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


def _export_attempt_items(events: Sequence[dict]) -> list[GeneratedFileItem]:
    """浏览器导出非成功终态的目录可见性（D02；权威 = map-action ACK store）。

    只投影永远不会有字节产物的终态 —— download_url 恒 None。成功导出的
    字节由 artifact ledger（ref:export/*）投影，两侧不重叠。
    """
    items: list[GeneratedFileItem] = []
    for event in events:
        projection = export_attempts.project_export_attempt(event)
        if projection is None:
            continue
        items.append(GeneratedFileItem(
            id=f"export-action:{projection.action_id}",
            name=projection.name, format=projection.format, source="export",
            created_at=projection.created_at, download_url=None,
            status=projection.status.value, size_bytes=None,
            media_type=(
                media_types.export_media_type(projection.format)
                if projection.format else None
            ),
        ))
    return items


def _report_items(reports: Sequence[Report]) -> list[GeneratedFileItem]:
    items = []
    for report in reports[:_MAX_PER_SOURCE]:
        ext = report_service.file_ext(report.format)
        name = report.title or f"report_{report.id[:8]}"
        if not name.lower().endswith(f".{ext}"):
            name = f"{name}.{ext}"
        url = None
        path_ok = bool(
            report.status == "completed" and report.file_path
            and report_service.validate_report_path(report.file_path, report_service.REPORT_DIR)
            and os.path.isfile(report.file_path)
        )
        if path_ok:
            url = report_service.report_download_url(report.id)
        # ck_report_status 只允许 pending/processing/completed/failed。
        status_map = {
            "pending": GeneratedFileStatus.PENDING,
            "processing": GeneratedFileStatus.PENDING,
            "failed": GeneratedFileStatus.FAILED,
        }
        status = status_map.get(str(report.status or "").lower())
        if status is None:
            status = GeneratedFileStatus.READY if path_ok else GeneratedFileStatus.UNAVAILABLE
        items.append(GeneratedFileItem(
            id=f"report:{report.id}", name=name, format=ext, source="report",
            created_at=_epoch(report.created_at), download_url=url,
            status=status.value,
            size_bytes=report.file_size if path_ok else None,
            media_type=media_types.report_media_type(report.format),
        ))
    return items


# ── 新 kind：georeferencing（G48）────────────────────────────────────

def _georef_items(session_id: str) -> list[GeneratedFileItem]:
    """地理配准 GeoTIFF 成品（权威 = georef state.json；下载端点带 sha 复验）。"""
    items: list[GeneratedFileItem] = []
    try:
        from app.services.georeferencing import store as georef_store

        plans = georef_store.list_plans(session_id)
    except Exception:  # noqa: BLE001 — georef store 不可用 = 目录降级，不冒充空
        return items
    for plan in plans[:_MAX_PER_SOURCE]:
        artifact = plan.latest_artifact
        if artifact is not None:
            exists = os.path.isfile(artifact.file_path)
            items.append(GeneratedFileItem(
                id=f"georef:{artifact.artifact_id}",
                name=f"{artifact.plan_id}_{artifact.artifact_id}.tif",
                format="tif", source="georef",
                created_at=_parse_iso(artifact.created_at),
                download_url=(
                    f"/api/v1/georeferencing/artifacts/{artifact.artifact_id}/download"
                    f"?session_id={session_id}" if exists else None
                ),
                status=(GeneratedFileStatus.READY if exists else GeneratedFileStatus.UNAVAILABLE).value,
                size_bytes=artifact.byte_size or None,
                media_type="image/tiff",
            ))
        elif plan.active_job_id:
            items.append(GeneratedFileItem(
                id=f"georef:{plan.plan_id}", name=plan.name, format="tif",
                source="georef", created_at=_parse_iso(plan.created_at),
                download_url=None, status=GeneratedFileStatus.PENDING.value,
            ))
    return items


def _parse_iso(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return _epoch(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


# ── 新 kind：brief releases ──────────────────────────────────────────

async def _brief_rows(db: AsyncSession, session_id: str) -> list[Any]:
    """简报专报行（权威 = map_brief_releases；旧库无表 = 该 kind 降级为空）。"""
    try:
        from app.models.db_model import MapBriefRelease

        return list((await db.scalars(select(MapBriefRelease).where(
            MapBriefRelease.conversation_id == session_id,
        ).order_by(MapBriefRelease.release_no.desc()).limit(_MAX_PER_SOURCE))).all())
    except Exception:  # noqa: BLE001
        return []


def _brief_items(rows: Sequence[Any], session_id: str) -> list[GeneratedFileItem]:
    items: list[GeneratedFileItem] = []
    for row in rows:
        created = _epoch(row.created_at)
        items.append(GeneratedFileItem(
            id=f"brief:{row.id}", name=f"brief-release-v{row.release_no}.html",
            format="html", source="brief", created_at=created,
            download_url=(
                f"/api/v1/chat/sessions/{session_id}"
                f"/releases/{row.id}/download"
            ),
            status=_brief_status(row.status),
            media_type="text/html; charset=utf-8",
        ))
        items.append(GeneratedFileItem(
            id=f"brief:{row.id}:facts", name=f"brief-facts-{row.id}.csv",
            format="csv", source="brief", created_at=created,
            download_url=(
                f"/api/v1/chat/sessions/{session_id}"
                f"/releases/{row.id}/facts.csv"
            ),
            status=_brief_status(row.status),
            media_type="text/csv; charset=utf-8",
        ))
    return items


def _brief_status(raw: str | None) -> str:
    value = str(raw or "").lower()
    if value in ("", "ready", "completed", "frozen"):
        return GeneratedFileStatus.READY.value
    if value in ("pending", "processing", "generating"):
        return GeneratedFileStatus.PENDING.value
    if value in ("failed",):
        return GeneratedFileStatus.FAILED.value
    return GeneratedFileStatus.UNKNOWN.value


# ── 聚合入口 ─────────────────────────────────────────────────────────

async def list_session_files(
    db: AsyncSession, session_id: str, user: dict, owner_token: str | None,
    *, conv: Any = None,
) -> SessionCatalog:
    actor = DeliveryActor.from_user_dict(user)
    actor.owner_token = owner_token
    # R1-A P1：同一 AsyncSession 严禁并发使用（asyncpg 下第二查询在途
    # 即失败；aiosqlite 串行化会掩盖）——db 系查询串行 await，其余
    # （内存 runner / Redis 台账）可并行。
    # 读序敏感：交付作业的投影由「未完成作业行」与「已完成交付」两次查询拼成，
    # 各自成快照，二者不可并发。写入侧是 回执落盘 → 状态改 completed；若
    # 「已完成」读在该提交之前、「未完成」读在之后，作业两侧都不出现（目录
    # 瞬时不隐身被打破）。先读未完成行、再读已完成交付：此后才完成的作业已在
    # 未完成读里，此前已完成的作业其回执先于状态提交落盘、已完成读必然读到。
    pending_rows = await _pending_delivery_rows(session_id)
    # Resolve at call time（与 ACK 路由同纪律）：部署/测试替换 session-store
    # adapter 时，目录读取与 ACK 写入使用同一事实源。
    from app.services.session_data import session_data_manager as action_store

    deliveries, records, action_events = await asyncio.gather(
        list_completed_session_deliveries(actor, session_id),
        artifact_registry.list_artifacts(session_id),
        action_store.get_map_action_events(session_id),
    )
    pending_rows = _drop_completed(pending_rows, deliveries)
    reports = await _session_reports(db, session_id, actor)
    brief_rows = await _brief_rows(db, session_id)
    # GOAL-20261201-04：新 producer 权威（job 行走 sync 引擎线程查询，
    # 不经本 AsyncSession —— 与 tools/atlas 同纪律；temporal 为文件系统）。
    from app.services.generated_files import producers

    atlas_rows, atlas_capped = await producers.atlas_rows(session_id)
    batch_rows, batch_capped = await producers.batch_rows(session_id)
    temporal_items, temporal_capped = await asyncio.to_thread(
        producers.temporal_list_items, session_id)
    # R1-A P3：逐文件 stat/is_file 是阻塞调用（export×2 + delivery 成员
    # + georef isfile 面），整体移出事件循环（与 #427 纪律一致）。
    items = await asyncio.to_thread(_aggregate_items, (
        deliveries, pending_rows, records, reports, brief_rows,
        session_id, actor.user_id, atlas_rows, batch_rows, temporal_items,
        action_events,
    ))
    truncated = [
        name for name, capped in (
            ("atlas", atlas_capped), ("batch", batch_capped),
            ("temporal", temporal_capped),
        ) if capped
    ]
    return SessionCatalog(
        items=sorted(items, key=_sort_key), truncated_sources=truncated)


def _aggregate_items(
    payload: tuple,
) -> list[GeneratedFileItem]:
    (deliveries, pending_rows, records, reports, brief_rows, session_id,
     user_id, atlas_rows, batch_rows, temporal_items, action_events) = payload
    from app.services.generated_files import producers

    return [
        *_delivery_files(deliveries),
        *_pending_delivery_items(pending_rows),
        *_export_items(records, session_id, user_id),
        *_export_attempt_items(action_events),
        *_report_items(reports),
        *_georef_items(session_id),
        *_brief_items(brief_rows, session_id),
        *producers.atlas_list_items(atlas_rows, session_id, user_id),
        *producers.batch_list_items(batch_rows),
        *temporal_items,
    ]


async def _pending_delivery_rows(session_id: str) -> list[AnalysisTask]:
    from app.core.database import SessionLocal

    def _query() -> list[AnalysisTask]:
        with SessionLocal() as sync_db:
            rows = sync_db.query(AnalysisTask).filter(
                AnalysisTask.task_type == _DELIVERY_TASK_TYPE,
                AnalysisTask.session_id == session_id,
                AnalysisTask.status != "completed",
            ).order_by(AnalysisTask.created_at.desc()).limit(_MAX_PENDING_DELIVERIES).all()
            return list(rows)

    return await asyncio.to_thread(_query)


def _drop_completed(
    pending_rows: Sequence[AnalysisTask], deliveries: Sequence[DeliveryJobView],
) -> list[AnalysisTask]:
    """两次读之间完成的作业：已完成视图已含其成员，去掉过期的未完成行。

    只对「视图带回执」的作业去重——回执缺失的已完成作业在已完成侧本就
    不可见，保留其未完成行（与去重前的行为一致）。
    """
    completed = {view.job_id for view in deliveries if view.receipt is not None}
    if not completed:
        return list(pending_rows)
    return [row for row in pending_rows if str(row.id) not in completed]


async def _session_reports(
    db: AsyncSession, session_id: str, actor: DeliveryActor,
) -> list[Report]:
    # Report downloads also require a signed-in identity, even on a token-owned session.
    if not actor.user_id:
        return []
    return list((await db.scalars(select(Report).where(
        Report.session_id == session_id,
    ).order_by(Report.created_at.desc()).limit(_MAX_PER_SOURCE))).all())
