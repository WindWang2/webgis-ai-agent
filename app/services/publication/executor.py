"""发布物化 executor（WP2）—— 冻结快照 → 有界投影产物 → CAS published。

与 atlas_batch.executor 同构：typed 失败 = job failed（错误证据直写
result_summary）；取消/重复投递沿 durable_job 框架语义。

发布事务（单点）：
1. 冻结快照读取（draft 行 + snapshot JSON）；
2. ref 源水合（复用 publication_export.hydrate_ref_sources —— 与矢量 PDF
   链同一水合事实源）；
3. 逐层有界投影（字段白名单/精度/bbox/预算）→ 原子写产物文件；
4. 产物齐全 → materialized=1 → CAS draft→published。
   任一步 typed 失败 → job failed（行保持 draft，可重试）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)


class PublicationMaterializeError(RuntimeError):
    """typed 物化失败（reason 机器可读；行保持 draft 可重试）。"""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


def _source_ref(entry: Mapping[str, object]) -> Optional[str]:
    """geojson 源的会话 ref（解析口径与 ``hydrate_geojson_sources`` 一致）。

    ``inlineData`` 的内容就在冻结 spec 里（无漂移面）→ None。
    """
    if isinstance(entry.get("inlineData"), dict):
        return None
    ref = entry.get("ref") or entry.get("ref_id")
    if not (isinstance(ref, str) and ref.startswith("ref:")):
        url = entry.get("url")
        if isinstance(url, str) and url.startswith("ref:"):
            ref = url
        else:
            return None
    return str(ref)


def _revision_number(value: object) -> Optional[int]:
    """数值型 content_revision（bool 不算）；其它 = 不可得。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _frozen_source_revisions(
    spec: Mapping[str, object], targets: Sequence[Mapping[str, object]],
) -> Dict[str, Tuple[str, Optional[int]]]:
    """可物化层 → (ref, 冻结在 spec 源上的 ``content_revision``）。

    MapSpec pipeline 在建源时把 ref 的 content_revision 盖到源条目上
    （feature-edit 改写后同样盖新值），草稿把它原样冻结进 ``spec`` ——
    即草稿时刻的数据身份。只收 ``type=geojson``、经 ``ref:`` 引用会话
    数据且盖了数值 revision 的源；未盖 revision 的源无从比对内容（如实
    降级为仅要素数核对）。
    """
    sources = spec.get("sources")
    sources = sources if isinstance(sources, Mapping) else {}
    out: Dict[str, Tuple[str, Optional[int]]] = {}
    for lyr in targets:
        entry = sources.get(str(lyr.get("source_id") or ""))
        if not isinstance(entry, Mapping) or entry.get("type") != "geojson":
            continue
        ref = _source_ref(entry)
        frozen = _revision_number(entry.get("content_revision"))
        if ref is None or frozen is None:
            continue
        out[str(lyr.get("layer_id") or "")] = (ref, frozen)
    return out


async def _live_ref_revisions(
    session_id: str, ref_ids: Sequence[str],
) -> Dict[str, Optional[int]]:
    """各 ref 的**当前** content_revision（描述符不可得 / 非数值 = None）。"""
    from app.services.session_data import session_data_manager

    out: Dict[str, Optional[int]] = {}
    getter = getattr(session_data_manager, "get_ref_descriptor", None)
    if getter is None:
        return {ref: None for ref in ref_ids}
    for ref in ref_ids:
        try:
            descriptor = await getter(session_id, ref)
        except Exception as exc:  # 探测失败不阻断物化 —— 该 ref 退回要素数核对
            logger.info(
                "publication: content revision probe failed ref=%s: %s",
                ref, type(exc).__name__)
            descriptor = None
        out[ref] = (
            _revision_number(descriptor.get("content_revision"))
            if isinstance(descriptor, Mapping) else None)
    return out


