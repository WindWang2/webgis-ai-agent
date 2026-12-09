"""
Geospatial Data Fabric: Spatial Catalog Service
Provides lightweight catalog search, indexing, filtering by keyword, bbox, CRS, tags, and source_type.
"""
import logging
from collections import OrderedDict
from typing import Any, Dict, List, Optional
from app.schemas.data_fabric_schema import DatasetDescriptor

logger = logging.getLogger(__name__)

#: 目录条目容量上限（#1715）：进程级单例此前只增不减（``unregister_dataset``
#: 零生产调用点），长生命周期 worker 随会话连接线性累积描述符。超出按 LRU
#: 逐出最旧条目（重复注册刷新序）；逐出仅丢索引条目，源重连 sync 即重建。
_DEFAULT_MAX_DATASETS = 20_000

#: ``unregister_by_profile`` 的“不限 owner”哨兵 —— 区别于显式 ``owner=None``
#: 的全局/legacy 语义（精确清理绝不误删其它会话的条目）。
_ANY_OWNER: Any = object()


def global_owner_visibility_allowed() -> bool:
    """legacy ``owner=None`` 全局条目是否对带 owner 的会话可见（#2392 F-DATA-06）。

    ``DATA_FABRIC_GLOBAL_OWNER_VISIBILITY``：
    - ``allow`` → True（legacy 单租户）；
    - ``deny``  → False（多租户隔离）；
    - ``auto``（默认）/ 未知 → 已部署环境（production/staging）False，
      development/test True。配置层不可用时按 deny（fail-closed）。
    """
    try:
        from app.core.config import settings

        mode = str(getattr(settings, "DATA_FABRIC_GLOBAL_OWNER_VISIBILITY", "auto") or "auto")
        mode = mode.strip().lower()
        if mode == "allow":
            return True
        if mode == "deny":
            return False
        return not settings.is_deployed_environment()
    except Exception:  # noqa: BLE001 - 配置不可用：隔离优先
        return False


def owner_scope_visible(
    entry_owner: Optional[str],
    owner: Optional[str],
    *,
    allow_global: Optional[bool] = None,
) -> bool:
    """条目 owner 对请求 owner 是否可见（SpatialCatalog / ConnectionManager 共用）。

    - 请求 ``owner=None``（legacy/全局视图）：legacy 看全部；strict 只看全局条目；
    - 请求带 owner：自己的条目恒可见；全局条目（entry_owner=None）仅在
      legacy 全局可见开启时可见；其它 owner 的条目恒不可见。
    """
    if allow_global is None:
        allow_global = global_owner_visibility_allowed()
    if owner is None:
        return True if allow_global else entry_owner is None
    if entry_owner == owner:
        return True
    return entry_owner is None and allow_global


def _bbox_intersects(box1: List[float], box2: List[float]) -> bool:
    """
    Check if two 2D bounding boxes [minx, miny, maxx, maxy] intersect.
    """
    if len(box1) < 4 or len(box2) < 4:
        return False
    return (
        box1[0] <= box2[2]
        and box1[2] >= box2[0]
        and box1[1] <= box2[3]
        and box1[3] >= box2[1]
    )


