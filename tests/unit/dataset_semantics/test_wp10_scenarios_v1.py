"""WP10 场景矩阵（GOAL-20261201-02 WP12 验收锚点）。

独立 oracle：密度/人均期望值全部手算（2 km × 2 km 分区、8 所学校、
人口 20000），不经被测实现推导。场景编号对应 goal WP10 列表：
1) 成都式多源计数/每 km²/每万人；2) CRS84 vs EPSG:4326 等价与未知拒绝；
4) 反经线 bbox 诚实化；7) 并发写/旧预览冲突（冲突在 WP-C 测试，
本文件覆盖 store 并发回归）。
"""
from __future__ import annotations

import asyncio

import pytest


def _utm_frames():
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point, Polygon

    zones = gpd.GeoDataFrame(
        {"zone": ["A"]},
        geometry=[Polygon([(500000, 3390000), (502000, 3390000),
                           (502000, 3392000), (500000, 3392000)])],
        crs="EPSG:32648",
    )
    pts = [(500200 + i * 100, 3390500 + (i % 2) * 300) for i in range(8)]
    schools = gpd.GeoDataFrame(
        {"name": [f"s{i}" for i in range(8)]},
        geometry=[Point(x, y) for x, y in pts],
        crs="EPSG:32648",
    )
    return zones, schools


class TestScenario1DensityDualOracle:
    """场景 1：计数 / 每 km² / 每万人 —— 手算 oracle。"""

    def test_per_km2_hand_computed(self):
        from app.lib.geo_analysis.aggregation import aggregate_with_denominator

        zones, schools = _utm_frames()
        out, evidence = aggregate_with_denominator(
            schools, zones, denominator_kind="area")
        assert evidence["denominator_kind"] == "area"
        assert out["numerator"].iloc[0] == 8
        # 分区 2000m × 2000m = 4,000,000 m²（手算）；8 所 → 2 所/km²。
        area_m2 = float(out["denominator"].iloc[0])
        assert area_m2 == pytest.approx(4_000_000.0, rel=1e-9)
        rate_per_km2 = float(out["rate"].iloc[0]) * 1e6
        assert rate_per_km2 == pytest.approx(2.0, rel=1e-9)

    def test_per_10k_population_hand_computed(self):
        from app.lib.geo_analysis.aggregation import aggregate_with_denominator

        zones, schools = _utm_frames()
        zones = zones.copy()
        zones["population"] = [20000]
        out, evidence = aggregate_with_denominator(
            schools, zones, denominator="population",
            denominator_kind="field")
        assert evidence["denominator_kind"] == "field"
        rate_per_10k = float(out["rate"].iloc[0]) * 1e4
        # 8 / 20000 × 10000 = 4 所/万人（手算）。
        assert rate_per_10k == pytest.approx(4.0, rel=1e-9)

    def test_missing_population_never_fabricates_density(self):
        from app.lib.gis.scientific_errors import MissingRequiredField
        from app.lib.geo_analysis.aggregation import aggregate_with_denominator

        zones, schools = _utm_frames()  # 无 population 列
        with pytest.raises(MissingRequiredField):
            aggregate_with_denominator(
                schools, zones, denominator="population",
                denominator_kind="field")

    def test_count_denominator_is_ratio_not_rate(self):
        from app.lib.geo_analysis.aggregation import aggregate_with_denominator

        zones, schools = _utm_frames()
        out, evidence = aggregate_with_denominator(
            schools, zones, denominator_kind="count")
        # count 分母是每分区要素数 → 恒为 1（或空分区 0），必须标 ratio。
        assert "ratio" in str(evidence.get("rate_unit", "")).lower()


class TestScenario2CrsEquivalence:
    """场景 2：CRS84/EPSG:4326 载体等价 + 未知 CRS 不 pass。"""

    def test_crs84_and_4326_equivalent_under_always_xy(self):
        from app.services.coordinate_operations.crs_contract import describe_crs
        from app.services.dataset_semantics.preflight import preflight_multi_dataset
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        d1 = describe_crs("OGC:CRS84")
        d2 = describe_crs("EPSG:4326")
        assert d1["carrier_convention"] == d2["carrier_convention"]
        assert d1["axis_official"][0]["unit_name"] == "degree"

        def desc(key, crs):
            return derive_descriptor(DatasetProfile(
                source="ref_descriptor", feature_count=2,
                geometry_types=["Point"], crs=crs,
                fields={"name": "string"}, fields_status="explicit",
                bbox=[104.0, 30.6, 104.1, 30.7]),
                dataset_key=key,
                features=[{"geometry": {"type": "Point",
                                        "coordinates": [104.0, 30.6]},
                           "properties": {"name": "a"}}])

        report = preflight_multi_dataset(
            {"a": desc("ref:a", "OGC:CRS84"), "b": desc("ref:b", "EPSG:4326")})
        assert report.verdict == "compatible"
        assert not any(g.code == "PREFLIGHT_CRS_MISMATCH" for g in report.gaps)

    def test_unknown_crs_is_not_pass(self):
        from app.services.dataset_semantics.preflight import (
            CODE_CRS_UNKNOWN,
            preflight_multi_dataset,
        )
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        d = derive_descriptor(DatasetProfile(
            source="ref_descriptor", feature_count=1,
            geometry_types=["Point"], crs="", fields={"name": "string"},
            fields_status="explicit"),
            dataset_key="ref:x",
            features=[{"geometry": {"type": "Point",
                                    "coordinates": [104.0, 30.6]},
                       "properties": {"name": "a"}}])
        report = preflight_multi_dataset({"a": d})
        assert any(g.code == CODE_CRS_UNKNOWN for g in report.gaps)
        assert report.verdict != "compatible"


