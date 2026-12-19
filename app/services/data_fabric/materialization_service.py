"""Geospatial Data Fabric: Materialization Service — V2 (ADR-0094).

单一物化管线（REST 与 agent 工具共用）：

- ``execute_query``：adapter 查询（V2 adapter 抛 typed error；in-band 标记
  仅作 V1 兼容兜底转换）。
- ``materialize``：按 ResultMode 分流——
  - FEATURES / MATERIALIZE：FeatureCollection → SessionStore ref
    （prefix 统一 ``data-fabric``）；
  - STATISTICS / DESCRIPTOR / VECTOR_TILE：零物化，data 直返 +
    query_evidence（不产生 ref，LLM/前端直接消费轻量结果）；
  - SAMPLE：有界特征直返（deterministic，不强制物化）。
- 真实性契约（V3 保留）：ref 存在 ⟺ payload 可取回；失败 = typed
  ``MATERIALIZATION_FAILED`` + ``ref_id=None``，绝不伪造。
- is_demo 语义（V2）：demo 判定优先读 ``QueryResult.is_demo``（V2 adapter
  显式标注），V1 source_type 判定作兜底。
- query_evidence（ADR-0094 §43）随结果返回并写入 FC metadata，供
  Map Product / Workflow lineage（ADR-0092）消费；不建第二 lineage store。
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

from app.lib.cancellation import OperationCancelled, checkpoint
from app.schemas.data_fabric_schema import QueryResult, QuerySpec
from app.services.data_fabric.base_adapter import GeospatialDataSourceAdapter
from app.services.data_fabric.errors import (
    DataFabricCancelledError,
    DataFabricError,
    MaterializationFailedError,
    QueryBudgetExceededError,
    SourceBadResponseError,
    error_from_query_result,
)
from app.services.data_fabric.fingerprint import dataset_fingerprint_service
from app.services.data_fabric.limits import (
    enforce_result_bounds,
    max_features,
    max_pages,
    max_response_bytes,
)
from app.services.data_fabric.query.execution import StreamingBudget
from app.services.data_fabric.query.normalize import normalize_query_spec
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import is_unavailable_ref

logger = logging.getLogger(__name__)

#: GeoParquet 磁盘工件 ref 前缀（对齐 raster 的 ``ref:raster/<id>`` 磁盘
#: cursor 先例；文件路径是实现细节，不进 LLM/前端）。
GEOPARQUET_REF_PREFIX = "ref:fabric-parquet/"

#: 会话/工件 id 白名单（路径段边界即拒绝 traversal/分隔符 —— 与 raster ref
#: 的 charset 纪律一致）。
_ID_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")

#: Durable DataObject 发布的字节预算（与 workspace snapshot 的 materialize
#: 默认预算同量级）：超预算文件仍落盘+登记台账，只是不做 BlobStore 复制，
#: durable="oversized" 诚实披露（绝不假装持久）。
_FABRIC_PARQUET_BLOB_PUBLISH_BUDGET_BYTES = 256 * 1024 * 1024

#: Default QuerySpec.limit when the caller omitted a spec (materialize_dataset).
_DEFAULT_MATERIALIZE_LIMIT = 100

#: Durable pagination checkpoints are control-plane refs, not a second plan store.
_PAGINATION_CHECKPOINT_SCHEMA = "fabric-pagination-checkpoint-v1"
_PAGINATION_ALIAS_PREFIX = "fabric-pagination-checkpoint:"
_PAGINATION_PAGE_PREFIX = "fabric-page"


def _query_evidence(result: QueryResult) -> Dict[str, Any]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    evidence = metadata.get("query_evidence")
    return evidence if isinstance(evidence, dict) else {}


def _pagination_strategy(adapter: GeospatialDataSourceAdapter, result: QueryResult) -> str:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    plan = metadata.get("query_plan") if isinstance(metadata.get("query_plan"), dict) else {}
    planned = plan.get("pagination_strategy")
    if planned in ("cursor", "offset"):
        return planned
    if result.next_cursor:
        return "cursor"
    source_type = str(getattr(getattr(adapter, "profile", None), "source_type", "") or "").lower()
    class_name = adapter.__class__.__name__.lower()
    if source_type in ("wfs", "ogc_api", "ogc_api_features") or "wfs" in class_name:
        return "offset"
    if str(getattr(adapter, "version", "")).startswith("1.0"):
        return "offset"
    capabilities = getattr(adapter, "capabilities_v2", None)
    if callable(capabilities):
        try:
            caps = capabilities()
            if getattr(caps, "offset_pagination", False):
                return "offset"
        except Exception:  # noqa: BLE001 - capability disclosure must not mask query truth
            logger.debug("pagination capability probe failed", exc_info=True)
    return "single_page"


def _version_identity(version: Any) -> Optional[tuple[str, str, str]]:
    if not isinstance(version, dict) or version.get("revision_strength") != "strong":
        return None
    content_hint = version.get("content_hint")
    source_revision = version.get("source_revision")
    schema_fingerprint = version.get("schema_fingerprint")
    if not any((content_hint, source_revision, schema_fingerprint)):
        return None
    return (
        str(content_hint or ""),
        str(source_revision or ""),
        str(schema_fingerprint or ""),
    )


def _merge_bbox(left: Optional[list[float]], right: Optional[list[float]]) -> Optional[list[float]]:
    if left is None:
        return right
    if right is None:
        return left
    return [min(left[0], right[0]), min(left[1], right[1]),
            max(left[2], right[2]), max(left[3], right[3])]


def _honest_truncation(query_result: QueryResult) -> tuple[bool, bool, Optional[int]]:
    """ISSUE-D09: a full page with unknown total is truncated, not complete.

    Returns ``(truncated, has_more, total_count)``. ``total_count`` is None
    when the true total is unknown so callers do not treat page size as the
    complete dataset.
    """
    feature_count = len(query_result.features or [])
    spec = query_result.query_spec
    limit = spec.limit if spec is not None and spec.limit else _DEFAULT_MATERIALIZE_LIMIT
    matching = query_result.total_matching
    unknown_matching = matching is None or matching == 0
    truncated = bool(query_result.truncated)
    evidence = (query_result.metadata or {}).get("query_evidence") or {}
    if evidence.get("pagination_complete") is True:
        truncated = False
    elif feature_count >= limit and unknown_matching:
        truncated = True
    has_more = bool(query_result.has_more) or truncated
    raw_total = query_result.total_count
    if raw_total:
        total_count: Optional[int] = raw_total
        if truncated and unknown_matching and raw_total == feature_count:
            total_count = None
    elif truncated:
        total_count = None
    else:
        total_count = feature_count
    return truncated, has_more, total_count


def _file_sha256(path: Path) -> str:
    """流式 sha256（仓库唯一口径 app/lib/data/fingerprints.sha256_of_file）。"""
    from app.lib.data.fingerprints import sha256_of_file

    return sha256_of_file(path)


def _publish_parquet_object(
    path: Path,
    session_id: str,
    title: str,
    content_sha256: str,
    geo_summary: Dict[str, Any],
    feature_count: int,
):
    """GeoParquet 文件 → DataObject（blob + manifest，BlobStore CAS）。"""
    from app.services.lakehouse.data_object import (
        normalize_owner_scope,
        publish_data_object,
    )

    return publish_data_object(
        {"data.parquet": path},
        kind="vector_parquet",
        owner_scope=normalize_owner_scope(session_id=session_id),
        payload={
            "feature_count": int(feature_count),
            **({"bbox": geo_summary["bbox"]} if "bbox" in geo_summary else {}),
            **({"crs": geo_summary["crs"]} if geo_summary.get("crs") is not None else {}),
            **({"geometry_types": geo_summary["geometry_types"]}
               if "geometry_types" in geo_summary else {}),
            "content_sha256": content_sha256,
            "title": title,
        },
        producer={"capability": "fabric.materialize", "tool": "materialize_geoparquet"},
        input_fingerprint=content_sha256,
    )


def _is_demo_source_type(source_type: Any) -> bool:
    """#767: source_type 是否解析到显式 demo/sample adapter。"""
    if not source_type or not isinstance(source_type, str):
        return False
    try:
        from app.services.data_fabric.registry import resolve_adapter_spec

        return bool(resolve_adapter_spec(source_type).is_demo)
    except Exception:
        return False


