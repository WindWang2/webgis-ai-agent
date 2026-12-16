"""GeoPackage Data Source Adapter (ads-v1 DS1, ADR-0171) — local GPKG assets.

Serves declared local GeoPackage files (``local_osm`` themes, ``local_poi``,
any future GPKG asset) through the unified adapter seam. Honest semantics:

- missing file / unreadable GPKG → typed ``SourceUnreachableError`` /
  ``SourceBadResponseError`` — **never** an empty-but-successful result, never
  fabricated features (registry.py:78-86 principle; geojson-alias #767 lesson);
- schema comes from ``pyogrio.read_info`` (zero-row read: fields, geometry
  type, CRS, feature count);
- bbox pushdown via ``pyogrio`` bbox filtering, projection via column
  selection, pagination via offset/limit on the materialized subset;
- path access is funnelled through ``resolve_safe_local_path`` (declared roots
  only, traversal blocked).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.schemas.data_fabric_schema import DataFabricHealth, QueryResult
from app.services.data_fabric.base_adapter import GeospatialDataSourceAdapter
from app.services.data_fabric.errors import (
    InvalidQueryError,
    QueryBudgetExceededError,
    SecurityBlockedError,
    SourceBadResponseError,
    SourceUnreachableError,
)
from app.services.data_fabric.security import (
    DataFabricSecurityError,
    _local_file_max_bytes_from_settings,
    _local_file_roots_from_settings,
    resolve_safe_local_path,
)

logger = logging.getLogger(__name__)

_PREVIEW_LIMIT = 10
#: Upper bound on features materialized for one query (bounded reads only).
_MAX_QUERY_FEATURES = 50_000


def _as_features(frame) -> List[Dict[str, Any]]:
    """Serialize spatial or aspatial pyogrio results under the feature contract."""
    import geopandas as gpd

    if not hasattr(frame, "to_geo_dict"):
        # pyogrio returns a plain DataFrame for attribute-only GPKG layers.
        frame = gpd.GeoDataFrame(frame, geometry=[None] * len(frame))
    return frame.to_geo_dict()["features"]


def _resolve_gpkg_path(endpoint: str, options: Dict[str, Any]) -> Path:
    """endpoint/base_dir option → a concrete .gpkg path (safe, declared only)."""
    raw = (endpoint or "").strip() or str(options.get("base_dir") or "").strip()
    if not raw or raw.startswith("${"):
        raise SourceUnreachableError(
            "geopackage source path is unset (env ref unresolved)",
            details={
                "hint": "set LOCAL_GEODATA_DIR (or the declared env var) and ingest "
                "local data first; an unset local asset is 'unavailable', never empty"
            },
        )
    theme_root = str(options.get("theme_root") or "").strip()
    base = Path(raw).expanduser()
    if theme_root and base.suffix.lower() != ".gpkg":
        base = base / theme_root
    roots = _local_file_roots_from_settings()
    max_bytes = _local_file_max_bytes_from_settings()
    if base.is_dir():
        candidates = sorted(base.glob("*.gpkg"))
        if not candidates:
            raise SourceUnreachableError(
                f"no .gpkg files under {base}",
                details={"hint": "ingest local data first"},
            )
        if len(candidates) > 1:
            raise InvalidQueryError("multiple GeoPackages found; configure an explicit .gpkg endpoint")
        try:
            resolved = [
                Path(resolve_safe_local_path(str(c), roots, max_bytes))
                for c in candidates
            ]
        except DataFabricSecurityError as e:
            raise SecurityBlockedError(str(e)) from e
        return resolved[0]
    try:
        return Path(resolve_safe_local_path(str(base), roots, max_bytes))
    except DataFabricSecurityError as e:
        raise SecurityBlockedError(str(e)) from e


class GeoPackageAdapter(GeospatialDataSourceAdapter):
    """Local GPKG asset adapter (data_type=vector)."""

    def __init__(self, connection_profile):
        super().__init__(connection_profile)
        self._path: Optional[Path] = None

    # -- internals ---------------------------------------------------------------
    def _gpkg_path(self) -> Path:
        if self._path is None:
            endpoint = self.profile.endpoint_url or self.profile.url or ""
            self._path = _resolve_gpkg_path(endpoint, dict(self.profile.options or {}))
        return self._path

    def _layers(self) -> List[str]:
        import pyogrio

        layers = pyogrio.list_layers(str(self._gpkg_path()))
        # pyogrio.list_layers → ndarray of (layer, geometry_type) rows
        return [str(row[0]) for row in layers]

    def _require_existing(self) -> Path:
        path = self._gpkg_path()
        if not path.exists():
            raise SourceUnreachableError(
                f"local GeoPackage missing: {path}",
                details={"hint": "ingest local data into LOCAL_GEODATA_DIR first"},
            )
        return path

    # -- adapter contract ----------------------------------------------------------
    def probe(self) -> bool:
        try:
            return self._gpkg_path().exists()
        except Exception:  # noqa: BLE001 — probe never raises
            return False

    def capabilities(self) -> List[str]:
        return ["bbox", "projection", "limit"]

    def list_datasets(self) -> List[Dict[str, Any]]:
        path = self._require_existing()
        datasets = [
            {"id": layer, "name": layer, "data_type": "vector"}
            for layer in self._layers()
        ]
        if len(datasets) == 1 and datasets[0]["id"] != path.stem:
            # single-layer file: expose under the file stem as an alias too
            datasets.append(
                {"id": path.stem, "name": path.stem, "data_type": "vector", "alias_of": datasets[0]["id"]}
            )
        return datasets

    def describe(self, dataset_id: str):
        import pyogrio
        from app.schemas.data_fabric_schema import DatasetDescriptor

        path = self._require_existing()
        layer = self._resolve_layer(dataset_id)
        try:
            info = pyogrio.read_info(str(path), layer=layer)
        except Exception as e:  # noqa: BLE001 — pyogrio error surface is broad
            raise SourceBadResponseError(f"pyogrio failed to read info for '{layer}': {e}") from e
        fields = [
            {"name": str(name), "type": str(dtype)}
            for name, dtype in zip(info["fields"].tolist(), info["dtypes"].tolist())
        ]
        return DatasetDescriptor(
            id=dataset_id,
            source_type="geopackage",
            source_id=self.profile.id,
            name=layer,
            data_type="vector",
            feature_count=int(info["features"]),
            geometry_type=str(info.get("geometry_type") or "Unknown"),
            crs=str(info.get("crs") or "") or None,
            srs=str(info.get("crs") or "") or None,
            fields=fields,
            query_capabilities=self.capabilities(),
            metadata={"layer": layer, "adapter": "ads.geopackage"},
        )

    def preview(self, dataset_id: str, limit: int = _PREVIEW_LIMIT) -> Dict[str, Any]:
        import pyogrio

        path = self._require_existing()
        layer = self._resolve_layer(dataset_id)
        try:
            gdf = pyogrio.read_dataframe(
                str(path), layer=layer, max_features=max(1, min(int(limit), _PREVIEW_LIMIT))
            )
        except Exception as e:  # noqa: BLE001
            raise SourceBadResponseError(f"GeoPackage read failed for '{layer}': {e}") from e
        return {
            "dataset_id": dataset_id,
            "columns": list(gdf.columns),
            "features": _as_features(gdf),
            "is_demo": False,
        }

    def query(self, dataset_id: str, query_spec) -> QueryResult:
        import pyogrio

        if any(getattr(query_spec, key, None) for key in ("where", "filter_expr", "datetime_range")):
            raise InvalidQueryError("GeoPackage adapter does not support attribute/time predicates")
        path = self._require_existing()
        layer = self._resolve_layer(dataset_id)
        limit = max(0, min(int(query_spec.limit or 0), _MAX_QUERY_FEATURES))
        offset = max(0, int(query_spec.offset or 0))
        if offset >= _MAX_QUERY_FEATURES:
            raise QueryBudgetExceededError("GeoPackage offset exceeds bounded scan budget")
        if limit and offset + limit > _MAX_QUERY_FEATURES:
            # 窗口被 50k 扫描预算截断会让 has_more/truncated 谎报 False
            # （静默少取）—— 明确 typed 拒绝超出预算的页窗口。
            raise QueryBudgetExceededError(
                "GeoPackage page window exceeds bounded scan budget"
            )
        columns = list(query_spec.columns or []) or None
        bbox = query_spec.bbox
        try:
            info = pyogrio.read_info(str(path), layer=layer)
            if bbox:
                if not info.get("crs"):
                    raise InvalidQueryError("GeoPackage bbox requires a known source CRS")
                from pyproj import Transformer

                bbox = Transformer.from_crs("EPSG:4326", info["crs"], always_xy=True).transform_bounds(*bbox)
            if limit <= 0:
                # #2424：limit=0 与 local_file（空页）同一语义，绝不当
                # 「不限页大小」读出整层（50k 预算内的全层并不等于空页）。
                # has_more 按 ADR-0343 取可证值：非 bbox → read_info 整层
                # 计数（零行传输）；bbox → 1 行探针（skip_features=offset,
                # max_features=1，总数不可知）。
                total_hint = info.get("features")
                if not isinstance(total_hint, int) or total_hint < 0:
                    total_hint = None
                if bbox:
                    probe = pyogrio.read_dataframe(
                        str(path), layer=layer, bbox=bbox, columns=columns,
                        skip_features=offset, max_features=1,
                    )
                    matched: Optional[int] = None
                    has_more = len(probe) > 0
                else:
                    matched = total_hint
                    has_more = bool(matched is not None and matched > offset)
                return QueryResult(
                    dataset_id=dataset_id,
                    query_spec=query_spec,
                    features=[],
                    returned_count=0, total_count=matched, total_matching=matched,
                    has_more=has_more, truncated=has_more,
                    metadata={
                        "adapter": "ads.geopackage",
                        "source": "local_gpkg",
                        "is_demo": False,
                        "count": 0,
                        "total_matched": matched,
                        "total_matched_exact": matched is not None,
                        "delivered_crs": None,
                    },
                )
            if limit:
                # #2233：页窗口直读（skip/max，+1 行判 has_more）—— >50k
                # 层配小 limit 不再被 50,001 行整幅扫描预算误杀。bbox 只读
                # 窗口时命中总数不可知 → total_matching=None（诚实），
                # 非 bbox 用 read_info 元数据的整层计数（零行传输）。
                fetch_limit = min(limit + 1, _MAX_QUERY_FEATURES + 1 - offset)
                gdf = pyogrio.read_dataframe(
                    str(path), layer=layer, bbox=bbox, columns=columns,
                    skip_features=offset, max_features=fetch_limit,
                )
                if hasattr(gdf, "crs") and gdf.crs is not None:
                    gdf = gdf.to_crs("EPSG:4326")
                page = gdf.iloc[:limit]
                has_more = len(gdf) > limit
                total_hint = info.get("features")
                if not isinstance(total_hint, int) or total_hint < 0:
                    total_hint = None
                matched = None if bbox else total_hint
                return QueryResult(
                    dataset_id=dataset_id,
                    query_spec=query_spec,
                    features=_as_features(page),
                    returned_count=len(page), total_count=total_hint, total_matching=matched,
                    has_more=has_more, truncated=has_more,
                    metadata={
                        "adapter": "ads.geopackage",
                        "source": "local_gpkg",
                        "is_demo": False,
                        "count": int(len(page)),
                        "total_matched": matched,
                        "total_matched_exact": matched is not None,
                        "delivered_crs": (
                            "EPSG:4326" if hasattr(gdf, "crs") and gdf.crs is not None else None
                        ),
                    },
                )
        except InvalidQueryError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SourceBadResponseError(f"GeoPackage read failed for '{layer}': {e}") from e

    def health(self) -> DataFabricHealth:
        reachable = self.probe()
        return DataFabricHealth(
            source_type="geopackage",
            reachable=reachable,
            status="healthy" if reachable else "unreachable",
            latency_ms=0.0,
            details={"path": str(self._path) if self._path else None},
        )

    # -- helpers -------------------------------------------------------------------
    def _resolve_layer(self, dataset_id: str) -> str:
        layers = self._layers()
        if dataset_id in layers:
            return dataset_id
        stem = self._gpkg_path().stem
        if dataset_id == stem and len(layers) == 1:
            return layers[0]
        raise InvalidQueryError(
            f"unknown layer '{dataset_id}'",
            details={"known_layers": layers},
        )
