"""
FlatGeobuf Data Source Adapter — V2 (ADR-0094 Wave F)

相对 V1 的升级（审计 C2 + Wave F 契约）：
- 真实端点读失败 → typed SourceUnreachableError/SourceBadResponseError（绝不回落
  synthetic fixture 冒充真实数据）；fixture 仅存于无端点的显式 demo 模式
  （is_demo=True / source="synthetic-demo"）。
- bbox + 投影下推：pyogrio 可用时走 ``read_dataframe(bbox=..., columns=[...],
  max_features=window)``（packed RTree + 列裁剪）；否则 gpd.read_file(bbox=...)。
- 诚实 metadata：``spatial_index_used`` 真实路径为 None（文件是否含 RTree
  不可知）；demo 在内存扫描，明确为 False。
- V2：normalize → plan → 执行；QueryResult 附 plan/evidence；SAMPLE +
  STATISTICS（本地有界聚合）模式。
"""
import json
from contextlib import contextmanager
from typing import Iterator
import hashlib
import logging
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

_FGB_CACHE_LOCK = threading.Lock()
_FGB_CACHE: dict[str, tuple[str, str]] = {}
_FGB_CACHE_MAX = 4
# #2233：按 URL 的下载锁 —— .partial 文件名曾是与目标文件确定对应的共享
# 路径，并发下载互踩（半成品交错/替换竞态）。
_FGB_DL_LOCKS_GUARD = threading.Lock()
#: url → [lock, 引用计数]：最后一个使用者离开时移除条目。不再按容量 clear()
#: —— 那会连仍被持有/等待的锁一起丢弃，同 URL 并发下载重新互踩。
_FGB_DL_LOCKS: dict[str, list] = {}


def _cached_remote_flatgeobuf(session, url: str, *, identity: str = "") -> str:
    """Download a remote FlatGeobuf once per (URL, validator, identity).

    F218：``identity`` 为租户/凭证/源 profile 摘要（空串保留旧的按 URL 语义
    供直接调用与测试使用）。远程缓存文件与锁均按该身份分区，认证源不会跨
    租户复用已下载内容。
    """
    cache_key = f"{url}\x00{identity}" if identity else url
    validator = ""
    try:
        head = session.head(url, timeout=(5, 15), allow_redirects=True)
        if getattr(head, "ok", False):
            validator = (
                head.headers.get("ETag")
                or head.headers.get("Last-Modified")
                or ""
            )
    except Exception:  # noqa: BLE001 — missing validator just skips the hit
        validator = ""
    def _fgb_cache_hit() -> Optional[str]:
        with _FGB_CACHE_LOCK:
            hit = _FGB_CACHE.get(cache_key)
            if hit and hit[0] == validator and validator and os.path.isfile(hit[1]):
                return hit[1]
        return None

    hit = _fgb_cache_hit()
    if hit:
        return hit
    cap = min(_local_file_max_bytes_from_settings(), 64 * 1024 * 1024)
    directory = os.path.join(tempfile.gettempdir(), "webgis-fgb-cache")
    os.makedirs(directory, exist_ok=True)
    # 稳定摘要文件名：hash(url) 受进程随机化影响（跨进程必 miss）且只有
    # 32 位（碰撞会把一个 URL 的文件当另一个返回）。带身份时按 cache_key
    # 分区，跨租户/凭证不会命中同一本地文件。
    local = os.path.join(
        directory, f"{hashlib.sha256(cache_key.encode('utf-8')).hexdigest()[:16]}.fgb"
    )
    with _FGB_DL_LOCKS_GUARD:
        entry = _FGB_DL_LOCKS.get(cache_key)
        if entry is None:
            entry = [threading.Lock(), 0]
            _FGB_DL_LOCKS[cache_key] = entry
        entry[1] += 1
    dl_lock = entry[0]
    try:
        with dl_lock:
            # #2427：拿到下载锁后重查缓存 —— 锁外检查发生在前一个下载者
            # 完成之前，并发等待者必须在这里命中直接返回，不再完整重下。
            hit = _fgb_cache_hit()
            if hit:
                return hit
            # 唯一 .partial 名（非确定性共享路径）+ 失败清理：并发下载不再
            # 互踩，预算中断/网络异常也不留半成品文件。
            response = session.get(url, stream=True, timeout=(5, 30))
            partial: Optional[str] = None
            try:
                response.raise_for_status()
                count = 0
                fd, partial = tempfile.mkstemp(prefix=".dl-", suffix=".partial", dir=directory)
                from app.services.data_fabric.limits import total_query_timeout

                fgb_deadline_s = float(total_query_timeout())
                with os.fdopen(fd, "wb") as target:
                    # F302：iter_content 大块缓冲会让慢滴源永不返回单块；
                    # 统一走带总墙钟 + read1 的分块迭代器。
                    for chunk in iter_bounded_response_chunks(
                        response, deadline_s=fgb_deadline_s,
                        chunk_size=64 * 1024, sock_timeout_cap=30.0,
                    ):
                        count += len(chunk)
                        if count > cap:
                            raise QueryBudgetExceededError(
                                "remote FlatGeobuf exceeds download byte budget"
                            )
                        target.write(chunk)
                os.replace(partial, local)
                partial = None
            finally:
                response.close()
                if partial is not None:
                    try:
                        os.unlink(partial)
                    except OSError:
                        pass
    finally:
        with _FGB_DL_LOCKS_GUARD:
            entry[1] -= 1
            if entry[1] <= 0:
                _FGB_DL_LOCKS.pop(cache_key, None)
    with _FGB_CACHE_LOCK:
        if len(_FGB_CACHE) >= _FGB_CACHE_MAX:
            _FGB_CACHE.pop(next(iter(_FGB_CACHE)), None)
        _FGB_CACHE[cache_key] = (validator or str(os.path.getmtime(local)), local)
    return local


