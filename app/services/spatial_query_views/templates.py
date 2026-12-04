"""查询视图模板（WP5）—— definition 工厂，非第二模型器。

三个可用模板（任务书 WP5）：
1. ``attr_spatial_intersect``  属性+空间交集（区域内满足属性条件的要素）
2. ``category_in_region``      区内同类实体参数筛选（region ref 的边界几何 +
                               类别 + 数值阈值参数化）
3. ``time_spatial_window``     时间区间+空间范围（定宽时间编码字典序窗口，
                               与 feature_pages 字符串 between 同口径）

约束（DECISIONS D11）：
- 模板只**实例化**同一 :class:`QueryDefinition`（同 compile/fingerprint 链），
  参数显式声明（类型/默认/范围）；模板实例与手写定义 fingerprint 可等价；
- 区域几何来自**实际数据 ref**（region 的边界要素几何由调用方提供或从
  region ref 提取），模板自身绝不虚构几何；
- evidence 口径与手写定义完全一致（同一 execute/receipt 面）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.spatial_query_views.contract import (
    MAX_DISTANCE_M,
    QueryDefinition,
    QueryParamSpec,
    definition_from_raw,
)
from app.services.spatial_query_views.errors import QueryViewError

TEMPLATE_IDS = ("attr_spatial_intersect", "category_in_region", "time_spatial_window")


def _param(name: str, type_: str, default: Any = None, **kw: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"name": name, "type": type_}
    if default is not None:
        out["default"] = default
    out.update(kw)
    return out


def attr_spatial_intersect_template(
    *,
    source_ref: str,
    predicate_geometry: Dict[str, Any],
    field: str,
    op: str = "gte",
    value: Any = None,
    source_revision: Optional[int] = None,
    order: Optional[str] = None,
    fields: Optional[List[str]] = None,
    title: Optional[str] = None,
) -> QueryDefinition:
    """模板 1：属性 + 空间交集。

    ``value`` 为 None 时生成数值参数占位（``min_value``，默认 0，范围
    显式声明）—— 参数化筛选的直接形态。
    """
    params: List[Dict[str, Any]] = []
    where_value: Any = value
    if value is None:
        params.append(_param("min_value", "number", 0, minimum=0))
        where_value = {"$param": "min_value"}
    raw = {
        "schema_version": 1,
        "source_ref": source_ref,
        "source_revision": source_revision,
        "where": {"field": field, "op": op, "value": where_value},
        "spatial": {"kind": "within", "geometry": predicate_geometry},
        "order": order,
        "fields": fields,
        "params": params,
        "title": title or "属性+空间交集",
    }
    return definition_from_raw(raw)


def category_in_region_template(
    *,
    source_ref: str,
    region_geometry: Dict[str, Any],
    category_field: str,
    categories: Optional[List[str]] = None,
    category_field_param: str = "category",
    numeric_field: Optional[str] = None,
    numeric_min: Optional[float] = None,
    source_revision: Optional[int] = None,
    order: Optional[str] = None,
    fields: Optional[List[str]] = None,
    title: Optional[str] = None,
) -> QueryDefinition:
    """模板 2：区内同类实体参数筛选（区内同类实体参数筛选）。

    - ``categories`` 给定 → where 用 ``in``（字面量集合）；
      否则 → string_list 参数占位（绑定时可变类别集合）。
    - ``numeric_field`` 给定 → 叠加数值下界参数（默认 0）。
    """
    params: List[Dict[str, Any]] = []
    terms: List[Dict[str, Any]] = []
    if categories:
        terms.append({
            "field": category_field, "op": "in", "values": list(categories)})
    else:
        params.append(_param(category_field_param, "string_list",
                             default=None))
        terms.append({
            "field": category_field, "op": "in",
            "values": {"$param": category_field_param}})
    if numeric_field is not None:
        params.append(_param("min_value", "number", 0, minimum=0))
        terms.append({
            "field": numeric_field, "op": "gte",
            "value": {"$param": "min_value"}})
    if numeric_min is not None:
        # 显式下界（非占位）直接写死。
        terms = [t for t in terms if not (
            t.get("op") == "gte" and isinstance(t.get("value"), dict))]
        terms.append({"field": numeric_field, "op": "gte", "value": numeric_min})
    raw = {
        "schema_version": 1,
        "source_ref": source_ref,
        "source_revision": source_revision,
        "where": {"op": "and", "terms": terms},
        "spatial": {"kind": "within", "geometry": region_geometry},
        "order": order,
        "fields": fields,
        "params": params,
        "title": title or "区内同类实体筛选",
    }
    return definition_from_raw(raw)


def time_spatial_window_template(
    *,
    source_ref: str,
    predicate_geometry: Dict[str, Any],
    time_field: str,
    time_start: Optional[str] = None,
    time_end: Optional[str] = None,
    distance_within_m: Optional[float] = None,
    source_revision: Optional[int] = None,
    order: Optional[str] = None,
    fields: Optional[List[str]] = None,
    title: Optional[str] = None,
) -> QueryDefinition:
    """模板 3：时间区间 + 空间范围。

    - 时间窗口 = 定宽时间编码的**字典序字符串 between**（如 "2023-01" ≤
      t < "2024-01" 用 between ["2023-01","2024-01"]；与 feature_pages
      字符串界口径一致 —— 缺省/非字符串不命中，诚实拒绝）。
      未给出的界 → 时间参数占位（string 类型，1-64 字符）。
    - 空间段：``predicate_geometry``（within）；或 ``distance_within_m``
      （米/显式 UTM，上限 MAX_DISTANCE_M）—— 二选一。
    """
    if distance_within_m is not None and not (0 < distance_within_m <= MAX_DISTANCE_M):
        raise QueryViewError(
            "bad_param", f"distance_within_m 需 0 < 值 ≤ {MAX_DISTANCE_M}")
    terms: List[Dict[str, Any]] = []
    bounds: List[Any] = []
    time_params: List[Dict[str, Any]] = []
    for key, given in (("start", time_start), ("end", time_end)):
        if given is not None:
            bounds.append(given)
        else:
            time_params.append(_param(f"time_{key}", "string"))
            bounds.append({"$param": f"time_{key}"})
    terms.append({"field": time_field, "op": "between", "gte": bounds[0],
                  "lte": bounds[1]})
    if distance_within_m is not None:
        spatial = {"kind": "distance_within", "geometry": predicate_geometry,
                   "distance_m": distance_within_m, "crs": "utm_auto"}
    else:
        spatial = {"kind": "within", "geometry": predicate_geometry}
    raw = {
        "schema_version": 1,
        "source_ref": source_ref,
        "source_revision": source_revision,
        "where": {"op": "and", "terms": terms},
        "spatial": spatial,
        "order": order,
        "fields": fields,
        "params": time_params,
        "title": title or "时间区间+空间范围",
    }
    return definition_from_raw(raw)


TEMPLATE_FACTORIES = {
    "attr_spatial_intersect": attr_spatial_intersect_template,
    "category_in_region": category_in_region_template,
    "time_spatial_window": time_spatial_window_template,
}


def build_template(
    template_id: str,
    **kwargs: Any,
) -> QueryDefinition:
    """模板 id → 实例化 QueryDefinition（未知 id typed 拒绝）。"""
    factory = TEMPLATE_FACTORIES.get(template_id)
    if factory is None:
        raise QueryViewError(
            "bad_param", f"未知模板: {template_id!r}",
            supported=list(TEMPLATE_FACTORIES))
    return factory(**kwargs)


def template_params_schema(definition: QueryDefinition) -> List[QueryParamSpec]:
    """模板实例的显式参数表（复用 QueryDefinition.params —— 无第二 schema）。"""
    return list(definition.params)


__all__ = [
    "TEMPLATE_FACTORIES",
    "TEMPLATE_IDS",
    "attr_spatial_intersect_template",
    "build_template",
    "category_in_region_template",
    "template_params_schema",
    "time_spatial_window_template",
]