class TestScenario4AntimeridianHonesty:
    """场景 4：反经线 bbox 不得伪报 disjoint（降级 unknown）。"""

    def _desc(self, key, bbox):
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        return derive_descriptor(DatasetProfile(
            source="ref_descriptor", feature_count=1,
            geometry_types=["Point"], crs="EPSG:4326",
            fields={"name": "string"}, fields_status="explicit", bbox=bbox),
            dataset_key=key,
            features=[{"geometry": {"type": "Point",
                                    "coordinates": [bbox[0], bbox[1]]},
                       "properties": {"name": "a"}}])

    def test_antimeridian_pair_is_unverifiable_not_disjoint(self):
        from app.services.dataset_semantics.preflight import (
            CODE_SPATIAL_DISJOINT,
            preflight_multi_dataset,
        )

        a = self._desc("ref:a", [179.5, -1.0, 180.0, 1.0])
        b = self._desc("ref:b", [-180.0, -1.0, -179.5, 1.0])
        report = preflight_multi_dataset({"a": a, "b": b})
        assert not any(g.code == CODE_SPATIAL_DISJOINT for g in report.gaps)
        spatial = next(c for c in report.checks
                       if c["check"] == "spatial_overlap")
        assert spatial["result"] == "unknown"
        assert report.verdict == "unknown"

    def test_ordinary_disjoint_still_fails(self):
        from app.services.dataset_semantics.preflight import (
            CODE_SPATIAL_DISJOINT,
            preflight_multi_dataset,
        )

        a = self._desc("ref:a", [104.0, 30.6, 104.1, 30.7])
        b = self._desc("ref:b", [116.0, 39.5, 116.8, 40.2])
        report = preflight_multi_dataset({"a": a, "b": b})
        assert any(g.code == CODE_SPATIAL_DISJOINT for g in report.gaps)
        assert report.verdict == "gaps"


class TestScenario7StoreConcurrency:
    """场景 7：并发 descriptor 写 → 无损坏、有界版本、幂等。"""

    def _desc(self, key, count):
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        return derive_descriptor(DatasetProfile(
            source="ref_descriptor", feature_count=count,
            geometry_types=["Point"], crs="EPSG:4326",
            fields={"name": "string"}, fields_status="explicit",
            bbox=[104.0, 30.6, 104.3, 30.7]),
            dataset_key=key,
            features=[{"geometry": {"type": "Point",
                                    "coordinates": [104.0, 30.6]},
                       "properties": {"name": f"p{i}"}}
                      for i in range(count)])

    @pytest.mark.asyncio
    async def test_concurrent_puts_do_not_corrupt(self, tmp_path):
        from app.services.dataset_semantics.store import DatasetSemanticStore

        store = DatasetSemanticStore(base_dir=tmp_path)
        key = "ref:concurrent"
        d1 = self._desc(key, 2)
        d2 = self._desc(key, 5)
        r1, r2 = await asyncio.gather(
            store.put("sess-c", key, d1),
            store.put("sess-c", key, d2))
        assert r1.ok and r2.ok
        rec = await store.get("sess-c", key)
        assert rec.ok
        assert rec.descriptor.descriptor_fingerprint in (
            d1.descriptor_fingerprint, d2.descriptor_fingerprint)
        versions = await store.list_versions("sess-c", key)
        assert len(versions) <= 8

    @pytest.mark.asyncio
    async def test_same_fingerprint_concurrent_put_idempotent(self, tmp_path):
        from app.services.dataset_semantics.store import DatasetSemanticStore

        store = DatasetSemanticStore(base_dir=tmp_path)
        key = "ref:idem"
        d = self._desc(key, 3)
        results = await asyncio.gather(*[
            store.put("sess-i", key, d) for _ in range(4)])
        assert all(r.ok for r in results)
        versions = await store.list_versions("sess-i", key)
        assert len(versions) == 1


class TestScenario2CrsUrnForms:
    """URN 形式的 EPSG/OGC 标识与短名等价（归一不丢 authority）。"""

    def test_urn_epsg_form_normalizes_to_epsg_class(self):
        from app.services.dataset_semantics.preflight import _crs_class

        assert _crs_class("urn:ogc:def:crs:EPSG::4326") == _crs_class("EPSG:4326")
        assert _crs_class("urn:ogc:def:crs:OGC:1.3:CRS84") == _crs_class(
            "OGC:CRS84")
        assert _crs_class("urn:ogc:def:crs:OGC::CRS84") == _crs_class("CRS84")