from app.services.data_fabric.base_adapter import GeospatialDataSourceAdapter
from app.services.data_fabric.adapters.postgis_adapter import (
    _filter_features_by_bbox,
)
from app.services.data_fabric.errors import (
    DataFabricError,
    InvalidQueryError,
    QueryBudgetExceededError,
    SecurityBlockedError,
    SourceBadResponseError,
    SourceUnreachableError,
)
from app.services.data_fabric.query.capabilities import get_capabilities
from app.services.data_fabric.query.evidence import build_evidence
from app.services.data_fabric.query.execution import (
    StreamingBudget,
    compute_aggregates,
    deterministic_sample,
)
from app.services.data_fabric.query.models import OffsetPage, QuerySpecV2, ResultMode
from app.services.data_fabric.query.normalize import normalize_query_spec
from app.services.data_fabric.query.planner import plan_query
from app.services.data_fabric.query.predicates import (
    evaluate_predicate,
    evaluate_temporal,
    iter_fields,
)
from app.services.data_fabric.security import (
    DataFabricSecurity,
    DataFabricSecurityError,
    _local_file_max_bytes_from_settings,
    _local_file_roots_from_settings,
    iter_bounded_response_chunks,
    make_safe_session,
    resolve_safe_local_path,
)
from app.schemas.data_fabric_schema import (
    DatasetDescriptor,
    QuerySpec,
    QueryResult,
    DataFabricHealth,
    ConnectionProfile,
)

logger = logging.getLogger(__name__)

FGB_MAGIC = b"fgb\x03fgb\x00"
MAX_PREVIEW_LIMIT = 50
MAX_QUERY_LIMIT = 5000
_REMOTE_SCHEMES = ("http://", "https://", "s3://", "minio://", "gs://")

SYNTHETIC_FGB_FIXTURES: Dict[str, Dict[str, Any]] = {
    "beijing_subway_stations": {
        "dataset_id": "beijing_subway_stations",
        "title": "Beijing Subway Stations FlatGeobuf",
        "description": "Spatial point index of Beijing metro stations with spatial indexing.",
        "geometry_type": "Point",
        "feature_count": 350,
        "crs": "EPSG:4326",
        "bbox": [116.1, 39.7, 116.7, 40.2],
        "columns": {"station_id": "int", "name_zh": "string", "line": "string", "passenger_flow": "int"},
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4074, 39.9042]},
                "properties": {"station_id": 101, "name_zh": "Tiananmen East", "line": "Line 1", "passenger_flow": 120000},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.3541, 39.9897]},
                "properties": {"station_id": 102, "name_zh": "Xitang", "line": "Line 10", "passenger_flow": 85000},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4600, 39.9100]},
                "properties": {"station_id": 103, "name_zh": "Guomao", "line": "Line 1", "passenger_flow": 210000},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.3100, 39.9500]},
                "properties": {"station_id": 104, "name_zh": "Zhongguancun", "line": "Line 4", "passenger_flow": 140000},
            },
        ],
    }
}


