"""WP4 · 任务数据候选发现与供给计划存储（生产数据面接线）。

把三处既有只读事实源组成候选证据包：
- 会话联邦目录（``data_catalog.DataCatalog.search``——session/upload/fabric
  三通道，owner 作用域强制）；
- 目录条目 → ``CoverageCandidate`` 的保守投影（role_class 关键词推导，
  推导不出 → ``unknown``——unknown 不得进入数值统计资格）；
- 供给计划存储（会话作用域、有界 LRU；与 DatasetSemanticStore 同风格，
  进程内单例）。

红线：候选只来自用户已有资产、本地已配置目录、已治理远程服务；不开放
任意 crawler/URL egress；temporal/license 无证据 → 显式空（unknown ≠ 编造）。
"""
from __future__ import annotations

import json
import logging
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from app.services.data_catalog.catalog import (
    CatalogEntry,
    CatalogFilter,
    get_data_catalog,
)
from app.services.task_data_supply.coverage import CoverageCandidate
from app.services.task_data_supply.requirement import (
    TaskDataRequirement,
    TaskScope,
    task_requirement,
)
from app.services.task_data_supply.supply_plan import SupplyPlan, SupplyPlanner

logger = logging.getLogger(__name__)

#: LogicalRole（catalog 词表）→ DATA_ROLES（workflow 词表）保守投影。
#: 推导不出 → 不声明服务角色（候选仍可见，但按「无证据」处理）。
_LOGICAL_ROLE_MAP = {
    "boundary": ("boundary",),
    "reference": ("reference",),
    "constraint": ("constraint",),
    "mask": ("constraint",),
    "observation": ("subject", "measure"),
    "source": ("subject",),
    "prediction": ("subject",),
    "result": ("subject",),
    "factor": ("criteria",),
    "baseline": ("baseline",),
}

_GENERIC_SOURCE_TYPES = {
    "", "session_ref", "upload", "project_artifact", "raster_disk",
}
_VECTOR_CATEGORIES = {"vector", "table"}
_VECTOR_SUBTYPES = {
    "geojson", "parquet", "shapefile", "gpkg", "feature", "vector",
    "poi_feature_set", "road_network",
}

_MAX_PLANS_PER_SESSION = 10
_MAX_SESSIONS = 200


def derive_role_class(entry: CatalogEntry) -> str:
    """Adapt CatalogEntry to the authoritative qualification contract."""
    from app.services.data_fabric.service_qualification import (
        qualification_for_descriptor,
    )

    source_type = str(entry.source_type or "")
    evidence = qualification_for_descriptor({
        "source_type": source_type,
        "metadata": {},
    })
    role_class = str(evidence.get("role_class") or "unknown")
    if source_type.lower() not in _GENERIC_SOURCE_TYPES:
        return role_class

    category = str(entry.category or "").lower()
    subtype = str(entry.artifact_subtype or "").lower()
    if category == "raster":
        if "cog" in subtype:
            return str(qualification_for_descriptor({
                "source_type": "cog", "metadata": {},
            }).get("role_class") or "unknown")
        return "unknown"
    if category in _VECTOR_CATEGORIES or subtype in _VECTOR_SUBTYPES:
        return str(qualification_for_descriptor({
            "source_type": "geojson", "metadata": {},
        }).get("role_class") or "unknown")
    return "unknown"


def entry_to_candidate(entry: CatalogEntry) -> CoverageCandidate:
    """目录条目 → 覆盖评估候选证据包（保守投影；无证据字段显式空）。"""
    scope = entry.scope or "session"
    if scope == "fabric":
        channel = ("data_fabric_stac" if "stac" in
                   (entry.source_type or "").lower()
                   else "data_fabric_catalog")
    else:
        channel = "local"  # 会话/上传资产：已在本地，获取零成本
    serves = _LOGICAL_ROLE_MAP.get((entry.logical_role or "").lower(), ())
    cost_hint: Dict[str, Any] = {}
    if entry.size_bytes:
        cost_hint = {"bytes": int(entry.size_bytes)}
    return CoverageCandidate(
        candidate_id=entry.entry_id,
        channel=channel,
        crs=entry.crs or "EPSG:4326",
        serves_roles=serves,
        declared_bbox=list(entry.extent) if entry.extent else None,
        temporal_coverage=None,        # 目录条目无时间证据 → 显式 unknown
        version=(entry.stable_identity or "")[:64],
        feature_count=entry.feature_count,
        fields=tuple(entry.fields or ()),
        geometry_kind="unknown",
        role_class=derive_role_class(entry),
        license="",                    # 无许可证据 → 空（评估侧披露）
        attribution="",
        cost_hint=cost_hint or None,
        # fabric 通道需携带 source_ref（sync id 约定的 source_id 部分），
        # 供执行面解析 CatalogItemModel；其余通道保持 scope 标注
        source=(entry.source_ref if scope == "fabric" and entry.source_ref
                else f"catalog:{scope}"),
    )


