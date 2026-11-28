"""支撑转换合同/资格/计划/执行 conformance 测试（WP1）。

契约锁定：
- 词表封闭（semantics / refusal codes / area_method / transform_kind）；
- 语义政策结构化拒绝（rate 缺分母、intensive_mean、ordinal/categorical、
  unknown、unit 缺失）—— 绝不静默面积加权或编造分母；
- 资格裁决纯几何/元数据（CRS 类、面数上限、目标重叠预检、id 唯一性、
  字段存在性、fingerprint），不读 LLM；
- TransformPlan 纯返回（内容 hash plan_id，不落任何存储）；
- execute 指纹复核：输入几何漂移 → version_drift 拒绝；
- 率编排：分子/分母同表各转换一次，逐目标相除；零/负分母 → None
  （no_value 语义：零分母不是零率）。

oracle fixture 与 test_kernel_crosswalk.py 同一几何（EPSG:32648）。
"""
from __future__ import annotations

import typing

import geopandas as gpd
import pytest
from pydantic import ValidationError
from shapely.geometry import box, mapping

from app.services.support_transform.contracts import (
    AREA_METHODS,
    FIELD_SEMANTICS,
    REFUSAL_CODES,
    TRANSFORM_KINDS,
    FieldContractSpec,
    SupportContract,
    SupportRefusal,
    SupportServiceError,
    SupportSpec,
    TransformPlan,
    contract_refusals,
)
from app.services.support_transform.eligibility import evaluate_contract
from app.services.support_transform.execute import execute_plan
from app.services.support_transform.plan import build_plan

CRS = "EPSG:32648"


def _sq(x0: float, y0: float, x1: float, y1: float) -> box:
    return box(x0, y0, x1, y1)


def _source_layer() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame([
        {"id": "S1", "pop": 900.0, "households": 300.0,
         "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "pop": 1200.0, "households": 400.0,
         "geometry": _sq(1000, 0, 3000, 1000).difference(
             _sq(1500, 400, 1600, 402))},
        {"id": "S3", "pop": 0.0, "households": 0.0,
         "geometry": _sq(3000, 0, 3200, 1000)},
    ], crs=CRS)