class FlatGeobufAdapter(GeospatialDataSourceAdapter):
    """
    FlatGeobuf Data Fabric Adapter (V2):
    Optimized binary reader utilizing FlatGeobuf header layout, packed R-tree
    spatial index, and fast selective feature streaming.
    """

    def __init__(self, connection_profile: ConnectionProfile):
        super().__init__(connection_profile)
        self.endpoint = (self.profile.endpoint or "").strip()
        self.allow_private = getattr(self.profile, "allow_private", False)
        # SSRF-safe session: every request (incl. redirects) is revalidated.
        self.session = make_safe_session(allow_private=self.allow_private)
        headers = (self.profile.options or {}).get("headers")
        if isinstance(headers, dict):
            self.session.headers.update(headers)

    def _cache_identity(self) -> str:
        """F218：缓存分区身份 —— 源 profile + 凭证摘要（绝不跨租户复用）。"""
        options = dict(self.profile.options or {})
        material = {
            "profile_id": self.profile.id or "",
            "source_type": self.profile.source_type or "",
            "endpoint": self.endpoint,
            "username": self.profile.username or "",
            "password": self.profile.password or "",
            "access_key": self.profile.access_key or "",
            "secret_key": self.profile.secret_key or "",
            "region": self.profile.region or "",
            "credentials": self.profile.credentials or {},
            "headers": options.get("headers"),
            "token": options.get("token"),
            "api_key": options.get("api_key"),
        }
        blob = json.dumps(material, sort_keys=True, default=str, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    # ── V2 capability（诚实声明：未实现不下发）──────────────────────────

    def _capabilities_v2(self):
        """flatgeobuf 默认矩阵已诚实（bbox 投影下推、无 filter/agg 下推）。"""
        return get_capabilities("flatgeobuf")

    # ── 源解析（本地守卫 / 远程 URL）────────────────────────────────────

    def _readable_path(self) -> str:
        """返回可读路径/URL；本地路径先过 Section 44 守卫。typed 错误。"""
        if self.endpoint.startswith(_REMOTE_SCHEMES):
            if self.endpoint.startswith(("http://", "https://")):
                return DataFabricSecurity.validate_url(
                    self.endpoint, allow_private=self.allow_private
                )
            # s3:// 需要本 seam 未托管的 GDAL/vsis3 凭据环境 —— 诚实 typed
            # 失败（不做凭据探测，也不回落 fixture）。
            raise SourceUnreachableError(
                "FlatGeobuf s3:// reads require a configured GDAL/vsis3 "
                "credential environment (not managed by this seam)",
                details={
                    "hint": "expose the object over http(s), or read it via the "
                            "GeoParquet adapter (fsspec + s3fs range reads)"
                },
            )
        try:
            resolved = resolve_safe_local_path(
                self.endpoint,
                _local_file_roots_from_settings(),
                _local_file_max_bytes_from_settings(),
            )
        except DataFabricSecurityError as e:
            raise SecurityBlockedError(str(e)) from e
        if not resolved.is_file():
            raise SourceUnreachableError(
                f"FlatGeobuf source configured but not readable: {self.endpoint}"
            )
        return str(resolved)

    @contextmanager
    def _readable_source(self) -> Iterator[str]:
        path = self._readable_path()
        if not path.startswith(("http://", "https://")):
            yield path
            return
        # One guarded local copy per (url, validator, source/credential identity).
        # describe/query/probe reuse it instead of downloading the whole file again.
        yield _cached_remote_flatgeobuf(
            self.session, path, identity=self._cache_identity()
        )

    def probe(self) -> bool:
        """Probe FlatGeobuf file accessibility and magic signature.

        Truthfulness: no-endpoint = explicit demo mode (reachable); an endpoint
        that IS configured but points at a missing/unreadable source is NOT.
        """
        if not self.endpoint:
            return True  # explicit demo mode
        try:
            with self._readable_source() as path:
                with open(path, "rb") as f:
                    header = f.read(8)
                    return header.startswith(FGB_MAGIC)
        except Exception as e:
            logger.debug(f"FlatGeobuf probe failed for {self.endpoint}: {e}")
            return False

    def capabilities(self) -> List[str]:
        return [
            "pushdown_bbox",
            "spatial_index",
            "vector_features",
            "fast_binary_scan",
            "packed_rtree",
        ]

    def list_datasets(self) -> List[Dict[str, Any]]:
        """List FlatGeobuf datasets."""
        dataset_name = os.path.basename(self.endpoint) if self.endpoint else "beijing_subway_stations"
        if not dataset_name.strip():
            dataset_name = "beijing_subway_stations"

        return [
            {
                "id": dataset_name,
                "title": f"FlatGeobuf ({dataset_name})",
                "source_type": "flatgeobuf",
                "format": "fgb",
            }
        ]

    def describe(self, dataset_id: str) -> DatasetDescriptor:
        """Fetch FlatGeobuf header metadata, geometry type, CRS, and feature count.

        审计 C2：synthetic fixture 仅存于无端点的 demo 模式（标注 is_demo）；
        真实端点读失败 → 诚实 stub（None = 未知），绝不 fixture。
        """
        if not self.endpoint:
            fixture = SYNTHETIC_FGB_FIXTURES.get(dataset_id, SYNTHETIC_FGB_FIXTURES["beijing_subway_stations"])
            fields = [{"name": k, "type": v} for k, v in fixture["columns"].items()]
            return DatasetDescriptor(
                id=dataset_id,
                title=fixture["title"],
                description=fixture["description"],
                source_type="flatgeobuf",
                geometry_type=fixture["geometry_type"],
                srs=fixture["crs"],
                bbox=fixture["bbox"],
                feature_count=fixture["feature_count"],
                fields=fields,
                schema_fields=fixture["columns"],
                metadata={
                    "spatial_index": None,
                    "is_demo": True,
                    "source": "synthetic-demo",
                },
            )

        error_type: Optional[str] = None
        error_message: Optional[str] = None
        file_size: Optional[int] = None
        try:
            with self._readable_source() as path:
                # 本地文件：魔数校验（fgb magic）
                if not path.startswith(("http://", "https://", "s3://", "minio://", "gs://")):
                    with open(path, "rb") as f:
                        magic = f.read(8)
                        if not magic.startswith(b"fgb"):
                            raise SourceBadResponseError(
                                f"Invalid FlatGeobuf magic header: {magic!r}"
                            )
                    file_size = os.path.getsize(path)

                # Fast pyogrio metadata inspect if available
                try:
                    import pyogrio

                    info = pyogrio.read_info(path)
                    fields = [{"name": name, "type": str(dtype)} for name, dtype in zip(info["fields"], info["dtypes"])]
                    schema_fields = {name: str(dtype) for name, dtype in zip(info["fields"], info["dtypes"])}
                    bbox = list(info["total_bounds"]) if info.get("total_bounds") is not None else None
                    crs = info.get("crs")
                    srs = str(crs) if crs is not None else None

                    return DatasetDescriptor(
                        id=dataset_id,
                        title=os.path.basename(self.endpoint),
                        description=f"FlatGeobuf dataset ({info.get('features', 0)} records)",
                        source_type="flatgeobuf",
                        geometry_type=info.get("geometry_type") or None,
                        srs=srs,
                        bbox=bbox,
                        feature_count=info.get("features"),
                        fields=fields,
                        schema_fields=schema_fields,
                        metadata={
                            "file_size": file_size,
                            "spatial_index": None,
                            "is_demo": False,
                        },
                    )
                except DataFabricError:
                    raise
                except Exception as pie:
                    logger.debug(f"Fast pyogrio read_info failed for '{dataset_id}': {pie}, fallback to geopandas")

                # geopandas fallback（无 pyogrio 时）
                import geopandas as gpd

                gdf = gpd.read_file(path)
                bbox = list(gdf.total_bounds) if not gdf.empty else None
                schema_fields = {col: str(dtype) for col, dtype in gdf.dtypes.items()}
                fields = [{"name": k, "type": str(v)} for k, v in schema_fields.items()]
                geom_type = gdf.geometry.type.iloc[0] if not gdf.empty else None

                return DatasetDescriptor(
                    id=dataset_id,
                    title=os.path.basename(self.endpoint),
                    description=f"FlatGeobuf dataset ({file_size or '?'} bytes)",
                    source_type="flatgeobuf",
                    geometry_type=geom_type,
                    srs=str(gdf.crs) if gdf.crs else None,
                    bbox=bbox,
                    feature_count=len(gdf),
                    fields=fields,
                    schema_fields=schema_fields,
                    metadata={
                        "file_size": file_size,
                        "spatial_index": None,
                        "is_demo": False,
                    },
                )
        except DataFabricError as e:
            error_type, error_message = e.code, str(e)
            logger.warning(f"FlatGeobuf describe error for '{dataset_id}': {e}")
        except Exception as e:
            error_type, error_message = "SOURCE_BAD_RESPONSE", str(e)
            logger.warning(f"FlatGeobuf describe error for '{dataset_id}': {e}")

        # 诚实 stub：None = 未知，绝不 fixture（审计 C2）
        return DatasetDescriptor(
            id=dataset_id,
            title=dataset_id,
            description=f"FlatGeobuf dataset (descriptor unavailable: {error_message})",
            source_type="flatgeobuf",
            geometry_type=None,
            srs=None,
            bbox=None,
            feature_count=None,
            fields=[],
            metadata={"error_type": error_type, "error": error_message, "is_demo": False},
        )

    def preview(self, dataset_id: str, limit: int = 10) -> Dict[str, Any]:
        """Fetch sample features preview."""
        bounded_limit = max(1, min(limit, MAX_PREVIEW_LIMIT))
        q_spec = QuerySpec(limit=bounded_limit)
        q_res = self.query(dataset_id, q_spec)
        return {
            "schema": {"table": dataset_id, "columns": q_res.schema_info.get("columns", [])},
            "properties": q_res.features[0]["properties"] if q_res.features else {},
            "features": q_res.features[:bounded_limit],
            "bbox": q_res.schema_info.get("dataset_bbox", [-180.0, -90.0, 180.0, 90.0]),
        }

    # ── 查询主路径 ─────────────────────────────────────────────────────

    def query(self, dataset_id: str, query_spec: QuerySpec) -> QueryResult:
        """V2: normalize → plan → 有界执行。

        真实端点读失败抛 typed 错误（绝不 synthetic fixture 冒充成功）；
        无端点时进入显式 demo 模式（is_demo=True）。
        """
        started = time.monotonic()
        try:
            v2 = normalize_query_spec(query_spec)  # 失败抛 typed InvalidQueryError
        except DataFabricError:
            raise

        descriptor = self.describe(dataset_id)
        from app.services.data_fabric.fingerprint import dataset_fingerprint_service

        fp = dataset_fingerprint_service.calculate_descriptor_fingerprint(descriptor)
        caps = self._capabilities_v2()
        plan = plan_query(v2, descriptor, caps, source_id=self.profile.id, dataset_fingerprint=fp)

        if not self.endpoint:
            return self._query_demo(dataset_id, v2, plan, started, fp, descriptor)

        if v2.spatial is not None and v2.spatial.op != "bbox":
            raise InvalidQueryError(
                f"FlatGeobuf adapter supports bbox spatial filtering only (got '{v2.spatial.op}')"
            )

        try:
            self._readable_path()
        except DataFabricError:
            raise

        if v2.output.mode == ResultMode.DESCRIPTOR:
            evidence = build_evidence(plan, started_at=started, result_count=0)
            return QueryResult(
                dataset_id=dataset_id,
                features=[],
                data=descriptor.model_dump(),
                total_count=0,
            # ADR-0352 WP2：DESCRIPTOR 应答零数据行 → 显式未知（None）。
                total_matching=None,
                returned_count=0,
                payload_type="descriptor",
                result_mode="descriptor",
                execution_time_seconds=round(time.monotonic() - started, 4),
                schema_info={"columns": list(descriptor.schema_fields.keys())},
                metadata=self._metadata(plan, evidence, started, extra={
                    "is_demo": False,
                    "source": "remote",
                    "spatial_index_used": None,
                }),
            )

        try:
            with self._readable_source() as safe_path:
                return self._execute_real(dataset_id, v2, plan, started, fp, descriptor, safe_path)
        except DataFabricError:
            raise
        except Exception as e:
            logger.warning(f"FlatGeobuf file query failed for '{dataset_id}': {e}")
            raise SourceBadResponseError(f"FlatGeobuf read failed: {e}") from e

    # ── 真实端点执行（pyogrio 优先 / geopandas 回退）───────────────────

    def _execute_real(
        self,
        dataset_id: str,
        v2: QuerySpecV2,
        plan,
        started: float,
        fp: Optional[str],
        descriptor: DatasetDescriptor,
        path: str,
    ) -> QueryResult:
        mode = v2.output.mode
        page = v2.page
        offset = page.offset if isinstance(page, OffsetPage) else 0
        query_bbox = v2.spatial.bbox if v2.spatial is not None else None
        # pyogrio 可用 → bbox/columns/max_features 下推；spatial_index_used
        # 如实为 None（文件是否含 RTree 未知，不再硬编码 True）。
        engine = "pyogrio"
        try:
            import pyogrio
        except ImportError:
            pyogrio = None
            engine = "geopandas"

        select = v2.select
        needed = self._needed_columns(v2, descriptor)

        window: int
        if mode == ResultMode.SAMPLE and v2.sample is not None:
            window = max(v2.sample.size, page.limit)
        else:
            window = page.limit
        # 读窗口 = offset + limit（+1 哨兵判定 has_more）；STATISTICS 全量有界扫描
        max_features = offset + window + 1 if mode != ResultMode.STATISTICS else v2.execution.max_rows
        if v2.filter is not None or v2.temporal is not None:
            # The paging window counts matches, not source rows. Scan a bounded
            # source prefix and reject incomplete scans instead of claiming EOF.
            max_features = v2.execution.max_rows + 1

        if mode == ResultMode.STATISTICS:
            return self._statistics_real(
                dataset_id, v2, plan, started, path, pyogrio, needed, engine,
            )

        read_geometry = mode != ResultMode.STATISTICS
        columns_arg = needed or None
        if pyogrio is not None:
            gdf = pyogrio.read_dataframe(
                path,
                bbox=tuple(query_bbox) if query_bbox else None,
                columns=columns_arg,
                max_features=max_features,
                read_geometry=read_geometry,
            )
        else:
            import geopandas as gpd

            kwargs: Dict[str, Any] = {}
            if columns_arg:
                kwargs["columns"] = columns_arg
            if query_bbox:
                kwargs["bbox"] = tuple(query_bbox)
            # 有界读取（rows slice → GDAL skip/max features）
            kwargs["rows"] = slice(0, max_features)
            try:
                gdf = gpd.read_file(path, **kwargs)
            except TypeError:
                kwargs.pop("rows", None)
                gdf = gpd.read_file(path, **kwargs).iloc[:max_features]

        if (v2.filter is not None or v2.temporal is not None) and len(gdf) > v2.execution.max_rows:
            raise QueryBudgetExceededError("FlatGeobuf local predicate scan exceeds max_rows; narrow bbox")
        features, prop_rows = self._gdf_to_features(gdf, None)
        if v2.filter is not None:
            features = [f for f in features if evaluate_predicate(v2.filter, f["properties"])]
        if v2.temporal is not None:
            features = [f for f in features if evaluate_temporal(v2.temporal, f["properties"])]
        # 精确 bbox 兜底（引擎 bbox 过滤即包围盒级；无几何读取时跳过）
        if query_bbox is not None and read_geometry:
            features = _filter_features_by_bbox(features, query_bbox)
        if (
            query_bbox is not None and read_geometry
            and v2.filter is None and v2.temporal is None
            and mode != ResultMode.SAMPLE
        ):
            # #2426：分页窗口按**过滤后**的匹配行计（本不变量与 ADR-0343
            # §2 一致）。「盒相交但几何不相交」的要素在窗口内被丢掉后，
            # 定长读取（offset+limit+1）会让本页短行、后续页漏行、
            # truncated 提前判完。扩展读前缀（倍增，封顶 max_rows+1）直到
            # 凑满 offset+limit+1（哨兵）或包络命中读完；常见情况首轮即
            # 凑满，与定长读取同成本。诚实注记（review F-2）：本地兜底
            # _filter_features_by_bbox 与引擎 bbox 同为包络级——当前栈
            # （pyogrio 引擎精确相交且回填窗口）上循环首轮即止；它防的是
            # 「本地过滤升级为精确几何 + 引擎为包络级」的组合，包络级
            # 引擎 + 包络级本地过滤不产生差异信号（语义=包络，不漏行）。
            need = offset + page.limit + 1
            requested = max_features
            while len(features) < need and len(gdf) >= requested:
                if requested >= v2.execution.max_rows + 1:
                    raise QueryBudgetExceededError(
                        "FlatGeobuf bbox pagination scan exceeds max_rows; narrow bbox"
                    )
                requested = min(v2.execution.max_rows + 1, max(requested * 2, need * 2))
                if pyogrio is not None:
                    gdf = pyogrio.read_dataframe(
                        path,
                        bbox=tuple(query_bbox),
                        columns=columns_arg,
                        max_features=requested,
                        read_geometry=read_geometry,
                    )
                else:
                    import geopandas as gpd

                    grow_kwargs: Dict[str, Any] = {}
                    if columns_arg:
                        grow_kwargs["columns"] = columns_arg
                    grow_kwargs["bbox"] = tuple(query_bbox)
                    grow_kwargs["rows"] = slice(0, requested)
                    try:
                        gdf = gpd.read_file(path, **grow_kwargs)
                    except TypeError:
                        grow_kwargs.pop("rows", None)
                        gdf = gpd.read_file(path, **grow_kwargs).iloc[:requested]
                grown, _ = self._gdf_to_features(gdf, None)
                features = _filter_features_by_bbox(grown, query_bbox)
        if select is not None:
            for feature in features:
                feature["properties"] = {key: value for key, value in feature["properties"].items() if key in select}

        budget = StreamingBudget(
            max_rows=v2.execution.max_rows,
            max_bytes=v2.execution.max_bytes,
            max_vertices=v2.execution.max_vertices,
        )
        for f in features:
            budget.add_feature(f)

        if mode == ResultMode.SAMPLE and v2.sample is not None:
            out = deterministic_sample(features, v2.sample, fp)
            # features 只是 offset+window+1 的有界读窗口，抽样后又是子集：
            # 不能把 len(features)（部分扫描量）当 total_matching 上报 —— 如实
            # 置 truncated=True、total_matching=None（真实总量未知）。
            truncated = True
        else:
            out = features[offset: offset + page.limit]
            truncated = len(features) > offset + page.limit

        total_matching: Optional[int] = None if truncated else len(features)
        evidence = build_evidence(
            plan, started_at=started, result_count=len(out),
            total_matching=total_matching, truncated=truncated,
            rows_fetched=len(gdf), rows_returned=len(out),
        )
        return QueryResult(
            dataset_id=dataset_id,
            features=out,
            data={"type": "FeatureCollection", "features": out},
            total_count=len(out),
            total_matching=total_matching,
            returned_count=len(out),
            truncated=truncated,
            has_more=truncated,
            result_mode=(
                "sample" if mode == ResultMode.SAMPLE
                else ("materialize" if mode == ResultMode.MATERIALIZE else "features")
            ),
            execution_time_seconds=round(time.monotonic() - started, 4),
            schema_info={"columns": list(select) if select else list(descriptor.schema_fields.keys()), "dataset_bbox": descriptor.bbox},
            metadata=self._metadata(plan, evidence, started, extra={
                "is_demo": False,
                "source": "remote",
                "column_projection": bool(select),
                # 诚实：驱动会在文件含 RTree 时使用之，但是否含不可知 → None
                "spatial_index_used": None,
                "engine": engine,
            }),
        )

    def _statistics_real(
        self,
        dataset_id: str,
        v2: QuerySpecV2,
        plan,
        started: float,
        path: str,
        pyogrio: Any,
        needed: List[str],
        engine: str,
    ) -> QueryResult:
        """STATISTICS：本地有界聚合（零 geometry 读取）。"""
        query_bbox = v2.spatial.bbox if v2.spatial is not None else None

        # 无过滤纯 count → read_info features（零特征读取）
        pure_count = (
            v2.filter is None and v2.spatial is None and v2.temporal is None
            and not v2.group_by
            and bool(v2.aggregate) and all(a.func == "count" and a.field is None for a in v2.aggregate)
        )
        if pure_count and pyogrio is not None:
            info = pyogrio.read_info(path)
            rows = [{"count": int(info.get("features") or 0)}]
            rows_scanned = 0
        else:
            # +1 sentinel: a prefix of max_rows is not a complete aggregate.
            scan_cap = int(v2.execution.max_rows)
            read_n = scan_cap + 1
            if pyogrio is not None:
                gdf = pyogrio.read_dataframe(
                    path,
                    bbox=tuple(query_bbox) if query_bbox else None,
                    columns=needed or None,
                    max_features=read_n,
                    read_geometry=False,
                )
                prop_rows = gdf.to_dict(orient="records")
            else:
                import geopandas as gpd

                try:
                    gdf = gpd.read_file(
                        path,
                        bbox=tuple(query_bbox) if query_bbox else None,
                        rows=read_n,
                    )
                except TypeError:
                    gdf = gpd.read_file(
                        path, bbox=tuple(query_bbox) if query_bbox else None,
                    ).iloc[:read_n]
                if needed:
                    gdf = gdf[[c for c in needed if c in gdf.columns]]
                prop_rows = gdf.to_dict(orient="records")
            if len(prop_rows) > scan_cap:
                raise QueryBudgetExceededError(
                    f"FlatGeobuf statistics scan exceeds max_rows ({scan_cap}); narrow the query",
                    details={"scanned": scan_cap, "truncated": True},
                )
            rows_scanned = len(prop_rows)
            if v2.filter is not None:
                prop_rows = [r for r in prop_rows if evaluate_predicate(v2.filter, r)]
            if v2.temporal is not None:
                prop_rows = [r for r in prop_rows if evaluate_temporal(v2.temporal, r)]
            rows = compute_aggregates(prop_rows, v2.aggregate or [], v2.group_by)

        evidence = build_evidence(
            plan, started_at=started, result_count=len(rows),
            rows_fetched=rows_scanned, rows_returned=len(rows),
        )
        return QueryResult(
            dataset_id=dataset_id,
            features=[],
            data=rows,
            total_count=len(rows),
            # ADR-0352 WP2：聚合行数 ≠ 匹配行数 → 匹配总数显式未知（None）。
            total_matching=None,
            returned_count=len(rows),
            payload_type="aggregation",
            result_mode="statistics",
            execution_time_seconds=round(time.monotonic() - started, 4),
            schema_info={"columns": list(rows[0].keys()) if rows else []},
            metadata=self._metadata(plan, evidence, started, extra={
                "is_demo": False,
                "source": "remote",
                "spatial_index_used": None,
                "engine": engine,
            }),
        )

    # ── 辅助 ───────────────────────────────────────────────────────────

    @staticmethod
    def _gdf_to_features(
        gdf: Any, select: Optional[List[str]]
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """GeoDataFrame → (features, 属性行)。投影在属性层应用。"""
        if gdf is None or len(gdf) == 0:
            return [], []
        # 不可序列化（NaN 坐标等）→ typed 错误：绝不吞成空 features ——
        # 那会让上层产出 truncated=False/total_matching=0 的「完整空结果」，
        # 把读取失败伪装成零命中。
        try:
            data = json.loads(gdf.to_json())
        except Exception as e:
            raise SourceBadResponseError(
                f"FlatGeobuf feature serialization failed: {e}"
            ) from e
        raw_features = data.get("features", []) if isinstance(data, dict) else []
        out: List[Dict[str, Any]] = []
        for f in raw_features:
            props = dict(f.get("properties") or {})
            if select is not None:
                props = {k: v for k, v in props.items() if k in select}
            out.append({
                "type": "Feature",
                "geometry": f.get("geometry"),
                "properties": props,
            })
        return out, [f["properties"] for f in out]

    def _needed_columns(self, v2: QuerySpecV2, descriptor: DatasetDescriptor) -> List[str]:
        """投影列 ∪ 谓词/时间/聚合/分组引用列。"""
        known = set(descriptor.schema_fields.keys()) | {f.get("name") for f in descriptor.fields if f.get("name")}
        names = set(v2.select or [])
        if v2.filter is not None:
            names.update(iter_fields(v2.filter))
        if v2.temporal is not None:
            names.add(v2.temporal.field)
        if v2.group_by:
            names.update(v2.group_by)
        for a in v2.aggregate or []:
            if a.field:
                names.add(a.field)
        # describe 失败（schema 未知）→ 只按请求列读取，GDAL 自行校验
        if not known:
            return sorted(names)
        return [n for n in sorted(names) if n in known]

    # ── demo 模式（无端点；显式标注）───────────────────────────────────

    def _query_demo(
        self,
        dataset_id: str,
        v2: QuerySpecV2,
        plan,
        started: float,
        fp: Optional[str],
        descriptor: DatasetDescriptor,
    ) -> QueryResult:
        """无端点 → 显式 synthetic demo（is_demo=True；metadata 全程标注）。"""
        fixture = SYNTHETIC_FGB_FIXTURES.get(dataset_id, SYNTHETIC_FGB_FIXTURES["beijing_subway_stations"])
        mode = v2.output.mode
        select = v2.select
        budget = StreamingBudget(
            max_rows=v2.execution.max_rows,
            max_bytes=v2.execution.max_bytes,
            max_vertices=v2.execution.max_vertices,
        )

        kept: List[Dict[str, Any]] = []
        for feat in fixture["features"]:
            if v2.filter is not None and not evaluate_predicate(v2.filter, feat["properties"]):
                continue
            if v2.temporal is not None and not evaluate_temporal(v2.temporal, feat["properties"]):
                continue
            props = dict(feat["properties"])
            if select is not None:
                props = {k: v for k, v in props.items() if k in select}
            feature = {"type": "Feature", "geometry": feat["geometry"], "properties": props}
            budget.add_feature(feature)
            kept.append(feature)

        if v2.spatial is not None:
            kept = _filter_features_by_bbox(kept, v2.spatial.bbox)

        rows = [f["properties"] for f in kept]

        if mode == ResultMode.STATISTICS:
            agg_rows = compute_aggregates(rows, v2.aggregate or [], v2.group_by)
            evidence = build_evidence(
                plan, started_at=started, result_count=len(agg_rows),
                rows_fetched=len(rows), rows_returned=len(agg_rows),
            )
            return QueryResult(
                dataset_id=dataset_id,
                features=[],
                data=agg_rows,
                total_count=len(agg_rows),
            # ADR-0352 WP2：聚合行数 ≠ 匹配行数 → 匹配总数显式未知（None）。
                total_matching=None,
                returned_count=len(agg_rows),
                payload_type="aggregation",
                result_mode="statistics",
                is_demo=True,
                execution_time_seconds=round(time.monotonic() - started, 4),
                schema_info={"columns": list(agg_rows[0].keys()) if agg_rows else []},
                metadata=self._metadata(plan, evidence, started, extra={
                    "is_demo": True,
                    "source": "synthetic-demo",
                    # Synthetic rows use a memory scan, not a packed RTree.
                    "spatial_index_used": False,
                }),
            )

        if mode == ResultMode.DESCRIPTOR:
            evidence = build_evidence(plan, started_at=started, result_count=0)
            return QueryResult(
                dataset_id=dataset_id,
                features=[],
                data=descriptor.model_dump(),
                total_count=0,
                total_matching=None,
                returned_count=0,
                payload_type="descriptor",
                result_mode="descriptor",
                is_demo=True,
                execution_time_seconds=round(time.monotonic() - started, 4),
                schema_info={"columns": list(fixture["columns"].keys())},
                metadata=self._metadata(plan, evidence, started, extra={
                    "is_demo": True,
                    "source": "synthetic-demo",
                }),
            )

        page = v2.page
        offset = page.offset if isinstance(page, OffsetPage) else 0
        if mode == ResultMode.SAMPLE and v2.sample is not None:
            out = deterministic_sample(kept, v2.sample, fp)
            truncated = False
        else:
            out = kept[offset: offset + page.limit]
            truncated = len(kept) > offset + page.limit

        total_matching: Optional[int] = None if truncated else offset + len(out)
        evidence = build_evidence(
            plan, started_at=started, result_count=len(out),
            total_matching=total_matching, truncated=truncated,
            rows_fetched=len(kept), rows_returned=len(out),
        )
        cols = list(select) if select else list(fixture["columns"].keys())
        return QueryResult(
            dataset_id=dataset_id,
            features=out,
            data={"type": "FeatureCollection", "features": out},
            total_count=len(out),
            total_matching=total_matching,
            returned_count=len(out),
            truncated=truncated,
            has_more=truncated,
            result_mode=(
                "sample" if mode == ResultMode.SAMPLE
                else ("materialize" if mode == ResultMode.MATERIALIZE else "features")
            ),
            is_demo=True,
            execution_time_seconds=round(time.monotonic() - started, 4),
            schema_info={"columns": cols},
            metadata=self._metadata(plan, evidence, started, extra={
                "is_demo": True,
                "source": "synthetic-demo",
                "spatial_index_used": False,  # synthetic memory scan
                "column_projection": bool(select),
            }),
        )

    # ── 公共 metadata 组装 ─────────────────────────────────────────────

    @staticmethod
    def _metadata(plan, evidence, started: float, extra: Dict[str, Any]) -> Dict[str, Any]:
        md: Dict[str, Any] = {
            "exec_time_ms": round((time.monotonic() - started) * 1000, 2),
            "pushdown_bbox": plan.pushed_spatial,
            "pushdown_filter": bool(plan.pushed_filters),
            "pushdown_projection": plan.pushed_projection,
            "query_plan": plan.model_dump(),
            "query_evidence": evidence.model_dump(),
        }
        md.update(extra)
        return md

    def health(self) -> DataFabricHealth:
        start_time = time.time()
        is_ok = self.probe()
        latency = round((time.time() - start_time) * 1000, 2)
        if is_ok:
            return DataFabricHealth(
                status="healthy",
                adapter="flatgeobuf",
                message="FlatGeobuf binary data source verified",
                latency_ms=latency,
                details={"endpoint": DataFabricSecurity.redact_url(self.endpoint) or "synthetic_fixture_mode"},
            )
        return DataFabricHealth(
            status="unreachable",
            adapter="flatgeobuf",
            # F297：message 中不拼原始含凭证 URL；details.endpoint 走 redact_url。
            message="FlatGeobuf source inaccessible",
            latency_ms=latency,
            details={"endpoint": DataFabricSecurity.redact_url(self.endpoint)},
        )