class TestScenario4Rfc7946CrossedBbox:
    """R1 修复：RFC 7946 倒置 bbox（west>east）不得伪报 disjoint。"""

    def _desc(self, key, bbox):
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        return derive_descriptor(DatasetProfile(
            source="ref_descriptor", feature_count=1,
            geometry_types=["Point"], crs="EPSG:4326",
            fields={"name": "string"}, fields_status="explicit", bbox=bbox),
            dataset_key=key,
            features=[{"geometry": {"type": "Point",
                                    "coordinates": [bbox[0], bbox[1]]},
                       "properties": {"name": "a"}}])

    def test_crossed_bbox_is_unverifiable(self):
        from app.services.dataset_semantics.preflight import (
            CODE_SPATIAL_DISJOINT,
            preflight_multi_dataset,
        )

        a = self._desc("ref:a", [170.0, -10.0, -170.0, 10.0])  # 跨反经线
        b = self._desc("ref:b", [175.0, -5.0, 179.0, 5.0])
        report = preflight_multi_dataset({"a": a, "b": b})
        assert not any(g.code == CODE_SPATIAL_DISJOINT for g in report.gaps)
        spatial = next(c for c in report.checks
                       if c["check"] == "spatial_overlap")
        assert spatial["result"] == "unknown"

    def test_crossed_vs_plain_still_unverifiable(self):
        from app.services.dataset_semantics.preflight import _bbox_overlap

        assert _bbox_overlap([170, -10, -170, 10], [0, 0, 1, 1]) is None
        # 正常 bbox 的判定不受影响。
        assert _bbox_overlap([0, 0, 1, 1], [2, 2, 3, 3]) is False
        assert _bbox_overlap([0, 0, 1, 1], [0.5, 0.5, 2, 2]) is True


class TestScenarioUnitFieldSemantics:
    """R1 回归：分类/序数字段同名不产假单位缺口；数值单位冲突仍检出。"""

    def _desc(self, key, fields, *, unit_overrides=None):
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor

        feats = [
            {"geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
             "properties": {name: (f"v{i}" if dtype == "string" else i)
                            for name, dtype in fields.items()}}
            for i in range(3)
        ]
        return derive_descriptor(
            DatasetProfile(
                source="ref_descriptor", feature_count=3,
                geometry_types=["Point"], crs="EPSG:4326",
                fields=fields,
                numeric_fields=[n for n, t in fields.items()
                                if t == "number"],
                fields_status="explicit"),
            dataset_key=key, features=feats,
            unit_overrides=unit_overrides)

    def test_same_named_categorical_fields_no_false_unit_gap(self):
        from app.services.dataset_semantics.preflight import (
            CODE_UNIT_UNVERIFIED,
            preflight_multi_dataset,
        )

        a = self._desc("ref:a", {"name": "string", "type": "string"})
        b = self._desc("ref:b", {"name": "string", "type": "string"})
        report = preflight_multi_dataset({"a": a, "b": b})
        assert not any(g.code == CODE_UNIT_UNVERIFIED for g in report.gaps)
        unit_check = next(c for c in report.checks
                          if c["check"] == "unit_consistency")
        assert unit_check["result"] == "pass"

    def test_numeric_unit_conflict_still_detected(self):
        from app.services.dataset_semantics.preflight import (
            CODE_UNIT_CONFLICT,
            preflight_multi_dataset,
        )

        a = self._desc("ref:a", {"长度": "number"},
                       unit_overrides={"长度": "meters"})
        b = self._desc("ref:b", {"长度": "number"},
                       unit_overrides={"长度": "feet"})
        report = preflight_multi_dataset({"a": a, "b": b})
        assert any(g.code == CODE_UNIT_CONFLICT for g in report.gaps)


class TestScenario4TaskScopeCrossedBbox:
    """R2 修复：任务范围判据遇倒置 bbox 不伪报 mismatch。"""

    def test_crossed_dataset_bbox_is_unverifiable_scope(self):
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.services.dataset_semantics import derive_descriptor
        from app.services.dataset_semantics.preflight import (
            CODE_SCOPE_MISMATCH,
            CODE_SCOPE_UNVERIFIABLE,
            preflight_multi_dataset,
        )

        d = derive_descriptor(DatasetProfile(
            source="ref_descriptor", feature_count=1,
            geometry_types=["Point"], crs="EPSG:4326",
            fields={"name": "string"}, fields_status="explicit",
            bbox=[170.0, -10.0, -170.0, 10.0]),
            dataset_key="ref:am",
            features=[{"geometry": {"type": "Point",
                                    "coordinates": [170.0, -10.0]},
                       "properties": {"name": "a"}}])
        report = preflight_multi_dataset(
            {"a": d}, task_scope={"place": "x", "bbox": [0, 0, 10, 10]})
        codes = [g.code for g in report.gaps]
        assert CODE_SCOPE_MISMATCH not in codes
        assert CODE_SCOPE_UNVERIFIABLE in codes