def _parse_bbox_arg(bbox: Any) -> Optional[List[float]]:
    """"minx,miny,maxx,maxy" | list → 校验后的 bbox。

    R2 评审 C P2-1：**已提供但解析失败**（形状/数值/NaN）→ 类型化拒绝，
    不再静默降级为无范围需求（静默会让 LLM 无法自纠）。
    """
    if bbox in (None, ""):
        return None
    if isinstance(bbox, str):
        parts = [p.strip() for p in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError(
                f"REQUIREMENT_SCOPE_INVALID: bbox 字符串需 4 个逗号分隔"
                f"数值，得到 {len(parts)} 个: {str(bbox)[:64]!r}")
        bbox = parts
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        try:
            vals = [float(b) for b in bbox]
        except (TypeError, ValueError):
            raise ValueError(
                f"REQUIREMENT_SCOPE_INVALID: bbox 分量不可解析为数值: "
                f"{str(bbox)[:64]!r}")
        if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
            raise ValueError(
                "REQUIREMENT_SCOPE_INVALID: bbox 含 NaN/±Inf 分量")
        if vals[1] > vals[3]:
            raise ValueError("REQUIREMENT_SCOPE_INVALID: bbox miny > maxy")
        return vals  # minx>maxx 允许（跨日期线，TaskScope 再校验其余）
    raise ValueError(
        f"REQUIREMENT_SCOPE_INVALID: bbox 形状错误: {type(bbox).__name__}")


def _parse_time_arg(time_range: Any) -> Optional[List[str]]:
    """"2024-01-01,2024-12-31" | list → [start, end]（坏输入类型化拒绝）。"""
    if time_range in (None, ""):
        return None
    if isinstance(time_range, str):
        parts = [p.strip() for p in time_range.split(",")]
        if len(parts) != 2:
            raise ValueError(
                f"REQUIREMENT_TIME_INVALID: time_range 字符串需 2 个逗号"
                f"分隔端点，得到 {len(parts)} 个: {str(time_range)[:64]!r}")
        time_range = parts
    if isinstance(time_range, (list, tuple)) and len(time_range) == 2:
        out = [str(t).strip() for t in time_range]
        if all(out):
            return out
    raise ValueError(
        "REQUIREMENT_TIME_INVALID: time_range 形状错误（需 [start, end]）")


async def discover_task_candidates(
    *,
    session_id: str,
    task_scope: TaskScope,
    roles: Tuple[str, ...] = (),
    keyword: str = "",
    limit: int = 24,
) -> Tuple[List[CoverageCandidate], Dict[str, Any]]:
    """会话联邦目录 → 候选证据包（有界；来源故障诚实披露）。

    返回 (candidates, meta)；meta 含 sources_queried 与条目遗漏说明。
    """
    from app.services.dataset_semantics.task_scope import _normalize_bbox

    filt_kwargs: Dict[str, Any] = {}
    norm_bbox = _normalize_bbox(task_scope.bbox) if (
        task_scope.bbox is not None
        and task_scope.bbox[0] <= task_scope.bbox[2]) else None
    if norm_bbox is not None:
        filt_kwargs["bbox"] = norm_bbox  # 粗筛：普通 bbox 才能传目录过滤
    # CatalogFilter.role 是单数等值轴（LogicalRole）；一个 DATA_ROLE 可映射
    # 多个 LogicalRole（如 subject ← observation/source/prediction/result），
    # 单值反查有歧义——仅当映射唯一时才下推该轴，否则全量查询后按
    # serves_roles 后置过滤（保守：映射不到的角色不冒充匹配）
    if len(roles) == 1:
        matches = [lr for lr, drs in _LOGICAL_ROLE_MAP.items()
                   if roles[0] in drs]
        if len(matches) == 1:
            filt_kwargs["role"] = matches[0]

    place = str(task_scope.place or "").strip()
    keyword_text = str(keyword or "").strip()
    variants: List[str] = []
    if keyword_text:
        variants.append(keyword_text)
    # Always keep one unfiltered federation query so existing session/project
    # assets are not hidden merely because their display name lacks the place.
    # Keyword variants retain CatalogFilter's coarse keyword pushdown; the empty
    # variant is a deliberate bounded recall/safety query, not a removed filter.
    variants.append("")
    combined = f"{place} {keyword_text}".strip()
    if place and combined not in variants:
        variants.append(combined[:64])
    variants = variants[:3]

    catalog = get_data_catalog()
    entries_by_key: Dict[Tuple[Any, ...], CatalogEntry] = {}
    sources: Dict[str, Dict[str, Any]] = {}
    executed_variants: List[str] = []
    query_errors: List[str] = []
    queries_run = 0
    raw_entries = 0
    total_matched = 0
    truncated = False
    for variant in variants:
        query_filter = dict(filt_kwargs)
        if variant:
            query_filter["keyword"] = variant[:64]
        executed_variants.append(variant)
        try:
            result = await catalog.search(
                session_id=session_id,
                filter_=CatalogFilter(**query_filter),
                limit=max(1, min(int(limit), 50)),
                owner=session_id,
            )
        except Exception as exc:  # noqa: BLE001
            query_errors.append(f"{variant or '<empty>'}: {str(exc)[:160]}")
            continue
        queries_run += 1
        total_matched += int(result.total_matched or 0)
        truncated = truncated or bool(result.truncated)
        for status in result.sources_queried:
            row = sources.setdefault(
                status.source, {"source": status.source, "count": 0, "error": ""})
            row["count"] += int(status.count or 0)
            if status.error:
                row["error"] = "; ".join(
                    filter(None, [row["error"], str(status.error)[:160]]))
        for entry in result.entries[:50]:
            raw_entries += 1
            key = (entry.scope, entry.entry_id, entry.source_ref,
                   entry.stable_identity or "")
            entries_by_key.setdefault(key, entry)

    if queries_run == 0:
        raise RuntimeError(
            "TASK_SUPPLY_DISCOVERY_ALL_QUERIES_FAILED: "
            + "; ".join(query_errors[:3]))

    candidate_limit = max(1, min(int(limit), 50))
    candidates: List[CoverageCandidate] = []
    skipped_invalid: List[str] = []
    not_serving = 0
    for entry in list(entries_by_key.values())[:candidate_limit]:
        try:
            cand = entry_to_candidate(entry)
        except ValueError as e:
            skipped_invalid.append(f"{entry.entry_id}: {e}")
            continue
        if roles and not (set(cand.serves_roles) & set(roles)):
            not_serving += 1
        candidates.append(cand)
    truncated = truncated or len(entries_by_key) > candidate_limit
    meta = {
        "sources_queried": list(sources.values()),
        "total_matched": total_matched,
        "total_matched_is_upper_bound": len(variants) > 1,
        "returned": len(candidates),
        "truncated": truncated,
        "skipped_invalid": skipped_invalid[:4],
        "not_serving_requested_roles": not_serving,
        "bbox_coarse_filter": norm_bbox is not None,
        "query_variants": executed_variants,
        "queries_run": queries_run,
        "query_errors": query_errors[:3],
        "deduplicated_entries": max(0, raw_entries - len(entries_by_key)),
        "note": ("跨日期线任务框不走目录 bbox 粗筛（全量枚举候选，"
                 "由覆盖评估精确判定）" if norm_bbox is None
                 and task_scope.bbox is not None else ""),
    }
    return candidates, meta


def build_requirement_from_args(
    *,
    place: str = "",
    bbox: Any = None,
    time_range: Any = None,
    roles: Tuple[Tuple[str, Tuple[str, ...]], ...] = (),
    provenance: str = "",
) -> TaskDataRequirement:
    """工具/路由参数 → 需求合同（角色→消费方法缺省映射显式化）。"""
    scope = TaskScope(
        place=place or "",
        bbox=_parse_bbox_arg(bbox),
        time_range=_parse_time_arg(time_range))
    demands: List[Dict[str, Any]] = []
    for role, methods in list(roles)[:16]:
        demands.append({
            "role": role,
            "consumption_methods": tuple(methods) or ("numeric_stats",),
        })
    prov = [{"source": provenance[:32] or "tool"}]
    return task_requirement(scope, demands, provenance=prov)


_STORE_SCHEMA = "task-supply-store-v1"
_STORE_ALIAS = "task-supply-plans"
_MAX_STORE_DOCUMENT_BYTES = 1_048_576
_MAX_CAS_ATTEMPTS = 5


def _empty_store_document() -> Dict[str, Any]:
    return {"schema": _STORE_SCHEMA, "revision": 1, "plans": {}, "order": []}


def _plan_has_receipts(payload: Dict[str, Any]) -> bool:
    return any(
        isinstance(step, dict) and step.get("outcome", "pending") != "pending"
        for step in (payload.get("steps") or [])
    )


class TaskSupplyStore:
    """Session-scoped supply plan documents.

    The synchronous methods preserve the original process-local test/legacy
    surface. Production callers use ``*_async`` with the active SessionStore:
    one control ref per session holds a CAS-revisioned, bounded document with
    at most ten plans. Redis therefore survives worker/restart; memory remains
    an explicitly non-durable local mode.
    """

    def __init__(self, session_store=None) -> None:
        self._session_store = session_store
        self._buckets: "OrderedDict[str, OrderedDict[str, SupplyPlan]]" = (
            OrderedDict())

    def storage_mode(self) -> str:
        if self._session_store is None:
            return "memory"
        if self._session_store.__class__.__name__ == "MemorySessionStore":
            return "memory"
        return "session_store"

    # ── legacy synchronous in-process surface ──

    def _bucket(self, sid: str) -> "OrderedDict[str, SupplyPlan]":
        b = self._buckets.get(sid)
        if b is None:
            b = OrderedDict()
            self._buckets[sid] = b
            while len(self._buckets) > _MAX_SESSIONS:
                self._buckets.popitem(last=False)
        else:
            self._buckets.move_to_end(sid)
        return b

    def save(self, session_id: str, plan: SupplyPlan) -> None:
        sid = str(session_id)[:128]
        b = self._bucket(sid)
        b[plan.plan_id] = plan
        b.move_to_end(plan.plan_id)
        while len(b) > _MAX_PLANS_PER_SESSION:
            b.popitem(last=False)

    def get(self, session_id: str, plan_id: str) -> Optional[SupplyPlan]:
        b = self._buckets.get(str(session_id)[:128])
        return b.get(str(plan_id)[:96]) if b is not None else None

    def drop(self, session_id: str, plan_id: str) -> bool:
        b = self._buckets.get(str(session_id)[:128])
        return b.pop(str(plan_id)[:96], None) is not None if b else False

    def list_ids(self, session_id: str) -> List[str]:
        b = self._buckets.get(str(session_id)[:128])
        return list(b.keys()) if b else []

    # ── durable SessionStore surface ──

    @staticmethod
    def _validate_document(payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict) or payload.get("schema") != _STORE_SCHEMA:
            raise ValueError("TASK_SUPPLY_STORE_VERSION_UNKNOWN")
        if not isinstance(payload.get("plans"), dict) or not isinstance(
                payload.get("order"), list):
            raise ValueError("TASK_SUPPLY_STORE_DOCUMENT_INVALID")
        if not isinstance(payload.get("revision"), int) or payload["revision"] < 1:
            raise ValueError("TASK_SUPPLY_STORE_REVISION_INVALID")
        return payload

    @staticmethod
    def _check_size(payload: Dict[str, Any]) -> None:
        size = len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))
        if size > _MAX_STORE_DOCUMENT_BYTES:
            raise ValueError("TASK_SUPPLY_STORE_DOCUMENT_TOO_LARGE")

    async def _read_document(self, session_id: str):
        backend = self._session_store
        if backend is None:
            return None, None
        sid = str(session_id)[:128]
        ref = await backend.resolve_alias(sid, _STORE_ALIAS)
        if ref == _STORE_ALIAS:
            return None, None
        payload = await backend.get(sid, ref)
        if payload is None:
            return None, None
        return ref, self._validate_document(payload)

    async def _mutate_document(self, session_id: str, mutator):
        backend = self._session_store
        if backend is None:
            raise RuntimeError("TASK_SUPPLY_STORE_NOT_CONFIGURED")
        sid = str(session_id)[:128]
        for _attempt in range(_MAX_CAS_ATTEMPTS):
            ref, current = await self._read_document(sid)
            is_new = current is None
            document = current if current is not None else _empty_store_document()
            expected_revision = int(document.get("revision") or 1)
            result = mutator(document)
            document["revision"] = expected_revision + 1
            self._check_size(document)
            if is_new:
                new_ref = await backend.store(sid, document, prefix="plan")
                won = await backend.set_alias_if_absent(sid, new_ref, _STORE_ALIAS)
                if won:
                    return result
                await backend.delete_ref(sid, new_ref)
                continue
            if await backend.overwrite(
                    sid, ref, document, expected_revision=expected_revision):
                return result
        raise RuntimeError("TASK_SUPPLY_STORE_CONTENDED")

    async def save_async(self, session_id: str, plan: SupplyPlan) -> str:
        if not plan.plan_id:
            raise ValueError("TASK_SUPPLY_PLAN_ID_REQUIRED")
        incoming = plan.to_persistent_dict()

        def _save(document: Dict[str, Any]) -> None:
            existing = document["plans"].get(plan.plan_id)
            # Cancellation is terminal plan authority: no late worker/replay save
            # may replace it with a ready/running/completed snapshot.
            if (isinstance(existing, dict)
                    and existing.get("state") == "cancelled"
                    and incoming.get("state") != "cancelled"):
                return
            # A deterministic rebuild must not erase already materialized receipts.
            if (isinstance(existing, dict) and _plan_has_receipts(existing)
                    and not _plan_has_receipts(incoming)):
                return
            document["plans"][plan.plan_id] = incoming
            order = document["order"]
            if plan.plan_id in order:
                order.remove(plan.plan_id)
            order.append(plan.plan_id)
            while len(order) > _MAX_PLANS_PER_SESSION:
                expired = order.pop(0)
                document["plans"].pop(expired, None)

        await self._mutate_document(session_id, _save)
        return self.storage_mode()

    async def get_async(self, session_id: str, plan_id: str) -> Optional[SupplyPlan]:
        _ref, document = await self._read_document(session_id)
        if document is None:
            return None
        payload = document["plans"].get(str(plan_id)[:96])
        if not isinstance(payload, dict):
            return None
        return SupplyPlan.from_persistent_dict(payload)

    async def list_ids_async(self, session_id: str) -> List[str]:
        _ref, document = await self._read_document(session_id)
        if document is None:
            return []
        return [str(pid)[:96] for pid in document["order"][:_MAX_PLANS_PER_SESSION]]

    async def drop_async(self, session_id: str, plan_id: str) -> bool:
        pid = str(plan_id)[:96]

        def _drop(document: Dict[str, Any]) -> bool:
            existed = document["plans"].pop(pid, None) is not None
            if pid in document["order"]:
                document["order"].remove(pid)
            return existed

        return bool(await self._mutate_document(session_id, _drop))

    async def cancel_async(self, session_id: str, plan_id: str, *,
                           reason: str = "") -> bool:
        pid = str(plan_id)[:96]

        def _cancel(document: Dict[str, Any]) -> bool:
            payload = document["plans"].get(pid)
            if not isinstance(payload, dict):
                return False
            plan = SupplyPlan.from_persistent_dict(payload)
            SupplyPlanner().record_cancel(plan, reason=reason)
            document["plans"][pid] = plan.to_persistent_dict()
            return True

        return bool(await self._mutate_document(session_id, _cancel))


_STORE: Optional[TaskSupplyStore] = None


def get_task_supply_store() -> TaskSupplyStore:
    global _STORE
    from app.services.session_data_protocol import get_session_store

    backend = get_session_store()
    if _STORE is None or _STORE._session_store is not backend:
        _STORE = TaskSupplyStore(session_store=backend)
    return _STORE


__all__ = [
    "TaskSupplyStore", "get_task_supply_store",
    "discover_task_candidates", "build_requirement_from_args",
    "entry_to_candidate", "derive_role_class",
]
