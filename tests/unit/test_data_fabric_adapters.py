"""
Unit Tests for All 10 Data Fabric Adapters Interface Contracts
(PostGIS, OGC API Features, WFS, WMS/WMTS, ArcGIS REST, STAC, GeoParquet, FlatGeobuf, PMTiles, S3)
"""
import os

import pytest

from app.schemas.data_fabric_schema import ConnectionProfile
from app.services.data_fabric.adapters import (
    PostGISAdapter,
    OGCApiFeaturesAdapter,
    WFSAdapter,
    WMSWMTSAdapter,
    ArcGISRESTAdapter,
    STACAdapter,
    GeoParquetAdapter,
    FlatGeobufAdapter,
    PMTilesAdapter,
    S3ObjectStorageSeam,
)


@pytest.mark.real_services
def test_postgis_adapter_interface():
    # #1603：本用例需要真实 PostGIS。#1734 之后 Backend Tests 与 nightly
    # order-randomization 腿都不再提供 PostGIS service（真实 PG 覆盖归
    # db-migrations / real-services-smoke 两个专属 lane），未打标记时该测
    # 试在两腿必红（SourceUnreachableError: Connection refused，
    # localhost:5432 无服务）。按 #661 契约改由 real-services-smoke lane
    # 拥有：只有显式 REAL_SERVICES=1 才武装（ambient DATABASE_URL 不算数），
    # 否则诚实 self-skip —— 既不把"连不上"伪装成"通过"，也不让缺服务的
    # lane 永久红。
    if os.environ.get("REAL_SERVICES") != "1":
        pytest.skip(
            "real-services lane: 未显式启用（需 REAL_SERVICES=1；"
            "ambient DATABASE_URL 不算数）"
        )
    dsn = os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/postgres")
    if not dsn.startswith(("postgresql://", "postgresql+")):
        pytest.skip("real-services lane: DATABASE_URL 未指向 Postgres")
    # ConnectionProfile 会把 DSN 解析进结构化字段（审计 C2 配套）——
    # describe 若连接失败将诚实抛 SourceUnreachableError，不再伪造 descriptor。
    # allow_private=True：real-services lane 的目标是 runner 本机 service
    # container（localhost:5432），是可信私网测试目标；默认 False 的 SSRF
    # 生产策略不变（tests/unit/test_data_fabric_security*.py 的
    # 「默认拒绝 + allow_private 不放过云元数据」用例原样守护）。data fabric
    # 无 env 级放行开关（allow_private 是 per-profile 字段，schema 默认
    # False），故在测试单点显式放行，而非改 workflow env 或全局策略。
    profile = ConnectionProfile(
        source_type="postgis",
        endpoint_url=dsn,
        name="test_postgis",
        allow_private=True,
    )
    adapter = PostGISAdapter(profile)
    assert isinstance(adapter.capabilities(), list)
    desc = adapter.describe("public.cities")
    assert desc.id == "public.cities"
    # More checkouts than maxconn=10: real psycopg2 connections reject custom
    # attributes, and every checkout must be returned rather than leaking slots.
    for _ in range(12):
        assert adapter.probe() is True


def test_ogc_api_adapter_interface():
    profile = ConnectionProfile(
        source_type="ogc_api",
        endpoint_url="https://93.184.216.34/ogc",
        name="test_ogc",
    )
    adapter = OGCApiFeaturesAdapter(profile)
    assert isinstance(adapter.capabilities(), list)


def test_wfs_adapter_interface():
    profile = ConnectionProfile(
        source_type="wfs",
        endpoint_url="https://93.184.216.34/wfs",
        name="test_wfs",
    )
    adapter = WFSAdapter(profile)
    assert isinstance(adapter.capabilities(), list)


def test_wms_wmts_adapter_interface():
    profile = ConnectionProfile(
        source_type="wms",
        endpoint_url="https://93.184.216.34/wms",
        name="test_wms",
    )
    adapter = WMSWMTSAdapter(profile)
    assert isinstance(adapter.capabilities(), list)


def test_arcgis_adapter_interface():
    profile = ConnectionProfile(
        source_type="arcgis",
        endpoint_url="https://93.184.216.34/FeatureServer/0",
        name="test_arcgis",
    )
    adapter = ArcGISRESTAdapter(profile)
    assert isinstance(adapter.capabilities(), list)


def test_stac_adapter_interface():
    profile = ConnectionProfile(
        source_type="stac",
        endpoint_url="https://earth-search.aws.element84.com/v1",
        name="test_stac",
    )
    adapter = STACAdapter(profile)
    assert isinstance(adapter.capabilities(), list)


def test_geoparquet_adapter_interface():
    # Demo mode (no endpoint): probe is reachable; describe returns the
    # synthetic fixture metadata. Configured-but-unreachable is covered in the
    # fault-injection suite (truthful probe()==False), not here (offline).
    profile = ConnectionProfile(
        source_type="geoparquet",
        endpoint_url="",
        name="test_parquet",
    )
    adapter = GeoParquetAdapter(profile)
    assert adapter.probe() is True
    desc = adapter.describe("data.parquet")
    assert desc.geometry_type == "MultiPolygon"


