"""物化与刷新（WP3）—— 查询视图 → 派生 ref（源永不改写）。

语义（DECISIONS D6/D7）：
- **preview 零突变**：以源当前 revision 重跑查询，与已物化 snapshot 按稳定
  id 对比（added/removed/changed 计数 + 有界样本）；写 only evidence。
- **stale 语义**：源 revision 与视图锚不符 → refresh/materialize 返回
  ``stale`` + 差异证据，**绝不无声重算**；显式 ``confirm_stale=True`` 才切换。
- **幂等**：同 (definition fingerprint + params + 源 ref revision) → 输出
  content sha 相同 → 直接返回既有 snapshot（不重复落 ref）。
- **物化 = 新 ref**（``sqv`` 前缀）+ artifact 台账 + lineage 溯源（additive，
  失败降级日志绝不阻断主链）；源数据只读。
- **apply 层**：MapSpec UpsertLayer（CAS）—— 派生层是真实 MapSpec 层
  （非前端视觉 filter），带 provenance + 条件披露；未确认预览绝不落层。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.services.spatial_query_views.contract import (
    compile_receipt,
    definition_from_raw,
    resolve_definition,
)
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.execute import collect_matches
from app.services.spatial_query_views import store as view_store

logger = logging.getLogger(__name__)

#: 稳定 id diff 的样本披露上限（计数恒精确，样本有界）。
DIFF_SAMPLE_LIMIT = 16


# ─── 源解析（fail-closed） ─────────────────────────────────────────────────


async def _resolve_source_fc(session_id: str, ref_id: str) -> Tuple[str, Dict[str, object], Dict[str, object]]:
    """alias → resolved ref + descriptor + FeatureCollection（typed fail-closed）。"""
    from app.services.session_data import session_data_manager

    resolved = await session_data_manager.resolve_alias(session_id, ref_id)
    descriptor = await session_data_manager.get_ref_descriptor(session_id, resolved) or {}
    res = await session_data_manager.get_ref_data_shared(session_id, resolved)
    if not res.success:
        raise QueryViewError(
            "source_unavailable",
            f"源 ref 不可用: {res.error or '未知原因'}",
            source_ref=resolved,
        )
    data = res.data
    fc = None
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
            fc = nested
        elif data.get("type") == "FeatureCollection":
            fc = data
    if fc is None:
        raise QueryViewError(
            "unsupported", "源 ref 不是 FeatureCollection", source_ref=resolved)
    return resolved, descriptor, fc


def _feature_identity(feature: Any) -> Optional[Tuple[str, str]]:
    """(stable_id, content_digest)；无稳定 id 返回 (None, digest)。"""
    from app.services.feature_pages import resolve_feature_stable_id

    if not isinstance(feature, dict):
        return None
    sid = resolve_feature_stable_id(feature)
    digest = hashlib.sha256(json.dumps(
        feature, sort_keys=True, ensure_ascii=False, default=str
    ).encode("utf-8")).hexdigest()[:16]
    return (str(sid) if sid is not None else None, digest)


def _identity_map(features: List[Any]) -> Dict[str, str]:
    """stable_id → content digest（重复 id 首中即返，与寻址语义一致）。"""
    out: Dict[str, str] = {}
    for f in features:
        ident = _feature_identity(f)
        if ident is None:
            continue
        sid, digest = ident
        if sid is not None and sid not in out:
            out[sid] = digest
    return out


def diff_snapshots(
    old_features: List[Any], new_features: List[Any]
) -> Dict[str, object]:
    """稳定 id × 内容 digest 差异（added/removed/changed，计数精确、样本有界）。"""
    old_map = _identity_map(old_features)
    new_map = _identity_map(new_features)
    added = sorted(set(new_map) - set(old_map))
    removed = sorted(set(old_map) - set(new_map))
    changed = sorted(sid for sid in (set(old_map) & set(new_map))
                     if old_map[sid] != new_map[sid])
    return {
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added_sample": added[:DIFF_SAMPLE_LIMIT],
        "removed_sample": removed[:DIFF_SAMPLE_LIMIT],
        "changed_sample": changed[:DIFF_SAMPLE_LIMIT],
        "unchanged_count": len(set(old_map) & set(new_map)) - len(changed),
    }


# ─── 源字段画像（资格面） ───────────────────────────────────────────────────


def _sample_source_fields(fc: Dict[str, object], limit: int = 200) -> Dict[str, str]:
    """采样字段名→粗类型（number/string/other）—— 编译资格面输入。"""
    fields: Dict[str, str] = {}
    for f in fc.get("features", [])[:limit]:
        props = f.get("properties") if isinstance(f, dict) else None
        if not isinstance(props, dict):
            continue
        for key, value in props.items():
            if key in fields:
                continue
            if isinstance(value, bool):
                fields[key] = "boolean"
            elif isinstance(value, (int, float)):
                fields[key] = "number"
            elif isinstance(value, str):
                fields[key] = "string"
            else:
                fields[key] = "other"
    return fields


# ─── 核心：运行 + 快照 ─────────────────────────────────────────────────────


async def _run_and_collect(
    session_id: str,
    view: Dict[str, object],
    param_values: Optional[Dict[str, object]],
) -> Tuple[Any, List[Any], Dict[str, object]]:
    """绑定定义 → 解析源（fail-closed）→ 全量收集 → receipt。

    取数后复查 revision（R1 P2 TOCTOU）：先读 revision 再取数会让「覆写
    落在两读之间」呈现为 stale=False × 新内容（不安全向）；复查落在收集
    之后，错配 → 安全侧的 stale 标记/拒绝。
    """
    definition = definition_from_raw(view["definition"])
    resolved = resolve_definition(definition, param_values)
    # 执行源 = 行锚 canonical ref（R1 P1：定义里可能是裸 alias，重绑可换
    # 数据集；行锚在保存时已解析为 canonical，别名重绑不影响已存视图）。
    canonical_source = str(view.get("source_ref") or resolved.source_ref)
    resolved_ref, descriptor, fc = await _resolve_source_fc(session_id, canonical_source)
    live_revision = descriptor.get("content_revision")
    result = await asyncio.to_thread(collect_matches, fc, resolved)
    # 复查（canonical ref 直读，别名重绑不再影响）。
    from app.services.session_data import session_data_manager

    live_descriptor = await session_data_manager.get_ref_descriptor(
        session_id, resolved_ref)
    after_revision = (live_descriptor or {}).get("content_revision")
    revision_changed = (
        isinstance(live_revision, int) and isinstance(after_revision, int)
        and after_revision != live_revision
    )
    effective_revision = after_revision if revision_changed else live_revision
    receipt = {
        "source_ref": resolved_ref,
        "source_revision": effective_revision,
        "revision_changed_during_scan": revision_changed,
        "anchor_revision": view.get("source_revision"),
        "stale": (
            effective_revision is not None
            and view.get("source_revision") is not None
            and int(effective_revision) != int(view["source_revision"])
        ),
        "field_profile": _sample_source_fields(fc),
        "evidence": result.evidence,
        "warnings": list(resolved.warnings),
    }
    return resolved, result.features, receipt


async def preview(
    session_id: str,
    view_id: str,
    *,
    param_values: Optional[Dict[str, object]] = None,
) -> Dict[str, object]:
    """零突变预览：当前源重跑 + 与 snapshot 稳定 id diff + 资格面 receipt。"""
    view = await view_store.get_view(view_id, session_id)
    resolved, features, receipt = await _run_and_collect(
        session_id, view, param_values)
    receipt["compile"] = compile_receipt(resolved, receipt["field_profile"])

    snapshot = view.get("snapshot") or {}
    snapshot_features: List[Any] = []
    diff_basis = "none"
    if snapshot.get("ref_id"):
        # F240：从 snapshot ref 读完整旧 FeatureCollection 做精确 diff；
        # 行内 sample_features（64 条）只是有界 UI 样本，不能冒充全量快照。
        from app.services.session_data import session_data_manager

        old_fc = None
        try:
            res = await session_data_manager.get_ref_data_shared(
                session_id, str(snapshot["ref_id"]))
            if res.success and isinstance(res.data, dict):
                nested = res.data.get("geojson")
                if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
                    old_fc = nested
                elif res.data.get("type") == "FeatureCollection":
                    old_fc = res.data
        except Exception:  # noqa: BLE001 — fallback is explicitly labelled below
            old_fc = None
        if old_fc is not None and isinstance(old_fc.get("features"), list):
            snapshot_features = old_fc["features"]
            diff_basis = "snapshot_ref"
        else:
            snapshot_features = snapshot.get("sample_features") or []
            diff_basis = "sample_estimate" if snapshot_features else "unavailable"
    elif snapshot.get("sample_features"):
        snapshot_features = snapshot.get("sample_features")
        diff_basis = "sample_estimate"
    diff = diff_snapshots(snapshot_features, features)
    diff["basis"] = diff_basis
    receipt["diff"] = diff
    receipt["snapshot_available"] = bool(snapshot.get("ref_id"))
    receipt["mutation"] = "none"  # 预览零突变，显式声明

    preview_payload = {
        "fingerprint": resolved.fingerprint,
        "stale": receipt["stale"],
        "matched": receipt["evidence"]["matched"],
        "added_count": diff["added_count"],
        "removed_count": diff["removed_count"],
        "changed_count": diff["changed_count"],
        "source_revision": receipt["source_revision"],
    }
    await view_store.record_preview(view_id, session_id, preview=preview_payload)
    return receipt


async def materialize(
    session_id: str,
    actor: Dict[str, object],
    view_id: str,
    *,
    param_values: Optional[Dict[str, object]] = None,
    confirm_stale: bool = False,
) -> Dict[str, object]:
    """物化：查询 → 新派生 ref（幂等）→ 行内 snapshot 指针更新。

    - **单飞**：per-session 互斥锁（SessionLockRegistry，Redis 跨 pod /
      进程内 fallback）—— 并发物化串行进入，幂等键复用既有 ref。
    - 源前进 → typed ``stale``（带 diff 证据），除非 ``confirm_stale=True``
      （用户/Agent 显式确认切换版本）。
    - 同定义+参数+源版本 → content sha 相同 → 幂等返回既有 ref。
    - 结果落 ``sqv`` 前缀 ref；artifact 台账 + lineage 溯源 additive。
    """
    from app.services.distributed_lock import session_lock_registry

    async with session_lock_registry.lock(
            f"{session_id}:sqv-materialize:{view_id}"):
        return await _materialize_locked(
            session_id, actor, view_id,
            param_values=param_values, confirm_stale=confirm_stale)


async def _materialize_locked(
    session_id: str,
    actor: Dict[str, object],
    view_id: str,
    *,
    param_values: Optional[Dict[str, object]] = None,
    confirm_stale: bool = False,
) -> Dict[str, object]:
    view = await view_store.get_view(view_id, session_id)
    resolved, features, receipt = await _run_and_collect(
        session_id, view, param_values)
    if receipt.get("revision_changed_during_scan"):
        # R2 P3：扫描期间源被覆写 → 收集内容与 revision 标记处于中间态
        #（v1 内容配 v2 锚）。安全向：拒绝并请重试（下一次扫描读到
        # 稳定版本），绝不把中间态钉成锚。
        raise QueryViewError(
            "stale",
            "扫描期间源数据再次变更（请重试；本次未物化）",
            anchor_revision=receipt["anchor_revision"],
            live_revision=receipt["source_revision"],
            fingerprint=resolved.fingerprint,
        )
    if receipt["stale"] and not confirm_stale:
        # 显式差异证据供确认（重新跑一次 preview 是浪费 —— 直接算 diff
        # 需要旧 snapshot 要素；行内只有样本 → 引导先 preview）。
        raise QueryViewError(
            "stale",
            "源数据已前进（先 preview 差异；确认后带 confirm_stale 重试）",
            anchor_revision=receipt["anchor_revision"],
            live_revision=receipt["source_revision"],
            fingerprint=resolved.fingerprint,
        )

    fc_out = {
        "type": "FeatureCollection",
        "features": features,
    }
    content_digest = hashlib.sha256(json.dumps(
        fc_out, sort_keys=True, ensure_ascii=False, default=str
    ).encode("utf-8")).hexdigest()

    snapshot = view.get("snapshot") or {}
    if snapshot.get("content_digest") == content_digest and snapshot.get("ref_id"):
        # 幂等：同内容直接复用（不重复落 ref、不换指针）。
        receipt["idempotent_reuse"] = True
        receipt["snapshot_ref"] = snapshot["ref_id"]
        receipt["content_digest"] = content_digest
        # R2 P3：复用路径同样推进锚（同内容覆写令 revision 前进时，
        # 旧行锚会让后续每次物化重复索要 confirm）。
        if view.get("source_revision") is not None \
                and receipt.get("source_revision") is not None \
                and int(receipt["source_revision"]) != int(view["source_revision"]):
            await view_store.record_preview(
                view_id, session_id,
                preview={
                    "anchor_advanced_to": receipt["source_revision"],
                    "idempotent_reuse": True,
                    "fingerprint": resolved.fingerprint,
                })
            await view_store.advance_anchor(
                view_id, session_id,
                revision=int(receipt["source_revision"]),
                expect_fingerprint=view.get("fingerprint"),
            )
        return receipt

    from app.services.session_data import session_data_manager

    try:
        snapshot_ref = await session_data_manager.store(
            session_id, fc_out, prefix="sqv")
    except ValueError as e:
        raise QueryViewError(
            "over_budget", f"物化载荷超出会话存储预算: {e}") from e

    receipt["idempotent_reuse"] = False
    receipt["snapshot_ref"] = snapshot_ref
    receipt["content_digest"] = content_digest
    receipt["feature_count"] = len(features)

    # snapshot 样本（有界，供后续 diff 与 UI 预览；不入全量）。
    sample_features = features[:64]
    snapshot_row = {
        "ref_id": snapshot_ref,
        "content_digest": content_digest,
        "feature_count": len(features),
        "fingerprint": resolved.fingerprint,
        "source_revision": receipt["source_revision"],
        "sample_features": sample_features,
        "evidence": {
            k: v for k, v in receipt["evidence"].items()
            if isinstance(v, (int, float, bool, str))
        },
    }
    await view_store.record_snapshot(
        view_id, session_id, snapshot=snapshot_row,
        snapshot_digest=content_digest[:32],
        preview={
            "fingerprint": resolved.fingerprint,
            "matched": len(features),
            "materialized": True,
            "source_revision": receipt["source_revision"],
        },
        expect_fingerprint=view.get("fingerprint"),
        advance_source_revision=receipt["source_revision"],
    )

    # additive 证据面：台账 + 溯源（失败降级日志，绝不阻断主链）。
    try:
        from app.services.artifact_registry import register_artifact
        from app.services.dataset_semantics.provenance import (
            lineage_provenance_mint,
        )

        await register_artifact(
            session_id,
            artifact_id=snapshot_ref,
            artifact_type="derived_feature_collection",
            producer_capability="spatial_query_views",
            producer_tool="webgis_query_view_materialize",
            inputs=[receipt["source_ref"]],
            metadata={
                "view_id": view_id,
                "fingerprint": resolved.fingerprint,
                "definition_digest": view.get("definition_digest"),
                "content_digest": content_digest[:16],
                "predicate_kind": (
                    resolved.spatial.get("kind") if resolved.spatial else None),
                "has_where": resolved.where is not None,
            },
        )
        await lineage_provenance_mint(
            session_id,
            snapshot_ref,
            inputs=[receipt["source_ref"]],
            algorithm="spatial_query_view.materialize",
            parameters={"fingerprint": resolved.fingerprint},
            producer="spatial_query_views",
        )
    except Exception:  # noqa: BLE001 — additive 证据面不阻断
        logger.warning("[sqv] artifact/provenance registration skipped",
                       exc_info=True)
    return receipt


# ─── MapSpec 派生层（apply；未确认预览绝不落层） ────────────────────────────


def build_layer_body(
    view: Dict[str, object],
    snapshot_ref: str,
    *,
    legend_spec: Optional[Dict[str, object]] = None,
) -> Tuple[Dict[str, object], Dict[str, object]]:
    """派生层 MapSpec 载荷（layer + source_data ref 模式）。

    层是真 MapSpec 层（非视觉 filter）；provenance 携带定义指纹/源锚/
    计数（CONTEXT.md「Derived Layer」溯源约定）；条件说明进 metadata
    供 HUD/图例披露。
    """
    snapshot = view.get("snapshot") or {}
    layer_id = f"sqv-{view['view_id'][:12]}"
    condition_note = _condition_note(view)
    provenance = {
        "producer": "spatial_query_views",
        "view_id": view["view_id"],
        "definition_digest": view.get("definition_digest"),
        "fingerprint": view.get("fingerprint"),
        "result_ref": snapshot_ref,
        "source_ref": view.get("source_ref"),
        "source_revision": (snapshot or {}).get("source_revision"),
        "feature_count": snapshot.get("feature_count"),
    }
    layer = {
        "id": layer_id,
        "type": "circle",
        "source": f"{layer_id}-src",
        "metadata": {
            "condition_note": condition_note,
            "scope_note": "空间查询视图物化层（派生数据，非源图层）",
        },
        "provenance": provenance,
    }
    if legend_spec:
        layer["legend_spec"] = legend_spec
    source_data = {
        "type": "geojson",
        "ref_id": snapshot_ref,
    }
    return layer, source_data


def _condition_note(view: Dict[str, object]) -> str:
    """有界条件说明（图例/标题合法来源提示；只描述，不渲染验收）。"""
    parts: List[str] = []
    definition = view.get("definition") or {}
    where = definition.get("where")
    if isinstance(where, dict):
        parts.append(_where_note(where))
    spatial = definition.get("spatial")
    if isinstance(spatial, dict):
        kind = spatial.get("kind")
        note = {
            "within": "范围内",
            "intersects": "与范围相交",
            "touches": "与范围接壤",
            "distance_within": (
                f"{_bound_repr(spatial.get('distance_m'))}m 内"),
        }.get(kind, kind)
        if note:
            parts.append(note)
    return " 且 ".join(parts) if parts else "全部要素"


def _bound_repr(value: Any) -> str:
    """条件说明的值渲染：占位符 → ``<参数名>``（不把内部 JSON 漏进 UI）。"""
    if isinstance(value, dict) and isinstance(value.get("$param"), str):
        return f"<{value['$param']}>"
    if isinstance(value, list):
        return "、".join(_bound_repr(v) for v in value[:5])
    return str(value)


def _where_note(where: Dict[str, object], depth: int = 0) -> str:
    op = where.get("op")
    if depth > 4:
        return "…"
    if op in ("and", "or"):
        joiner = " 且 " if op == "and" else " 或 "
        return joiner.join(
            _where_note(t, depth + 1) for t in where.get("terms", [])[:8])
    if op == "not":
        return f"非({_where_note(where.get('term', {}), depth + 1)})"
    field = where.get("field", "?")
    op_note = {
        "eq": "=", "ne": "≠", "gte": "≥", "gt": ">", "lte": "≤", "lt": "<",
        "contains": "含", "startswith": "前缀",
    }.get(op)
    if op == "in":
        values = where.get("values") or []
        shown = "、".join(_bound_repr(v) for v in values[:5])
        return f"{field}∈{{{shown}}}"
    if op == "between":
        return f"{field}∈[{_bound_repr(where.get('gte'))},{_bound_repr(where.get('lte'))}]"
    value = where.get("value", where.get("values"))
    if op_note:
        return f"{field} {op_note} {_bound_repr(value)}"
    return f"{field} {op} {_bound_repr(value)}"


async def apply_layer(
    session_id: str,
    actor: Dict[str, object],
    view_id: str,
    *,
    expected_mapspec_revision: Optional[int] = None,
    legend_spec: Optional[Dict[str, object]] = None,
    origin: str = "user",
) -> Dict[str, object]:
    """把已物化 snapshot 挂为 MapSpec 派生层（CAS；无 snapshot → typed 拒绝）。

    ``origin="user"``（UI 面板）必须带 ``expected_mapspec_revision``
    （引擎 user-CAS 纪律）；``origin="agent"``（Pi 工具）由 dispatch
    门面铸身份，无需客户端 revision。
    """
    if origin not in ("user", "agent", "system"):
        origin = "user"
    if origin == "user" and expected_mapspec_revision is None:
        raise QueryViewError(
            "conflict",
            "user 突变必须带 expected_mapspec_revision（先读当前 MapSpec revision）")
    view = await view_store.get_view(view_id, session_id)
    snapshot = view.get("snapshot") or {}
    snapshot_ref = snapshot.get("ref_id")
    if not snapshot_ref:
        raise QueryViewError(
            "not_found", "该视图尚未物化（先 materialize 再 apply）", view_id=view_id)
    layer, source_data = build_layer_body(
        view, snapshot_ref, legend_spec=legend_spec)
    from app.services.mapspec_store import mapspec_store

    result = await mapspec_store.layer_upsert(
        session_id, layer, source_data,
        origin=origin,
        actor=f"spatial_query_views:{actor.get('user_id') or 'anonymous'}",
        expected_revision=expected_mapspec_revision,
    )
    if not result.get("success"):
        return {
            "success": False,
            "error": result.get("error") or "mapspec_apply_failed",
            "detail": {
                k: v for k, v in result.items()
                if k in ("error_type", "correction_hint", "expected_revision",
                         "current_revision")
            },
        }
    return {
        "success": True,
        "layer_id": layer["id"],
        "snapshot_ref": snapshot_ref,
        "condition_note": layer["metadata"]["condition_note"],
        "feature_count": snapshot.get("feature_count"),
        "mapspec_revision": result.get("revision"),
        "provenance": layer["provenance"],
    }


__all__ = [
    "DIFF_SAMPLE_LIMIT",
    "apply_layer",
    "build_layer_body",
    "diff_snapshots",
    "materialize",
    "preview",
]
