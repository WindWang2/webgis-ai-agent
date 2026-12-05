"""MAUP 多支撑比较协议 conformance 测试（WP3，描述性）。

契约锁定：
- 嵌套网格（4×4 细 vs 2×2 粗，同一源）→ 单元级 Spearman≈1.0（构造单调
  数据）+ 迁移矩阵类稳定；
- 非嵌套（平移半格）→ not_comparable_units 披露且不做单元级（绝不强行
  join）；
- 同形 fingerprint → 直接配对；
- 守恒/残差/分布摘要齐备；time_basis 不一致拒绝；
- 红线：descriptive_only 标志在位；无任何 "confidence interval" /
  显著性检验字样产出。
"""
from __future__ import annotations

import json
import math

import pytest
from shapely.geometry import box, mapping

from app.services.support_transform.contracts import (
    FieldContractSpec,
    SupportContract,
    SupportSpec,
)
from app.services.support_transform.compare import compare_supports

CRS = "EPSG:32648"
NX_FINE, NY_FINE = 4, 4          # 细网格 4×4
DX, DY = 800.0, 500.0            # 细格 800×500 m
NX_COARSE, NY_COARSE = 2, 2      # 粗网格 2×2


def _sq(x0: float, y0: float, x1: float, y1: float) -> box:
    return box(x0, y0, x1, y1)


def _source_fc() -> dict:
    """16 个源面（与细格同形），pop 严格单调（构造 Spearman=1 数据）。"""
    feats = []
    for j in range(NY_FINE):
        for i in range(NX_FINE):
            pop = 10.0 * (i + NX_FINE * j) + 5.0   # 5,15,…,155（无并列）
            feats.append({
                "type": "Feature",
                "properties": {"id": f"S_{i}_{j}", "pop": pop},
                "geometry": mapping(_sq(i * DX, j * DY,
                                        (i + 1) * DX, (j + 1) * DY)),
            })
    return {"type": "FeatureCollection", "features": feats,
            "crs": {"type": "name", "properties": {"name": CRS}}}


def _grid_fc(nx: int, ny: int, offset_x: float = 0.0,
             time_basis: str | None = None) -> dict:
    feats = []
    w = NX_FINE * DX / nx
    h = NY_FINE * DY / ny
    for j in range(ny):
        for i in range(nx):
            feats.append({
                "type": "Feature",
                "properties": {"id": f"C_{i}_{j}"},
                "geometry": mapping(_sq(offset_x + i * w, j * h,
                                        offset_x + (i + 1) * w,
                                        (j + 1) * h)),
            })
    fc = {"type": "FeatureCollection", "features": feats,
          "crs": {"type": "name", "properties": {"name": CRS}}}
    if time_basis is not None:
        fc["metadata"] = {"time_basis": time_basis}
    return fc


def _contract(target_time_basis: str | None = "census2020") -> SupportContract:
    return SupportContract(
        source=SupportSpec(role="source", ref="cmp:source", crs=CRS,
                           feature_count=NX_FINE * NY_FINE,
                           geometry_kind="polygon",
                           time_basis=target_time_basis),
        target=SupportSpec(role="target", ref="cmp:target", crs=CRS,
                           feature_count=1, geometry_kind="polygon",
                           time_basis=target_time_basis),
        fields=[FieldContractSpec(field="pop", semantics="extensive",
                                  unit="persons")],
    )


def _find_variant(receipt, name):
    for v in receipt.variants:
        if v.name == name:
            return v
    raise AssertionError(f"variant {name} missing")


def _find_unit(receipt, pair: set[str]):
    for u in receipt.unit_comparisons:
        if set(u.pair) == pair:
            return u
    raise AssertionError(f"unit comparison {pair} missing")


# ══ 嵌套网格：单元级 Spearman + 迁移矩阵 ══════════════════════════════════


