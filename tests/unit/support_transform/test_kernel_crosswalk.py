"""面→面统计支撑转换内核 conformance 测试（support_transform 数值内核）。

手算 oracle fixture（绑定，不许改数字）——EPSG:32648（成都 UTM 带，投影米制）：

- 源层：
  - S1 = 方块 (0,0)-(1000,1000)，面积 1,000,000；pop=900 households=300；
  - S2 = (1000,0)-(3000,1000) 带洞（洞面积 200），外框 2,000,000 →
    S2 面积 = 1,999,800；pop=1200 households=400 pop_ratio=0.25；
  - S3 = (3000,0)-(3200,1000)，面积 200,000；pop=0 households=0。
- 目标层（真分区，边界接触面积=0 不算重叠）：
  - T1 = (0,0)-(1500,1000)：∩S1=1,000,000，∩S2=500,000；
  - T2 = (1500,0)-(2500,1000)：∩S2=999,800（洞恰在 T1/T2 边界 x=1500
    起始 —— 边界接触不形成面积的断言点）；
  - T3 = (2500,0)-(3300,1000)：∩S2=500,000，∩S3=200,000。

期望（pop，面积权重）：T1=900+600000000/1999800=1200.0300030003…；
T2=1199760000/1999800=599.9399939994…；T3=300.0300030003…；Σ=2100.0。

oracle 数字复核说明（实现与测试同步锁定，不改数字）：
- 任务书给的洞坐标 (1500,400)-(1600,600) 面积是 20,000 而非 200，与全部
  绑定面积数字（S2=1,999,800 / T2∩S2=999,800）矛盾；fixture 取
  (1500,400)-(1600,402)（100×2=200 m²，同样恰从 x=1500 边界起始），
  保住全部绑定 oracle 值；
- 「T2 coverage=1.0」与任务书自己的 ∩S2=999,800（T2 面积 1,000,000）
  矛盾 → coverage 按 covered/target_area 公式 = 0.9998 断言（洞扣除的
  直接证据），其余 oracle 数字全部按绑定值锁定。
"""
from __future__ import annotations

import math

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import GeometryCollection, LineString, Polygon, box, mapping

from app.lib.geo_analysis.support_transform import (
    KERNEL_VERSION,
    SUPPORT_TRANSFORM_SCHEMA_VERSION,
    AllocationResult,
    CrosswalkRow,
    CrosswalkTable,
    SupportTransformError,
    apply_crosswalk,
    build_area_crosswalk,
    extract_source_values,
    transform_extensive_field,
)

CRS = "EPSG:32648"

# ── oracle 常量（绑定，不许改）───────────────────────────────────────────
POP_S2_T1 = 600000000 / 1999800             # 300.0300030003…
POP_S2_T2 = 1199760000 / 1999800            # 599.9399939994…
POP_T1 = 900 + POP_S2_T1                    # 1200.0300030003…
POP_T2 = POP_S2_T2                          # 599.9399939994…
POP_T3 = 600000000 / 1999800                # 300.0300030003…
S2_RESIDUAL_SCENE2 = 1200 - POP_S2_T1 - POP_S2_T2   # 300.0300030003…
S2_AREA = 1999800.0


def _sq(x0: float, y0: float, x1: float, y1: float) -> Polygon:
    return box(x0, y0, x1, y1)


def _s2_with_hole() -> Polygon:
    """S2：外框 (1000,0)-(3000,1000)，洞 200 m²，洞左缘恰在 x=1500 边界。"""
    return _sq(1000, 0, 3000, 1000).difference(_sq(1500, 400, 1600, 402))


def _source_layer() -> gpd.GeoDataFrame:
    rows = [
        {"id": "S1", "pop": 900.0, "households": 300.0, "pop_ratio": 0.75,
         "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "pop": 1200.0, "households": 400.0, "pop_ratio": 0.25,
         "geometry": _s2_with_hole()},
        {"id": "S3", "pop": 0.0, "households": 0.0, "pop_ratio": 0.0,
         "geometry": _sq(3000, 0, 3200, 1000)},
    ]
    return gpd.GeoDataFrame(rows, crs=CRS)


