"""Cursor 分页不变量表驱动测试（ADR-0352 WP1，P2-F-1 遗留收口）。

不变量（cursor 分页查询上强制）：``has_more=True ⇒ next_cursor 非空``。

表驱动覆盖**全部返回 QueryResult 的适配器**（适配器清单 =
``app/services/data_fabric/registry.py`` 注册面，2026-12-19 实测；完全
清单见 planning/GOAL-20261218-P5-DATA-ACCESS-CONTRACT-PMTILES-HEALTH/BASELINE.md）：

- 能产真实游标（keyset / links.next）：postgis、ogc_api、stac —— has_more=True
  时必带游标，manager 强制器 no-op；
- offset 语义（无游标代码）：local_file(geojson/sqlite)、geopackage、wfs、
  flatgeobuf、geoparquet、arcgis、stats_api —— cursor 端点查询上诚实降级
  （has_more=False + truncated=True + truncation_reason="cursor_unavailable"）；
- 单文件有界取数（只报 truncated）：geojson_url；
- 元数据应答（features=[]，无续页语义）：wms（无公开 GetMap 面 → typed
  QueryUnsupportedError，无 QueryResult 即无可违反面）、s3、pmtiles、generic。

不动 offset 分页本身的语义（``has_more=True ∧ next_cursor=None`` 在 offset
分页上是合法组合，由既有 ADR-0343 契约测试覆盖）。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile, QuerySpec
from app.services.data_fabric.query.cursor_contract import (
    CURSOR_UNAVAILABLE,
    apply_cursor_page_invariant,
    enforce_cursor_page_invariant,
    is_cursor_paged,
)
from tests.unit.test_ogc_adapters_753 import (
    ARCGIS_LAYER,
    ARCGIS_SERVICE,
    FakeResponse,
    OGC_ITEMS,
    OGC_PARCELS,
    WFS_CAPABILITIES,
)

FEATURE_IDS = ["f1", "f2", "f3", "f4", "f5"]
PAGE = 2


def _five_features():
    return [
        {"type": "Feature", "id": fid,
         "geometry": {"type": "Point", "coordinates": [float(i), 0.0]},
         "properties": {"name": fid}}
        for i, fid in enumerate(FEATURE_IDS)
    ]


@pytest.fixture(autouse=True)
def _local_roots(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_FABRIC_LOCAL_FILE_ROOTS", str(tmp_path))
    return tmp_path


# ── 各适配器真实 query() 驱动器（tmp_path 需求两组）────────────────────────

_TMP_DRIVERS = set()


def _driver(needs_tmp: bool = False):
    def _wrap(fn):
        fn._needs_tmp = needs_tmp
        _TMP_DRIVERS.add(fn)
        return fn
    return _wrap


@_driver(needs_tmp=True)
def _drv_local_geojson(tmp_path):
    path = tmp_path / "inv.geojson"
    path.write_text(json.dumps(
        {"type": "FeatureCollection", "features": _five_features()}), encoding="utf-8")
    from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter

    return (LocalFileAdapter(ConnectionProfile(
        source_type="local_file", name="lf", options={"base_dir": str(path)})), "inv")


@_driver(needs_tmp=True)
def _drv_local_sqlite(tmp_path):
    path = tmp_path / "inv.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (name TEXT)")
    conn.executemany("INSERT INTO t VALUES (?)", [(f,) for f in FEATURE_IDS])
    conn.commit()
    conn.close()
    from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter

    return (LocalFileAdapter(ConnectionProfile(
        source_type="local_file", name="sq", options={"base_dir": str(path)})), "inv:t")


@_driver(needs_tmp=True)
def _drv_geopackage(tmp_path):
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import Point

    path = tmp_path / "inv.gpkg"
    gdf = gpd.GeoDataFrame(
        pd.DataFrame({"name": FEATURE_IDS}),
        geometry=[Point(float(i), 0.0) for i in range(5)], crs="EPSG:4326")
    gdf.to_file(path, driver="GPKG", layer="pts")
    from app.services.data_fabric.adapters.geopackage_adapter import GeoPackageAdapter

    return (GeoPackageAdapter(ConnectionProfile(
        source_type="geopackage", name="gp", endpoint=str(path))), "pts")


@_driver(needs_tmp=True)
def _drv_flatgeobuf(tmp_path):
    import geopandas as gpd
    from shapely.geometry import Point

    path = tmp_path / "inv.fgb"
    gdf = gpd.GeoDataFrame(
        {"name": FEATURE_IDS},
        geometry=[Point(float(i), 0.0) for i in range(5)], crs="EPSG:4326")
    gdf.to_file(str(path), driver="FlatGeobuf")
    from app.services.data_fabric.adapters.flatgeobuf_adapter import FlatGeobufAdapter

    return (FlatGeobufAdapter(ConnectionProfile(
        source_type="flatgeobuf", name="fgb", endpoint=str(path))), "inv")


@_driver()
def _drv_wfs():
    from app.services.data_fabric.adapters.wfs_adapter import WFSAdapter

    class _Session:
        def get(self, url, params=None, timeout=None, **kw):
            p = params or {}
            if "GetCapabilities" in url or p.get("REQUEST") == "GetCapabilities":
                return FakeResponse(content=WFS_CAPABILITIES)
            start = int(p.get("STARTINDEX", 0) or 0)
            count = int(p.get("COUNT") or p.get("MAXFEATURES") or 10)
            return FakeResponse(json_data={
                "type": "FeatureCollection",
                "numberMatched": len(FEATURE_IDS),
                "features": _five_features()[start: start + count],
            })

    profile = ConnectionProfile(provider_type="wfs", endpoint="")
    profile.url = "https://wfs.example.com/wfs"
    adapter = WFSAdapter(profile)
    adapter.session = _Session()
    return adapter, "roads"


@_driver()
def _drv_stac():
    from app.services.data_fabric.adapters.stac_adapter import STACAdapter

    class _Session:
        def _doc(self, start: int, limit: int) -> dict:
            doc = {
                "type": "FeatureCollection",
                "numberMatched": len(FEATURE_IDS),
                "features": _five_features()[start: start + limit],
            }
            if start + limit < len(FEATURE_IDS):
                doc["links"] = [{"rel": "next",
                                 "href": f"https://stac.example.com/search?token={start + limit}"}]
            return doc

        def post(self, url, json=None, timeout=None, stream=False, **kw):
            payload = json or {}
            start = int(payload.get("token") or 0)
            return FakeResponse(json_data=self._doc(start, int(payload.get("limit", 10))))

    profile = ConnectionProfile(provider_type="stac", endpoint="https://stac.example.com")
    adapter = STACAdapter(profile)
    adapter.session = _Session()
    return adapter, "inv-collection"


@_driver()
def _drv_ogc_api():
    from app.services.data_fabric.adapters.ogc_api_adapter import OGCAPIAdapter

    first_page = dict(OGC_ITEMS)
    first_page["numberMatched"] = len(FEATURE_IDS)
    first_page["features"] = _five_features()
    first_page["links"] = [{"rel": "next",
                            "href": "https://ogc.example.com/collections/parcels/items?token=next-1"}]

    class _Session:
        def get(self, url, params=None, timeout=None, **kw):
            p = params or {}
            if url.endswith("/conformance"):
                return FakeResponse(json_data={"conformsTo": []})
            if "/items" in url:
                if "token=next-1" in str(p) or "token=next-1" in url:
                    return FakeResponse(json_data={
                        "type": "FeatureCollection", "numberMatched": 5,
                        "features": []})
                return FakeResponse(json_data=first_page)
            if url.endswith("/collections/parcels"):
                return FakeResponse(json_data=OGC_PARCELS)
            if url.endswith("/queryables"):
                return FakeResponse(json_data={"properties": {}})
            return FakeResponse(json_data={})

    profile = ConnectionProfile(provider_type="ogc_api", endpoint="")
    profile.url = "https://ogc.example.com"
    adapter = OGCAPIAdapter(profile)
    adapter.session = _Session()
    return adapter, "parcels"


@_driver()
def _drv_postgis():
    from tests.unit.test_data_fabric_postgis_v2 import _adapter as _pg_adapter

    rows = [(i, f"s{i}", '{"type":"Point","coordinates":[104,30]}')
            for i in range(1, 6)]
    return _pg_adapter([], rows=rows), "public.schools"


@_driver()
def _drv_arcgis():
    from app.services.data_fabric.adapters.arcgis_adapter import ArcGISAdapter

    # exceededTransferLimit=True（2000 页帽服务语义）→ offset has_more、无游标。
    query_response = {
        "features": [
            {"attributes": {"pid": i},
             "geometry": {"paths": [[[100, 20], [101, 21]]]}}
            for i in range(5)],
        "exceededTransferLimit": True,
    }

    class _Session:
        def __init__(self):
            self.calls = []
            self.layer_overrides = {"maxRecordCount": 2000, "supportsPagination": True}

        def get(self, url, params=None, timeout=None, **kw):
            self.calls.append({"url": url, "params": dict(params or {})})
            if url.rstrip("/").endswith("FeatureServer"):
                return FakeResponse(json_data=ARCGIS_SERVICE)
            if url.rstrip("/").endswith("/0"):
                layer = dict(ARCGIS_LAYER)
                layer.update(self.layer_overrides)
                return FakeResponse(json_data=layer)
            if url.rstrip("/").endswith("/query"):
                return FakeResponse(json_data=query_response)
            return FakeResponse(json_data={})

    profile = ConnectionProfile(provider_type="arcgis", endpoint="")
    profile.url = "https://arc.example.com/arcgis/rest/services/Hosted/FS/FeatureServer"
    adapter = ArcGISAdapter(profile)
    adapter.session = _Session()
    return adapter, "0"


@_driver(needs_tmp=True)
def _drv_geoparquet(monkeypatch=None, tmp_path=None):
    from app.services.data_fabric.vector_carrier import arrow_available

    if not arrow_available():
        pytest.skip("pyarrow not installed")
    from tests.unit.test_geoparquet_fast_lane_v5 import (
        _adapter as _gpq_adapter,
        _attr_features,
        _write_parquet,
    )

    path = _write_parquet(tmp_path, "inv.parquet", _attr_features(5))
    return _gpq_adapter(monkeypatch, tmp_path, path), "inv"


@_driver()
def _drv_stats_api():
    from app.services.data_fabric.adapters.stats_api_adapter import StatsApiAdapter

    profile = ConnectionProfile(
        source_type="stats_api", name="stats", endpoint_url="https://stats.example.com",
        options={"datasets": [{"dataset_id": "inv", "path": "rows"}]})
    adapter = StatsApiAdapter(profile)
    adapter._fetch_json = lambda url, params=None: {
        "results": [{"name": f"f{i+1}"} for i in range(5)], "total": 5}
    return adapter, "inv"


@_driver()
def _drv_geojson_url():
    from app.services.data_fabric.adapters.geojson_url_adapter import GeojsonUrlAdapter

    class _Session:
        def get(self, url, timeout=None, stream=True, **kw):
            return FakeResponse(json_data={
                "type": "FeatureCollection", "features": _five_features()})

    profile = ConnectionProfile(provider_type="geojson_url", endpoint="")
    profile.url = "https://cdn.example.com/inv.geojson"
    adapter = GeojsonUrlAdapter(profile)
    adapter.session = _Session()
    return adapter, "inv"


@_driver()
def _drv_wms():
    from app.services.data_fabric.adapters.wms_wmts_adapter import WMSWMTSAdapter

    profile = ConnectionProfile(provider_type="wms", endpoint="")
    profile.url = ""
    return WMSWMTSAdapter(profile), "inv"


@_driver()
def _drv_s3():
    from app.services.data_fabric.adapters.s3_storage_seam import S3StorageSeam

    return S3StorageSeam(ConnectionProfile(
        source_type="s3", name="s3", options={})), "inv"


@_driver()
def _drv_pmtiles():
    from app.services.data_fabric.adapters.pmtiles_adapter import PMTilesAdapter

    return PMTilesAdapter(ConnectionProfile(
        source_type="pmtiles", name="pmt", endpoint="")), "world_basemap_vector"


@_driver()
def _drv_generic():
    from app.services.data_fabric.connection_manager import GenericDataSourceAdapter

    profile = ConnectionProfile(id="sample", source_type="generic", name="demo")
    return GenericDataSourceAdapter(profile), "sample"


#: 表：全部返回 QueryResult 的适配器（registry.py 注册面，2026-12-19 实测）。
#: kind: cursor（能产游标）/ offset / bounded / metadata / unsupported
ADAPTER_TABLE = [
    ("postgis", "cursor", _drv_postgis),
    ("ogc_api", "cursor", _drv_ogc_api),
    ("stac", "cursor", _drv_stac),
    ("local_file-geojson", "offset", _drv_local_geojson),
    ("local_file-sqlite", "offset", _drv_local_sqlite),
    ("geopackage", "offset", _drv_geopackage),
    ("wfs", "offset", _drv_wfs),
    ("flatgeobuf", "offset", _drv_flatgeobuf),
    ("arcgis", "offset", _drv_arcgis),
    ("stats_api", "offset", _drv_stats_api),
    ("geojson_url", "bounded", _drv_geojson_url),
    ("wms_wmts", "metadata", _drv_wms),
    ("s3", "metadata", _drv_s3),
    ("pmtiles", "metadata", _drv_pmtiles),
    ("generic", "demo", _drv_generic),
]


def _cursor_spec() -> QuerySpec:
    return QuerySpec(limit=PAGE, page_kind="cursor")


def _assert_invariant(out) -> None:
    """不变量本体：has_more=True ⇒ next_cursor 非空。"""
    assert not (out.has_more and not out.next_cursor), (
        f"cursor-page invariant violated: has_more={out.has_more} "
        f"next_cursor={out.next_cursor!r}")


@pytest.mark.parametrize(
    "row_id,kind,driver",
    [(r, k, d) for r, k, d in ADAPTER_TABLE],
    ids=[r for r, k, d in ADAPTER_TABLE],
)
def test_cursor_page_invariant_table(row_id, kind, driver, tmp_path):
    """表驱动：每个返回 QueryResult 的适配器在 cursor 端点语义下满足不变量。"""
    kwargs = {"tmp_path": tmp_path}
    if driver._needs_tmp and driver is _drv_geoparquet:
        pytest.skip("pyarrow-dependent row covered by dedicated test below")
    raw_adapter, ds = driver(**kwargs) if driver._needs_tmp else driver()
    spec = _cursor_spec()
    raw = raw_adapter.query(ds, spec)
    out = apply_cursor_page_invariant(raw, spec)
    _assert_invariant(out)

    if kind == "cursor":
        assert out.has_more is True, f"{row_id}: first page must report continuation"
        assert out.next_cursor, f"{row_id}: cursor-capable adapter must emit a cursor"
        assert out.truncation_reason is None
    elif kind == "offset":
        assert out.has_more is False, f"{row_id}: must downgrade on cursor endpoint"
        assert out.truncated is True, f"{row_id}: must disclose truncation"
        assert out.truncation_reason == CURSOR_UNAVAILABLE
        assert out.next_cursor is None
        meta_disc = (out.metadata or {}).get("cursor_disclosure") or {}
        assert meta_disc.get("reason") == CURSOR_UNAVAILABLE
    elif kind == "bounded":
        assert out.has_more is False and out.truncation_reason is None
    elif kind == "metadata":
        assert out.has_more is False and out.truncation_reason is None
        assert out.features == []
    elif kind == "demo":
        # demo 样本（generic）：可数样本页但从不宣称续页。
        assert out.has_more is False and out.truncation_reason is None


def test_cursor_page_invariant_geoparquet(monkeypatch, tmp_path):
    """geoparquet 行（驱动器需要 monkeypatch 本地根设置；pyarrow 缺席则跳过）。"""
    from app.services.data_fabric.vector_carrier import arrow_available

    if not arrow_available():
        pytest.skip("pyarrow not installed")
    adapter, ds = _drv_geoparquet(monkeypatch=monkeypatch, tmp_path=tmp_path)
    spec = _cursor_spec()
    raw = adapter.query(ds, spec)
    out = apply_cursor_page_invariant(raw, spec)
    _assert_invariant(out)
    assert out.has_more is False
    assert out.truncated is True
    assert out.truncation_reason == CURSOR_UNAVAILABLE


def test_wms_with_credentials_refuses_public_getmap():
    """带凭证的 WMS：redacted URL 不可执行 → typed QueryUnsupportedError。"""
    from app.services.data_fabric.errors import QueryUnsupportedError
    from app.services.data_fabric.adapters.wms_wmts_adapter import WMSWMTSAdapter

    profile = ConnectionProfile(
        provider_type="wms", endpoint="",
        url="https://wms.example.com/wms?LAYERS=inv",
        credentials={"user": "u", "password": "p"})
    adapter = WMSWMTSAdapter(profile)
    with pytest.raises(QueryUnsupportedError):
        adapter.query("inv", _cursor_spec())


# ── 强制器纯函数矩阵（形状穷举）────────────────────────────────────────────


def test_enforce_invariant_shape_matrix():
    """合法组合放行、非法组合降级 —— 强制器的输入输出形状穷举。"""
    from app.schemas.data_fabric_schema import QueryResult

    def _res(**kw):
        return QueryResult(dataset_id="d", **kw)

    # 非法组合：has_more=True ∧ next_cursor=None → 降级
    out = enforce_cursor_page_invariant(_res(has_more=True, next_cursor=None))
    assert out.has_more is False and out.truncated is True
    assert out.truncation_reason == CURSOR_UNAVAILABLE
    assert out.metadata["cursor_disclosure"]["downgraded"] is True

    # 非法组合（空串游标同样视作缺失）
    out2 = enforce_cursor_page_invariant(_res(has_more=True, next_cursor=""))
    assert out2.has_more is False and out2.truncation_reason == CURSOR_UNAVAILABLE

    # 合法组合放行（不触碰字段）
    ok1 = _res(has_more=True, next_cursor="c1", truncated=True)
    assert enforce_cursor_page_invariant(ok1) is ok1
    ok2 = _res(has_more=False, next_cursor=None)
    assert enforce_cursor_page_invariant(ok2) is ok2
    ok3 = _res(has_more=False, next_cursor="stale")
    assert enforce_cursor_page_invariant(ok3) is ok3 and ok3.truncation_reason is None


def test_offset_paging_not_downgraded(tmp_path):
    """offset 分页查询不套不变量：has_more=True ∧ next_cursor=None 原样保留。"""
    adapter, ds = _drv_local_geojson(tmp_path)
    spec = QuerySpec(limit=PAGE, offset=0)  # 无 page_kind=cursor
    raw = adapter.query(ds, spec)
    out = apply_cursor_page_invariant(raw, spec)
    assert out.has_more is True and out.next_cursor is None
    assert out.truncation_reason is None
    assert "cursor_disclosure" not in (out.metadata or {})


def test_is_cursor_paged_detection():
    assert is_cursor_paged(QuerySpec(limit=2, page_kind="cursor")) is True
    assert is_cursor_paged(QuerySpec(limit=2, cursor="tok")) is True
    assert is_cursor_paged(QuerySpec(limit=2, offset=2)) is False
    assert is_cursor_paged(None) is False


# ── manager 级接线（查询漏斗同一强制点）────────────────────────────────────


def test_manager_async_applies_invariant(tmp_path, monkeypatch):
    """query_catalog_item_async 漏斗：local_file 的 cursor 查询被降级披露。"""
    from app.services.data_fabric import manager as df_manager

    adapter, ds_name = _drv_local_geojson(tmp_path)
    monkeypatch.setattr(
        df_manager, "_execute_remote_query",
        lambda a, sid, name, spec: a.query(name, spec))
    monkeypatch.setattr(
        df_manager.DataFabricManager, "_governed_adapter",
        classmethod(lambda cls, model: adapter))

    class _Item:
        id = "inv"
        name = ds_name
        data_source = None
        source_id = "s1"

    class _Q:
        def filter(self, *a, **k):
            return self

        def first(self):
            return _Item()

    class _DB:
        def query(self, *_a, **_k):
            return _Q()

    result = asyncio.run(
        df_manager.DataFabricManager.query_catalog_item_async(_DB(), "inv", _cursor_spec())
    )
    _assert_invariant(result)
    assert result.has_more is False
    assert result.truncation_reason == CURSOR_UNAVAILABLE
    assert result.truncated is True


def test_manager_async_cursor_adapter_passthrough(tmp_path, monkeypatch):
    """游标能力适配器经 manager 漏斗：游标与续页语义原样保留。"""
    from app.services.data_fabric import manager as df_manager

    adapter, ds_name = _drv_stac()
    monkeypatch.setattr(
        df_manager, "_execute_remote_query",
        lambda a, sid, name, spec: a.query(name, spec))
    monkeypatch.setattr(
        df_manager.DataFabricManager, "_governed_adapter",
        classmethod(lambda cls, model: adapter))

    class _Item:
        id = "inv"
        name = ds_name
        data_source = None
        source_id = "s1"

    class _Q:
        def filter(self, *a, **k):
            return self

        def first(self):
            return _Item()

    class _DB:
        def query(self, *_a, **_k):
            return _Q()

    result = asyncio.run(
        df_manager.DataFabricManager.query_catalog_item_async(_DB(), "inv", _cursor_spec())
    )
    _assert_invariant(result)
    assert result.has_more is True
    assert result.next_cursor
    assert result.truncation_reason is None


# ── 工具面（query_dataset）接线（review P1-1 回归）────────────────────────


def test_tool_face_cursor_query_downgrades(tmp_path):
    """query_dataset 工具的 cursor 查询序列与 manager 漏斗同口径。

    工具面代码路径（data_fabric_tools.py query_dataset cursor 分支）：
    ``execute_query(adapter, ds, spec)`` → ``apply_cursor_page_invariant``。
    本回归钉该组合语义：offset 适配器在 cursor 查询上诚实降级披露。
    execute_query 的熔断门对本地适配器是直通（真实 registry，健康熔断）。
    """
    from app.schemas.data_fabric_schema import QuerySpec
    from app.services.data_fabric import materialization_service as ms
    from app.services.data_fabric.query.cursor_contract import apply_cursor_page_invariant

    adapter, ds = _drv_local_geojson(tmp_path)
    spec = QuerySpec(limit=PAGE, page_kind="cursor")
    raw = ms.materialization_service.execute_query(adapter, ds, spec)
    result = apply_cursor_page_invariant(raw, spec)
    _assert_invariant(result)
    assert result.has_more is False
    assert result.truncation_reason == CURSOR_UNAVAILABLE
    assert result.truncated is True
    assert result.returned_count == PAGE


def test_tool_face_offset_query_not_downgraded(tmp_path):
    """工具面无 cursor 的查询（offset 语义）不套不变量 —— 合法组合保留。"""
    from app.schemas.data_fabric_schema import QuerySpec
    from app.services.data_fabric import materialization_service as ms
    from app.services.data_fabric.query.cursor_contract import apply_cursor_page_invariant

    adapter, ds = _drv_local_geojson(tmp_path)
    spec = QuerySpec(limit=PAGE, offset=0)
    raw = ms.materialization_service.execute_query(adapter, ds, spec)
    result = apply_cursor_page_invariant(raw, spec)
    assert result.has_more is True and result.next_cursor is None
    assert result.truncation_reason is None