def test_nested_grid_unit_level_spearman_and_migration():
    receipt = compare_supports(
        _contract(), [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "pop")
    assert receipt.descriptive_only is True
    assert not receipt.refusals
    fine = _find_variant(receipt, "fine")
    coarse = _find_variant(receipt, "coarse")
    assert fine.executed and coarse.executed
    # 全域守恒（源总量 16 格 Σ=1280）
    assert fine.source_total == pytest.approx(1280.0)
    for v in (fine, coarse):
        assert v.conservation_rel_error <= 1e-9
        assert v.residual_total == pytest.approx(0.0, abs=1e-6)
        assert v.coverage_min == pytest.approx(1.0)
    # 分布摘要齐备且有序
    for v in (fine, coarse):
        dist = v.distribution
        assert dist["p25"] <= dist["median"] <= dist["p75"]
        assert dist["min"] <= dist["p25"] and dist["p75"] <= dist["max"]
        assert "mean" in dist and "cv" in dist
    # 单元级：细→粗精确聚合 → Spearman=1.0、迁移矩阵全对角
    unit = _find_unit(receipt, {"fine", "coarse"})
    assert unit.mode == "nested_aggregation"
    assert unit.paired_units == 4
    assert unit.spearman == pytest.approx(1.0, abs=1e-12)
    assert unit.boundary_crossing_ratio == pytest.approx(0.0)
    total = sum(sum(r) for r in unit.migration_matrix)
    assert total == 4
    diag = sum(unit.migration_matrix[i][i] for i in range(4))
    assert diag == total


def test_shifted_grid_not_comparable_no_forced_join():
    """平移半格：包含/铺满验证失败 → skipped + 披露，绝不强行 join。"""
    receipt = compare_supports(
        _contract(),
        [("fine", _grid_fc(4, 4)),
         ("shifted", _grid_fc(2, 2, offset_x=400.0))],
        _source_fc(), "pop")
    unit = _find_unit(receipt, {"fine", "shifted"})
    assert unit.mode == "skipped"
    assert unit.paired_units == 0
    assert unit.spearman is None
    assert any("not_comparable_units" in d for d in unit.disclosures)


def test_identical_geometry_direct_paired():
    """同形（fingerprint 相等）→ 直接配对：误差全 0、Spearman=1。"""
    receipt = compare_supports(
        _contract(),
        [("fine", _grid_fc(4, 4)), ("fine2", _grid_fc(4, 4))],
        _source_fc(), "pop")
    unit = _find_unit(receipt, {"fine", "fine2"})
    assert unit.mode == "identical_units"
    assert unit.paired_units == 16
    assert unit.spearman == pytest.approx(1.0, abs=1e-12)
    assert unit.unit_abs_error["max"] == pytest.approx(0.0)


# ══ 纪律拒绝与红线 ════════════════════════════════════════════════════════


def test_time_basis_mismatch_refused():
    """变体时间口径与合同不一致 → time_basis_mismatch，该变体不执行。"""
    receipt = compare_supports(
        _contract(),
        [("fine", _grid_fc(4, 4, time_basis="census2020")),
         ("bad", _grid_fc(2, 2, time_basis="projection2030"))],
        _source_fc(), "pop")
    bad = _find_variant(receipt, "bad")
    assert not bad.executed
    assert any(r.code == "time_basis_mismatch" for r in bad.refusals)
    assert _find_variant(receipt, "fine").executed


def test_descriptive_only_and_no_confidence_language():
    """红线：descriptive_only=True；payload 无 confidence/significance 字样。"""
    receipt = compare_supports(
        _contract(), [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "pop")
    assert receipt.descriptive_only is True
    text = json.dumps(receipt.model_dump(mode="json"), default=str).lower()
    assert "confidence" not in text
    assert "significance" not in text
    assert any("scale_sensitivity_descriptive_only=true" in d
               for d in receipt.disclosures)


def test_value_field_must_be_declared_additive():
    """比较字段未声明 → field_missing；声明为不可加语义 → 拒绝。"""
    c = _contract()
    receipt = compare_supports(
        c, [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "undeclared_field")
    assert any(r.code == "field_missing" for r in receipt.refusals)
    assert all(not v.executed for v in receipt.variants)

    c2 = _contract()
    c2.fields = [FieldContractSpec(field="pop", semantics="ordinal", unit="")]
    receipt2 = compare_supports(
        c2, [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "pop")
    assert any(r.code == "not_areally_additive" for r in receipt2.refusals)


def test_quantile_classes_and_arity_validated():
    """k ∈ {3,4,5}；变体数 2..5。"""
    with pytest.raises(ValueError, match="quantile_classes"):
        compare_supports(_contract(),
                         [("a", _grid_fc(4, 4)), ("b", _grid_fc(2, 2))],
                         _source_fc(), "pop", quantile_classes=6)
    with pytest.raises(ValueError, match="variants"):
        compare_supports(_contract(), [("a", _grid_fc(4, 4))],
                         _source_fc(), "pop")


def test_seed_recorded_but_no_rng_in_protocol():
    """fixed_seed 仅入 lineage 记录；协议本身无 RNG（两次运行逐位一致）。"""
    r1 = compare_supports(
        _contract(), [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "pop", fixed_seed=42)
    r2 = compare_supports(
        _contract(), [("fine", _grid_fc(4, 4)), ("coarse", _grid_fc(2, 2))],
        _source_fc(), "pop", fixed_seed=42)
    assert r1.seed == 42
    assert r1.model_dump() == r2.model_dump()  # 时间戳不在 CompareReceipt
    u1 = _find_unit(r1, {"fine", "coarse"})
    assert u1.spearman == pytest.approx(1.0, abs=1e-12)
    assert math.isfinite(u1.spearman)