def _target_layer(extra: list[dict] | None = None) -> gpd.GeoDataFrame:
    rows = [
        {"id": "T1", "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "geometry": _sq(1500, 0, 2500, 1000)},
        {"id": "T3", "geometry": _sq(2500, 0, 3300, 1000)},
    ]
    rows.extend(extra or [])
    return gpd.GeoDataFrame(rows, crs=CRS)


def _fc(features: list[dict], crs: str = CRS) -> dict:
    feats = []
    for f in features:
        props = dict(f["properties"])
        props.setdefault("id", f["id"])
        feats.append({"type": "Feature", "id": f["id"],
                      "properties": props, "geometry": mapping(f["geometry"])})
    return {"type": "FeatureCollection", "features": feats,
            "crs": {"type": "name", "properties": {"name": crs}}}


# ══ build_area_crosswalk：oracle 交叉表 ════════════════════════════════════


def test_oracle_crosswalk_rows_and_weights():
    """交叉表行按 (源输入序, target_id 升序)；weight=∩面积/源面积。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    assert isinstance(table, CrosswalkTable)
    assert table.source_ids == ["S1", "S2", "S3"]
    assert table.area_crs == CRS
    assert table.tolerance_m2 == 1e-6
    # S1: 只有 T1；S2: T1/T2/T3（行内 target_id 升序）；S3: 只有 T3
    assert [(r.source_id, r.target_id) for r in table.rows] == [
        ("S1", "T1"),
        ("S2", "T1"), ("S2", "T2"), ("S2", "T3"),
        ("S3", "T3"),
    ]
    by_pair = {(r.source_id, r.target_id): r for r in table.rows}
    assert by_pair[("S1", "T1")].intersection_area_m2 == pytest.approx(1_000_000)
    assert by_pair[("S2", "T1")].intersection_area_m2 == pytest.approx(500_000)
    # 洞恰在 T2 内 → 1,000,000 − 200（oracle 绑定）
    assert by_pair[("S2", "T2")].intersection_area_m2 == pytest.approx(999_800)
    assert by_pair[("S2", "T3")].intersection_area_m2 == pytest.approx(500_000)
    assert by_pair[("S3", "T3")].intersection_area_m2 == pytest.approx(200_000)
    assert table.source_areas_m2["S2"] == pytest.approx(S2_AREA)
    assert table.target_areas_m2["T3"] == pytest.approx(800_000)
    # 权重 = 面积比
    assert by_pair[("S2", "T2")].weight == pytest.approx(999800 / S2_AREA)
    assert isinstance(by_pair[("S1", "T1")], CrosswalkRow)
    # weight_for 查询辅助：缺失对 = 0.0（无面积即无权重）
    assert table.weight_for("S2", "T2") == pytest.approx(999800 / S2_AREA)
    assert table.weight_for("S1", "T3") == 0.0


def test_full_coverage_source_weight_sum_is_one():
    """full-coverage 源的权重和 = 1（fsum 容差 1e-9）；面积账本闭合。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    rows_by_source: dict[str, list[float]] = {}
    for r in table.rows:
        rows_by_source.setdefault(r.source_id, []).append(r.weight)
    for sid, weights in rows_by_source.items():
        assert math.fsum(weights) == pytest.approx(1.0, abs=1e-9), sid
    # 覆盖面积 = 源面积（full coverage fixture）
    assert math.fsum(r.intersection_area_m2 for r in table.rows
                     if r.source_id == "S2") == pytest.approx(S2_AREA)


def test_boundary_touch_is_not_overlap_and_counted_degenerate():
    """边界接触（面积≈0）不算目标重叠，也不形成权重行 —— 丢弃+计数。"""
    # T4 堆在目标行上方：与 T1 共享 y=1000 边（分区接触，面积 0 合法）
    targets = _target_layer(extra=[{"id": "T4", "geometry": _sq(0, 1000, 1500, 2000)}])
    table = build_area_crosswalk(_source_layer(), targets)
    # S1/S2 顶边（y=1000）与 T4 底边接触 → 退化对丢弃且计数，不产生行
    assert ("S1", "T4") not in {(r.source_id, r.target_id) for r in table.rows}
    assert ("S2", "T4") not in {(r.source_id, r.target_id) for r in table.rows}
    assert table.dropped_degenerate_pairs >= 1
    # 主 fixture（无边线接触对）计数为 0
    clean = build_area_crosswalk(_source_layer(), _target_layer())
    assert clean.dropped_degenerate_pairs == 0


def test_fingerprint_is_stable_sha256_of_sorted_id_wkb():
    """fingerprint = sha256(sorted("source:"/​"target:" + id + ":" + wkb))。"""
    s, t = _source_layer(), _target_layer()
    table = build_area_crosswalk(s, t)
    assert len(table.source_fingerprint) == 64
    assert len(table.target_fingerprint) == 64
    # 重算一致
    again = build_area_crosswalk(s, t)
    assert table.source_fingerprint == again.source_fingerprint
    assert table.target_fingerprint == again.target_fingerprint
    # 独立复算（同一公式）
    import hashlib

    payload = "\n".join(sorted(
        f"source:{sid}:{g.wkb_hex}" for sid, g in zip(
            table.source_ids, s.geometry.to_numpy(), strict=True)))
    assert table.source_fingerprint == hashlib.sha256(
        payload.encode("utf-8")).hexdigest()


# ══ apply_crosswalk：oracle 分配 ═══════════════════════════════════════════


def test_oracle_pop_allocation_and_conservation():
    """pop 面积权重分配：T1/T2/T3 手算值 + 守恒恒等式。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    res = apply_crosswalk(table, {"S1": 900.0, "S2": 1200.0, "S3": 0.0})
    assert isinstance(res, AllocationResult)
    assert res.target_values["T1"] == pytest.approx(POP_T1, abs=1e-6)
    assert res.target_values["T2"] == pytest.approx(POP_T2, abs=1e-6)
    assert res.target_values["T3"] == pytest.approx(POP_T3, abs=1e-6)
    assert math.fsum(res.target_values.values()) == pytest.approx(2100.0, abs=1e-6)
    # 源残差全部 ≈0（full coverage）
    for sid in ("S1", "S2", "S3"):
        assert res.source_residual[sid] == pytest.approx(0.0, abs=1e-6)
    assert res.mass_conserving is True
    assert res.conservation_max_abs_error <= 1e-6
    assert res.conservation_rel_error <= 1e-9
    assert res.target_values_rounded is None
    # 恒等式 Σtarget + Σresidual = Σsource（浮点内严格）
    lhs = math.fsum(res.target_values.values()) + math.fsum(res.source_residual.values())
    assert lhs == pytest.approx(2100.0, abs=1e-6)
    # coverage：T1/T2 全覆盖（T2 = 999800/1000000 —— 洞扣除的断言点）
    assert res.target_coverage["T1"] == pytest.approx(1.0)
    assert res.target_coverage["T2"] == pytest.approx(999800 / 1000000)
    assert res.target_coverage["T3"] == pytest.approx(0.875)
    assert res.target_methods["T1"] == "area_weighted"
    assert res.source_methods["S1"] == "area_weighted"


def test_oracle_households_largest_remainder():
    """households largest_remainder：T1=400 T2=200 T3=100，Σ=700。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    res = apply_crosswalk(table, {"S1": 300.0, "S2": 400.0, "S3": 0.0},
                          rounding="largest_remainder")
    rounded = res.target_values_rounded
    assert rounded is not None
    assert rounded == {"T1": 400, "T2": 200, "T3": 100}
    # 逐源总和严格 = 原整数；float 估计仍在 target_values（不冒充观测）
    assert math.fsum(rounded.values()) == 700
    for sid in ("S1", "S2", "S3"):
        assert res.source_residual[sid] == pytest.approx(0.0, abs=1e-6)
    assert res.target_values["T1"] == pytest.approx(400.0100010001, abs=1e-6)


def test_largest_remainder_tie_breaks_by_target_id_ascending():
    """余数并列 → target_id 升序决胜（与输入行序无关）。"""
    sources = gpd.GeoDataFrame(
        [{"id": "S", "v": 1.0, "geometry": _sq(0, 0, 2000, 1000)}], crs=CRS)
    # 输入顺序故意 Tb 在前：并列时仍应归 Ta（升序）
    targets = gpd.GeoDataFrame(
        [{"id": "Tb", "geometry": _sq(1000, 0, 2000, 1000)},
         {"id": "Ta", "geometry": _sq(0, 0, 1000, 1000)}], crs=CRS)
    table = build_area_crosswalk(sources, targets)
    res = apply_crosswalk(table, {"S": 1.0}, rounding="largest_remainder")
    assert res.target_values_rounded == {"Ta": 1, "Tb": 0}


def test_non_integer_value_with_largest_remainder_rejected():
    """largest_remainder 仅允许整数值输入，否则拒绝。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    with pytest.raises(ValueError, match="integer"):
        apply_crosswalk(table, {"S1": 900.5, "S2": 1200.0, "S3": 0.0},
                        rounding="largest_remainder")


def test_unknown_rounding_mode_rejected():
    table = build_area_crosswalk(_source_layer(), _target_layer())
    with pytest.raises(ValueError, match="rounding"):
        apply_crosswalk(table, {"S1": 1.0}, rounding="bankers_rounding")


# ══ 场景 2：部分目标域（残差账本）══════════════════════════════════════════


def test_scene2_partial_domain_residual_ledger():
    """targets 只取 T1+T2：S2 残差=300.03…，S3 无行源全额残差（值 0）。"""
    targets = gpd.GeoDataFrame(
        [{"id": "T1", "geometry": _sq(0, 0, 1500, 1000)},
         {"id": "T2", "geometry": _sq(1500, 0, 2500, 1000)}], crs=CRS)
    table = build_area_crosswalk(_source_layer(), targets)
    res = apply_crosswalk(table, {"S1": 900.0, "S2": 1200.0, "S3": 0.0})
    assert res.target_values["T1"] == pytest.approx(POP_T1, abs=1e-6)
    assert res.target_values["T2"] == pytest.approx(POP_T2, abs=1e-6)
    assert res.source_residual["S2"] == pytest.approx(S2_RESIDUAL_SCENE2, abs=1e-6)
    # S3 无任何相交行 → 全额 residual（值 0 → 残差 0），method 记 no_target_coverage
    assert res.source_allocated["S3"] == 0.0
    assert res.source_residual["S3"] == 0.0
    assert res.source_methods["S3"] == "no_target_coverage"
    # 恒等式严格：Σtarget + Σresidual = 2100
    lhs = math.fsum(res.target_values.values()) + math.fsum(res.source_residual.values())
    assert lhs == pytest.approx(2100.0, abs=1e-9)
    assert res.mass_conserving is True


def test_no_row_source_with_value_keeps_full_residual():
    """有值但无相交行的源：全额残差，不丢值。"""
    sources = gpd.GeoDataFrame(
        [{"id": "S1", "pop": 100.0, "geometry": _sq(0, 0, 1000, 1000)},
         {"id": "Sfar", "pop": 50.0, "geometry": _sq(5000, 0, 6000, 1000)}],
        crs=CRS)
    targets = gpd.GeoDataFrame(
        [{"id": "T1", "geometry": _sq(0, 0, 1500, 1000)}], crs=CRS)
    table = build_area_crosswalk(sources, targets)
    res = apply_crosswalk(table, {"S1": 100.0, "Sfar": 50.0})
    assert res.target_values == {"T1": pytest.approx(100.0)}
    assert res.source_residual["Sfar"] == pytest.approx(50.0)
    assert res.source_methods["Sfar"] == "no_target_coverage"


# ══ 结构化拒绝 ═════════════════════════════════════════════════════════════


def test_overlap_target_rejected():
    """目标层非真分区 → overlap_target 拒绝（不许伪装守恒分配）。"""
    targets = _target_layer(extra=[{"id": "T_ovl", "geometry": _sq(0, 0, 800, 1000)}])
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(_source_layer(), targets)
    assert ei.value.code == "overlap_target"


def test_empty_target_rejected():
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(_source_layer(), gpd.GeoDataFrame(
            [{"id": "T", "geometry": Polygon()}], crs=CRS))
    assert ei.value.code == "empty_target"


def test_no_overlap_rejected():
    """源∩目标全空 → no_overlap 拒绝（目标平移 10km）。"""
    targets = gpd.GeoDataFrame(
        [{"id": "T1", "geometry": _sq(10000, 0, 11000, 1000)}], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(_source_layer(), targets)
    assert ei.value.code == "no_overlap"


def test_geographic_frame_rejected():
    """EPSG:4326 直接喂内核 → extent_unsupported（指引先投影）。"""
    src = _source_layer().to_crs("EPSG:4326")
    tgt = _target_layer().to_crs("EPSG:4326")
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, tgt)
    assert ei.value.code == "extent_unsupported"
    assert ei.value.correction_hint  # 自愈提示在场


def test_web_mercator_frame_rejected():
    """3857 是投影米但非局部度量 → extent_unsupported。"""
    src = _source_layer().to_crs("EPSG:3857")
    tgt = _target_layer().to_crs("EPSG:3857")
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, tgt)
    assert ei.value.code == "extent_unsupported"


def test_wide_extent_and_polar_rejected():
    """经度跨度 >6°（跨带）或 |lat|>84°（极区）→ extent_unsupported。"""
    # 跨带：同一 32648 帧内两点相距 800km（≈7.2°）
    wide_src = gpd.GeoDataFrame(
        [{"id": "W1", "geometry": _sq(0, 0, 100, 100)},
         {"id": "W2", "geometry": _sq(799900, 0, 800000, 100)}], crs=CRS)
    wide_tgt = gpd.GeoDataFrame(
        [{"id": "WT1", "geometry": _sq(0, 0, 100, 100)}], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(wide_src, wide_tgt)
    assert ei.value.code == "extent_unsupported"
    # 极区：y≈9,450,000m（≈85°N）
    polar_src = gpd.GeoDataFrame(
        [{"id": "P1", "geometry": _sq(499950, 9450000, 500050, 9450100)}],
        crs=CRS)
    polar_tgt = gpd.GeoDataFrame(
        [{"id": "PT1", "geometry": _sq(499950, 9450000, 500050, 9450100)}],
        crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(polar_src, polar_tgt)
    assert ei.value.code == "extent_unsupported"


def test_duplicate_source_id_rejected():
    src = gpd.GeoDataFrame(
        [{"id": "S1", "pop": 1.0, "geometry": _sq(0, 0, 500, 1000)},
         {"id": "S1", "pop": 2.0, "geometry": _sq(500, 0, 1000, 1000)}],
        crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, _target_layer())
    assert ei.value.code == "degenerate_source"


def test_mixed_frames_rejected():
    """两层不同 CRS → extent_unsupported（必须同一投影米制帧）。"""
    src = _source_layer()  # 32648
    tgt = _target_layer().to_crs("EPSG:32647")
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, tgt)
    assert ei.value.code == "extent_unsupported"


def test_feature_cap_enforced_before_heavy_work():
    """面数硬上限（各 20,000）→ cap_exceeded（先拒绝不 OOM）。"""
    from app.lib.geo_analysis.support_transform import (
        SUPPORT_TRANSFORM_MAX_SOURCE_FEATURES,
        SUPPORT_TRANSFORM_MAX_TARGET_FEATURES,
    )

    n = SUPPORT_TRANSFORM_MAX_SOURCE_FEATURES + 1
    src = gpd.GeoDataFrame(
        [{"id": f"S{i}", "geometry": _sq(i * 2.0, 0, i * 2.0 + 1, 1)}
         for i in range(n)], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, _target_layer())
    assert ei.value.code == "cap_exceeded"

    m = SUPPORT_TRANSFORM_MAX_TARGET_FEATURES + 1
    tgt = gpd.GeoDataFrame(
        [{"id": f"T{i}", "geometry": _sq(i * 2.0, 0, i * 2.0 + 1, 1)}
         for i in range(m)], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(_source_layer(), tgt)
    assert ei.value.code == "cap_exceeded"


def test_sindex_candidate_pair_cap_rejected_before_oom():
    """sindex 候选对 > 5,000,000 → cap_exceeded（在求交前拒绝）。"""
    from app.lib.geo_analysis.support_transform import MAX_SINDEX_CANDIDATE_PAIRS

    assert MAX_SINDEX_CANDIDATE_PAIRS == 5_000_000
    # 3000 个同形状大方源（不同 id）× 3000 个窄条目标 = 9M 候选对
    big = _sq(0, 0, 30000, 100)
    src = gpd.GeoDataFrame(
        [{"id": f"S{i}", "geometry": big} for i in range(3000)], crs=CRS)
    tgt = gpd.GeoDataFrame(
        [{"id": f"T{i}", "geometry": _sq(i * 10.0, 0, (i + 1) * 10.0, 100)}
         for i in range(3000)], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, tgt)
    assert ei.value.code == "cap_exceeded"


def test_geometry_collection_polygon_parts_extracted():
    """GeometryCollection：取 polygon parts，line 忽略；分配面积正确。"""
    gc = GeometryCollection([
        _sq(0, 0, 1000, 1000), LineString([(0, 0), (1000, 1000)])])
    src = gpd.GeoDataFrame(
        [{"id": "G1", "pop": 100.0, "geometry": gc}], crs=CRS)
    table = build_area_crosswalk(src, _target_layer())
    res = apply_crosswalk(table, {"G1": 100.0})
    assert res.target_values["T1"] == pytest.approx(100.0)


def test_all_invalid_geometry_rejected():
    """全部几何无效/空 → invalid_geometry 拒绝（不静默空转）。"""
    src = gpd.GeoDataFrame(
        [{"id": "E1", "pop": 1.0, "geometry": Polygon()},
         {"id": "E2", "pop": 1.0, "geometry": None}], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        build_area_crosswalk(src, _target_layer())
    assert ei.value.code == "invalid_geometry"


def test_geometry_collection_without_polygon_dropped_and_counted():
    """仅含线的 GeometryCollection 被丢弃并计数；其余源不受影响。"""
    src = gpd.GeoDataFrame(
        [{"id": "S1", "pop": 100.0, "geometry": _sq(0, 0, 1000, 1000)},
         {"id": "SL", "pop": 999.0,
          "geometry": GeometryCollection([LineString([(0, 0), (10, 10)])])}],
        crs=CRS)
    table = build_area_crosswalk(src, _target_layer())
    assert "SL" not in table.source_ids
    assert table.dropped_invalid_source == 1
    res = apply_crosswalk(table, {"S1": 100.0})
    assert res.target_values["T1"] == pytest.approx(100.0)


# ══ 值政策（NaN/inf/负值/缺键/多键）════════════════════════════════════════


def test_inf_value_rejected():
    table = build_area_crosswalk(_source_layer(), _target_layer())
    with pytest.raises(SupportTransformError) as ei:
        apply_crosswalk(table, {"S1": float("inf"), "S2": 1.0, "S3": 0.0})
    assert ei.value.code == "non_finite_value"


def test_extra_key_rejected():
    table = build_area_crosswalk(_source_layer(), _target_layer())
    with pytest.raises(KeyError):
        apply_crosswalk(table, {"S1": 1.0, "S2": 1.0, "S3": 0.0, "S9": 1.0})


def test_missing_keys_disclosed_not_fabricated():
    """缺键源 → missing_value_sources 披露；面积仍算覆盖；不编造分配。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    res = apply_crosswalk(table, {"S1": 900.0})
    assert res.missing_value_sources == ["S2", "S3"]
    # S2/S3 不分配：T3 的 0.875 覆盖里 S2/S3 部分仍算「覆盖」但值为 0
    assert res.source_allocated["S2"] == 0.0
    assert res.source_covered_area_m2["S2"] == pytest.approx(S2_AREA)
    assert res.source_covered_area_m2["S3"] == pytest.approx(200_000)
    assert res.target_values["T1"] == pytest.approx(900.0)
    assert res.target_values["T3"] == 0.0
    assert res.mass_conserving is True  # 对已提供值严格成立


def test_negative_rejected_then_allowed_sign_preserved():
    """负值：默认拒绝；allow_negative=True 保号守恒（不钳制不截断）。"""
    table = build_area_crosswalk(_source_layer(), _target_layer())
    with pytest.raises(SupportTransformError) as ei:
        apply_crosswalk(table, {"S1": -900.0, "S2": 1200.0, "S3": 0.0})
    assert ei.value.code == "negative_not_allowed"

    res = apply_crosswalk(table, {"S1": -900.0, "S2": 1200.0, "S3": 0.0},
                          allow_negative=True)
    # T1 = −900 + 600000000/1999800（S2 的正贡献 + S1 的负贡献保号穿传）
    assert res.target_values["T1"] == pytest.approx(-900.0 + POP_S2_T1, abs=1e-6)
    # 负总量合法穿传：Σtarget = −900 + 1200 + 0 = 300
    total = math.fsum(res.target_values.values())
    assert total == pytest.approx(300.0, abs=1e-6)
    assert res.mass_conserving is True
    for sid in ("S1", "S2", "S3"):
        assert res.source_residual[sid] == pytest.approx(0.0, abs=1e-6)


# ══ 确定性 / 重排不变性 ════════════════════════════════════════════════════


def test_reorder_invariance_bitwise():
    """features 打乱（ids/几何不变）→ 同 fingerprint、结果逐位一致。"""
    s, t = _source_layer(), _target_layer()
    base = build_area_crosswalk(s, t)
    base_alloc = apply_crosswalk(base, {"S1": 900.0, "S2": 1200.0, "S3": 0.0},
                                 rounding="largest_remainder")
    # 源层逆序 + 目标层轮换
    s2 = pd.concat([s.iloc[[2, 1, 0]]], ignore_index=True)
    t2 = pd.concat([t.iloc[[1, 2, 0]]], ignore_index=True)
    perm = build_area_crosswalk(s2, t2)
    perm_alloc = apply_crosswalk(perm, {"S1": 900.0, "S2": 1200.0, "S3": 0.0},
                                 rounding="largest_remainder")
    assert perm.source_fingerprint == base.source_fingerprint
    assert perm.target_fingerprint == base.target_fingerprint
    assert perm_alloc.target_values == base_alloc.target_values  # 逐位
    assert perm_alloc.target_values_rounded == base_alloc.target_values_rounded
    assert perm_alloc.source_residual == base_alloc.source_residual
    # 行多重集一致（重排不改配对与权重）
    assert sorted((r.source_id, r.target_id, r.weight)
                  for r in perm.rows) == sorted(
        (r.source_id, r.target_id, r.weight) for r in base.rows)


def test_repeat_run_bitwise_identical():
    """同输入两次运行逐位一致（无 RNG、固定累加序）。"""
    s, t = _source_layer(), _target_layer()
    a = apply_crosswalk(build_area_crosswalk(s, t),
                        {"S1": 900.0, "S2": 1200.0, "S3": 0.0})
    b = apply_crosswalk(build_area_crosswalk(s, t),
                        {"S1": 900.0, "S2": 1200.0, "S3": 0.0})
    assert a.target_values == b.target_values
    assert a.source_residual == b.source_residual
    assert a.conservation_max_abs_error == b.conservation_max_abs_error


# ══ transform_extensive_field（FC 级入口）══════════════════════════════════


def test_extensive_field_end_to_end_metadata_and_evidence():
    """FC 入口：目标面 FC + metadata 披露 + evidence；EPSG:4326 输入自动投影。"""
    src_fc = _fc([
        {"id": "S1", "properties": {"pop": 900.0}, "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "properties": {"pop": 1200.0}, "geometry": _s2_with_hole()},
        {"id": "S3", "properties": {"pop": 0.0}, "geometry": _sq(3000, 0, 3200, 1000)},
    ])
    tgt_fc = _fc([
        {"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "properties": {}, "geometry": _sq(1500, 0, 2500, 1000)},
        {"id": "T3", "properties": {}, "geometry": _sq(2500, 0, 3300, 1000)},
    ])
    res = transform_extensive_field(src_fc, tgt_fc, "pop")
    assert res.success, res.summary
    fc = res.data
    assert fc["type"] == "FeatureCollection"
    feats = {f["properties"]["target_id"]: f["properties"] for f in fc["features"]}
    assert feats["T1"]["pop"] == pytest.approx(POP_T1, abs=1e-6)
    assert feats["T3"]["pop_coverage"] == pytest.approx(0.875)
    assert feats["T1"]["pop_method"] == "area_weighted"
    md = fc["metadata"]
    assert md["schema_version"] == SUPPORT_TRANSFORM_SCHEMA_VERSION == 1
    assert md["kernel_version"] == KERNEL_VERSION
    assert md["area_crs"] == CRS
    assert md["method"] == "area_weighted"
    assert md["estimate"] is True
    assert md["mass_conserving"] is True
    assert md["source_fingerprint"] and md["target_fingerprint"]
    assert md["conservation_max_abs_error"] <= 1e-6
    assert md["residual_total"] == pytest.approx(0.0, abs=1e-6)
    assert res.evidence is not None and res.evidence.get("working_crs") == CRS
    # 目标特征按 target_id 升序（确定性输出序）
    ids = [f["properties"]["target_id"] for f in fc["features"]]
    assert ids == sorted(ids)


def test_extensive_field_4326_input_projects_then_succeeds():
    """EPSG:4326 FC 经 to_utm_gdf 投影后进入米制内核（服务层正确入口）。"""
    import math as _m

    lon0, lat0 = 103.95, 30.72   # 成都（UTM 48 带）

    def lon(x: float) -> float:
        return lon0 + x / (111320.0 * _m.cos(_m.radians(lat0)))

    def lat(y: float) -> float:
        return lat0 + y / 110540.0

    def wgs(x0: float, y0: float, x1: float, y1: float) -> Polygon:
        return Polygon([(lon(x0), lat(y0)), (lon(x1), lat(y0)),
                        (lon(x1), lat(y1)), (lon(x0), lat(y1)),
                        (lon(x0), lat(y0))])

    src_fc = _fc([{"id": "S1", "properties": {"pop": 900.0},
                   "geometry": wgs(0, 0, 1000, 1000)}], crs="EPSG:4326")
    tgt_fc = _fc([
        {"id": "T1", "properties": {}, "geometry": wgs(0, 0, 500, 1000)},
        {"id": "T2", "properties": {}, "geometry": wgs(500, 0, 1000, 1000)},
    ], crs="EPSG:4326")
    res = transform_extensive_field(src_fc, tgt_fc, "pop")
    assert res.success, res.summary
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in res.data["features"]}
    assert feats["T1"]["pop"] == pytest.approx(450.0, rel=1e-4)
    assert feats["T2"]["pop"] == pytest.approx(450.0, rel=1e-4)
    assert res.data["metadata"]["area_crs"].startswith("EPSG:326")


def test_extensive_field_missing_field_typed_rejection():
    src_fc = _fc([{"id": "S1", "properties": {"pop": 1.0},
                   "geometry": _sq(0, 0, 1000, 1000)}])
    tgt_fc = _fc([{"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)}])
    res = transform_extensive_field(src_fc, tgt_fc, "no_such_field")
    assert not res.success
    assert res.error_type == "missing_field"
    assert res.correction_hint


def test_extensive_field_nan_becomes_missing_disclosure():
    """NaN 值 → missing 计数披露，不编造 0、不分配（调用方契约）。"""
    src_fc = _fc([
        {"id": "S1", "properties": {"pop": 900.0}, "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "properties": {"pop": float("nan")},
         "geometry": _sq(1000, 0, 3000, 1000)},
    ])
    tgt_fc = _fc([
        {"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "properties": {}, "geometry": _sq(1500, 0, 3000, 1000)},
    ])
    res = transform_extensive_field(src_fc, tgt_fc, "pop")
    assert res.success, res.summary
    md = res.data["metadata"]
    assert md["missing_value_count"] == 1
    assert "S2" in md["missing_value_sources"]
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in res.data["features"]}
    assert feats["T1"]["pop"] == pytest.approx(900.0)
    assert res.evidence.get("empty_count", 0) == 0


def test_extensive_field_negative_policy():
    src_fc = _fc([{"id": "S1", "properties": {"pop": -900.0},
                   "geometry": _sq(0, 0, 1000, 1000)}])
    tgt_fc = _fc([{"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)}])
    res = transform_extensive_field(src_fc, tgt_fc, "pop")
    assert not res.success
    assert res.error_type == "negative_not_allowed"
    res2 = transform_extensive_field(src_fc, tgt_fc, "pop", allow_negative=True)
    assert res2.success
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in res2.data["features"]}
    assert feats["T1"]["pop"] == pytest.approx(-900.0)


def test_extensive_field_rounding_report_only():
    """largest_remainder 输出 _rounded 报告用舍入，float 估计不冒充观测。"""
    src_fc = _fc([
        {"id": "S1", "properties": {"hh": 1.0}, "geometry": _sq(0, 0, 2000, 1000)}])
    tgt_fc = _fc([
        {"id": "Ta", "properties": {}, "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "Tb", "properties": {}, "geometry": _sq(1000, 0, 2000, 1000)}])
    res = transform_extensive_field(src_fc, tgt_fc, "hh", rounding="largest_remainder")
    assert res.success
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in res.data["features"]}
    assert feats["Ta"]["hh_rounded"] == 1
    assert feats["Tb"]["hh_rounded"] == 0
    assert feats["Ta"]["hh"] == pytest.approx(0.5)   # float 估计保留
    assert res.data["metadata"]["rounding"] == "largest_remainder"


def test_extract_source_values_policy():
    """extract_source_values：NaN→missing、inf→typed 拒绝、负值政策、保序。"""
    gdf = _source_layer()
    values, missing, disc = extract_source_values(gdf, "pop")
    assert values == {"S1": 900.0, "S2": 1200.0, "S3": 0.0}
    assert missing == []
    assert disc["negative_values"] == 0
    gdf2 = gpd.GeoDataFrame(
        [{"id": "A", "pop": float("nan"), "geometry": _sq(0, 0, 100, 100)},
         {"id": "B", "pop": "not-a-number", "geometry": _sq(100, 0, 200, 100)}],
        crs=CRS)
    values2, missing2, _ = extract_source_values(gdf2, "pop")
    assert values2 == {}
    assert missing2 == ["A", "B"]   # 非数值与 NaN 都归 missing（不编造 0）
    # inf 值 → typed 拒绝（调用方不可静默放行）
    gdf3 = gpd.GeoDataFrame(
        [{"id": "A", "pop": float("inf"), "geometry": _sq(0, 0, 100, 100)}],
        crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        extract_source_values(gdf3, "pop")
    assert ei.value.code == "non_finite_value"
    # 负值未显式允许 → 拒绝
    gdf4 = gpd.GeoDataFrame(
        [{"id": "A", "pop": -1.0, "geometry": _sq(0, 0, 100, 100)}], crs=CRS)
    with pytest.raises(SupportTransformError) as ei:
        extract_source_values(gdf4, "pop")
    assert ei.value.code == "negative_not_allowed"
    values4, _, disc4 = extract_source_values(gdf4, "pop", allow_negative=True)
    assert values4 == {"A": -1.0}
    assert disc4["negative_values"] == 1