def test_flatgeobuf_adapter_interface():
    # Demo mode (no endpoint): probe is reachable. Real-http probe behavior is
    # exercised offline via FakeFabricAdapter in the fault-injection suite.
    profile = ConnectionProfile(
        source_type="flatgeobuf",
        endpoint_url="",
        name="test_fgb",
    )
    adapter = FlatGeobufAdapter(profile)
    assert adapter.probe() is True


def test_pmtiles_adapter_interface():
    # Demo mode (no endpoint): probe is reachable; describe returns tile type.
    profile = ConnectionProfile(
        source_type="pmtiles",
        endpoint_url="",
        name="test_pmtiles",
    )
    adapter = PMTilesAdapter(profile)
    assert adapter.probe() is True
    desc = adapter.describe("pmtiles_layer")
    assert desc.feature_type == "tile"


def test_s3_storage_seam_interface():
    profile = ConnectionProfile(
        source_type="s3",
        endpoint_url="s3://spatial-bucket/layer.geojson",
        name="test_s3",
    )
    adapter = S3ObjectStorageSeam(profile)
    assert adapter.probe() is True
    health = adapter.health()
    assert health.reachable is True


def test_postgis_release_closes_conn_when_putconn_fails(caplog):
    """DATA-04: if pool.putconn() raises, the connection must be explicitly
    closed (so the pool slot is reclaimed) and the failure logged at WARNING,
    not silently swallowed.

    Previously _release_connection did `except Exception: pass`, leaving the
    connection neither returned to the pool nor deterministically closed, which
    drifts the pool's bookkeeping toward maxconn exhaustion.
    """
    from app.services.data_fabric.adapters import postgis_adapter as pga_mod

    class _FakeConn:
        __slots__ = ("closed", "close_calls")

        def __init__(self):
            self.closed = False
            self.close_calls = 0

        def close(self):
            self.close_calls += 1
            self.closed = True

    class _FakePool:
        def __init__(self, conn):
            self._conn = conn
            self.putconn_calls = 0

        def getconn(self):
            return self._conn

        def putconn(self, conn):
            self.putconn_calls += 1
            raise RuntimeError("pool putconn simulated failure")

    fake_conn = _FakeConn()
    fake_pool = _FakePool(fake_conn)

    profile = ConnectionProfile(
        source_type="postgis",
        endpoint_url="postgresql://user:pass@localhost:5432/gisdb",
        name="test_postgis_pool",
    )
    adapter = PostGISAdapter(profile)

    # Force the adapter onto our fake pool for its (host,port,db,user) key.
    pool_key = pga_mod._pool_key(
        adapter.host, adapter.port or 5432, adapter.database, adapter.username,
        password=adapter.password, options=adapter.options,
    )
    pga_mod._POSTGIS_POOLS[pool_key] = fake_pool
    try:
        acquired = adapter._get_connection()
        assert acquired is fake_conn
        assert not hasattr(acquired, "_is_pooled")

        import logging
        with caplog.at_level(logging.WARNING, logger=pga_mod.logger.name):
            adapter._release_connection(acquired)

        # putconn was attempted and raised; the conn must be explicitly closed.
        assert fake_pool.putconn_calls == 1
        assert fake_conn.close_calls == 1, "conn.close() must reclaim the slot on putconn failure"
        # The failure must be observable (not a silent pass).
        assert any(
            "putconn" in rec.message.lower() and rec.levelno == logging.WARNING
            for rec in caplog.records
        ), "putconn failure must be logged at WARNING"
    finally:
        pga_mod._POSTGIS_POOLS.pop(pool_key, None)


def test_postgis_release_puts_back_on_success():
    """DATA-04 (behavior-preservation): on the happy path the pooled connection
    is returned via putconn and NOT closed."""
    from app.services.data_fabric.adapters import postgis_adapter as pga_mod

    class _FakeConn:
        __slots__ = ("close_calls",)

        def __init__(self):
            self.close_calls = 0

        def close(self):
            self.close_calls += 1

    class _FakePool:
        def __init__(self, conn):
            self._conn = conn
            self.putconn_calls = 0

        def getconn(self):
            return self._conn

        def putconn(self, conn):
            self.putconn_calls += 1

    fake_conn = _FakeConn()
    fake_pool = _FakePool(fake_conn)

    profile = ConnectionProfile(
        source_type="postgis",
        endpoint_url="postgresql://user:pass@localhost:5432/gisdb",
        name="test_postgis_pool_ok",
    )
    adapter = PostGISAdapter(profile)
    pool_key = pga_mod._pool_key(
        adapter.host, adapter.port or 5432, adapter.database, adapter.username,
        password=adapter.password, options=adapter.options,
    )
    pga_mod._POSTGIS_POOLS[pool_key] = fake_pool
    try:
        acquired = adapter._get_connection()
        adapter._release_connection(acquired)
        assert fake_pool.putconn_calls == 1
        assert fake_conn.close_calls == 0, "happy-path pooled conn must not be closed"
    finally:
        pga_mod._POSTGIS_POOLS.pop(pool_key, None)