def _target_layer(extra: list[dict] | None = None) -> gpd.GeoDataFrame:
    rows = [
        {"id": "T1", "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "geometry": _sq(1500, 0, 2500, 1000)},
        {"id": "T3", "geometry": _sq(2500, 0, 3300, 1000)},
    ]
    rows.extend(extra or [])
    return gpd.GeoDataFrame(rows, crs=CRS)


def _fc(gdf: gpd.GeoDataFrame, extra_metadata: dict | None = None) -> dict:
    feats = []
    for _, row in gdf.iterrows():
        feats.append({
            "type": "Feature",
            "properties": {k: v for k, v in row.items() if k != "geometry"},
            "geometry": mapping(row.geometry),
        })
    fc = {"type": "FeatureCollection", "features": feats,
          "crs": {"type": "name", "properties": {"name": str(gdf.crs)}}}
    if extra_metadata:
        fc["metadata"] = extra_metadata
    return fc


def _field(**kw) -> FieldContractSpec:
    base = dict(field="pop", semantics="extensive", unit="persons")
    base.update(kw)
    return FieldContractSpec(**base)


def _spec(role: str, count: int, **kw) -> SupportSpec:
    base = dict(role=role, ref=f"ref:{role}", crs=CRS, feature_count=count,
                geometry_kind="polygon")
    base.update(kw)
    return SupportSpec(**base)


def _contract(n_targets: int = 3, **kw) -> SupportContract:
    fields = kw.pop("fields", None) or [
        _field(),
        _field(field="households", semantics="count", unit="households"),
    ]
    base = dict(
        source=_spec("source", 3, **kw.pop("source_kw", {})),
        target=_spec("target", n_targets, **kw.pop("target_kw", {})),
        fields=fields,
    )
    base.update(kw)
    return SupportContract(**base)


# ══ 词表封闭 ═══════════════════════════════════════════════════════════════


def test_field_semantics_vocabulary_is_closed():
    """FieldSemantics Literal 与常量词表一致（单一登记点）。"""
    from app.services.support_transform.contracts import FieldSemantics

    assert set(typing.get_args(FieldSemantics)) == set(FIELD_SEMANTICS)
    assert FIELD_SEMANTICS == frozenset({
        "extensive", "count", "intensive_mean", "rate", "ratio",
        "ordinal", "categorical", "unknown"})
    assert FIELD_SEMANTICS is not None and isinstance(FIELD_SEMANTICS, frozenset)


def test_refusal_codes_closed_and_typed():
    """Refusal code 封闭词表；SupportRefusal 只接受在册 code。"""
    required = {
        "unknown_denominator", "no_weight_variable", "not_areally_additive",
        "semantics_undeclared", "unit_undeclared", "field_missing",
        "cap_exceeded", "crs_unsupported", "target_overlap", "duplicate_id",
        "time_basis_mismatch", "version_drift", "not_implemented",
        "feature_count_mismatch",
    }
    assert required <= REFUSAL_CODES
    with pytest.raises(ValueError):
        SupportRefusal(code="not_a_code", message="x")


def test_spec_rejects_unknown_unit_literal():
    """unit 的字面 "unknown" 一律拒绝（未知必须显式缺席，不可冒充声明）。"""
    with pytest.raises(ValidationError):
        _spec("source", 3, unit="unknown")


def test_area_method_and_transform_kind_vocab():
    """area_method/transform_kind 词表封闭；非法值构造期拒绝。"""
    assert AREA_METHODS == frozenset({"area_weighted", "ancillary_weighted"})
    assert TRANSFORM_KINDS == frozenset(
        {"areal_interpolation", "point_exact_aggregation"})
    with pytest.raises(ValidationError):
        _contract(area_method="bogus")
    with pytest.raises(ValidationError):
        _contract(transform_kind="kernel_of_doom")


# ══ 语义政策（contract_refusals）═══════════════════════════════════════════


def _codes(refusals: list[SupportRefusal]) -> list[str]:
    return [r.code for r in refusals]


def test_rate_without_denominator_refusal():
    """rate 缺 denominator_field → unknown_denominator。"""
    c = _contract(fields=[_field(field="pop_ratio", semantics="rate",
                                 numerator_field="pop", unit="")])
    assert "unknown_denominator" in _codes(contract_refusals(c))


def test_rate_denominator_must_be_extensive_or_count():
    """分母字段存在但语义非 extensive/count → unknown_denominator。"""
    c = _contract(fields=[
        _field(field="r", semantics="rate", numerator_field="pop",
               denominator_field="d", denominator_unit="m2", unit=""),
        _field(field="pop", semantics="extensive", unit="persons"),
        _field(field="d", semantics="rate", numerator_field="pop", unit=""),
    ])
    assert "unknown_denominator" in _codes(contract_refusals(c))


def test_rate_without_denominator_unit_refusal():
    c = _contract(fields=[
        _field(field="r", semantics="ratio", numerator_field="pop",
               denominator_field="households", unit=""),
        _field(field="households", semantics="count", unit="households"),
    ])
    assert "unknown_denominator" in _codes(contract_refusals(c))


def test_intensive_mean_refused_v1_never_silently_area_weighted():
    """intensive_mean：v1 直接 refusal（population-weighted mean 留 v2）。"""
    c = _contract(fields=[
        _field(field="mean_age", semantics="intensive_mean", unit="years")])
    refusals = contract_refusals(c)
    assert "no_weight_variable" in _codes(refusals)
    hint = " ".join(r.correction_hint for r in refusals)
    assert "面积加权" in hint or "area" in hint.lower()


def test_ordinal_and_categorical_refused():
    """序数/名义字段不满足面积可加性 → not_areally_additive。"""
    for sem in ("ordinal", "categorical"):
        c = _contract(fields=[_field(field="zone_class", semantics=sem, unit="")])
        assert "not_areally_additive" in _codes(contract_refusals(c)), sem


def test_unknown_semantics_refused():
    """语义未声明 → semantics_undeclared（未知不可暗推）。"""
    c = _contract(fields=[_field(field="mystery", semantics="unknown", unit="")])
    assert "semantics_undeclared" in _codes(contract_refusals(c))


def test_extensive_without_unit_refused():
    """extensive/count 必须带非空 unit。"""
    c = _contract(fields=[_field(field="pop", unit="")])
    assert "unit_undeclared" in _codes(contract_refusals(c))


def test_fields_cap_bounded():
    """合同字段 ≤ 16（有界纪律）。"""
    fields = [_field(field=f"f{i}", unit="u") for i in range(17)]
    with pytest.raises(ValidationError):
        _contract(fields=fields)


def test_ancillary_weighted_reserved_not_implemented():
    """ancillary_weighted 是预留枚举：构造合法，但政策 refusal not_implemented。"""
    c = _contract(area_method="ancillary_weighted")
    codes = _codes(contract_refusals(c))
    assert "not_implemented" in codes


def test_point_exact_kind_refused_with_spatial_aggregate_hint():
    """point_exact_aggregation：合同合法，但 v1 拒绝执行并指向 spatial_aggregate。"""
    c = _contract(transform_kind="point_exact_aggregation")
    refusals = contract_refusals(c)
    assert "not_implemented" in _codes(refusals)
    assert any("spatial_aggregate" in r.correction_hint for r in refusals)


def test_time_basis_mismatch_refusal():
    """time_basis 可空但必须一致：source 有 target 无 → time_basis_mismatch。"""
    c = _contract(
        source_kw={"time_basis": "census2020"},
        target_kw={"time_basis": None})
    assert "time_basis_mismatch" in _codes(contract_refusals(c))


# ══ 资格裁决（纯几何/元数据，不读 LLM）════════════════════════════════════


def test_eligibility_happy_path_with_fingerprints():
    src, tgt = _source_layer(), _target_layer()
    verdict = evaluate_contract(_contract(), src, tgt)
    assert verdict.passed, [r.message for r in verdict.refusals]
    assert verdict.refusals == []
    assert len(verdict.source_fingerprint) == 64
    assert len(verdict.target_fingerprint) == 64
    assert verdict.disclosures


def test_eligibility_crs_gate_refusal_not_exception():
    src = _source_layer().to_crs("EPSG:4326")
    tgt = _target_layer().to_crs("EPSG:4326")
    verdict = evaluate_contract(_contract(), src, tgt)
    assert not verdict.passed
    assert "crs_unsupported" in _codes(verdict.refusals)


def test_eligibility_feature_count_mismatch():
    src, tgt = _source_layer(), _target_layer()
    verdict = evaluate_contract(_contract(n_targets=5), src, tgt)
    assert "feature_count_mismatch" in _codes(verdict.refusals)


def test_eligibility_feature_cap_and_spec_bound():
    # 合同 spec 自身有界（>20_000 构造期拒绝）
    with pytest.raises(ValidationError):
        _spec("source", 20_001)
    # 数据侧超限 → 资格 refusal（不异常；cap 先于 mismatch 判定）
    n = 20_001
    src = gpd.GeoDataFrame(
        [{"id": f"S{i}", "pop": 1.0, "households": 1.0,
          "geometry": _sq(i * 2.0, 0, i * 2.0 + 1, 1)}
         for i in range(n)], crs=CRS)
    verdict = evaluate_contract(
        _contract(source_kw={"feature_count": 20_000}), src, _target_layer())
    assert "cap_exceeded" in _codes(verdict.refusals)


def test_eligibility_missing_field_refusal():
    src, tgt = _source_layer(), _target_layer()
    c = _contract(fields=[_field(field="nope", unit="persons")])
    verdict = evaluate_contract(c, src, tgt)
    assert "field_missing" in _codes(verdict.refusals)


def test_eligibility_duplicate_ids_refusal():
    src = gpd.GeoDataFrame([
        {"id": "S1", "pop": 1.0, "households": 1.0,
         "geometry": _sq(0, 0, 500, 1000)},
        {"id": "S1", "pop": 2.0, "households": 2.0,
         "geometry": _sq(500, 0, 1000, 1000)},
    ], crs=CRS)
    verdict = evaluate_contract(
        _contract(source_kw={"feature_count": 2}), src, _target_layer())
    assert "duplicate_id" in _codes(verdict.refusals)


def test_eligibility_target_overlap_refusal():
    tgt = _target_layer(extra=[{"id": "T_ovl", "geometry": _sq(0, 0, 800, 1000)}])
    verdict = evaluate_contract(_contract(n_targets=4), _source_layer(), tgt)
    assert "target_overlap" in _codes(verdict.refusals)


# ══ 计划（纯返回，不落存储）════════════════════════════════════════════════


def test_plan_deterministic_pure_and_structured():
    src_fc, tgt_fc = _fc(_source_layer()), _fc(_target_layer())
    plan1 = build_plan(_contract(), src_fc, tgt_fc)
    plan2 = build_plan(_contract(), src_fc, tgt_fc)
    assert isinstance(plan1, TransformPlan)
    assert plan1.executable is True
    assert plan1.refusals == []
    # 内容 hash：同输入同 plan_id；不落任何存储（纯返回、可复算）
    assert plan1.plan_id == plan2.plan_id
    assert len(plan1.plan_id) == 64
    assert plan1.summary["source_features"] == 3
    assert plan1.summary["target_features"] == 3
    assert plan1.summary["estimated_crosswalk_rows_max"] >= 5
    assert plan1.disclosures


def test_plan_carries_refusals_and_not_executable():
    c = _contract(fields=[_field(field="mystery", semantics="unknown", unit="")])
    plan = build_plan(c, _fc(_source_layer()), _fc(_target_layer()))
    assert plan.executable is False
    assert "semantics_undeclared" in _codes(plan.refusals)


def test_plan_fingerprints_pinned_for_drift_detection():
    plan = build_plan(_contract(), _fc(_source_layer()), _fc(_target_layer()))
    assert len(plan.summary["source_fingerprint"]) == 64
    assert len(plan.summary["target_fingerprint"]) == 64


# ══ 执行（指纹复核 + 率编排）═══════════════════════════════════════════════


def test_execute_success_receipt_and_fc_payload():
    plan = build_plan(_contract(), _fc(_source_layer()), _fc(_target_layer()))
    receipt, payload = execute_plan(plan, _fc(_source_layer()),
                                    _fc(_target_layer()))
    assert receipt.plan_id == plan.plan_id
    assert receipt.lineage["kernel_version"] == "1.0.0"
    ledger = receipt.fields["pop"]
    assert ledger["mass_conserving"] is True
    assert ledger["target_total"] == pytest.approx(2100.0, abs=1e-6)
    assert ledger["source_total"] == pytest.approx(2100.0)
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in payload["features"]}
    assert feats["T1"]["pop"] == pytest.approx(1200.0300030003, abs=1e-6)
    assert feats["T3"]["pop_coverage"] == pytest.approx(0.875)
    assert feats["T1"]["pop_method"] == "area_weighted"
    assert payload["metadata"]["estimate"] is True
    assert payload["metadata"]["lineage"]["plan_id"] == plan.plan_id


