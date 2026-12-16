"""ads-v1 local asset adapter tests (DS1, ADR-0171).

Real round-trips against temporary real files (GPKG via pyogrio, GeoJSON,
sqlite, GeoTIFF via rasterio): the adapters must read what the file actually
contains and fail typed when it is missing — never fabricate.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile, QuerySpec
from app.services.data_fabric.adapters.cog_adapter import COGAdapter
from app.services.data_fabric.adapters.geopackage_adapter import GeoPackageAdapter
from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter


def _profile(source_type: str, endpoint: str = "", options: dict | None = None) -> ConnectionProfile:
    return ConnectionProfile(
        source_type=source_type, endpoint_url=endpoint, name="ads_local_test",
        options=options or {},
    )


@pytest.fixture(autouse=True)
def declared_local_root(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "DATA_FABRIC_LOCAL_FILE_ROOTS", str(tmp_path))


@pytest.fixture
def gpkg_path(tmp_path: Path) -> Path:
    """A real single-layer GeoPackage with two points."""
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import Point

    gdf = gpd.GeoDataFrame(
        pd.DataFrame({"name": ["a", "b"], "value": [1, 2]}),
        geometry=[Point(116.4, 39.9), Point(121.4, 31.2)],
        crs="EPSG:4326",
    )
    path = tmp_path / "themes" / "pois.gpkg"
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(path, driver="GPKG", layer="pois")
    return path


@pytest.fixture
def aspatial_gpkg_path(tmp_path: Path) -> Path:
    """A real attribute-only GeoPackage layer; pyogrio returns a DataFrame."""
    import geopandas as gpd

    path = tmp_path / "attributes.gpkg"
    gpd.GeoDataFrame({"name": ["a", "b"], "value": [1, 2]}).to_file(
        path, driver="GPKG", layer="rows"
    )
    return path


@pytest.fixture
def geojson_path(tmp_path: Path) -> Path:
    path = tmp_path / "export.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "1", "geometry": {"type": "Point", "coordinates": [116.0, 39.0]},
             "properties": {"name": "x", "value": 10}},
            {"type": "Feature", "id": "2", "geometry": {"type": "Point", "coordinates": [5.0, 5.0]},
             "properties": {"name": "y", "value": 20}},
        ],
    }), encoding="utf-8")
    return path


@pytest.fixture
def sqlite_path(tmp_path: Path) -> Path:
    path = tmp_path / "yearbook.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE county_stats (county TEXT, year INTEGER, gdp REAL)")
    conn.executemany("INSERT INTO county_stats VALUES (?,?,?)", [("a", 2020, 100.0), ("b", 2021, 200.0)])
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def cog_path(tmp_path: Path) -> Path:
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    path = tmp_path / "dem.tif"
    profile = {
        "driver": "GTiff", "width": 32, "height": 32, "count": 1,
        "dtype": "float32", "crs": "EPSG:4326",
        "transform": from_origin(100.0, 50.0, 0.01, 0.01),
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(np.zeros((1, 32, 32), dtype="float32"))
    return path


# ── GeoPackage ───────────────────────────────────────────────────────────────


def test_geopackage_roundtrip(gpkg_path):
    adapter = GeoPackageAdapter(_profile("geopackage", options={"base_dir": str(gpkg_path.parent)}))
    assert adapter.probe() is True
    datasets = adapter.list_datasets()
    assert any(d["id"] == "pois" for d in datasets)
    desc = adapter.describe("pois")
    assert desc.feature_count == 2
    assert {"name": "name", "type": "object"} in [dict(f) for f in desc.fields] or \
        any(f["name"] == "name" for f in desc.fields)
    assert desc.crs and "4326" in desc.crs


def test_geopackage_bbox_query(gpkg_path):
    adapter = GeoPackageAdapter(_profile("geopackage", options={"base_dir": str(gpkg_path.parent)}))
    result = adapter.query("pois", QuerySpec(bbox=[116.0, 39.0, 117.0, 40.0], limit=10))
    assert len(result.features) == 1
    assert result.metadata["source"] == "local_gpkg"


def test_geopackage_projected_crs_bbox_and_output(gpkg_path):
    import geopandas as gpd

    projected = gpkg_path.parent / "projected.gpkg"
    gpd.read_file(gpkg_path).to_crs(3857).to_file(projected, layer="pois", driver="GPKG")
    adapter = GeoPackageAdapter(_profile("geopackage", endpoint=str(projected)))
    result = adapter.query("pois", QuerySpec(bbox=[116, 39, 117, 40], fields=["name"], limit=1))
    assert len(result.features) == 1
    assert result.features[0]["geometry"]["coordinates"] == pytest.approx([116.4, 39.9])
    assert result.features[0]["properties"] == {"name": "a"}


def test_geopackage_refuses_ignored_predicate_and_discloses_pagination(gpkg_path):
    from app.services.data_fabric.errors import InvalidQueryError

    adapter = GeoPackageAdapter(_profile("geopackage", endpoint=str(gpkg_path)))
    with pytest.raises(InvalidQueryError):
        adapter.query("pois", QuerySpec(where="value = 1"))
    result = adapter.query("pois", QuerySpec(limit=1))
    assert result.has_more and result.truncated
    assert result.total_matching == 2


@pytest.mark.parametrize("limit", [1, 0])
def test_geopackage_aspatial_query_returns_null_geometry_features(aspatial_gpkg_path, limit):
    import pandas as pd
    import pyogrio

    frame = pyogrio.read_dataframe(str(aspatial_gpkg_path), layer="rows")
    assert isinstance(frame, pd.DataFrame)
    assert not hasattr(frame, "crs")  # regression guard: real pyogrio boundary
    adapter = GeoPackageAdapter(_profile("geopackage", endpoint=str(aspatial_gpkg_path)))
    result = adapter.query("rows", QuerySpec(limit=limit))
    # #2424：limit=0 = 空页（不再是「不限页大小」读出全层）；两种 limit
    # 下 offset 之后都有未取行 → has_more 均为真。
    assert result.returned_count == limit
    assert result.total_count == 2
    assert result.total_matching == 2
    assert result.has_more is True
    assert result.metadata["delivered_crs"] is None
    assert len(result.features) == result.returned_count
    if limit:
        # 要素内容断言只对非空页有意义（limit=0 = 空页，#2424）。
        assert result.features[0]["properties"] == {"name": "a", "value": 1}
        assert result.features[0]["geometry"] is None


def test_geopackage_limit_zero_is_empty_page_consistent_with_local_file(gpkg_path):
    """#2424：limit=0 → 空页（与 local_file LIMIT 0 / 切片空页一致），
    has_more 按可证总数取值；bbox 路径总数不可知 → 1 行探针判 has_more。"""
    adapter = GeoPackageAdapter(_profile("geopackage", endpoint=str(gpkg_path)))

    empty = adapter.query("pois", QuerySpec(limit=0))
    assert empty.returned_count == 0 and empty.features == []
    assert empty.total_matching == 2 and empty.has_more is True

    tail = adapter.query("pois", QuerySpec(limit=0, offset=2))
    assert tail.returned_count == 0 and tail.has_more is False

    # bbox：总数不可知（None），探针证明 offset 处仍有匹配行。
    bbox_page = adapter.query("pois", QuerySpec(bbox=[116.0, 39.0, 117.0, 40.0], limit=0))
    assert bbox_page.returned_count == 0
    assert bbox_page.total_matching is None
    assert bbox_page.has_more is True
    bbox_tail = adapter.query("pois", QuerySpec(bbox=[116.0, 39.0, 117.0, 40.0], limit=0, offset=1))
    assert bbox_tail.has_more is False

    # 正 limit 分页不受影响。
    page = adapter.query("pois", QuerySpec(limit=1))
    assert page.returned_count == 1 and page.has_more is True


def test_geopackage_aspatial_preview_and_describe_remain_compatible(aspatial_gpkg_path):
    adapter = GeoPackageAdapter(_profile("geopackage", endpoint=str(aspatial_gpkg_path)))
    desc = adapter.describe("rows")
    assert desc.feature_count == 2
    assert desc.geometry_type == "Unknown"
    assert desc.crs is None
    preview = adapter.preview("rows")
    assert preview["columns"] == ["name", "value"]
    assert preview["features"][0]["geometry"] is None
    assert preview["features"][0]["properties"] == {"name": "a", "value": 1}


def test_geopackage_missing_is_typed_unreachable(tmp_path):
    adapter = GeoPackageAdapter(_profile("geopackage", options={"base_dir": str(tmp_path / "void")}))
    assert adapter.probe() is False
    from app.services.data_fabric.errors import SourceUnreachableError

    with pytest.raises(SourceUnreachableError):
        adapter.list_datasets()


def test_geopackage_unresolved_env_is_unavailable_not_empty():
    adapter = GeoPackageAdapter(_profile("geopackage", options={"base_dir": "${LOCAL_GEODATA_DIR}"}))
    from app.services.data_fabric.errors import SourceUnreachableError

    with pytest.raises(SourceUnreachableError):
        adapter.list_datasets()


# ── Local file ───────────────────────────────────────────────────────────────


def test_local_file_geojson_roundtrip(geojson_path):
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(geojson_path)}))
    assert adapter.probe() is True
    desc = adapter.describe("export")
    assert desc.feature_count == 2
    result = adapter.query("export", QuerySpec(bbox=[115.0, 38.0, 117.0, 40.0], limit=5))
    assert len(result.features) == 1
    assert result.features[0]["properties"]["name"] == "x"


def test_local_file_geojson_pagination_contract(tmp_path):
    """#2423：GeoJSON 分页必须显式下发 returned_count/total_matching/has_more
    —— schema 默认 0/0/False 曾把仍有后续页的结果谎报成已结束（静默截断；
    真实总数只藏在 metadata.total_matched）。首页/中间页/末页 + bbox 过滤 +
    limit=0 空页（ADR-0343）。"""
    path = tmp_path / "five.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(i), 0.0]},
             "properties": {"i": i}}
            for i in range(5)
        ],
    }), encoding="utf-8")
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(path)}))

    page1 = adapter.query("five", QuerySpec(limit=2))
    assert (page1.returned_count, page1.total_matching, page1.has_more) == (2, 5, True)
    assert page1.truncated is True and len(page1.features) == 2

    page2 = adapter.query("five", QuerySpec(limit=2, offset=2))
    assert (page2.returned_count, page2.total_matching, page2.has_more) == (2, 5, True)

    page3 = adapter.query("five", QuerySpec(limit=2, offset=4))
    assert (page3.returned_count, page3.total_matching, page3.has_more) == (1, 5, False)

    # bbox 过滤后 total_matching = 过滤后精确计数（可证），不是 0 占位。
    bbox_page = adapter.query("five", QuerySpec(bbox=[-0.5, -0.5, 0.5, 0.5], limit=10))
    assert (bbox_page.returned_count, bbox_page.total_matching, bbox_page.has_more) == (1, 1, False)

    # limit=0 → 空页；has_more 按可证总数（offset 之后仍有行）。
    empty = adapter.query("five", QuerySpec(limit=0))
    assert empty.returned_count == 0 and empty.features == []
    assert empty.total_matching == 5 and empty.has_more is True


def test_local_file_sqlite_pagination_contract(tmp_path):
    """#2423（sqlite 分支）：LIMIT/OFFSET 翻页此前 has_more 恒 False ——
    永远谎称末页。匹配总数 = 无谓词路径的表行数（COUNT(*) 可证）。"""
    path = tmp_path / "rows.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (a INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(7)])
    conn.commit()
    conn.close()
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(path)}))

    p1 = adapter.query("rows:t", QuerySpec(limit=3))
    assert (p1.returned_count, p1.total_matching, p1.has_more) == (3, 7, True)
    p2 = adapter.query("rows:t", QuerySpec(limit=3, offset=3))
    assert (p2.returned_count, p2.has_more) == (3, True)
    p3 = adapter.query("rows:t", QuerySpec(limit=3, offset=6))
    assert (p3.returned_count, p3.total_matching, p3.has_more) == (1, 7, False)
    p0 = adapter.query("rows:t", QuerySpec(limit=0))
    assert p0.returned_count == 0 and p0.total_matching == 7 and p0.has_more is True


def test_local_file_sqlite_roundtrip(sqlite_path):
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(sqlite_path)}))
    datasets = adapter.list_datasets()
    assert any(d["id"] == "yearbook:county_stats" for d in datasets)
    result = adapter.query(
        "yearbook:county_stats",
        QuerySpec(columns=["county", "gdp"], limit=10, offset=0),
    )
    assert len(result.features) == 2
    assert result.features[0]["properties"]["county"] == "a"


def test_local_file_missing_is_typed(tmp_path):
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(tmp_path / "nope.geojson")}))
    from app.services.data_fabric.errors import SourceUnreachableError

    with pytest.raises(SourceUnreachableError):
        adapter.list_datasets()


def test_local_file_rejects_unknown_format(tmp_path):
    p = tmp_path / "asset.parquet"
    p.write_bytes(b"PAR1")
    adapter = LocalFileAdapter(_profile("local_file", options={"base_dir": str(p)}))
    from app.services.data_fabric.errors import InvalidQueryError

    with pytest.raises(InvalidQueryError):
        adapter.capabilities()


# ── COG ──────────────────────────────────────────────────────────────────────


def test_cog_describe_and_query_unsupported(cog_path):
    adapter = COGAdapter(_profile("cog", options={"base_dir": str(cog_path)}))
    assert adapter.probe() is True
    desc = adapter.describe("dem")
    assert desc.data_type == "raster"
    assert desc.bbox == pytest.approx([100.0, 49.68, 100.32, 50.0])
    from app.services.data_fabric.errors import QueryUnsupportedError

    with pytest.raises(QueryUnsupportedError):
        adapter.query("dem", QuerySpec(limit=1))


@pytest.mark.parametrize("operation", ["describe", "preview"])
def test_cog_reads_use_guarded_opener(cog_path, monkeypatch, operation):
    from contextlib import contextmanager
    from app.lib.geo_raster import env

    original = env.open_raster
    opened = []

    @contextmanager
    def guarded_open(path, *args, **kwargs):
        opened.append(path)
        with original(path, *args, **kwargs) as dataset:
            yield dataset

    monkeypatch.setattr(env, "open_raster", guarded_open)
    adapter = COGAdapter(_profile("cog", options={"base_dir": str(cog_path)}))
    result = getattr(adapter, operation)("dem")
    assert opened == [str(cog_path)]
    if operation == "describe":
        assert result.data_type == "raster"
        assert result.bbox == pytest.approx([100.0, 49.68, 100.32, 50.0])
    else:
        assert result["shape"] == [16, 16]
        assert result["dtype"] == "float32"
        assert result["crs"] == "EPSG:4326"
        assert result["is_demo"] is False


@pytest.mark.parametrize("operation", ["describe", "preview"])
def test_cog_read_errors_remain_typed(tmp_path, operation):
    from app.services.data_fabric.errors import SourceBadResponseError

    path = tmp_path / "invalid.tif"
    path.write_bytes(b"not a raster")
    adapter = COGAdapter(_profile("cog", options={"base_dir": str(path)}))
    with pytest.raises(SourceBadResponseError, match="rasterio"):
        getattr(adapter, operation)("invalid")


@pytest.mark.parametrize("operation", ["describe", "preview"])
def test_cog_private_remote_address_rejected_before_open(monkeypatch, operation):
    from app.lib.geo_raster import env
    from app.services.data_fabric.errors import SecurityBlockedError

    def unexpected_open(*args, **kwargs):
        pytest.fail("Private remote target reached the raster opener")

    monkeypatch.setattr(env, "open_raster", unexpected_open)
    adapter = COGAdapter(_profile("cog", endpoint="http://127.0.0.1/private.tif"))
    with pytest.raises(SecurityBlockedError):
        getattr(adapter, operation)("private")


def test_cog_missing_asset_is_typed(tmp_path):
    from app.services.data_fabric.errors import SourceUnreachableError

    adapter = COGAdapter(_profile("cog", options={"base_dir": str(tmp_path / "missing.tif")}))
    with pytest.raises(SourceUnreachableError, match="COG asset missing"):
        adapter.describe("missing")
