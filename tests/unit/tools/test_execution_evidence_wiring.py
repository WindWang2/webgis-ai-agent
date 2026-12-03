"""WP04/WP03 执行面证据接线测试（GOAL-20261201-02）。

- temporal_change：跨快照量纲溯源（percent vs fraction 标尺漂移 →
  kind_changed；无单位证据 → unverified 不虚构可比）；
- overlay_analysis：与 spatial_join 同款双层 preflight（未声明投影样
  坐标 blocked；正常 WGS84 → spatial_semantics 证据块）；
- zonal_stats：栅格侧有界元数据（crs/分辨率/nodata/对齐关系 + 面积
  加权披露）。
"""
from __future__ import annotations

import pytest

from app.tools._spatial_semantics_helpers import bounded_raster_side_facts as _bounded_raster_side_facts
from app.tools.temporal_tools import _temporal_semantics_evidence


def _fc(props: dict, n: int = 5):
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [104.0 + i * 1e-3, 30.6]},
             "properties": dict(props)}
            for i in range(n)
        ],
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
    }


class TestTemporalSemanticsEvidence:
    def test_scale_drift_is_suspect_not_silent(self):
        # 万人 vs 人：中位数差 10000× → scale_suspect（启发式披露）。
        t1 = _fc({"population": 12.5})   # 万人
        t2 = _fc({"population": 125000})  # 人
        ev = _temporal_semantics_evidence(t1, t2, ["population"])
        entry = ev["fields"][0]
        assert entry["verdict"] == "scale_suspect"
        assert entry["scale_factor"] == pytest.approx(10000.0)
        assert ev["comparable"] is False
        assert ev["changed_fields"] == ["population"]
        assert "疑似单位口径漂移" in entry["note"]

    def test_unknown_units_are_unverified_not_comparable(self):
        # 无量纲证据：不得宣称 comparable。
        t1 = _fc({"val": 10})
        t2 = _fc({"val": 20})
        ev = _temporal_semantics_evidence(t1, t2, ["val"])
        assert ev["fields"][0]["verdict"] == "unverified"
        assert ev["comparable"] is False

    def test_missing_field_detected(self):
        ev = _temporal_semantics_evidence(
            _fc({"population": 100}), _fc({"other": 1}), ["population"])
        assert ev["fields"][0]["verdict"] == "field_missing"

    def test_consistent_requires_positive_unit_evidence(self):
        # 字段名带单位 hint（area_m2 两侧同名同值域）→ consistent。
        t1 = _fc({"area_m2": 100})
        t2 = _fc({"area_m2": 120})
        ev = _temporal_semantics_evidence(t1, t2, ["area_m2"])
        assert ev["fields"][0]["verdict"] == "consistent"
        assert ev["comparable"] is True

    def test_no_metric_fields_returns_none(self):
        assert _temporal_semantics_evidence(_fc({}), _fc({}), []) is None

    def test_evidence_is_bounded(self):
        fields = [f"f{i}" for i in range(20)]
        ev = _temporal_semantics_evidence(_fc({f: 1 for f in fields}),
                                          _fc({f: 2 for f in fields}), fields)
        assert len(ev["fields"]) <= 8


class TestOverlayPreflightWiring:
    @pytest.fixture
    def registry(self):
        from app.tools.registry import ToolRegistry
        from app.tools import init_tools

        r = ToolRegistry()
        init_tools(r)
        return r

    @pytest.mark.asyncio
    async def test_undeclared_projected_coords_typed_rejected(self, registry):
        # 投影样量级坐标但无 CRS 声明 → typed 拒绝（SSC 稳定码），
        # 绝不默认 4326（与 spatial_join 同款纪律；registry 折叠为
        # VALIDATION_ERROR 响应而非 raise）。
        projected = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"id": 1},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     [500000, 3000000], [500100, 3000000],
                     [500100, 3000100], [500000, 3000000]]]}}
            ],
        }
        wgs = _fc({"id": 1})
        out = await registry.dispatch(
            "overlay_analysis",
            {"layer_a": projected, "layer_b": wgs, "how": "intersection"})
        assert out.get("success") is False
        assert "SSC_CRS_UNDECLARED_NON_DEGREE" in str(out.get("message"))

    @pytest.mark.asyncio
    async def test_wgs84_overlay_carries_semantics_evidence(self, registry):
        a = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"id": 1},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     [104.0, 30.6], [104.2, 30.6],
                     [104.2, 30.8], [104.0, 30.6]]]}}
            ],
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        }
        b = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"id": 2},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     [104.1, 30.65], [104.3, 30.65],
                     [104.3, 30.85], [104.1, 30.65]]]}}
            ],
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        }
        out = await registry.dispatch(
            "overlay_analysis", {"layer_a": a, "layer_b": b,
                                 "how": "intersection"})
        assert out.get("success") is True, out
        ev = out.get("spatial_semantics")
        assert isinstance(ev, dict)
        assert ev.get("source_crs") == "EPSG:4326"
        assert ev.get("crs_source") == "declared"


