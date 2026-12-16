"""ADR-0343 分页契约一致性测试（#2423–#2427 波次）。

五个数据访问适配器（local_file / GeoPackage / WFS / FlatGeobuf / STAC）
用同一组 5 要素夹具跑 **首页 / 中间页 / 末页 / limit=0** 四种情形，
按 ADR-0343 第 2 节的表断言 returned_count / total_matching / has_more /
truncated 四字段取值：

- 未知总数的唯一表示是 ``None``（绝不 0 占位）；
- ``has_more`` 以「以当前 offset/limit 继续翻页还能取到行」为准
  （WFS 用**本地过滤前**的远端窗口；STAC 用 links.next 权威）；
- limit=0 只在 legacy 本地适配器可达（V2 路径被 normalize 钳为默认页），
  语义 = 空页 + 可证 has_more。
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile, QuerySpec
from tests.unit.test_ogc_adapters_753 import FakeResponse, WFS_CAPABILITIES

FEATURE_IDS = ["f1", "f2", "f3", "f4", "f5"]
PAGE = 2


def _five_features():
    return [
        {"type": "Feature", "id": fid,
         "geometry": {"type": "Point", "coordinates": [float(i), 0.0]},
         "properties": {"name": fid}}
        for i, fid in enumerate(FEATURE_IDS)
    ]


def _assert_page(result, *, returned: int, total, has_more: bool, ids=None) -> None:
    """ADR-0343 第 1 节：四字段在单页上的统一断言。"""
    assert result.returned_count == returned == len(result.features), (
        f"returned_count must equal len(features) exactly: "
        f"{result.returned_count} vs {len(result.features)}"
    )
    assert result.total_matching == total, (
        f"total_matching must be the provable total or None (never a 0 "
        f"placeholder): got {result.total_matching!r}, want {total!r}"
    )
    assert result.has_more is has_more
    assert result.truncated is has_more, "truncated == has_more on the five adapters"
    if ids is not None:
        got = [f["properties"]["name"] for f in result.features]
        assert sorted(got) == sorted(ids), f"page rows must be exact: {got} vs {ids}"


# ── 本地夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _local_roots(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_FABRIC_LOCAL_FILE_ROOTS", str(tmp_path))
    return tmp_path


@pytest.fixture
def geojson_adapter(tmp_path):
    path = tmp_path / "contract.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection", "features": _five_features(),
    }), encoding="utf-8")
    from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter

    return LocalFileAdapter(ConnectionProfile(
        source_type="local_file", name="lf", options={"base_dir": str(path)})), "contract"


@pytest.fixture
def geopackage_adapter(tmp_path):
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import Point

    path = tmp_path / "contract.gpkg"
    gdf = gpd.GeoDataFrame(
        pd.DataFrame({"name": FEATURE_IDS}),
        geometry=[Point(float(i), 0.0) for i in range(5)],
        crs="EPSG:4326",
    )
    gdf.to_file(path, driver="GPKG", layer="pts")
    from app.services.data_fabric.adapters.geopackage_adapter import GeoPackageAdapter

    return GeoPackageAdapter(ConnectionProfile(
        source_type="geopackage", name="gp", endpoint=str(path))), "pts"


@pytest.fixture
def flatgeobuf_adapter(tmp_path):
    import geopandas as gpd
    from shapely.geometry import Point

    path = tmp_path / "contract.fgb"
    gdf = gpd.GeoDataFrame(
        {"name": FEATURE_IDS},
        geometry=[Point(float(i), 0.0) for i in range(5)],
        crs="EPSG:4326",
    )
    gdf.to_file(str(path), driver="FlatGeobuf")
    from app.services.data_fabric.adapters.flatgeobuf_adapter import FlatGeobufAdapter

    return FlatGeobufAdapter(ConnectionProfile(
        source_type="flatgeobuf", name="fgb", endpoint=str(path))), "contract"


@pytest.fixture
def sqlite_adapter(tmp_path):
    path = tmp_path / "contract.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (name TEXT)")
    conn.executemany("INSERT INTO t VALUES (?)", [(f,) for f in FEATURE_IDS])
    conn.commit()
    conn.close()
    from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter

    return LocalFileAdapter(ConnectionProfile(
        source_type="local_file", name="sq", options={"base_dir": str(path)})), "contract:t"


# ── 远端 fake（WFS / STAC）────────────────────────────────────────────────


class _WfsSession:
    """按 STARTINDEX/COUNT 切片的 WFS 2.0 GetFeature；numberMatched=5。"""

    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None, **kw):
        self.calls.append({"url": url, "params": dict(params or {})})
        p = params or {}
        if "GetCapabilities" in url or (p.get("REQUEST") == "GetCapabilities"):
            return FakeResponse(content=WFS_CAPABILITIES)
        start = int(p.get("STARTINDEX", 0) or 0)
        count = int(p.get("COUNT") or p.get("MAXFEATURES") or 10)
        rows = _five_features()[start: start + count]
        return FakeResponse(json_data={
            "type": "FeatureCollection",
            "numberMatched": len(FEATURE_IDS),
            "features": rows,
            "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        })


@pytest.fixture
def wfs_adapter():
    from app.services.data_fabric.adapters.wfs_adapter import WFSAdapter

    profile = ConnectionProfile(provider_type="wfs", endpoint="")
    profile.url = "https://wfs.example.com/wfs"
    adapter = WFSAdapter(profile)
    adapter.session = _WfsSession()
    return adapter, "roads"


class _StacSession:
    """POST /search 首页 + links.next(href) 游标链的 STAC fake。"""

    def __init__(self):
        self.calls = []

    def _doc(self, start: int, limit: int) -> dict:
        rows = _five_features()[start: start + limit]
        doc = {
            "type": "FeatureCollection",
            "numberMatched": len(FEATURE_IDS),
            "features": rows,
        }
        if start + limit < len(FEATURE_IDS):
            doc["links"] = [{
                "rel": "next",
                "href": f"https://stac.example.com/search?token={start + limit}",
            }]
        return doc

    def post(self, url, json=None, timeout=None, stream=False, **kw):
        self.calls.append({"url": url, "json": dict(json or {})})
        payload = json or {}
        start = int(payload.get("token") or 0)
        return FakeResponse(json_data=self._doc(start, int(payload.get("limit", 10))))

    def get(self, url, timeout=None, stream=False, **kw):
        self.calls.append({"url": url})
        token = "0"
        if "token=" in url:
            token = url.rsplit("token=", 1)[1].split("&")[0]
        return FakeResponse(json_data=self._doc(int(token), 2))


@pytest.fixture
def stac_adapter():
    from app.services.data_fabric.adapters.stac_adapter import STACAdapter

    profile = ConnectionProfile(provider_type="stac", endpoint="https://stac.example.com")
    adapter = STACAdapter(profile)
    adapter.session = _StacSession()
    return adapter, "contract-collection"


# ── 四情形 × 五适配器 ──────────────────────────────────────────────────────


LOCAL_ADAPTERS = ["geojson_adapter", "geopackage_adapter", "sqlite_adapter"]


@pytest.mark.parametrize("fixture_name", LOCAL_ADAPTERS)
def test_local_adapters_offset_paging_contract(request, fixture_name):
    """首页 / 中间页 / 末页：offset 分页在本地适配器上四字段一致。"""
    adapter, ds = request.getfixturevalue(fixture_name)
    _assert_page(adapter.query(ds, QuerySpec(limit=PAGE, offset=0)),
                 returned=2, total=5, has_more=True, ids=["f1", "f2"])
    _assert_page(adapter.query(ds, QuerySpec(limit=PAGE, offset=PAGE)),
                 returned=2, total=5, has_more=True, ids=["f3", "f4"])
    _assert_page(adapter.query(ds, QuerySpec(limit=PAGE, offset=2 * PAGE)),
                 returned=1, total=5, has_more=False, ids=["f5"])
    # 越过末页：空页 + has_more False（总数仍可证）。
    beyond = adapter.query(ds, QuerySpec(limit=PAGE, offset=5))
    _assert_page(beyond, returned=0, total=5, has_more=False)
    assert beyond.next_cursor is None, "offset 分页绝不伪造游标（ADR-0343 §2）"


@pytest.mark.parametrize("fixture_name", LOCAL_ADAPTERS)
def test_local_adapters_limit_zero_is_empty_page(request, fixture_name):
    """limit=0（legacy 路径可达）= 空页；has_more 按可证总数（ADR-0343 §2）。"""
    adapter, ds = request.getfixturevalue(fixture_name)
    result = adapter.query(ds, QuerySpec(limit=0))
    _assert_page(result, returned=0, total=5, has_more=True)
    assert result.next_cursor is None, "空页也不得带下游标"


def test_local_file_geojson_bbox_filtered_total(tmp_path):
    """bbox 过滤后 total_matching = 过滤后精确计数（可证，绝不 0 占位）。"""
    path = tmp_path / "contract_bbox.geojson"
    path.write_text(json.dumps({
        "type": "FeatureCollection", "features": _five_features(),
    }), encoding="utf-8")
    from app.services.data_fabric.adapters.local_file_adapter import LocalFileAdapter

    adapter = LocalFileAdapter(ConnectionProfile(
        source_type="local_file", name="lf", options={"base_dir": str(path)}))
    result = adapter.query("contract_bbox", QuerySpec(bbox=[-0.5, -0.5, 0.5, 0.5], limit=10))
    _assert_page(result, returned=1, total=1, has_more=False, ids=["f1"])
    outside = adapter.query("contract_bbox", QuerySpec(bbox=[10.0, 10.0, 11.0, 11.0], limit=10))
    assert outside.total_matching == 0 and outside.features == [], (
        "全排除的 bbox 必须是诚实空页（不是 0 占位）")


def test_wfs_offset_paging_contract(wfs_adapter):
    """首页 / 中间页 / 末页：numberMatched=5，STARTINDEX 下推。"""
    adapter, ds = wfs_adapter
    _assert_page(adapter.query(ds, QuerySpec(limit=PAGE, offset=0)),
                 returned=2, total=5, has_more=True, ids=["f1", "f2"])
    _assert_page(adapter.query(ds, QuerySpec(limit=PAGE, offset=PAGE)),
                 returned=2, total=5, has_more=True, ids=["f3", "f4"])
    p3 = adapter.query(ds, QuerySpec(limit=PAGE, offset=2 * PAGE))
    _assert_page(p3, returned=1, total=5, has_more=False, ids=["f5"])
    assert p3.next_cursor is None, "offset 分页末页不带游标"


def test_wfs_limit_zero_normalizes_to_default_page(wfs_adapter):
    """limit=0 在 V2 路径不可达：normalize 钳为默认页（100）→ 全量返回，
    绝不是「空页 + has_more=True」。"""
    adapter, ds = wfs_adapter
    result = adapter.query(ds, QuerySpec(limit=0))
    _assert_page(result, returned=5, total=5, has_more=False)
    assert result.next_cursor is None


def test_flatgeobuf_offset_paging_contract(flatgeobuf_adapter):
    """首页 / 中间页 / 末页：窗口哨兵 +1，精确总数在末页可证。

    FlatGeobuf 经引擎 RTree 读出的行序是索引序（非文件序），按 ADR-0343
    契约断言集合与计数，不钉引擎内部行序。"""
    adapter, ds = flatgeobuf_adapter
    p1 = adapter.query(ds, QuerySpec(limit=PAGE, offset=0))
    _assert_page(p1, returned=2, total=None, has_more=True)
    p2 = adapter.query(ds, QuerySpec(limit=PAGE, offset=PAGE))
    _assert_page(p2, returned=2, total=None, has_more=True)
    p3 = adapter.query(ds, QuerySpec(limit=PAGE, offset=2 * PAGE))
    _assert_page(p3, returned=1, total=5, has_more=False)
    # 页间不相交、并集 = 全部 5 要素。
    ids = (
        {f["properties"]["name"] for f in p1.features}
        | {f["properties"]["name"] for f in p2.features}
        | {f["properties"]["name"] for f in p3.features}
    )
    assert ids == set(FEATURE_IDS)


def test_flatgeobuf_limit_zero_normalizes_to_default_page(flatgeobuf_adapter):
    adapter, ds = flatgeobuf_adapter
    result = adapter.query(ds, QuerySpec(limit=0))
    _assert_page(result, returned=5, total=5, has_more=False)
    assert result.next_cursor is None


def test_stac_cursor_paging_contract(stac_adapter):
    """首页 / 中间页 / 末页：links.next 权威，numberMatched 全程可证。"""
    adapter, ds = stac_adapter
    p1 = adapter.query(ds, QuerySpec(limit=PAGE))
    _assert_page(p1, returned=2, total=5, has_more=True, ids=["f1", "f2"])
    assert p1.next_cursor, "cursor page must carry links.next cursor"

    p2 = adapter.query(ds, QuerySpec(limit=PAGE, cursor=p1.next_cursor))
    _assert_page(p2, returned=2, total=5, has_more=True, ids=["f3", "f4"])

    p3 = adapter.query(ds, QuerySpec(limit=PAGE, cursor=p2.next_cursor))
    _assert_page(p3, returned=1, total=5, has_more=False, ids=["f5"])
    assert p3.next_cursor is None


def test_stac_limit_zero_normalizes_to_default_page(stac_adapter):
    adapter, ds = stac_adapter
    result = adapter.query(ds, QuerySpec(limit=0))
    _assert_page(result, returned=5, total=5, has_more=False)
    assert result.next_cursor is None, "全量页即末页，links.next 必须缺席"