def test_execute_version_drift_rejected():
    """输入几何变更后重放 plan → version_drift 拒绝。"""
    src_fc, tgt_fc = _fc(_source_layer()), _fc(_target_layer())
    plan = build_plan(_contract(), src_fc, tgt_fc)
    drifted = _target_layer()
    drifted.loc[0, "geometry"] = _sq(0, 0, 1600, 1000)  # 几何漂移
    with pytest.raises(SupportServiceError) as ei:
        execute_plan(plan, src_fc, _fc(drifted))
    assert ei.value.code == "version_drift"


def test_execute_refused_plan_rejected():
    c = _contract(fields=[_field(field="mystery", semantics="unknown", unit="")])
    plan = build_plan(c, _fc(_source_layer()), _fc(_target_layer()))
    with pytest.raises(SupportServiceError) as ei:
        execute_plan(plan, _fc(_source_layer()), _fc(_target_layer()))
    assert ei.value.code == "semantics_undeclared"


def test_execute_point_exact_refused_with_hint():
    c = _contract(transform_kind="point_exact_aggregation")
    plan = build_plan(c, _fc(_source_layer()), _fc(_target_layer()))
    with pytest.raises(SupportServiceError) as ei:
        execute_plan(plan, _fc(_source_layer()), _fc(_target_layer()))
    assert ei.value.code == "not_implemented"
    assert "spatial_aggregate" in ei.value.correction_hint