def _is_demo_adapter_source(query_result: QueryResult) -> bool:
    """V2：优先 QueryResult.is_demo（adapter 显式标注），V1 判定兜底。"""
    if getattr(query_result, "is_demo", False):
        return True
    return _is_demo_source_type((query_result.metadata or {}).get("source_type"))


def _breaker_source_key(adapter: GeospatialDataSourceAdapter) -> str:
    """熔断器的 per-source 键（#1714）：adapter 所属 profile id。

    与查询路径同一把键 —— manager ``_execute_remote_query`` 用
    ``ds_model.id``，而 governed adapter 的 ``profile.id`` 即 ``ds_model.id``
    （``_profile_from_model``/``fabric_profile`` 都以源 id 建 profile）——
    于是查询/describe 与物化路径共享同一道门。profile 缺失（mock seam）
    时回退类名限定键，绝不静默并入全局键。
    """
    from app.services.data_fabric.health import adapter_health_key

    return adapter_health_key(adapter)


class MaterializationService:
    """Data Fabric 物化管线（V2 单管线）。"""

    def execute_query(
        self,
        adapter: GeospatialDataSourceAdapter,
        dataset_id: str,
        query_spec: QuerySpec,
    ) -> QueryResult:
        """执行查询；V2 typed error 直接传播，V1 in-band 标记兜底转换。

        #1714：远端调用经 ``get_breaker_registry().call`` 包裹 —— 与查询/
        describe 路径（manager ``_execute_remote_query``）同一道门。此前物化
        路径完全绕开熔断器：源故障期间每次 materialize 都付满 adapter 超时，
        且熔断器永远打不开（与查询路径的 fail-fast 不对称）。
        """
        from app.services.data_fabric.circuit_breaker import get_breaker_registry

        registry = get_breaker_registry()

        def _query_and_validate() -> QueryResult:
            try:
                result = adapter.query(dataset_id, query_spec)
            except DataFabricError:
                raise
            except Exception as e:
                logger.error("[MaterializationService] query failed for '%s': %s", dataset_id, e)
                raise
            # V1 兼容：仍返回 in-band 标记的 adapter（如 WMS）→ typed error。
            err = error_from_query_result(result)
            if err is not None:
                logger.error("[MaterializationService] query failed for '%s': %s", dataset_id, err)
                # Raise INSIDE the breaker-wrapped callable so the in-band
                # failure is recorded as a breaker failure (a non-raising
                # empty result would be counted as success and reset the
                # counter —— same discipline as _execute_remote_query).
                raise err
            return result

        return registry.call(_breaker_source_key(adapter), _query_and_validate)

    async def _pagination_checkpoint_key(
        self,
        session_id: str,
        dataset_id: str,
        spec: QuerySpec,
        adapter: GeospatialDataSourceAdapter,
        task_supply_dedup_key: Optional[str],
    ) -> str:
        normalized = normalize_query_spec(spec)
        identity = {
            "session_id": session_id,
            "dataset_id": dataset_id,
            "adapter": _breaker_source_key(adapter),
            "query": normalized.canonical_dict(),
            "task_supply_dedup_key": task_supply_dedup_key or "",
        }
        payload = json.dumps(identity, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    async def _load_pagination_checkpoint(
        self, session_id: str, key: str, dataset_id: str,
    ) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
        alias = f"{_PAGINATION_ALIAS_PREFIX}{key}"
        ref = await session_data_manager.resolve_alias(session_id, alias)
        if ref == alias:
            return None, None
        payload = await session_data_manager.get(session_id, ref)
        if not isinstance(payload, dict):
            return None, None
        if (payload.get("schema") != _PAGINATION_CHECKPOINT_SCHEMA
                or payload.get("session_id") != session_id
                or payload.get("dataset_id") != dataset_id
                or payload.get("checkpoint_key") != key):
            raise MaterializationFailedError("pagination checkpoint identity mismatch")
        return ref, payload

    async def _save_pagination_checkpoint(
        self, session_id: str, key: str, dataset_id: str,
        payload: Dict[str, Any], run_id: str,
    ) -> str:
        alias = f"{_PAGINATION_ALIAS_PREFIX}{key}"
        for _attempt in range(3):
            ref = await session_data_manager.resolve_alias(session_id, alias)
            if ref == alias:
                document = dict(payload)
                document.update({
                    "schema": _PAGINATION_CHECKPOINT_SCHEMA,
                    "session_id": session_id,
                    "dataset_id": dataset_id,
                    "checkpoint_key": key,
                    "revision": 1,
                    "updated_at": time.time(),
                    "run_id": run_id,
                })
                new_ref = await session_data_manager.store(
                    session_id, document, prefix="checkpoint",
                )
                if is_unavailable_ref(new_ref):
                    raise MaterializationFailedError("pagination checkpoint store unavailable")
                await session_data_manager.set_alias_if_absent(
                    session_id, new_ref, alias,
                )
                resolved = await session_data_manager.resolve_alias(session_id, alias)
                if resolved != new_ref:
                    await session_data_manager.delete_ref(session_id, new_ref)
                    ref = resolved
                else:
                    return new_ref
            current = await session_data_manager.get(session_id, ref)
            if not isinstance(current, dict):
                raise MaterializationFailedError("pagination checkpoint vanished")
            expected = int(current.get("revision") or 0)
            document = dict(payload)
            document.update({
                "schema": _PAGINATION_CHECKPOINT_SCHEMA,
                "session_id": session_id,
                "dataset_id": dataset_id,
                "checkpoint_key": key,
                "revision": expected + 1,
                "updated_at": time.time(),
                "run_id": run_id,
            })
            if await session_data_manager.overwrite(
                session_id, ref, document, expected_revision=expected,
            ):
                return ref
        raise MaterializationFailedError("pagination checkpoint CAS unavailable")

    async def _store_pagination_page(
        self, session_id: str, key: str, page_index: int,
        features: list[Dict[str, Any]], evidence: Dict[str, Any],
        dataset_version: Any, pagination: Dict[str, Any], run_id: str,
    ) -> str:
        fingerprint = await asyncio.to_thread(
            dataset_fingerprint_service.calculate_data_fingerprint, features,
        )
        payload = {
            "type": "FeatureCollection",
            "features": features,
            "properties": {
                "pagination_key": key,
                "page_index": page_index,
                "run_id": run_id,
                "content_sha256": fingerprint,
                "rows_returned": len(features),
                "response_bytes": evidence.get("response_bytes"),
                "query_evidence": evidence,
                "dataset_version": dataset_version,
                "pagination": pagination,
            },
        }
        ref = await session_data_manager.store(
            session_id, payload, prefix=_PAGINATION_PAGE_PREFIX,
        )
        if is_unavailable_ref(ref):
            raise MaterializationFailedError("pagination page store unavailable")
        return ref

    async def _restore_pagination_pages(
        self, session_id: str, key: str, checkpoint: Dict[str, Any],
    ) -> tuple[list[Dict[str, Any]], list[str]]:
        features: list[Dict[str, Any]] = []
        refs: list[str] = []
        for index, ref in enumerate(checkpoint.get("page_refs") or []):
            payload = await session_data_manager.get(session_id, ref)
            if not isinstance(payload, dict):
                raise MaterializationFailedError("pagination page ref is unavailable")
            props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
            rows = payload.get("features")
            if (props.get("pagination_key") != key
                    or props.get("page_index") != index
                    or not isinstance(rows, list)):
                raise MaterializationFailedError("pagination page identity mismatch")
            actual = await asyncio.to_thread(
                dataset_fingerprint_service.calculate_data_fingerprint, rows,
            )
            if actual != props.get("content_sha256") or len(rows) != props.get("rows_returned"):
                raise MaterializationFailedError("pagination page verification failed")
            features.extend(rows)
            refs.append(ref)
        return features, refs

    async def _adopt_orphan_pagination_page(
        self, session_id: str, key: str, expected_index: int,
    ) -> Optional[tuple[str, list[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]]:
        refs = await session_data_manager.list_refs(session_id)
        for ref in refs:
            payload = await session_data_manager.get(session_id, ref)
            if not isinstance(payload, dict):
                continue
            props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
            if props.get("pagination_key") != key or props.get("page_index") != expected_index:
                continue
            rows = payload.get("features")
            if not isinstance(rows, list):
                continue
            actual = await asyncio.to_thread(
                dataset_fingerprint_service.calculate_data_fingerprint, rows,
            )
            if actual != props.get("content_sha256") or len(rows) != props.get("rows_returned"):
                raise MaterializationFailedError("orphan pagination page verification failed")
            evidence = props.get("query_evidence") if isinstance(props.get("query_evidence"), dict) else {}
            return ref, rows, evidence, props
        return None

    async def _cleanup_pagination(
        self, session_id: str, checkpoint_ref: Optional[str],
        page_refs: list[str], key: str, run_id: str = "",
    ) -> None:
        refs = list(dict.fromkeys(page_refs or []))
        if checkpoint_ref:
            try:
                checkpoint_payload = await session_data_manager.get(session_id, checkpoint_ref)
                if (not run_id or not isinstance(checkpoint_payload, dict)
                        or checkpoint_payload.get("run_id") == run_id):
                    refs.append(checkpoint_ref)
            except Exception as cleanup_error:  # noqa: BLE001
                logger.warning("failed to inspect pagination checkpoint %s: %s", checkpoint_ref, cleanup_error)
        try:
            alias = f"{_PAGINATION_ALIAS_PREFIX}{key}"
            aliased = await session_data_manager.resolve_alias(session_id, alias)
            if aliased and aliased != alias:
                payload = await session_data_manager.get(session_id, aliased)
                if not run_id or not isinstance(payload, dict) or payload.get("run_id") == run_id:
                    refs.append(aliased)
        except Exception as cleanup_error:  # noqa: BLE001
            logger.warning("failed to resolve pagination checkpoint %s: %s", key, cleanup_error)
        for ref in refs:
            try:
                await session_data_manager.delete_ref(session_id, ref)
            except Exception as cleanup_error:  # noqa: BLE001
                logger.warning("failed to delete pagination ref %s: %s", ref, cleanup_error)

    async def materialize(
        self,
        dataset_id: str,
        query_result: QueryResult,
        session_id: str = "default",
        layer_name: Optional[str] = None,
        *,
        output_format: Optional[str] = None,
        task_supply_dedup_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """按 ResultMode 物化/直返（见模块 docstring）。

        ``output_format="geoparquet"`` 是显式 opt-in（Wave 5）：FEATURES/
        MATERIALIZE/SAMPLE 走 GeoParquet 磁盘工件 lane（``ref:fabric-parquet/
        <id>``）；缺省 None 时行为与此前完全一致（GeoJSON session ref）。
        轻量结果模式（statistics/descriptor/vector_tile）保持零物化直返，
        不受 format 影响。
        """
        layer_title = layer_name or f"Materialized Layer {dataset_id}"
        is_demo = _is_demo_adapter_source(query_result)
        evidence = (query_result.metadata or {}).get("query_evidence") or {}
        mode = query_result.result_mode or "features"

        # ---- 轻量结果模式：零物化直返 ----
        if mode in ("statistics", "descriptor", "vector_tile"):
            return {
                "status": "success",
                "success": True,
                "ref_id": None,
                "result_mode": mode,
                "dataset_id": dataset_id,
                "layer_name": layer_title,
                "feature_count": 0,
                "total_count": query_result.total_count or 0,
                "data": query_result.data,
                "fingerprint": None,
                "is_demo": is_demo,
                "schema_info": query_result.schema_info,
                "metadata": query_result.metadata,
                "query_evidence": evidence,
            }

        if output_format == "geoparquet":
            return await self._materialize_geoparquet_result(
                dataset_id, query_result, session_id, layer_title,
                is_demo, evidence, mode,
            )

        # ---- FEATURES / MATERIALIZE / SAMPLE：payload → ref（SAMPLE 有界直返
        # 特征 + ref 由调用方决定；这里统一物化以便地图/分析消费）----
        truncated, has_more, total_count = _honest_truncation(query_result)
        feature_count = len(query_result.features)
        geojson_payload = {
            "type": "FeatureCollection",
            "features": query_result.features,
            "properties": {
                "dataset_id": dataset_id,
                "layer_name": layer_title,
                "total_count": total_count,
                "truncated": truncated,
                "schema_info": query_result.schema_info,
                "result_mode": mode,
            },
        }
        # evidence 写入 FC metadata（lineage 供数；ADR-0092 artifact lineage
        # 的输入侧，不建第二 store）
        if evidence:
            geojson_payload["properties"]["query_evidence"] = evidence
        if task_supply_dedup_key:
            geojson_payload["properties"]["task_supply_dedup_key"] = str(
                task_supply_dedup_key
            )[:160]
        # 资源守卫（Section 22 / #425）：入库前拒绝超限（服务器忽略 limit 时
        # 不得 OOM 进程）。指纹计算前只做这一次。
        enforce_result_bounds(query_result.features)
        fingerprint = await asyncio.to_thread(
            dataset_fingerprint_service.calculate_data_fingerprint,
            query_result.features,
        )

        try:
            ref_id = await session_data_manager.store(session_id, geojson_payload, prefix="data-fabric")
        except Exception as e:
            logger.error("[MaterializationService] store failed for '%s': %s", dataset_id, e)
            return self._failure(
                dataset_id, layer_title, feature_count, total_count,
                fingerprint, query_result,
                MaterializationFailedError(f"session store failed: {e}"),
            )

        if is_unavailable_ref(ref_id):
            logger.error(
                "[MaterializationService] store returned unavailable ref for '%s': %s",
                dataset_id, ref_id,
            )
            return self._failure(
                dataset_id, layer_title, feature_count, total_count,
                fingerprint, query_result,
                MaterializationFailedError("session store unavailable"),
            )

        verification = None
        expected_sha = evidence.get("content_sha256")
        if expected_sha:
            stored = await session_data_manager.get(session_id, ref_id)
            stored_features = stored.get("features") if isinstance(stored, dict) else None
            if not isinstance(stored_features, list):
                stored_features = []
            stored_sha = await asyncio.to_thread(
                dataset_fingerprint_service.calculate_data_fingerprint,
                stored_features,
            )
            expected_count = evidence.get("rows_returned")
            if not isinstance(expected_count, int) or isinstance(expected_count, bool):
                expected_count = feature_count
            verification = {
                "ok": (len(stored_features) == expected_count
                       and stored_sha == expected_sha),
                "method": "session_ref_readback",
                "feature_count": len(stored_features),
                "content_sha256": stored_sha,
            }
            if not verification["ok"]:
                deleter = getattr(session_data_manager, "delete_ref", None)
                if deleter is not None:
                    try:
                        await deleter(session_id, ref_id)
                    except Exception as cleanup_error:  # noqa: BLE001
                        logger.warning(
                            "[MaterializationService] failed to delete unverified ref '%s': %s",
                            ref_id, cleanup_error,
                        )
                return self._failure(
                    dataset_id, layer_title, feature_count, total_count,
                    fingerprint, query_result,
                    MaterializationFailedError(
                        "materialized ref failed independent count/checksum verification"),
                )

        # set_alias best-effort（失败不 invalidate ref）。
        try:
            await session_data_manager.set_alias(session_id, ref_id, layer_title)
            if task_supply_dedup_key:
                await session_data_manager.set_alias(
                    session_id, ref_id, f"task-supply:{task_supply_dedup_key}"
                )
        except Exception as ae:
            logger.warning(
                "[MaterializationService] set_alias failed (%s); ref '%s' still valid",
                ae, ref_id,
            )

        logger.info(
            "[MaterializationService] materialized '%s' -> ref_id %s (%d features, mode=%s)",
            dataset_id, ref_id, feature_count, mode,
        )
        return {
            "status": "success",
            "success": True,
            "ref_id": ref_id,
            "result_mode": mode,
            "dataset_id": dataset_id,
            "layer_name": layer_title,
            "feature_count": feature_count,
            "total_count": total_count,
            "total_matching": query_result.total_matching,
            "truncated": truncated,
            "next_cursor": query_result.next_cursor,
            "has_more": has_more,
            "fingerprint": fingerprint,
            "content_sha256": fingerprint,
            "verification": verification,
            "is_demo": is_demo,
            "schema_info": query_result.schema_info,
            "metadata": query_result.metadata,
            "query_evidence": evidence,
        }

    async def materialize_geoparquet(
        self,
        session_id: str,
        table: Any,
        title: str,
        *,
        row_group_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Arrow Table → GeoParquet 磁盘工件（V6：一等台账公民 + 内容身份）。

        落盘 ``<DATA_DIR>/<session>/fabric-geoparquet/<16hex>.parquet``
        （zstd，经 ``vector_carrier.table_to_geoparquet``），返回 ``ref
        = ref:fabric-parquet/<id>`` 与磁盘 ``path`` —— 对齐 raster PNG 磁盘
        ref 先例的最小诚实语义（路径不透明，ref 即 cursor）。

        V6（ADR-0249）闭合此前的 write-only 悬空引用：

        - **路径单点**：``artifact_registry.fabric_parquet_path`` 是唯一路径
          派生（本函数不再自带目录约定）；
        - **台账注册**：写后 ``register_artifact``（type=fabric_geoparquet，
          descriptor=真实 bbox/count/crs/digest）—— ref 进 ledger，GC/probe
          由此可见（注册失败降级日志，绝不阻断工具路径）；
        - **内容身份**：文件流式 sha256 恒计算；预算内（256MiB，与 workspace
          materialize 预算同量级）额外发布 DataObject（blobs+manifest 经
          BlobStore CAS —— durable identity，同内容重发布免费去重）；
          超预算诚实跳过（durable="oversized"），绝不假装。

        - pyarrow 缺失 → typed ``VectorCarrierUnavailable``（诚实降级：
          dict-lane ``materialize`` 缺省路径不受任何影响）；
        - session_id 过白名单校验（路径段边界拒绝 traversal）。
        """
        from app.services.artifact_registry import fabric_parquet_path
        from app.services.data_fabric.vector_carrier import (
            VectorCarrierUnavailable,
            arrow_available,
            table_geo_summary,
            table_to_geoparquet,
        )

        if not arrow_available():
            raise VectorCarrierUnavailable(
                "GeoParquet materialization requires the optional 'pyarrow' "
                "dependency; fall back to the GeoJSON dict-lane materialize "
                "or install pyarrow",
            )
        if not isinstance(session_id, str) or not _ID_RE.match(session_id):
            raise ValueError(f"invalid session id for disk artifact: {session_id!r}")
        artifact_id = secrets.token_hex(8)  # 16 hex
        ref = f"{GEOPARQUET_REF_PREFIX}{artifact_id}"
        path = fabric_parquet_path(session_id, ref)
        if path is None:  # 防御性（id 由本函数铸造，恒合法）
            raise ValueError(f"unresolvable fabric-parquet ref: {ref}")

        def _write() -> int:
            path.parent.mkdir(parents=True, exist_ok=True)
            # 原子发布（#1634）：同目录隐藏 tmp + os.replace —— 写盘中途崩溃
            # 不落残缺 .parquet 到终态路径（sha256/register_artifact 都在写后，
            # 残缺文件无台账，ledger GC 按记录清，永远看不见它 = 磁盘孤儿）。
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent),
            )
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                table_to_geoparquet(
                    table, str(tmp_path), compression="zstd",
                    row_group_size=row_group_size,
                )
                os.replace(tmp_path, path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
            return path.stat().st_size

        size = await asyncio.to_thread(_write)

        # 内容身份：流式 sha256（O(payload) IO，恒算 —— 内容寻址默认参与
        # DataObject 身份）；geo 摘要零额外几何扫描（schema 元数据读回）。
        content_sha256 = await asyncio.to_thread(_file_sha256, path)
        geo_summary = table_geo_summary(table)

        # Durable 发布（预算内）：blobs+manifest → BlobStore（CAS 去重）。
        data_object_id: Optional[str] = None
        manifest_location: Optional[str] = None
        durable_state = "published"
        if size <= _FABRIC_PARQUET_BLOB_PUBLISH_BUDGET_BYTES:
            try:
                identity = await asyncio.to_thread(
                    _publish_parquet_object,
                    path, session_id, title, content_sha256, geo_summary,
                    int(table.num_rows),
                )
                data_object_id = identity.data_object_id
                manifest_location = identity.manifest_location
            except Exception as e:  # noqa: BLE001 — durable 发布失败诚实降级
                durable_state = "failed"
                logger.warning(
                    "[MaterializationService] data object publish failed for "
                    "%s: %s", ref, e,
                )
        else:
            durable_state = "oversized"

        # 台账注册（best-effort；ref 成为 ledger 一等公民 —— GC/probe 可见）。
        try:
            from app.services.artifact_registry import register_artifact

            await register_artifact(
                session_id,
                artifact_id=ref,
                artifact_type="fabric_geoparquet",
                producer_capability="fabric.materialize",
                producer_tool="materialize_geoparquet",
                descriptor={
                    "feature_count": int(table.num_rows),
                    **({"bbox": geo_summary["bbox"]} if "bbox" in geo_summary else {}),
                    **({"crs": geo_summary["crs"]} if isinstance(geo_summary.get("crs"), str) else {}),
                },
                metadata={
                    "content_sha256": content_sha256,
                    "byte_size": int(size),
                    **({"data_object_id": data_object_id} if data_object_id else {}),
                    "storage": "disk-cursor",
                },
            )
        except Exception as e:  # noqa: BLE001 — 注册是增值记录，绝不阻断
            logger.warning(
                "[MaterializationService] ledger registration skipped for %s: %s",
                ref, e,
            )

        logger.info(
            "[MaterializationService] geoparquet artifact '%s' -> %s (%d bytes, "
            "durable=%s)",
            title, path, size, durable_state,
        )
        return {
            "status": "success",
            "success": True,
            "ref": ref,
            "title": title,
            "format": "geoparquet",
            "feature_count": int(table.num_rows),
            "bytes": int(size),
            # G18：磁盘工件物理路径（_materialize_geoparquet_result 透传 written["path"]；
            # 契约测试 test_geoparquet_fast_lane_v5 期望该键存在）。
            "path": str(path),
            "content_sha256": content_sha256,
            **({"data_object_id": data_object_id} if data_object_id else {}),
            "durable": durable_state,
            **({"manifest": manifest_location} if manifest_location else {}),
        }

    async def _materialize_geoparquet_result(
        self,
        dataset_id: str,
        query_result: QueryResult,
        session_id: str,
        layer_title: str,
        is_demo: bool,
        evidence: Dict[str, Any],
        mode: str,
    ) -> Dict[str, Any]:
        """``materialize(output_format="geoparquet")`` 分支：features → 载体
        表 → 磁盘工件（一次 Arrow 编码，杜绝 GeoJSON 再序列化）。"""
        from app.services.data_fabric.vector_carrier import (
            features_to_arrow,
        )

        features = query_result.features
        feature_count = len(features)
        truncated, has_more, total_count = _honest_truncation(query_result)

        # 资源守卫与 dict lane 同一红线（Section 22 / #425）。
        enforce_result_bounds(features)

        fingerprint = await asyncio.to_thread(
            dataset_fingerprint_service.calculate_data_fingerprint,
            features,
        )
        schema_info = query_result.schema_info if isinstance(query_result.schema_info, dict) else {}
        crs = schema_info.get("crs") or None
        try:
            table = await asyncio.to_thread(features_to_arrow, features, crs=crs)
        except DataFabricError:
            raise  # VectorCarrierUnavailable / EncodeError 原样（typed）
        except Exception as e:
            raise MaterializationFailedError(f"GeoParquet encode failed: {e}") from e
        try:
            written = await self.materialize_geoparquet(session_id, table, layer_title)
        except DataFabricError:
            raise
        except Exception as e:
            return self._failure(
                dataset_id, layer_title, feature_count, total_count,
                fingerprint, query_result,
                MaterializationFailedError(f"GeoParquet write failed: {e}"),
            )
        metadata = dict(query_result.metadata or {})
        metadata["materialization_format"] = "geoparquet"
        return {
            "status": "success",
            "success": True,
            "ref": written["ref"],
            "ref_id": None,  # session-store ref 不产生（磁盘工件 lane）
            "artifact_ref": written["ref"],
            "format": "geoparquet",
            "result_mode": mode,
            "dataset_id": dataset_id,
            "layer_name": layer_title,
            "feature_count": feature_count,
            "total_count": total_count,
            "total_matching": query_result.total_matching,
            "truncated": truncated,
            "has_more": has_more,
            # G18：透传磁盘工件物理证据（既有契约测试 test_geoparquet_fast_lane_v5
            # 期望 path；bytes/sha256/durable 为 additive 证据键）。
            "path": written.get("path"),
            "bytes": written.get("bytes"),
            "content_sha256": written.get("content_sha256"),
            "durable": written.get("durable"),
            "fingerprint": fingerprint,
            "is_demo": is_demo,
            "schema_info": query_result.schema_info,
            "metadata": metadata,
            "query_evidence": evidence,
        }

    @staticmethod
    def _failure(
        dataset_id: str,
        layer_title: str,
        feature_count: int,
        total_count: Optional[int],
        fingerprint: Optional[str],
        query_result: QueryResult,
        err: DataFabricError,
    ) -> Dict[str, Any]:
        """真实失败结果（无 ref、无 success）。"""
        d = err.to_dict()
        return {
            "status": "failed",
            "success": False,
            "ref_id": None,
            "dataset_id": dataset_id,
            "layer_name": layer_title,
            "feature_count": feature_count,
            "total_count": total_count,
            "fingerprint": fingerprint,
            "is_demo": _is_demo_adapter_source(query_result),
            "schema_info": query_result.schema_info,
            "metadata": query_result.metadata,
            "error_type": d["error_type"],
            "error": d["error"],
        }

    async def materialize_dataset(
        self,
        adapter: GeospatialDataSourceAdapter,
        dataset_id: str,
        query_spec: Optional[QuerySpec] = None,
        session_id: str = "",
        layer_name: Optional[str] = None,
        task_supply_dedup_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Query all bounded pages, then use the one shared materialization path."""
        if not session_id:
            raise ValueError("materialization requires an explicit session_id")
        spec = query_spec or QuerySpec(limit=_DEFAULT_MATERIALIZE_LIMIT)
        layer_title = layer_name or f"Materialized Layer {dataset_id}"
        checkpoint_ref: Optional[str] = None
        page_refs: list[str] = []
        checkpoint_key = ""
        pagination_run_id = secrets.token_hex(8)
        aggregate: Optional[QueryResult] = None
        result: Optional[QueryResult] = None
        started = time.monotonic()
        try:
            normalized = normalize_query_spec(spec)
            budget = normalized.execution
            if normalized.output.mode.value != "features":
                result = await asyncio.to_thread(self.execute_query, adapter, dataset_id, spec)
                return await self.materialize(
                    dataset_id, result, session_id=session_id, layer_name=layer_title,
                    task_supply_dedup_key=task_supply_dedup_key,
                )
            row_limit = min(
                budget.max_rows,
                normalized.output.max_features or budget.max_rows,
                max_features(),
            )
            byte_limit = min(
                budget.max_bytes,
                normalized.output.max_bytes or budget.max_bytes,
                max_response_bytes(),
            )
            page_limit = min(budget.max_pages, max_pages())
            checkpoint_key = await self._pagination_checkpoint_key(
                session_id, dataset_id, spec, adapter, task_supply_dedup_key,
            )
            checkpoint_ref, saved = await self._load_pagination_checkpoint(
                session_id, checkpoint_key, dataset_id,
            )
            if saved is not None:
                features, page_refs = await self._restore_pagination_pages(
                    session_id, checkpoint_key, saved,
                )
            else:
                features = []
            base_evidence: Dict[str, Any] = dict((saved or {}).get("base_evidence") or {})
            base_metadata: Dict[str, Any] = dict((saved or {}).get("base_metadata") or {})
            result_mode = str((saved or {}).get("result_mode") or "features")
            schema_info = dict((saved or {}).get("schema_info") or {})
            is_demo = bool((saved or {}).get("is_demo"))
            pages_read = int((saved or {}).get("pages_read") or 0)
            rows_fetched = int((saved or {}).get("rows_fetched") or 0)
            bytes_read = int((saved or {}).get("bytes_read") or 0)
            http_requests = int((saved or {}).get("http_requests") or 0)
            next_cursor = (saved or {}).get("next_cursor")
            next_offset = int((saved or {}).get("next_offset") or 0)
            strategy = str((saved or {}).get("pagination_strategy") or "")
            dataset_version = (saved or {}).get("dataset_version")
            version_identity = _version_identity(dataset_version)
            version_drift = False
            version_notes: list[str] = list((saved or {}).get("version_notes") or [])
            fetched_bbox = (saved or {}).get("fetched_bbox")
            total_matching = (saved or {}).get("total_matching")
            warnings: list[str] = list((saved or {}).get("warnings") or [])
            complete = bool((saved or {}).get("complete"))
            stop_reason = (saved or {}).get("pagination_stop_reason")
            streaming = StreamingBudget(row_limit, byte_limit, budget.max_vertices)
            streaming.rows = len(features)
            streaming.bytes = int((saved or {}).get("payload_bytes") or 0)
            streaming.vertices = int((saved or {}).get("vertices_read") or 0)
            current_spec = spec
            if saved is not None:
                if strategy == "cursor" and next_cursor:
                    current_spec = spec.model_copy(update={"cursor": next_cursor, "offset": 0})
                elif strategy == "offset":
                    current_spec = spec.model_copy(update={"offset": next_offset, "cursor": None})
            seen_cursors: set[str] = set()
            if next_cursor:
                seen_cursors.add(str(next_cursor))

            async def persist_checkpoint() -> None:
                nonlocal checkpoint_ref
                checkpoint_ref = await self._save_pagination_checkpoint(
                    session_id, checkpoint_key, dataset_id,
                    {
                        "page_refs": page_refs,
                        "pages_read": pages_read,
                        "rows_fetched": rows_fetched,
                        "bytes_read": bytes_read,
                        "payload_bytes": streaming.bytes,
                        "vertices_read": streaming.vertices,
                        "http_requests": http_requests,
                        "next_cursor": next_cursor,
                        "next_offset": next_offset,
                        "pagination_strategy": strategy,
                        "dataset_version": dataset_version,
                        "version_notes": version_notes,
                        "fetched_bbox": fetched_bbox,
                        "total_matching": total_matching,
                        "warnings": warnings[-32:],
                        "complete": complete,
                        "pagination_stop_reason": stop_reason,
                        "base_evidence": base_evidence,
                        "base_metadata": base_metadata,
                        "result_mode": result_mode,
                        "schema_info": schema_info,
                        "is_demo": is_demo,
                    },
                    pagination_run_id,
                )

            if not complete and not stop_reason:
                orphan = await self._adopt_orphan_pagination_page(
                    session_id, checkpoint_key, pages_read,
                )
                if orphan is not None:
                    orphan_ref, orphan_features, orphan_evidence, orphan_props = orphan
                    pagination = orphan_props.get("pagination")
                    if not isinstance(pagination, dict):
                        raise MaterializationFailedError("orphan pagination transition missing")
                    page_rows = int(orphan_evidence.get("rows_fetched") or len(orphan_features))
                    rows_fetched += page_rows
                    bytes_read += int(orphan_evidence.get("response_bytes") or 0)
                    http_requests += int(orphan_evidence.get("http_requests") or 1)
                    pages_read += 1
                    for feature in orphan_features:
                        streaming.add_feature(feature)
                    features.extend(orphan_features)
                    page_refs.append(orphan_ref)
                    warnings.extend(str(w) for w in (orphan_evidence.get("warnings") or [])[:8])
                    fetched_bbox = _merge_bbox(fetched_bbox, orphan_evidence.get("fetched_bbox"))
                    if orphan_evidence.get("total_matching") is not None:
                        total_matching = orphan_evidence["total_matching"]
                    page_version = orphan_props.get("dataset_version")
                    if dataset_version is None:
                        dataset_version = page_version
                    identity = _version_identity(page_version)
                    if identity is not None:
                        if version_identity is None:
                            version_identity = identity
                            dataset_version = page_version
                        elif identity != version_identity:
                            version_drift = True
                            raise SourceBadResponseError(
                                "dataset version changed during pagination",
                                details={"reason": "dataset_version_drift"},
                            )
                    elif not version_notes:
                        version_notes.append(
                            "source did not provide a strong dataset version; cross-page snapshot consistency is unverified"
                        )
                    if not base_evidence:
                        base_evidence = dict(orphan_evidence)
                    base_metadata = {
                        key: orphan_props[key]
                        for key in ("query_plan", "source_type", "is_demo", "source",
                                    "offset_pushed", "srs_negotiated")
                        if key in orphan_props
                    }
                    result_mode = str(pagination.get("result_mode") or result_mode)
                    schema_info = dict(pagination.get("schema_info") or schema_info)
                    is_demo = bool(pagination.get("is_demo", is_demo))
                    strategy = str(pagination.get("pagination_strategy") or strategy)
                    next_cursor = pagination.get("next_cursor")
                    next_offset = int(pagination.get("next_offset") or 0)
                    complete = bool(pagination.get("complete"))
                    stop_reason = pagination.get("pagination_stop_reason")
                    await persist_checkpoint()

            def apply_resume_position() -> None:
                nonlocal current_spec
                if strategy == "cursor" and next_cursor:
                    current_spec = spec.model_copy(update={"cursor": next_cursor, "offset": 0})
                elif strategy == "offset":
                    current_spec = spec.model_copy(update={"offset": next_offset, "cursor": None})

            apply_resume_position()

            while not complete and not stop_reason:
                checkpoint()
                if pages_read >= page_limit:
                    complete = False
                    stop_reason = "page_budget"
                    break
                remaining_s = budget.deadline_s - (time.monotonic() - started)
                if remaining_s < 1.0:
                    complete = False
                    stop_reason = "deadline"
                    break
                remaining_rows = row_limit - rows_fetched
                if remaining_rows <= 0:
                    complete = False
                    stop_reason = "row_budget"
                    break
                current_offset = int(getattr(current_spec, "offset", 0) or 0)
                request_limit = min(
                    int(getattr(current_spec, "limit", 0) or normalized.page.limit),
                    remaining_rows,
                )
                if strategy == "offset" and str(getattr(adapter, "version", "")).startswith("1.0"):
                    expanded_rows = current_offset + request_limit
                    if rows_fetched + expanded_rows > row_limit:
                        complete = False
                        stop_reason = "row_budget"
                        break
                page_spec = current_spec.model_copy(update={
                    "limit": request_limit,
                    "deadline_s": remaining_s,
                })
                result = await asyncio.to_thread(self.execute_query, adapter, dataset_id, page_spec)
                checkpoint()
                if result.query_spec is None:
                    result.query_spec = page_spec
                evidence = _query_evidence(result)
                if not base_evidence:
                    base_evidence = dict(evidence)
                if not base_metadata:
                    base_metadata = {
                        key: value for key, value in (result.metadata or {}).items()
                        if key in ("query_plan", "source_type", "is_demo", "source",
                                   "offset_pushed", "srs_negotiated")
                    }
                result_mode = str(result.result_mode or result_mode)
                schema_info = dict(result.schema_info or schema_info)
                is_demo = bool(getattr(result, "is_demo", is_demo))
                pages_read += 1
                http_requests += int(evidence.get("http_requests") or 1)
                page_bytes = int(evidence.get("response_bytes") or 0)
                bytes_read += page_bytes
                page_rows = int(evidence.get("rows_fetched") or len(result.features or []))
                rows_fetched += page_rows
                warnings.extend(str(w) for w in (evidence.get("warnings") or [])[:8])
                fetched_bbox = _merge_bbox(fetched_bbox, evidence.get("fetched_bbox"))
                if result.total_matching is not None:
                    if total_matching is not None and total_matching != result.total_matching:
                        raise SourceBadResponseError(
                            "source total count changed during pagination",
                            details={"reason": "dataset_version_drift"},
                        )
                    total_matching = result.total_matching
                page_version = evidence.get("dataset_version")
                if dataset_version is None:
                    dataset_version = page_version
                identity = _version_identity(page_version)
                if identity is not None:
                    if version_identity is None:
                        version_identity = identity
                        dataset_version = page_version
                    elif identity != version_identity:
                        version_drift = True
                        raise SourceBadResponseError(
                            "dataset version changed during pagination",
                            details={"reason": "dataset_version_drift"},
                        )
                elif not version_notes:
                    version_notes.append(
                        "source did not provide a strong dataset version; cross-page snapshot consistency is unverified"
                    )
                if bytes_read > byte_limit:
                    complete = False
                    stop_reason = "byte_budget"
                    break
                before = (streaming.rows, streaming.bytes, streaming.vertices)
                try:
                    for feature in result.features or []:
                        streaming.add_feature(feature)
                except QueryBudgetExceededError as budget_error:
                    streaming.rows, streaming.bytes, streaming.vertices = before
                    complete = False
                    stop_reason = (
                        "row_budget" if "row budget" in str(budget_error)
                        else "byte_budget" if "byte budget" in str(budget_error)
                        else "vertex_budget"
                    )
                    break
                if rows_fetched > row_limit:
                    complete = False
                    stop_reason = "row_budget"
                    break
                strategy = strategy or _pagination_strategy(adapter, result)
                has_more = bool(result.has_more or result.truncated)
                if pages_read == 1 and not has_more:
                    features.extend(result.features or [])
                    complete = True
                    stop_reason = None
                    break
                complete = not has_more
                stop_reason = None
                if has_more:
                    if strategy == "cursor":
                        if not result.next_cursor:
                            complete = False
                            stop_reason = "missing_next_cursor"
                        else:
                            cursor = str(result.next_cursor)
                            if cursor in seen_cursors:
                                raise SourceBadResponseError("pagination cursor repeated")
                            seen_cursors.add(cursor)
                            next_cursor = cursor
                            next_offset = 0
                    elif strategy == "offset":
                        advance = int(evidence.get("rows_fetched") or len(result.features or []))
                        if advance <= 0:
                            raise SourceBadResponseError("source returned an empty nonterminal page")
                        metadata_offset = (result.metadata or {}).get("next_offset")
                        next_offset = (
                            int(metadata_offset)
                            if isinstance(metadata_offset, int) and not isinstance(metadata_offset, bool)
                            else current_offset + advance
                        )
                        next_cursor = None
                    else:
                        complete = False
                        stop_reason = "pagination_unsupported"
                    if has_more and len(features) + len(result.features or []) >= row_limit:
                        complete = False
                        stop_reason = "row_budget"
                    elif has_more and pages_read >= page_limit:
                        complete = False
                        stop_reason = "page_budget"
                pagination = {
                    "pagination_strategy": strategy,
                    "next_cursor": next_cursor if not complete else None,
                    "next_offset": next_offset if not complete else 0,
                    "complete": complete,
                    "pagination_stop_reason": stop_reason,
                    "result_mode": result_mode,
                    "schema_info": schema_info,
                    "is_demo": is_demo,
                    "base_metadata": base_metadata,
                }
                page_ref = await self._store_pagination_page(
                    session_id, checkpoint_key, pages_read - 1,
                    result.features or [], evidence, page_version, pagination,
                    pagination_run_id,
                )
                page_refs.append(page_ref)
                features.extend(result.features or [])
                await persist_checkpoint()
                saved = None
                if complete or stop_reason:
                    break
                apply_resume_position()

            fingerprint = await asyncio.to_thread(
                dataset_fingerprint_service.calculate_data_fingerprint, features,
            )
            aggregate_evidence = {
                **base_evidence,
                "query_fingerprint": base_evidence.get("query_fingerprint"),
                "capability_snapshot": base_evidence.get("capability_snapshot") or {},
                "response_bytes": bytes_read,
                "bytes_read": bytes_read,
                "rows_fetched": rows_fetched,
                "rows_returned": len(features),
                "result_count": len(features),
                "http_requests": http_requests,
                "pages_read": pages_read,
                "pagination_strategy": strategy or None,
                "pagination_complete": complete,
                "pagination_stop_reason": stop_reason,
                "version_drift_detected": version_drift,
                "version_note": "; ".join(version_notes) if version_notes else None,
                "fetched_bbox": fetched_bbox,
                "dataset_version": dataset_version,
                "total_matching": total_matching,
                "truncated": not complete,
                "warnings": list(dict.fromkeys(warnings))[-32:],
                "execution_duration_s": round(time.monotonic() - started, 4),
            }
            if base_evidence.get("content_sha256") is not None:
                aggregate_evidence["content_sha256"] = fingerprint
            metadata = dict(base_metadata)
            metadata["query_evidence"] = aggregate_evidence
            aggregate = QueryResult(
                dataset_id=dataset_id,
                query_spec=spec,
                features=features,
                total_count=total_matching if total_matching is not None else len(features),
                total_matching=total_matching,
                returned_count=len(features),
                truncated=not complete,
                has_more=not complete,
                next_cursor=next_cursor if not complete else None,
                result_mode=result_mode,
                execution_time_seconds=round(time.monotonic() - started, 4),
                schema_info=schema_info,
                metadata=metadata,
                is_demo=is_demo,
            )
            materialized = await self.materialize(
                dataset_id, aggregate, session_id=session_id, layer_name=layer_title,
                task_supply_dedup_key=task_supply_dedup_key,
            )
            if checkpoint_ref or page_refs:
                await self._cleanup_pagination(
                    session_id, checkpoint_ref, page_refs, checkpoint_key,
                    pagination_run_id,
                )
            return materialized
        except OperationCancelled:
            await self._cleanup_pagination(session_id, checkpoint_ref, page_refs, checkpoint_key, pagination_run_id)
            raise
        except asyncio.CancelledError:
            await self._cleanup_pagination(session_id, checkpoint_ref, page_refs, checkpoint_key, pagination_run_id)
            raise
        except DataFabricCancelledError as exc:
            await self._cleanup_pagination(session_id, checkpoint_ref, page_refs, checkpoint_key, pagination_run_id)
            raise OperationCancelled(str(exc)) from exc
        except DataFabricError as exc:
            logger.error("[MaterializationService] paginated query failed for '%s': %s", dataset_id, exc)
            await self._cleanup_pagination(session_id, checkpoint_ref, page_refs, checkpoint_key, pagination_run_id)
            if aggregate is None:
                # ADR-0352 WP2：失败占位聚合显式未知（绝不默认 0 占位）。
                aggregate = QueryResult(dataset_id=dataset_id, features=[],
                                        total_matching=None, metadata={})
            return self._failure(
                dataset_id, layer_title, len(aggregate.features),
                aggregate.total_count, None, aggregate, exc,
            )
        except Exception as exc:
            logger.exception("[MaterializationService] paginated materialization failed for '%s'", dataset_id)
            await self._cleanup_pagination(session_id, checkpoint_ref, page_refs, checkpoint_key, pagination_run_id)
            if aggregate is None:
                # ADR-0352 WP2：失败占位聚合显式未知（绝不默认 0 占位）。
                aggregate = QueryResult(dataset_id=dataset_id, features=[],
                                        total_matching=None, metadata={})
            return self._failure(
                dataset_id, layer_title, len(aggregate.features),
                aggregate.total_count, None, aggregate,
                MaterializationFailedError(f"paginated materialization failed: {exc}"),
            )

# Global singleton instance
materialization_service = MaterializationService()
