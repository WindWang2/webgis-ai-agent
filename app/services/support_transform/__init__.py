"""G-SUPPORT 统计支撑转换域 —— 公开面（内核 + 合同 + 资格 + 计划/执行/比较）。

分层纪律见 contracts.py 模块 docstring；数值内核
app/lib/geo_analysis/support_transform.py 是唯一权威实现，本包只编排。
"""
from __future__ import annotations

from app.services.support_transform.contracts import (
    ADDITIVE_SEMANTICS,
    AREA_METHODS,
    FIELD_SEMANTICS,
    MAX_COMPARE_VARIANTS,
    MAX_FEATURES_PER_LAYER,
    MAX_FIELDS_PER_SUPPORT_CONTRACT,
    REFUSAL_CODES,
    SUPPORT_CONTRACT_SCHEMA_VERSION,
    TRANSFORM_KINDS,
    FieldContractSpec,
    FieldSemantics,
    SupportContract,
    SupportRefusal,
    SupportServiceError,
    SupportSpec,
    TransformPlan,
    TransformReceipt,
    contract_refusals,
)
from app.services.support_transform.eligibility import (
    EligibilityVerdict,
    evaluate_contract,
)
from app.services.support_transform.execute import execute_plan
from app.services.support_transform.plan import build_plan
from app.services.support_transform.service import (
    compare_supports,
    inspect_supports,
)

__all__ = [
    "ADDITIVE_SEMANTICS",
    "AREA_METHODS",
    "FIELD_SEMANTICS",
    "MAX_COMPARE_VARIANTS",
    "MAX_FEATURES_PER_LAYER",
    "MAX_FIELDS_PER_SUPPORT_CONTRACT",
    "REFUSAL_CODES",
    "SUPPORT_CONTRACT_SCHEMA_VERSION",
    "TRANSFORM_KINDS",
    "EligibilityVerdict",
    "FieldContractSpec",
    "FieldSemantics",
    "SupportContract",
    "SupportRefusal",
    "SupportServiceError",
    "SupportSpec",
    "TransformPlan",
    "TransformReceipt",
    "build_plan",
    "compare_supports",
    "contract_refusals",
    "evaluate_contract",
    "execute_plan",
    "inspect_supports",
]
