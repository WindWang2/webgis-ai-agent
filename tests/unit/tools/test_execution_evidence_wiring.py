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
