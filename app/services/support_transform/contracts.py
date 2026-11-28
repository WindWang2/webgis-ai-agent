"""G-SUPPORT 统计支撑转换域 —— 单一登记点（版本化合同 + 封闭词表）。

常量纪律与 app/services/field_contracts/contracts.py 对齐：词表 frozenset
封闭、规模硬上限、调用方不自造第二套。分层：

- ``contracts``：pydantic 合同/计划/回执模型 + 语义政策（纯函数）；
- ``eligibility``：纯几何/元数据资格裁决（不读 LLM、无 I/O）；
- ``plan``：preview 产物（内容 hash plan_id，不写任何存储）；
- ``execute``：指纹复核 + 内核调用 + 率字段编排（分子/分母同表各一次）；
- ``compare``：MAUP 多支撑比较协议（WP3，描述性 —— 不做跨尺度显著性
  检验、无概率设计绝不生成置信区间）；
- ``service``：inspect/plan/execute/compare 的 session 无关薄编排（供
  工具/REST 消费；产物经工具层 ref_offload 落 session store，本域不做
  DB/存储）。

数值内核在 app/lib/geo_analysis/support_transform.py（本包只编排、
不复制数值实现）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ─── 版本 ─────────────────────────────────────────────────────────────────
SUPPORT_CONTRACT_SCHEMA_VERSION = 1

# ─── 合同规模门（有界纪律）────────────────────────────────────────────────
MAX_FIELDS_PER_SUPPORT_CONTRACT = 16
#: 单层面数上限 —— 与内核 SUPPORT_TRANSFORM_MAX_*_FEATURES 同源对齐
MAX_FEATURES_PER_LAYER = 20_000
#: 比较协议变体数上限（两两单元级比较 O(k²)）
MAX_COMPARE_VARIANTS = 5

# ─── 封闭词表 ─────────────────────────────────────────────────────────────
#: 字段统计语义（任务书词表；unknown = 未声明，不可暗推）
FIELD_SEMANTICS = frozenset(
    {"extensive", "count", "intensive_mean", "rate", "ratio",
     "ordinal", "categorical", "unknown"})
#: 面积可加语义：只有这两类可做 areal interpolation
ADDITIVE_SEMANTICS = frozenset({"extensive", "count"})
#: 字段语义封闭类型（与 FIELD_SEMANTICS 一致；测试钉住二者同步）
FieldSemantics = Literal[
    "extensive", "count", "intensive_mean", "rate", "ratio",
    "ordinal", "categorical", "unknown"]
#: 面积权重方法：v1 只有 area_weighted；ancillary 预留（拒绝 not_implemented）
AREA_METHODS = frozenset({"area_weighted", "ancillary_weighted"})
#: 转换分型：观测/估计显式分型。point_exact（点真值精确聚合）v1 由既有
#: spatial_aggregate 承担 —— 本服务仅合同校验 + 回执标注，不重复实现。
TRANSFORM_KINDS = frozenset({"areal_interpolation", "point_exact_aggregation"})
GEOMETRY_KINDS = frozenset({"polygon", "multipolygon"})
TIME_BASIS_POLICIES = frozenset({"must_match", "free"})

# ─── 拒绝码（封闭集；contracts/eligibility/plan/execute 只从这里取）───────
REFUSAL_CODES = frozenset({
    # 语义政策（contract_refusals）
    "unknown_denominator",     # rate/ratio 分母缺失/非可加语义/无单位
    "no_weight_variable",      # intensive_mean 无人口动量权重变量（v1 拒绝）
    "not_areally_additive",    # ordinal/categorical 不满足面积可加性
    "semantics_undeclared",    # 语义未声明（unknown）
    "unit_undeclared",         # 可加总量缺单位
    "not_implemented",         # 预留枚举/路径（ancillary、point_exact）
    "time_basis_mismatch",     # 时间口径不一致（合同内/比较变体间）
    # 资格裁决（eligibility，纯几何/元数据）
    "crs_unsupported",         # 非同一投影米制帧
    "cap_exceeded",            # 面数超硬上限
    "target_overlap",          # 目标层非真分区（预检）
    "duplicate_id",            # stable id 重复
    "field_missing",           # 字段不存在
    "feature_count_mismatch",  # 合同声明面数与实际不符
    # 执行（execute；内核 typed 码同族透传）
    "version_drift",           # 输入指纹与 plan 不一致
    "plan_refused",            # plan 不可执行
    "invalid_geometry", "empty_target", "no_overlap", "extent_unsupported",
    "non_finite_value", "negative_not_allowed", "missing_field",
})


class _Model(BaseModel):
    """全封闭基类：未知键一律拒绝（合同不允许隐式扩展）。"""

    model_config = ConfigDict(extra="forbid")


class SupportRefusal(_Model):
    """结构化拒绝/披露项（code ∈ REFUSAL_CODES 封闭词表）。"""

    code: str
    message: str = Field(min_length=1)
    field: str = ""
    correction_hint: str = ""

    @field_validator("code")
    @classmethod
    def _code_in_vocabulary(cls, v: str) -> str:
        if v not in REFUSAL_CODES:
            raise ValueError(f"refusal code {v!r} not in REFUSAL_CODES")
        return v


class SupportSpec(_Model):
    """一层数据的支撑身份（role/crs/数量/几何族/时间口径/许可）。"""

    role: Literal["source", "target"]
    ref: str = Field(min_length=1, max_length=128)
    layer_fingerprint: str = ""          # 由 eligibility/plan 填充
    crs: str = Field(min_length=1, max_length=128)
    stable_id_property: str = ""         # "" = 自动（id/name/code → 行序）
    feature_count: int = Field(ge=1, le=MAX_FEATURES_PER_LAYER)
    geometry_kind: Literal["polygon", "multipolygon"]
    time_basis: str | None = None        # 可空；比较时必须一致
    license: str | None = None           # 可空披露
    unit: str = ""                       # 层级单位披露；字面 "unknown" 拒绝

    @field_validator("unit")
    @classmethod
    def _unit_not_unknown(cls, v: str) -> str:
        if v.strip().lower() == "unknown":
            raise ValueError(
                "unit literal 'unknown' is banned: omit the field instead")
        return v


class FieldContractSpec(_Model):
    """单字段转换合同（语义/单位/分母/负值与整数政策）。"""

    field: str = Field(min_length=1, max_length=128)
    semantics: FieldSemantics
    unit: str = ""
    numerator_field: str | None = None
    denominator_field: str | None = None
    denominator_unit: str | None = None
    allow_negative: bool = False
    integer_count: bool = False


class SupportContract(_Model):
    """统计支撑转换合同（schema_version=1；观测/估计显式分型）。"""

    schema_version: Literal[1] = SUPPORT_CONTRACT_SCHEMA_VERSION
    source: SupportSpec
    target: SupportSpec
    fields: list[FieldContractSpec] = Field(min_length=1,
                                            max_length=MAX_FIELDS_PER_SUPPORT_CONTRACT)
    area_method: str = "area_weighted"
    tolerance_m2: float = Field(default=1e-6, gt=0.0)
    time_basis_policy: Literal["must_match", "free"] = "must_match"
    transform_kind: str = "areal_interpolation"

    @field_validator("area_method")
    @classmethod
    def _area_method_in_vocabulary(cls, v: str) -> str:
        if v not in AREA_METHODS:
            raise ValueError(f"area_method {v!r} not in AREA_METHODS")
        return v

    @field_validator("transform_kind")
    @classmethod
    def _transform_kind_in_vocabulary(cls, v: str) -> str:
        if v not in TRANSFORM_KINDS:
            raise ValueError(f"transform_kind {v!r} not in TRANSFORM_KINDS")
        return v


def contract_refusals(contract: SupportContract) -> list[SupportRefusal]:
    """语义政策裁决（纯函数；每条拒绝都结构化、附自愈提示）。

    政策（绝不静默降级）：
    - rate/ratio：numerator_field + denominator_field 必须齐备且两者指向
      声明为 extensive/count 的同合同字段，denominator_unit 非空；否则
      unknown_denominator；
    - intensive_mean：v1 直接 refusal（population-weighted mean 留 v2），
      **绝不静默面积加权**；
    - ordinal/categorical：不满足面积可加性 → not_areally_additive；
    - unknown：semantics_undeclared；
    - extensive/count 缺 unit（或字面 unknown）→ unit_undeclared；
    - area_method=ancillary_weighted / transform_kind=point_exact_aggregation
      → not_implemented（预留词表，指向既有实现）；
    - time_basis_policy=must_match 且 source/target 口径不一致
      → time_basis_mismatch。
    """
    refusals: list[SupportRefusal] = []
    by_name = {f.field: f for f in contract.fields}
    for f in contract.fields:
        if f.semantics == "unknown":
            refusals.append(SupportRefusal(
                code="semantics_undeclared", field=f.field,
                message=f"field '{f.field}' has undeclared semantics",
                correction_hint="声明字段语义（extensive/count 可加；"
                                "rate/ratio 需分子分母）；未知语义不暗推"))
            continue
        if f.semantics in ("ordinal", "categorical"):
            refusals.append(SupportRefusal(
                code="not_areally_additive", field=f.field,
                message=f"field '{f.field}' semantics {f.semantics!r} is not "
                        "areally additive",
                correction_hint="序数/名义字段不可按面积拆分；先改为可加总量"
                                "或比率（分子分母分别转换）"))
            continue
        if f.semantics == "intensive_mean":
            refusals.append(SupportRefusal(
                code="no_weight_variable", field=f.field,
                message="intensive_mean requires a population-weighted mean "
                        "path which v1 does not implement",
                correction_hint="v1 不做 population-weighted mean，绝不静默"
                                "面积加权；如需均值请换算成总量/动量后 v2"))
            continue
        if f.semantics in ("rate", "ratio"):
            num = by_name.get(f.numerator_field or "")
            den = by_name.get(f.denominator_field or "")
            num_ok = (f.numerator_field is not None and num is not None
                      and num.semantics in ADDITIVE_SEMANTICS)
            den_ok = (f.denominator_field is not None and den is not None
                      and den.semantics in ADDITIVE_SEMANTICS
                      and bool(f.denominator_unit))
            if not (num_ok and den_ok):
                refusals.append(SupportRefusal(
                    code="unknown_denominator", field=f.field,
                    message=f"rate/ratio field '{f.field}' lacks a declared "
                            "additive numerator/denominator or denominator unit",
                    correction_hint="率=分子分母各自 areal 转换后再除；请在"
                                    "合同声明两者（semantics=extensive/count）"
                                    "与 denominator_unit"))
            continue
        if f.semantics in ADDITIVE_SEMANTICS and (
                not f.unit or f.unit.strip().lower() == "unknown"):
            refusals.append(SupportRefusal(
                code="unit_undeclared", field=f.field,
                message=f"additive field '{f.field}' needs a declared unit",
                correction_hint="可加总量必须声明单位（如 persons/households）"))
    if contract.area_method != "area_weighted":
        refusals.append(SupportRefusal(
            code="not_implemented", field="",
            message=f"area_method {contract.area_method!r} is reserved (v2)",
            correction_hint="v1 仅 area_weighted；ancillary 加权留 v2"))
    if contract.transform_kind != "areal_interpolation":
        refusals.append(SupportRefusal(
            code="not_implemented", field="",
            message=f"transform_kind {contract.transform_kind!r} is not "
                    "executed by this service (v1)",
            correction_hint="point_exact_aggregation 由既有 spatial_aggregate "
                            "承担；本服务仅做合同校验+回执标注"))
    if (contract.time_basis_policy == "must_match"
            and contract.source.time_basis != contract.target.time_basis):
        refusals.append(SupportRefusal(
            code="time_basis_mismatch", field="",
            message="source/target time_basis differ (policy=must_match)",
            correction_hint="时间口径可空但必须一致；跨期比较请显式 "
                            "time_basis_policy 或对齐口径"))
    return refusals


class TransformPlan(_Model):
    """preview 产物（无数据写入）：内容 hash plan_id + 资格裁决 + 摘要。"""

    plan_id: str = Field(min_length=1)
    executable: bool
    contract: SupportContract
    method: str = "area_weighted"
    summary: dict = Field(default_factory=dict)
    disclosures: list[str] = Field(default_factory=list)
    refusals: list[SupportRefusal] = Field(default_factory=list)


class TransformReceipt(_Model):
    """执行回执：per-source/per-target/global 账本 + lineage（UTC 时间戳）。"""

    plan_id: str = Field(min_length=1)
    executed_at: str
    lineage: dict = Field(default_factory=dict)
    fields: dict = Field(default_factory=dict)   # field -> ledger snapshot
    disclosures: list[str] = Field(default_factory=list)


class SupportServiceError(Exception):
    """typed 服务拒绝（code ∈ REFUSAL_CODES；correction_hint 自愈提示）。"""

    def __init__(self, code: str, message: str, correction_hint: str = "") -> None:
        if code not in REFUSAL_CODES:
            raise ValueError(f"unknown SupportServiceError code: {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.correction_hint = correction_hint
