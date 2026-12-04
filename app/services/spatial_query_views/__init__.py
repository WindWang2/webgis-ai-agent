"""spatial_query_views —— 可复用空间查询、派生图层与数据探索（GOAL-20261129-02）。

把「当前临时筛选」提升为**有空间谓词、持久定义、数据版本锚、可重复执行
和可成图的分析视图/派生层**。模块分层：

- :mod:`contract` —— 查询定义 typed 契约：属性谓词复用
  ``feature_pages`` 的闭词表 AST（同一求值真相，绝不复制语义），
  空间谓词是本线新增的封闭子集（within/intersects/touches/distance_within），
  参数化（``{"$param": name}`` 占位 + 类型化参数表），canonical fingerprint
  与编译 typed receipt。
- :mod:`spatial_eval` —— 精确空间谓词求值（shapely prepared geometry；
  distance_within 在显式 UTM 投影平面取米距离，拒绝裸度数）。
- :mod:`execute` —— 查询计划与精确执行（bbox 预筛披露、属性×空间复合、
  扫描/命中/拒绝计数证据、有界预算）。
- :mod:`store` —— 命名视图持久化（revision CAS + 源锚 stale 语义）与
  物化（新 ref，源永不改写，幂等 content sha）。

纪律（与仓内其他线一致）：
- 不重写 feature_pages / selection_handles / data_fabric / MapSpec 语义，
  只消费；大数据不进 LLM/前端上下文（有界 receipt + ref）；
- 距离必须米 + 显式 CRS；bbox 只是预筛，绝不冒充 exact；
- 不支持的谓词/数据形态在资格面**明确拒绝**（typed），绝不静默降级。
"""
from app.services.spatial_query_views.contract import (
    DEFINITION_SCHEMA_VERSION,
    MAX_DEFINITION_JSON_BYTES,
    MAX_DISTANCE_M,
    MAX_FIELD_NAMES,
    MAX_PARAMS,
    MAX_PREDICATE_VERTICES,
    PARAM_NAME_MAX_LEN,
    SPATIAL_KINDS,
    QueryDefinition,
    QueryParamSpec,
    ResolvedQuery,
    SpatialPredicateSpec,
    collect_referenced_fields,
    compile_receipt,
    definition_from_raw,
    fingerprint_of,
    resolve_definition,
)
from app.services.spatial_query_views.errors import (
    QueryViewError,
    error_payload,
)
from app.services.spatial_query_views.templates import (
    TEMPLATE_FACTORIES,
    TEMPLATE_IDS,
    build_template,
)

__all__ = [
    "TEMPLATE_FACTORIES",
    "TEMPLATE_IDS",
    "build_template",
    "DEFINITION_SCHEMA_VERSION",
    "MAX_DEFINITION_JSON_BYTES",
    "MAX_DISTANCE_M",
    "MAX_FIELD_NAMES",
    "MAX_PARAMS",
    "MAX_PREDICATE_VERTICES",
    "PARAM_NAME_MAX_LEN",
    "SPATIAL_KINDS",
    "QueryDefinition",
    "QueryParamSpec",
    "ResolvedQuery",
    "SpatialPredicateSpec",
    "QueryViewError",
    "collect_referenced_fields",
    "compile_receipt",
    "definition_from_raw",
    "error_payload",
    "fingerprint_of",
    "resolve_definition",
]