def test_execute_rate_orchestration_zero_denominator_is_none():
    """率字段：分子/分母同表各转换一次；零分母目标 → None（不是 0 率）。"""
    tgt = _target_layer(extra=[{"id": "T4", "geometry": _sq(0, 1000, 1500, 2000)}])
    c = _contract(
        n_targets=4,
        fields=[
            _field(),
            _field(field="households", semantics="count", unit="households"),
            _field(field="pop_per_hh", semantics="rate", unit="",
                   numerator_field="pop", denominator_field="households",
                   denominator_unit="households"),
        ])
    plan = build_plan(c, _fc(_source_layer()), _fc(tgt))
    assert plan.executable, [r.message for r in plan.refusals]
    _receipt, payload = execute_plan(plan, _fc(_source_layer()), _fc(tgt))
    feats = {f["properties"]["target_id"]: f["properties"]
             for f in payload["features"]}
    # 有分母目标：率 = 分子估计 / 分母估计（有值）
    assert feats["T1"]["pop_per_hh"] == pytest.approx(
        feats["T1"]["pop"] / feats["T1"]["households"], rel=1e-12)
    assert feats["T1"]["pop_per_hh_method"] == "ratio_of_transformed"
    # 零/无分母目标：rate=None（no_value 语义），绝不是 0.0
    assert feats["T4"]["pop_per_hh"] is None
    assert feats["T4"]["pop_per_hh_method"] == "no_value"
    assert feats["T4"]["households"] == 0.0


# ══ service.inspect_supports（B 线工具/REST 的集成面）══════════════════════


def test_inspect_supports_draft_and_verdict():
    """inspect：合同草案字段语义全 unknown + 资格裁决结构齐备。"""
    from app.services.support_transform.service import inspect_supports

    out = inspect_supports(_fc(_source_layer()), _fc(_target_layer()),
                           ["pop", "households"])
    draft = out["contract"]
    assert draft["source"]["feature_count"] == 3
    assert draft["target"]["feature_count"] == 3
    assert all(f["semantics"] == "unknown" for f in draft["fields"])
    # 未知语义 → 语义政策显式拒绝（不暗推）
    assert any(r["code"] == "semantics_undeclared" for r in out["refusals"])
    # 资格：几何/元数据全过（CRS/面数/id/重叠），指纹在册
    assert out["eligibility"]["passed"] is True
    assert len(out["eligibility"]["source_fingerprint"]) == 64
    assert len(out["eligibility"]["target_fingerprint"]) == 64
    assert out["eligibility"]["disclosures"]