class TestZonalRasterSideFacts:
    def _write_tif(self, path, crs="EPSG:4326"):
        rasterio = pytest.importorskip("rasterio")
        from rasterio.transform import from_origin

        import numpy as np

        with rasterio.open(
            path, "w", driver="GTiff", height=10, width=10, count=1,
            dtype="float32", crs=crs,
            transform=from_origin(104.0, 30.7, 0.01, 0.01),
        ) as ds:
            ds.write(np.ones((10, 10), dtype="float32"), 1)
            ds.nodata = -9999.0
        return str(path)

    def test_metadata_disclosure_same_crs(self, tmp_path):
        path = self._write_tif(tmp_path / "r.tif")
        zones = _fc({"id": 1})
        facts = _bounded_raster_side_facts(path, zones)
        assert facts["crs"].startswith("EPSG:4326")
        assert facts["resolution"] == [0.01, 0.01]
        assert facts["nodata"] == -9999.0
        assert facts["band_count"] == 1
        assert facts["zones_crs_relation"] == "same"
        assert "not_area_weighted" in facts["area_weighting"]
        assert facts["evidence_tier"] == "metadata"

    def test_metadata_disclosure_different_crs(self, tmp_path):
        path = self._write_tif(tmp_path / "r3857.tif", crs="EPSG:3857")
        facts = _bounded_raster_side_facts(path, _fc({"id": 1}))
        assert facts["zones_crs_relation"] == "different"
        assert facts["note"]

    def test_unreadable_raster_is_honest_error(self, tmp_path):
        facts = _bounded_raster_side_facts(str(tmp_path / "nope.tif"), {})
        assert "error" in facts


class TestBufferFootUnitsOracle:
    """WP10 场景 3：ft/ft_us 缓冲半径 → 独立测地 oracle（pyproj Geod）。"""

    @pytest.fixture
    def registry(self):
        from app.tools.registry import ToolRegistry
        from app.tools.spatial import register_spatial_tools

        r = ToolRegistry()
        register_spatial_tools(r)
        return r

    def _point_fc(self):
        return {
            "type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
            "features": [{"type": "Feature",
                          "geometry": {"type": "Point",
                                       "coordinates": [0.001, 0.001]},
                          "properties": {}}],
        }

    def _max_radius_m(self, out: dict, center=(0.001, 0.001)) -> float:
        from pyproj import Geod

        geod = Geod(ellps="WGS84")
        geom = out["data"]["features"][0]["geometry"]
        ring = geom["coordinates"][0] if geom["type"] == "Polygon" else \
            geom["coordinates"][0][0]
        dists = [geod.inv(center[0], center[1], pt[0], pt[1])[2]
                 for pt in ring]
        return max(dists)

    @pytest.mark.asyncio
    async def test_buffer_1000_ft_geodesic_radius(self, registry):
        out = await registry.dispatch(
            "buffer_analysis",
            {"geojson": self._point_fc(), "distance": 1000, "unit": "ft"})
        assert out.get("success") is True, out
        # 1000 ft = 304.8 m 精确；UTM 投影往返 + 顶点采样容差 1%。
        radius = self._max_radius_m(out)
        assert radius == pytest.approx(304.8, rel=0.01)
        assert out["spatial_semantics"]["working_crs"]

    @pytest.mark.asyncio
    async def test_buffer_1000_ft_us_geodesic_radius(self, registry):
        out = await registry.dispatch(
            "buffer_analysis",
            {"geojson": self._point_fc(), "distance": 1000, "unit": "ft_us"})
        assert out.get("success") is True, out
        # 1000 US survey ft = 1000×1200/3937 = 304.8006096... m（手算）。
        expected = 1000 * 1200 / 3937
        radius = self._max_radius_m(out)
        assert radius == pytest.approx(expected, rel=0.01)
        # 与 1000 国际英尺结果可区分（差 ~0.6 mm 级别在 1% 容差内不可辨 ——
        # 这里只断言两单位都被接受且量值正确，区分性由 unit_authority 单测锁定）。

    @pytest.mark.asyncio
    async def test_buffer_rejects_unknown_unit(self, registry):
        out = await registry.dispatch(
            "buffer_analysis",
            {"geojson": self._point_fc(), "distance": 100, "unit": "yard"})
        assert out.get("success") is False