class SpatialCatalogService:
    """Lightweight Spatial Catalog Service（agent 工具面会话级投影）。

    C4 修复（ADR-0094 §10 / 审计）：注册与查询支持 ``owner`` 作用域。owner=None
    表示全局/legacy 条目（单租户语义，旧行为保留）；带 owner 的查询只看到
    自己的 + 全局条目——跨会话（跨租户）数据不再互相可见。
    并发：注册/查询在锁内进行（connect/search 并行时 dict 迭代不再 race）。
    有界（#1715）：条目数按 LRU 上限 ``max_entries`` 逐出，进程级单例不再
    无界累积；连接断连/逐出时 ``unregister_by_profile`` 回收其目录足迹。
    """

    def __init__(self, max_entries: int = _DEFAULT_MAX_DATASETS):
        import threading

        self._catalog: "OrderedDict[str, DatasetDescriptor]" = OrderedDict()
        self._tags: Dict[str, List[str]] = {}
        self._search_text: Dict[str, str] = {}
        self._profile_map: Dict[str, str] = {}
        self._owner_map: Dict[str, Optional[str]] = {}
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.RLock()

    def register_dataset(
        self,
        descriptor: DatasetDescriptor,
        tags: Optional[List[str]] = None,
        profile_id: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> DatasetDescriptor:
        """Register or update a dataset descriptor in the catalog."""
        with self._lock:
            self._catalog[descriptor.id] = descriptor
            self._catalog.move_to_end(descriptor.id)  # 重复注册刷新 LRU 序
            if tags is not None:
                self._tags[descriptor.id] = list(tags)
            elif descriptor.id not in self._tags:
                self._tags[descriptor.id] = []
            # Normalize the keyword index once per registration, not once per
            # row on every search. NUL separates fields to prevent cross-field hits.
            self._search_text[descriptor.id] = "\0".join(
                [descriptor.id, descriptor.name or "", descriptor.title or "",
                 descriptor.description or "", *self._tags[descriptor.id]]
            ).lower()
            if profile_id:
                self._profile_map[descriptor.id] = profile_id
            # 重复注册以最近一次 owner 为准（会话重连）
            self._owner_map[descriptor.id] = owner
            # #1715：有界目录 —— 超容按 LRU 逐出（进程级单例绝不无界累积）。
            while len(self._catalog) > self._max_entries:
                evicted_id, _ = self._catalog.popitem(last=False)
                self._tags.pop(evicted_id, None)
                self._search_text.pop(evicted_id, None)
                self._profile_map.pop(evicted_id, None)
                self._owner_map.pop(evicted_id, None)

        logger.info("[SpatialCatalog] Registered dataset '%s' (owner=%s)", descriptor.id, owner)
        return descriptor

    def unregister_dataset(self, dataset_id: str) -> bool:
        """Remove a dataset descriptor from the catalog."""
        with self._lock:
            return self._remove_locked(dataset_id)

    def unregister_by_profile(self, profile_id: str, owner: Any = _ANY_OWNER) -> int:
        """移除某数据源注册的全部目录条目（#1715 级联清理），返回移除条数。

        连接断连/LRU 逐出时由 ``connection_manager`` 调用，回收该源的目录
        足迹（此前 ``unregister_dataset`` 零调用点 → 目录只增不减）。

        ``owner`` 语义：
        - 缺省（``_ANY_OWNER``）：不限 owner —— 调用方已确认无存活连接引用
          该 profile；
        - 显式 ``owner="sess"`` / ``owner=None``：仅移除该 (owner, profile)
          注册的条目（精确清理，不误删其它会话/全局连接的同源条目）。
        """
        with self._lock:
            victims = [
                did for did, pid in self._profile_map.items()
                if pid == profile_id
                and (owner is _ANY_OWNER or self._owner_map.get(did) == owner)
            ]
            for did in victims:
                self._remove_locked(did)
        if victims:
            logger.info(
                "[SpatialCatalog] Unregistered %d datasets for profile '%s' (owner=%s)",
                len(victims), profile_id, "any" if owner is _ANY_OWNER else owner,
            )
        return len(victims)

    def _remove_locked(self, dataset_id: str) -> bool:
        """调用方必须已持有 ``self._lock``。"""
        if dataset_id in self._catalog:
            del self._catalog[dataset_id]
            self._tags.pop(dataset_id, None)
            self._search_text.pop(dataset_id, None)
            self._profile_map.pop(dataset_id, None)
            self._owner_map.pop(dataset_id, None)
            logger.info("[SpatialCatalog] Unregistered dataset '%s'", dataset_id)
            return True
        return False

    def _visible(
        self,
        dataset_id: str,
        owner: Optional[str],
        allow_global: Optional[bool] = None,
    ) -> bool:
        """owner 作用域可见性：owner=None（legacy/全局视图）看全部；
        带 owner 看自己 + owner=None 注册的全局条目。

        #2392 F-DATA-06：strict（多租户）下全局条目对带 owner 的会话不可见，
        ``owner=None`` 视图也只看全局条目（见 ``owner_scope_visible``）。"""
        return owner_scope_visible(
            self._owner_map.get(dataset_id, None), owner, allow_global=allow_global
        )

    def get_dataset(
        self, dataset_id: str, owner: Optional[str] = None
    ) -> Optional[DatasetDescriptor]:
        """Retrieve a dataset descriptor by ID（owner 作用域过滤）。"""
        with self._lock:
            if not self._visible(dataset_id, owner):
                return None
            return self._catalog.get(dataset_id)

    def get_profile_id(
        self, dataset_id: str, owner: Optional[str] = None
    ) -> Optional[str]:
        """Retrieve the profile_id associated with a dataset_id（owner 过滤）。"""
        with self._lock:
            if not self._visible(dataset_id, owner):
                return None
            return self._profile_map.get(dataset_id)

    def list_datasets(self, owner: Optional[str] = None) -> List[DatasetDescriptor]:
        """List datasets in the catalog（owner 作用域过滤）。"""
        with self._lock:
            return [
                d for did, d in self._catalog.items()
                if self._visible(did, owner)
            ]

    def search(
        self,
        query: Optional[str] = None,
        bbox: Optional[List[float]] = None,
        crs: Optional[str] = None,
        tags: Optional[List[str]] = None,
        source_type: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        owner: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Search datasets matching optional filters:
        - query: keyword match against dataset id, title, description, or tags (case-insensitive)
        - bbox: spatial extent bounding box filter [minx, miny, maxx, maxy]
        - crs: CRS/SRS code filter (e.g. 'EPSG:4326')
        - tags: list of tags to filter against
        - source_type: data source type filter (e.g. 'postgis', 'wfs')
        """
        matched: List[DatasetDescriptor] = []

        query_lower = query.lower().strip() if query else None
        source_type_lower = source_type.lower().strip() if source_type else None
        crs_normalized = crs.upper().replace("EPSG:", "") if crs else None

        with self._lock:
            # 一次性快照：catalog 与旁路索引（tags/search_text/profile/owner）
            # 必须同锁读取，否则并发 unregister 会让结果出现空 tags/profile=None。
            catalog_snapshot = list(self._catalog.items())
            tags_snapshot = dict(self._tags)
            search_text_snapshot = dict(self._search_text)
            profile_snapshot = dict(self._profile_map)
            owner_snapshot = dict(self._owner_map)

        # #2392 F-DATA-06：与 _visible 同一 owner 口径（此前 search 自带一份
        # 过滤，owner=None 视图与全局条目回落无法统一收紧）。
        allow_global = global_owner_visibility_allowed()
        for dataset_id, descriptor in catalog_snapshot:
            if not owner_scope_visible(
                owner_snapshot.get(dataset_id), owner, allow_global=allow_global
            ):
                continue
            dataset_tags = tags_snapshot.get(dataset_id, [])

            # 1. Source type filter
            if source_type_lower:
                if descriptor.source_type.lower() != source_type_lower:
                    continue

            # 2. CRS / SRS filter
            if crs_normalized:
                desc_srs = (descriptor.srs or "").upper().replace("EPSG:", "")
                if crs_normalized not in desc_srs:
                    continue

            # 3. Tags filter
            if tags:
                requested_tags = [t.lower() for t in tags]
                existing_tags_lower = [t.lower() for t in dataset_tags]
                if not any(t in existing_tags_lower for t in requested_tags):
                    continue

            # 4. Keyword query filter
            if query_lower:
                search_text = search_text_snapshot.get(dataset_id, "")
                if query_lower not in search_text:
                    continue
                if "\0" in query_lower:
                    # Preserve substring semantics for unusual input, too.
                    fields = [descriptor.id, descriptor.name or "",
                              descriptor.title or "", descriptor.description or "",
                              *dataset_tags]
                    if not any(query_lower in field.lower() for field in fields):
                        continue

            # 5. Spatial BBox filter
            if bbox:
                if not descriptor.bbox or not _bbox_intersects(descriptor.bbox, bbox):
                    continue

            matched.append(descriptor)

        total = len(matched)
        page_items = matched[offset : offset + limit]

        items_dict = []
        for d in page_items:
            dump = d.model_dump()
            dump["tags"] = tags_snapshot.get(d.id, [])
            dump["profile_id"] = profile_snapshot.get(d.id)
            items_dict.append(dump)

        return {
            "total": total,
            "items": items_dict,
            "limit": limit,
            "offset": offset,
        }

    def clear(self) -> None:
        """Clear all entries in catalog."""
        with self._lock:
            self._catalog.clear()
            self._tags.clear()
            self._search_text.clear()
            self._profile_map.clear()
            self._owner_map.clear()


# Global singleton instance
spatial_catalog_service = SpatialCatalogService()
