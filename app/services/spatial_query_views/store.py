"""命名查询视图持久化（WP3）—— 行形态照抄 G46 exploration_views。

纪律：
- 行内只存有界定义/参数/证据（definition ≤32KB、preview ≤8KB 由服务层
  保证）；**匹配要素集永不入行**（物化结果活在会话 ref）。
- 归属校验同 G46：不区分「不存在」与「别人的」（无存在性泄漏）。
- 修改一律 revision CAS：``expected_revision`` 不符 → typed ``conflict``。
- 所有 DB 访问走 ``SessionLocal`` + ``asyncio.to_thread``（G46 同款，
  不阻塞事件循环）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

from app.services.spatial_query_views.contract import (
    definition_from_raw,
    resolve_definition,
)
from app.services.spatial_query_views.errors import QueryViewError

logger = logging.getLogger(__name__)

#: 行内 JSON 有界帽（definition / preview / snapshot 各自适用）。
ROW_JSON_MAX_BYTES = 32_768
PREVIEW_JSON_MAX_BYTES = 8_192
LIST_PAGE_LIMIT = 100


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


# ─── 行投影（有界、无计划外泄露） ───────────────────────────────────────────


def _row_to_view(row: Any, *, include_definition: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "view_id": row.id,
        "session_id": row.session_id,
        "project_id": row.project_id,
        "title": row.title,
        "status": row.status,
        "revision": row.revision,
        "definition_digest": row.definition_digest,
        "fingerprint": row.fingerprint,
        "source_ref": row.source_ref,
        "source_revision": row.source_revision,
        "snapshot": row.snapshot,
        "snapshot_digest": row.snapshot_digest,
        "preview": row.preview,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_definition:
        out["definition"] = row.definition
        out["params"] = row.params
    return out


# ─── 归属 ───────────────────────────────────────────────────────────────────


async def _owned_row(view_id: str, session_id: str) -> Any:
    def _query() -> Any:
        from app.core.database import SessionLocal
        from app.models.spatial_query_view import SpatialQueryView

        with SessionLocal() as db:
            row = db.get(SpatialQueryView, view_id)
            if row is None or row.session_id != session_id:
                return None
            return row

    row = await asyncio.to_thread(_query)
    if row is None:
        raise QueryViewError(
            "not_found", "视图不存在或不在当前会话（不区分两者）", view_id=view_id)
    return row


def _check_revision(row: Any, expected_revision: Optional[int]) -> None:
    if expected_revision is not None and int(expected_revision) != int(row.revision):
        raise QueryViewError(
            "conflict",
            f"视图 revision 已前进（当前 {row.revision}，提交基于 {expected_revision}）",
            current_revision=row.revision,
        )


# ─── 源锚（保存时钉 canonical ref + live revision —— 不无声追新） ──────────


async def _resolve_anchor(
    session_id: str, source_ref: str, pinned: Optional[int]
) -> "tuple[str, int]":
    """视图源锚：**canonical resolved ref_id**（R1 P1：裸 alias 可被重绑，
    指向 revision 碰巧相同的另一数据集 → 绕过 stale 门）+ live revision。

    显式钉版（definition.source_revision）仍然作为 revision 锚优先；
    ref 恒为解析后的 canonical 形态（alias 重绑不再影响已存视图）。
    源不可解析 → typed ``source_unavailable``（保存一个无锚视图会让后续
    stale 语义失效 —— fail-closed 而不是锚 1 假装新鲜）。
    """
    from app.services.session_data import session_data_manager

    resolved = await session_data_manager.resolve_alias(session_id, source_ref)
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved)
    revision = (descriptor or {}).get("content_revision")
    if not isinstance(revision, int) or revision < 1:
        raise QueryViewError(
            "source_unavailable",
            "源 ref 无 content_revision（不可锚定）；请先以强版本 ref 保存数据",
            source_ref=resolved,
        )
    return resolved, int(pinned) if pinned is not None else int(revision)


# ─── CRUD ───────────────────────────────────────────────────────────────────


async def save_view(
    session_id: str,
    actor: Dict[str, Any],
    definition_raw: Any,
    *,
    param_values: Optional[Dict[str, Any]] = None,
    title: str = "",
    project_id: Optional[str] = None,
) -> Dict[str, Any]:
    """保存命名查询视图（definition 校验 + 默认参数绑定 + 源锚 + 指纹入库）。"""
    definition = definition_from_raw(definition_raw)
    resolved = resolve_definition(definition, param_values)
    blob = definition.model_dump(mode="json")
    if _json_bytes(blob) > ROW_JSON_MAX_BYTES:
        raise QueryViewError(
            "bad_definition",
            f"定义过大（{_json_bytes(blob)} B > {ROW_JSON_MAX_BYTES}）")
    title = (title or definition.title or "").strip()[:200]
    canonical_ref, anchor_revision = await _resolve_anchor(
        session_id, resolved.source_ref, resolved.source_revision)

    def _insert() -> Any:
        from app.core.database import SessionLocal
        from app.models.spatial_query_view import SpatialQueryView

        with SessionLocal() as db:
            row = SpatialQueryView(
                session_id=session_id,
                project_id=project_id,
                created_by=actor.get("user_id"),
                org_id=actor.get("org_id"),
                title=title,
                status="draft",
                revision=1,
                definition=blob,
                definition_digest=resolved.definition_digest,
                params=definition.model_dump(mode="json").get("params") or [],
                fingerprint=resolved.fingerprint,
                source_ref=canonical_ref,
                source_revision=anchor_revision,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return row

    row = await asyncio.to_thread(_insert)
    return _row_to_view(row, include_definition=True)


async def get_view(view_id: str, session_id: str) -> Dict[str, Any]:
    row = await _owned_row(view_id, session_id)
    return _row_to_view(row, include_definition=True)


async def list_views(
    session_id: str,
    *,
    include_archived: bool = False,
) -> List[Dict[str, Any]]:
    def _query() -> List[Any]:
        from sqlalchemy import select as sa_select
        from app.core.database import SessionLocal
        from app.models.spatial_query_view import SpatialQueryView

        with SessionLocal() as db:
            stmt = sa_select(SpatialQueryView).where(
                SpatialQueryView.session_id == session_id)
            if not include_archived:
                # 归档过滤下推 LIMIT 之前（R1 P3：归档行不得挤占活跃行配额）。
                stmt = stmt.where(SpatialQueryView.status != "archived")
            stmt = stmt.order_by(
                SpatialQueryView.created_at.desc()).limit(LIST_PAGE_LIMIT)
            rows = db.scalars(stmt).all()
            return list(rows)

    rows = await asyncio.to_thread(_query)
    return [_row_to_view(r) for r in rows]


async def update_view(
    view_id: str,
    session_id: str,
    *,
    expected_revision: int,
    definition_raw: Optional[Any] = None,
    param_values: Optional[Dict[str, Any]] = None,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """更新定义/参数/标题（CAS；fingerprint 与锚重算）。"""
    row = await _owned_row(view_id, session_id)
    _check_revision(row, expected_revision)

    update_fields: Dict[str, Any] = {}
    if definition_raw is not None or param_values is not None:
        current_definition = row.definition if definition_raw is None else definition_raw
        definition = definition_from_raw(current_definition)
        resolved = resolve_definition(definition, param_values)
        blob = definition.model_dump(mode="json")
        if _json_bytes(blob) > ROW_JSON_MAX_BYTES:
            raise QueryViewError(
                "bad_definition",
                f"定义过大（{_json_bytes(blob)} B > {ROW_JSON_MAX_BYTES}）")
        canonical_ref, anchor_revision = await _resolve_anchor(
            session_id, resolved.source_ref, resolved.source_revision)
        update_fields.update({
            "definition": blob,
            "definition_digest": resolved.definition_digest,
            "params": definition.model_dump(mode="json").get("params") or [],
            "fingerprint": resolved.fingerprint,
            "source_ref": canonical_ref,
            "source_revision": anchor_revision,
            # 定义变了 → 旧物化不再是本定义的结果（snapshot 保留可复现，
            # 但行内指纹切换后语义归位为「未物化」）。
            "snapshot": None,
            "snapshot_digest": None,
            "preview": None,
            "preview_digest": None,
        })
    if title is not None:
        update_fields["title"] = title.strip()[:200]
    new_revision = int(row.revision) + 1
    update_fields["revision"] = new_revision

    def _update() -> Any:
        from sqlalchemy import update as sa_update
        from app.core.database import SessionLocal
        from app.models.spatial_query_view import SpatialQueryView

        with SessionLocal() as db:
            expected = int(row.revision)
            result = db.execute(
                sa_update(SpatialQueryView)
                .where(
                    SpatialQueryView.id == view_id,
                    SpatialQueryView.session_id == session_id,
                    SpatialQueryView.revision == expected,
                )
                .values(**update_fields)
            )
            if int(result.rowcount or 0) != 1:
                db.rollback()
                live = db.get(SpatialQueryView, view_id)
                if live is None or live.session_id != session_id:
                    raise QueryViewError(
                        "not_found", "视图已删除", view_id=view_id)
                raise QueryViewError(
                    "conflict", "视图 revision 已被并发修改",
                    current_revision=live.revision)
            db.commit()
            live = db.get(SpatialQueryView, view_id)
            db.refresh(live)
            return live

    live = await asyncio.to_thread(_update)
    return _row_to_view(live, include_definition=True)


async def set_view_status(
    view_id: str,
    session_id: str,
    *,
    status: str,
    expected_revision: int,
) -> Dict[str, Any]:
    if status not in ("draft", "archived"):
        raise QueryViewError("bad_definition", "status 仅支持 draft/archived")
    row = await _owned_row(view_id, session_id)
    _check_revision(row, expected_revision)

    def _update() -> Any:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            live = db.get(type(row), view_id)
            if live is None:
                raise QueryViewError("not_found", "视图已删除", view_id=view_id)
            # G46 同款事务内 CAS 复检（R1 P2：读-写两事务间的并发提交）。
            if int(live.revision) != int(row.revision):
                raise QueryViewError(
                    "conflict", "视图 revision 已被并发修改",
                    current_revision=live.revision)
            live.status = status
            live.revision = int(live.revision) + 1
            db.commit()
            db.refresh(live)
            return live

    live = await asyncio.to_thread(_update)
    return _row_to_view(live)


async def delete_view(
    view_id: str, session_id: str, *, expected_revision: int,
) -> Dict[str, Any]:
    """删除行（已物化 ref 不删 —— 派生数据是会话资产，撤销只删定义）。

    ``expected_revision`` 必填（G46 同款 CAS；并发修改 → typed conflict）。
    """
    row = await _owned_row(view_id, session_id)
    _check_revision(row, expected_revision)

    def _delete() -> None:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            live = db.get(type(row), view_id)
            if live is None:
                return
            if int(live.revision) != int(row.revision):
                raise QueryViewError(
                    "conflict", "视图 revision 已被并发修改",
                    current_revision=live.revision)
            db.delete(live)
            db.commit()

    await asyncio.to_thread(_delete)
    return {"deleted": True, "view_id": view_id}


async def record_snapshot(
    view_id: str,
    session_id: str,
    *,
    snapshot: Dict[str, Any],
    snapshot_digest: str,
    preview: Optional[Dict[str, Any]] = None,
    expect_fingerprint: Optional[str] = None,
    advance_source_revision: Optional[int] = None,
) -> Dict[str, Any]:
    """物化证据回写（store 内部用；有界帽 + CAS 在此强制）。

    - ``expect_fingerprint``（R1 P2 TOCTOU）：物化起点读到的行 fingerprint；
      落库时行 fingerprint 已变（定义被并发更新）→ typed ``conflict``，
      snapshot ref 保留为会话产物但不挂到已换定义的行上。
    - ``advance_source_revision``（R1 P2 粘性 stale）：确认切换后把行锚
      前进到本次物化使用的源版本，后续物化不再重复索要确认。
    """
    if _json_bytes(snapshot) > ROW_JSON_MAX_BYTES:
        raise QueryViewError(
            "over_budget", "snapshot 证据超出行内帽", max_bytes=ROW_JSON_MAX_BYTES)
    if preview is not None and _json_bytes(preview) > PREVIEW_JSON_MAX_BYTES:
        preview = {"truncated": True,
                   "note": "diff 证据超帽，仅保留计数",
                   **{k: v for k, v in preview.items()
                      if isinstance(v, (int, float, bool, str))}}
    row = await _owned_row(view_id, session_id)

    def _update() -> Any:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            live = db.get(type(row), view_id)
            if live is None:
                raise QueryViewError("not_found", "视图已删除", view_id=view_id)
            if expect_fingerprint is not None \
                    and str(live.fingerprint) != str(expect_fingerprint):
                raise QueryViewError(
                    "conflict",
                    "定义已被并发更新（本物化基于旧定义；ref 保留，请重新物化）",
                    current_fingerprint=str(live.fingerprint),
                    expected_fingerprint=str(expect_fingerprint),
                )
            live.snapshot = snapshot
            live.snapshot_digest = snapshot_digest
            if advance_source_revision is not None:
                live.source_revision = int(advance_source_revision)
            if preview is not None:
                live.preview = preview
                live.preview_digest = fingerprint_of_preview(preview)
            db.commit()
            db.refresh(live)
            return live

    live = await asyncio.to_thread(_update)
    return _row_to_view(live)


async def advance_anchor(
    view_id: str,
    session_id: str,
    *,
    revision: int,
    expect_fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    """行源锚只前进（revision 单调向新）；CAS fingerprint（R2 P3：
    幂等复用路径的锚推进与 record_snapshot 同纪律）。"""
    row = await _owned_row(view_id, session_id)

    def _update() -> Any:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            live = db.get(type(row), view_id)
            if live is None:
                raise QueryViewError("not_found", "视图已删除", view_id=view_id)
            if expect_fingerprint is not None \
                    and str(live.fingerprint) != str(expect_fingerprint):
                raise QueryViewError(
                    "conflict", "定义已被并发更新（锚不推进）",
                    current_fingerprint=str(live.fingerprint))
            if int(live.source_revision) > revision:
                return live  # 已更新（并发物化先行）—— 幂等不回退
            live.source_revision = revision
            db.commit()
            db.refresh(live)
            return live

    live = await asyncio.to_thread(_update)
    return _row_to_view(live)


async def record_preview(
    view_id: str,
    session_id: str,
    *,
    preview: Dict[str, Any],
) -> Dict[str, Any]:
    """preview 证据回写：**只写 preview/preview_digest 两列**（R1 P2
    lost-update：preview 零突变承诺覆盖行内证据，不回写旧 snapshot 指针）。"""
    if _json_bytes(preview) > PREVIEW_JSON_MAX_BYTES:
        preview = {"truncated": True,
                   "note": "diff 证据超帽，仅保留计数",
                   **{k: v for k, v in preview.items()
                      if isinstance(v, (int, float, bool, str))}}
    row = await _owned_row(view_id, session_id)

    def _update() -> Any:
        from app.core.database import SessionLocal

        with SessionLocal() as db:
            live = db.get(type(row), view_id)
            if live is None:
                raise QueryViewError("not_found", "视图已删除", view_id=view_id)
            live.preview = preview
            live.preview_digest = fingerprint_of_preview(preview)
            db.commit()
            db.refresh(live)
            return live

    live = await asyncio.to_thread(_update)
    return _row_to_view(live)


def fingerprint_of_preview(preview: Dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(
        json.dumps(preview, sort_keys=True, ensure_ascii=False, default=str)
        .encode("utf-8")).hexdigest()[:16]