def materialize_publication(publication_id: str) -> Dict[str, Any]:
    """冻结快照 → 产物落盘 → CAS published（同步核心；worker 与测试直调共用）。

    返回 {status, publication_id, layers: {layer_id: bytes}, total_bytes}。
    """
    from sqlalchemy import update as sqlalchemy_update

    from app.core.async_runner import run_sync
    from app.tools._utils import db_session

    from app.models.map_publication import (
        PUBLICATION_STATUS_DRAFT,
        MapPublication,
        utcnow_naive,
    )
    from app.services.publication.contract import (
        DataMode, PublicationBlockerReason, projected_content_sha256,
    )
    from app.services.publication.projection import (
        PUBLICATION_TOTAL_BUDGET_BYTES,
        project_feature_collection,
    )
    from app.services.publication import store as pub_store
    from app.services.publication.service import hydrate_geojson_sources

    with db_session() as db:
        row = db.get(MapPublication, publication_id)
        if row is None:
            raise PublicationMaterializeError(
                "publication_not_found", f"发布 {publication_id} 不存在"
            )
        if row.status != PUBLICATION_STATUS_DRAFT:
            raise PublicationMaterializeError(
                "not_draft", f"发布 {publication_id} 状态为 {row.status}，仅 draft 可物化"
            )
        snapshot = dict(row.snapshot or {})
        session_id = row.session_id

    spec = snapshot.get("spec")
    if not isinstance(spec, dict):
        raise PublicationMaterializeError("snapshot_invalid", "快照缺少冻结 spec")
    layer_infos = snapshot.get("layers") or []
    targets = [
        lyr for lyr in layer_infos
        if isinstance(lyr, dict) and lyr.get("data_mode") == DataMode.materialized.value
    ]
    if not targets:
        raise PublicationMaterializeError(
            PublicationBlockerReason.FIELD_WHITELIST_EMPTY.value,
            "没有可物化的层（发布选择为空或全部被阻断）",
        )

    # 水合（async 数据面 → 线程安全包装；与矢量 PDF 链同一事实源）。
    try:
        hydrated, failed = run_sync(hydrate_geojson_sources(spec, session_id))
    except Exception as exc:  # noqa: BLE001 — typed 包装（job failed 证据）
        raise PublicationMaterializeError(
            "hydration_failed", f"会话数据水合失败：{type(exc).__name__}"
        ) from exc

    # review F186：要素数之外的**内容**一致性证据 —— 冻结 spec 的 geojson 源
    # 带着草稿时刻的 ref content_revision；这里读各 ref 的当前值（不可得
    # = None，退回要素数核对）。
    frozen_revisions = _frozen_source_revisions(spec, targets)
    live_revisions: Dict[str, Optional[int]] = {}
    if frozen_revisions:
        try:
            live_revisions = run_sync(_live_ref_revisions(
                session_id, sorted({ref for ref, _frozen in frozen_revisions.values()})))
        except Exception as exc:  # 探测失败不阻断物化（降级为要素数核对）
            logger.info("publication: content revision probe unavailable: %s",
                        type(exc).__name__)

    total_bytes = 0
    written: Dict[str, int] = {}
    counts: Dict[str, int] = {}
    for lyr in targets:
        layer_id = str(lyr.get("layer_id", ""))
        source_id = str(lyr.get("source_id", ""))
        fc = hydrated.get(source_id)
        if fc is None:
            raise PublicationMaterializeError(
                "source_data_unavailable",
                f"层 {layer_id} 的源 {source_id} 数据不可用（会话数据可能已失效）",
            )
        scope_meta = snapshot.get("scope") or {}
        precision_raw = scope_meta.get("geometry_precision") if isinstance(scope_meta, dict) else None
        precision = int(6 if precision_raw is None else precision_raw)
        projected, blocker = project_feature_collection(
            fc,
            field_whitelist=list(lyr.get("field_whitelist") or []),
            precision=precision,
            bbox=None,
        )
        if blocker is not None or projected is None:
            raise PublicationMaterializeError(
                (blocker.reason.value if blocker else "projection_failed"),
                f"层 {layer_id} 投影失败：{blocker.message if blocker else '未知'}",
            )
        # R1 P3-10：物化与冻结快照的一致性核对 —— draft 后 ref 数据若被编辑，
        # 要素数与 reader doc 分母漂移 = 科学语义不诚实，typed 失败（作者重出草稿）。
        actual_count = len(projected.get("features") or [])
        frozen_count = int(lyr.get("feature_count") or 0)
        if actual_count != frozen_count:
            raise PublicationMaterializeError(
                "snapshot_data_drift",
                f"层 {layer_id} 物化要素数 {actual_count} 与冻结快照 {frozen_count} 不一致"
                "（数据在草稿后被编辑）—— 请重新创建草稿",
            )
        # review F186：要素数不变的内容编辑（改属性 / 挪几何）不会改变计数，
        # 却会静默替换发布内容 —— 以草稿时刻冻结的 content_revision 比对
        # ref 当前值，不符即同一 typed 失败。
        frozen_rev = frozen_revisions.get(layer_id)
        if frozen_rev is not None:
            live_rev = live_revisions.get(frozen_rev[0])
            if live_rev is not None and live_rev != frozen_rev[1]:
                raise PublicationMaterializeError(
                    "snapshot_data_drift",
                    f"层 {layer_id} 的源数据在草稿后被编辑（content_revision "
                    f"冻结 {frozen_rev[1]} → 当前 {live_rev}，要素数未变）"
                    "—— 请重新创建草稿",
                )
        # review F186：投影后内容的 canonical sha256 —— 草稿时冻结（含白名单与
        # 精度投影之后的真实待发布内容），不依赖源是否盖 content_revision；无
        # revision 的源同样能发现「要素数不变但属性/几何已改」。空串 = 存量快照。
        frozen_hash = str(lyr.get("content_sha256") or "")
        if frozen_hash and projected_content_sha256(projected) != frozen_hash:
            raise PublicationMaterializeError(
                "snapshot_data_drift",
                f"层 {layer_id} 的投影内容与草稿冻结时不一致（要素数未变，内容已改）"
                "—— 请重新创建草稿",
            )
        counts[layer_id] = actual_count
        size = pub_store.write_layer_artifact(publication_id, layer_id, projected)
        written[layer_id] = size
        total_bytes += size
        if total_bytes > PUBLICATION_TOTAL_BUDGET_BYTES:
            raise PublicationMaterializeError(
                PublicationBlockerReason.SNAPSHOT_BUDGET_EXCEEDED.value,
                f"物化累计 {total_bytes} 字节超过发布预算",
            )

    # 产物快照文件（巡检/恢复）+ 发布 CAS（draft→published；发布事务终点）。
    pub_store.write_snapshot_file(publication_id, snapshot)

    # R1 P2-3：发布门在 CAS 单点（发布事务内 fail-closed）—— 不依赖提交期
    # 路由检查（retry/未来第二提交面都必须过这道门）。

    hard = [
        b for b in (snapshot.get("blockers") or [])
        if isinstance(b, dict) and b.get("reason") in (
            "license_unknown", "snapshot_budget_exceeded", "mapspec_invalid",
        )
    ]
    if not (snapshot.get("meta") or {}).get("license"):
        hard.append({"reason": "license_unknown", "message": "发布许可未声明"})
    if hard:
        raise PublicationMaterializeError(
            str(hard[0].get("reason") or "publish_blocked"),
            f"发布门阻断（物化前复查）：{hard[0].get('message')}",
        )

    # R1 P3-5：DB 级 CAS（UPDATE … WHERE status IN expected）—— 消除
    # 并发 revoke × in-flight publish 的复活窗口（0 行更新即放弃）。
    with db_session() as db:
        moved = db.execute(
            sqlalchemy_update(MapPublication)
            .where(
                MapPublication.id == publication_id,
                MapPublication.status == PUBLICATION_STATUS_DRAFT,
            )
            .values(
                status="published",
                materialized=1,
                published_at=utcnow_naive(),
            )
        )
        db.commit()
        if moved.rowcount == 0:
            # 并发/重放：已 published/revoked —— 不回退、不重复 CAS。
            logger.info(
                "[publication] publish CAS skipped publication_id=%s (not draft)",
                publication_id,
            )

    return {
        "status": "published",
        "publication_id": publication_id,
        "layers": written,
        "total_bytes": total_bytes,
    }


__all__ = [
    "PublicationMaterializeError",
    "materialize_publication",
]
