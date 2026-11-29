"""查询定义契约（WP1）—— typed 模型 + 参数化 + canonical fingerprint。

语义真相分工（不复制）：
- 属性谓词 AST：``feature_pages._validate_ast``（闭词表/有界）是唯一校验
  真相；求值走 ``feature_pages.evaluate_where``（execute 层）。本模块只在
  参数解析**之后**把绑定结果送回该真相复验。
- 空间谓词：本线新增封闭子集 ``within|intersects|touches|distance_within``，
  见 :mod:`spatial_eval`。``bbox`` 不是谓词（只是预筛），不在词表。
- 参数化：定义里任意「叶标量位」可用 ``{"$param": name}`` 占位
  （where 叶值/界、distance_m）；绑定后复验 AST。占位不在字段名/op 等
  结构位 —— 结构位出现占位会由复验以 typed 400 拒绝。

fingerprint：canonical JSON（sort_keys + 紧凑分隔 + ensure_ascii=False）
sha256[:16]。definition（模板，缺省参数绑定）与 bound（显式参数）分别
成 fingerprint —— 同定义同参数同源版本 ⇒ 同 fingerprint ⇒ 幂等。
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.services.feature_pages import (
    FILTER_MAX_FIELD_LEN,
    FeaturePageError,
    _validate_ast,
    parse_order_param,
)
from app.services.spatial_query_views.errors import QueryViewError

#: 定义 JSON 尺寸帽（对齐 G46 plan ≤32KB 纪律）。
MAX_DEFINITION_JSON_BYTES = 32_768

#: 空间谓词封闭词表（bbox/overlaps 等明确不在 —— 资格面诚实拒绝）。
SPATIAL_KINDS = ("within", "intersects", "touches", "distance_within")

#: 谓词几何坐标点数上限（顶点预算；超出 typed 拒绝，不让 CPU 无界）。
MAX_PREDICATE_VERTICES = 2_000

#: distance_within 距离上限（米）。UTM 平面口径在百公里内亚米级误差、
#: 超出诚实性坍塌 —— 拒绝而不是给一个不可信的「精确」。
MAX_DISTANCE_M = 100_000.0

#: 参数个数上限（对齐 FILTER_MAX_TERMS=16 的词表纪律）。
MAX_PARAMS = 16

PARAM_NAME_MAX_LEN = 64

#: 输出投影字段数上限（与 feature_pages.MAX_FIELDS 一致）。
MAX_FIELD_NAMES = 64

DEFINITION_SCHEMA_VERSION = 1

_PARAM_TYPES = ("number", "string", "number_list", "string_list")

_GEOJSON_GEOMETRY_TYPES = (
    "Point", "MultiPoint", "LineString", "MultiLineString",
    "Polygon", "MultiPolygon",
)


class QueryParamSpec(BaseModel):
    """typed 参数声明（显式、有默认、范围/取值可选约束）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=PARAM_NAME_MAX_LEN)
    type: Literal["number", "string", "number_list", "string_list"]
    default: Optional[Any] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Optional[List[str]] = None

    @property
    def has_default(self) -> bool:
        return self.default is not None


class SpatialPredicateSpec(BaseModel):
    """空间谓词（封闭子集；几何为 GeoJSON geometry，EPSG:4326 经纬度）。

    - ``distance_within`` 必须给 ``distance_m``（0 < m ≤ MAX_DISTANCE_M
      或 ``{"$param": name}`` 占位）且 ``crs="utm_auto"`` —— 距离是
      **显式 UTM 投影平面的米**，绝不接受裸度数或无 CRS 口径（fail closed）。
    - ``within/intersects/touches`` 为 EPSG:4326 平面 lon/lat 语义
      （与 PostGIS geometry 语义同口径），receipt 披露。
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["within", "intersects", "touches", "distance_within"]
    geometry: Dict[str, Any]
    distance_m: Optional[Any] = None
    crs: Optional[Literal["utm_auto"]] = None

    @field_validator("distance_m")
    @classmethod
    def _distance_m_shape(cls, v: Any) -> Any:
        """数值或 ``{"$param": name}`` 占位；其余形状早拒（typed 由上层包装）。"""
        if v is None:
            return None
        if isinstance(v, dict) and len(v) == 1 and isinstance(v.get("$param"), str):
            return v
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or not math.isfinite(float(v)):
            raise ValueError("distance_m 必须是有限数值或 {\"$param\": name} 占位")
        if float(v) <= 0 or float(v) > MAX_DISTANCE_M:
            raise ValueError(f"distance_m 需 0 < 值 ≤ {MAX_DISTANCE_M}")
        return v


class QueryDefinition(BaseModel):
    """查询定义（模板）。params 显式声明；绑定见 :func:`resolve_definition`。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = DEFINITION_SCHEMA_VERSION
    source_ref: str = Field(..., min_length=1, max_length=255)
    source_revision: Optional[int] = Field(default=None, ge=1)
    where: Optional[Dict[str, Any]] = None
    spatial: Optional[SpatialPredicateSpec] = None
    order: Optional[str] = Field(default=None, max_length=FILTER_MAX_FIELD_LEN + 1)
    fields: Optional[List[str]] = Field(default=None, max_length=MAX_FIELD_NAMES)
    params: List[QueryParamSpec] = Field(default_factory=list, max_length=MAX_PARAMS)
    title: Optional[str] = Field(default=None, max_length=200)

    @property
    def has_predicate(self) -> bool:
        return self.where is not None or self.spatial is not None


class ResolvedQuery:
    """绑定参数后的可执行查询（不可变视图）。

    ``canonical`` 是绑定后的规范形态（无 params 段）；
    ``fingerprint`` 是它的 sha256[:16]；
    ``definition_digest`` 是模板指纹（同一套定义以默认值绑定后的
    canonical fingerprint）—— 区分「定义变了」与「只是参数变了」。
    """

    __slots__ = (
        "definition_digest", "fingerprint", "canonical", "warnings",
        "where", "spatial", "order", "fields", "source_ref", "source_revision",
    )

    def __init__(
        self,
        *,
        canonical: Dict[str, Any],
        where: Optional[Dict[str, Any]],
        spatial: Optional[Dict[str, Any]],
        order: Optional[str],
        fields: Optional[List[str]],
        source_ref: str,
        source_revision: Optional[int],
        warnings: List[str],
        definition_digest: str,
    ) -> None:
        self.canonical = canonical
        self.fingerprint = fingerprint_of(canonical)
        self.definition_digest = definition_digest
        self.where = where
        self.spatial = spatial
        self.order = order
        self.fields = fields
        self.source_ref = source_ref
        self.source_revision = source_revision
        self.warnings = warnings

    def to_receipt(self) -> Dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "source_ref": self.source_ref,
            "source_revision": self.source_revision,
            "warnings": list(self.warnings),
            "has_where": self.where is not None,
            "has_spatial": self.spatial is not None,
            "order": self.order,
            "fields": list(self.fields) if self.fields else None,
        }


# ─── canonical JSON / fingerprint ──────────────────────────────────────────


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def fingerprint_of(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()[:16]


# ─── 原始定义 → typed 模型 ─────────────────────────────────────────────────


def definition_from_raw(raw: Any) -> QueryDefinition:
    """原始 JSON → :class:`QueryDefinition`；一切畸形 typed ``bad_definition``。

    raw 可以是 dict 或 JSON 字符串（工具面友好）；尺寸帽在此强制。
    """
    if isinstance(raw, str):
        if len(raw) > MAX_DEFINITION_JSON_BYTES:
            raise QueryViewError(
                "bad_definition", f"定义超出 {MAX_DEFINITION_JSON_BYTES} 字节",
                max_bytes=MAX_DEFINITION_JSON_BYTES)
        import json as _json
        try:
            raw = _json.loads(raw)
        except ValueError as e:
            raise QueryViewError("bad_definition", f"定义不是合法 JSON: {e}") from e
    if not isinstance(raw, dict):
        raise QueryViewError("bad_definition", "定义必须是 JSON object")
    size = len(canonical_json(raw).encode("utf-8"))
    if size > MAX_DEFINITION_JSON_BYTES:
        raise QueryViewError(
            "bad_definition", f"定义超出 {MAX_DEFINITION_JSON_BYTES} 字节",
            max_bytes=MAX_DEFINITION_JSON_BYTES, actual_bytes=size)
    try:
        return QueryDefinition.model_validate(raw)
    except ValidationError as e:
        raise QueryViewError(
            "bad_definition", f"定义结构非法: {_first_error(e)}",
            pydantic_errors=_bounded_errors(e)) from e


def _first_error(e: ValidationError) -> str:
    errs = e.errors()
    if not errs:
        return str(e)
    loc = ".".join(str(p) for p in errs[0].get("loc", ()))
    return f"{loc}: {errs[0].get('msg', '')}"


def _bounded_errors(e: ValidationError, limit: int = 8) -> List[Dict[str, Any]]:
    out = []
    for err in e.errors()[:limit]:
        out.append({
            "loc": [str(p) for p in err.get("loc", ())],
            "msg": str(err.get("msg", ""))[:120],
            "type": str(err.get("type", "")),
        })
    return out


# ─── 参数解析（$param 占位 → 绑定值） ──────────────────────────────────────


def _is_placeholder(node: Any) -> bool:
    return (
        isinstance(node, dict)
        and len(node) == 1
        and "$param" in node
        and isinstance(node["$param"], str)
    )


def _check_param_value(spec: QueryParamSpec, value: Any, name: str) -> Any:
    """类型/范围/取值校验（bool 不是 number —— JSON 语义）。"""
    if spec.type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise QueryViewError("bad_param", f"参数 {name!r} 需要数值", param=name)
        num = float(value)
        if not math.isfinite(num):
            raise QueryViewError("bad_param", f"参数 {name!r} 必须有限", param=name)
        if spec.minimum is not None and num < spec.minimum:
            raise QueryViewError(
                "bad_param", f"参数 {name!r} 低于下限 {spec.minimum}",
                param=name, minimum=spec.minimum)
        if spec.maximum is not None and num > spec.maximum:
            raise QueryViewError(
                "bad_param", f"参数 {name!r} 超过上限 {spec.maximum}",
                param=name, maximum=spec.maximum)
        return value
    if spec.type == "string":
        if not isinstance(value, str):
            raise QueryViewError("bad_param", f"参数 {name!r} 需要字符串", param=name)
        if not value or len(value) > 256:
            raise QueryViewError("bad_param", f"参数 {name!r} 长度需 1-256", param=name)
        if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
            raise QueryViewError("bad_param", f"参数 {name!r} 含控制字符", param=name)
        if spec.choices is not None and value not in spec.choices:
            raise QueryViewError(
                "bad_param", f"参数 {name!r} 不在允许取值内", param=name,
                choices=spec.choices[:16])
        return value
    if spec.type in ("number_list", "string_list"):
        if not isinstance(value, list) or not value or len(value) > 64:
            raise QueryViewError("bad_param", f"参数 {name!r} 需 1-64 个元素的数组", param=name)
        if spec.type == "number_list":
            for item in value:
                if isinstance(item, bool) or not isinstance(item, (int, float)) \
                        or not math.isfinite(float(item)):
                    raise QueryViewError(
                        "bad_param", f"参数 {name!r} 数组元素需为有限数值", param=name)
        else:
            for item in value:
                if not isinstance(item, str) or not item or len(item) > 256:
                    raise QueryViewError(
                        "bad_param", f"参数 {name!r} 数组元素需为 1-256 字符字符串",
                        param=name)
        return value
    raise QueryViewError("bad_param", f"参数 {name!r} 类型未知: {spec.type}", param=name)


def _substitute(node: Any, params: Dict[str, QueryParamSpec],
                values: Dict[str, Any], strict: bool = True) -> Any:
    if _is_placeholder(node):
        name = node["$param"]
        spec = params.get(name)
        if spec is None:
            raise QueryViewError("bad_param", f"占位引用未声明参数 {name!r}", param=name)
        if name in values:
            return _check_param_value(spec, values[name], name)
        if spec.has_default:
            return _check_param_value(spec, spec.default, name)
        if strict:
            raise QueryViewError("bad_param", f"参数 {name!r} 缺少取值且无默认", param=name)
        return node  # 模板路径：必填缺省占位保留（结构指纹）
    if isinstance(node, dict):
        return {k: _substitute(v, params, values, strict) for k, v in node.items()}
    if isinstance(node, list):
        return [_substitute(v, params, values, strict) for v in node]
    return node


def _validate_param_declarations(params: List[QueryParamSpec]) -> None:
    names = set()
    for spec in params:
        if spec.name in names:
            raise QueryViewError("bad_param", f"参数名重复: {spec.name!r}", param=spec.name)
        names.add(spec.name)
        if any(ord(c) < 0x20 or ord(c) == 0x7F for c in spec.name):
            raise QueryViewError("bad_param", f"参数名含控制字符: {spec.name!r}", param=spec.name)
        if spec.default is not None:
            # 默认值自身必须过类型校验（绑定路径同函数，语义一致）。
            _check_param_value(spec, spec.default, spec.name)
        if spec.choices is not None:
            if not (1 <= len(spec.choices) <= 64):
                raise QueryViewError(
                    "bad_param", f"参数 {spec.name!r} choices 需 1-64 项", param=spec.name)
            if spec.type != "string":
                raise QueryViewError(
                    "bad_param", f"参数 {spec.name!r} choices 仅支持 string 型", param=spec.name)


# ─── 空间谓词结构校验（几何合法性在 spatial_eval 做精确检查） ───────────────


def _geometry_vertex_count(geometry: Dict[str, Any]) -> int:
    coords = geometry.get("coordinates")

    def walk(node: Any) -> int:
        if isinstance(node, (list, tuple)) and node and isinstance(node[0], (int, float)):
            return 1
        if isinstance(node, (list, tuple)):
            return sum(walk(p) for p in node)
        return 0

    return walk(coords)


def _check_geometry_structure(geometry: Dict[str, Any]) -> List[str]:
    """结构校验：类型词表、有限坐标、经纬度域、顶点预算。返回 warnings。"""
    warnings: List[str] = []
    gtype = geometry.get("type")
    if gtype not in _GEOJSON_GEOMETRY_TYPES:
        raise QueryViewError(
            "bad_spatial", f"谓词几何类型不支持: {gtype!r}",
            supported=list(_GEOJSON_GEOMETRY_TYPES))
    vertices = _geometry_vertex_count(geometry)
    if vertices == 0:
        raise QueryViewError("bad_spatial", "谓词几何无坐标")
    if vertices > MAX_PREDICATE_VERTICES:
        raise QueryViewError(
            "bad_spatial", f"谓词几何顶点数超预算 {MAX_PREDICATE_VERTICES}",
            vertices=vertices, max_vertices=MAX_PREDICATE_VERTICES)
    finite_ok = _walk_finite(geometry.get("coordinates"))
    if not finite_ok:
        raise QueryViewError("bad_spatial", "谓词几何坐标必须为有限数值")
    lonlat = _walk_lonlat_domain(geometry.get("coordinates"))
    if lonlat is False:
        raise QueryViewError(
            "bad_spatial", "谓词几何坐标超出经纬度域（lon∈[-180,180], lat∈[-90,90]）")
    if _crosses_antimeridian(geometry.get("coordinates")):
        warnings.append("antimeridian_planar_semantics")
    return warnings


def _walk_finite(node: Any) -> bool:
    if isinstance(node, (list, tuple)) and node and isinstance(node[0], (int, float)):
        if len(node) < 2:
            return False
        return all(isinstance(v, (int, float)) and not isinstance(v, bool)
                   and math.isfinite(float(v)) for v in node)
    if isinstance(node, (list, tuple)):
        return all(_walk_finite(p) for p in node)
    return False


def _walk_lonlat_domain(node: Any) -> Optional[bool]:
    """True=全部在域内；False=有越界；None=无坐标位（不该发生，防御）。"""
    if isinstance(node, (list, tuple)) and node and isinstance(node[0], (int, float)):
        if len(node) < 2:
            return None
        lon, lat = float(node[0]), float(node[1])
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            return False
        return True
    if isinstance(node, (list, tuple)):
        results = [_walk_lonlat_domain(p) for p in node]
        if any(r is False for r in results):
            return False
        if any(r is None for r in results):
            return None
        return True
    return None


def _bbox_of_geometry(geometry: Dict[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    coords = geometry.get("coordinates")
    xs: List[float] = []
    ys: List[float] = []

    def walk(node: Any) -> None:
        if isinstance(node, (list, tuple)) and node and isinstance(node[0], (int, float)):
            if len(node) >= 2:
                xs.append(float(node[0]))
                ys.append(float(node[1]))
            return
        if isinstance(node, (list, tuple)):
            for p in node:
                walk(p)

    walk(coords)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _crosses_antimeridian(coords: Any) -> bool:
    """包络宽度 > 180° 视为跨反经线（平面语义下需用户拆分，披露即可）。"""
    bbox = _bbox_of_geometry({"coordinates": coords})
    if bbox is None:
        return False
    return (bbox[2] - bbox[0]) > 180.0


# ─── 绑定（模板 + 参数值 → ResolvedQuery） ─────────────────────────────────


def resolve_definition(
    definition: QueryDefinition,
    param_values: Optional[Dict[str, Any]] = None,
) -> ResolvedQuery:
    """绑定参数 → 复验 → canonical 化 → :class:`ResolvedQuery`。

    所有失败 typed（``bad_param`` / ``bad_definition`` / ``bad_spatial``）。
    列表型参数占位写在容器位整体替换（如 ``{"op":"in","values":{"$param":"cats"}}``）。
    """
    if not definition.has_predicate:
        raise QueryViewError(
            "bad_definition", "定义至少需要 where（属性谓词）或 spatial（空间谓词）之一")
    specs = {p.name: p for p in definition.params}
    _validate_param_declarations(definition.params)
    values = dict(param_values or {})
    extra = set(values) - set(specs)
    if extra:
        raise QueryViewError(
            "bad_param", f"提供了未声明的参数: {sorted(extra)[:8]}",
            unknown=sorted(extra)[:8])

    bound = _bind(definition, specs, values)
    if values:
        # 模板指纹：同一定义以默认值绑定（缺省必填参数保持占位 —— 模板
        # 结构指纹，显式参数值不入）。
        template = _bind(definition, specs, {}, strict=False)
        definition_digest = fingerprint_of(template.canonical)
    else:
        definition_digest = bound.fingerprint_value
    return ResolvedQuery(
        canonical=bound.canonical,
        where=bound.where,
        spatial=bound.spatial,
        order=bound.order,
        fields=bound.fields,
        source_ref=definition.source_ref,
        source_revision=definition.source_revision,
        warnings=bound.warnings,
        definition_digest=definition_digest,
    )


class _Bound:
    __slots__ = ("canonical", "where", "spatial", "order", "fields",
                 "warnings", "fingerprint_value")

    def __init__(self, **kw: Any) -> None:
        for k, v in kw.items():
            setattr(self, k, v)


def _bind(
    definition: QueryDefinition,
    specs: Dict[str, QueryParamSpec],
    values: Dict[str, Any],
    strict: bool = True,
) -> _Bound:
    """占位替换 → 各段复验 → canonical dict。

    ``strict=False`` 为模板指纹路径：必填缺省占位保留原样，
    where 段跳过 AST 复验（占位不是合法叶值，复验留给实例绑定）。
    """
    warnings: List[str] = []

    # where：占位替换 → feature_pages 复验（唯一 AST 真相）。
    where_out: Optional[Dict[str, Any]] = None
    if definition.where is not None:
        substituted = _substitute(definition.where, specs, values, strict)
        if strict:
            try:
                where_out = _validate_ast(substituted)
            except FeaturePageError as e:
                raise QueryViewError(
                    "bad_definition", f"where 谓词非法: {e}",
                    stage="post_param_validation") from e
        else:
            where_out = substituted

    # spatial：占位替换（distance_m）→ 结构校验。
    spatial_out: Optional[Dict[str, Any]] = None
    if definition.spatial is not None:
        sp = definition.spatial
        distance_m: Optional[Any] = sp.distance_m
        if _is_placeholder(distance_m):
            distance_val = _substitute(distance_m, specs, values, strict)
            if isinstance(distance_val, dict) and not strict:
                distance_m = distance_val  # 模板路径：必填缺省占位保留
            else:
                if isinstance(distance_val, bool) \
                        or not isinstance(distance_val, (int, float)) \
                        or not math.isfinite(float(distance_val)) \
                        or float(distance_val) <= 0 \
                        or float(distance_val) > MAX_DISTANCE_M:
                    raise QueryViewError(
                        "bad_param", "distance_m 需 0 < 值 ≤ MAX_DISTANCE_M 的数值",
                        max_distance_m=MAX_DISTANCE_M)
                distance_m = float(distance_val)
        spatial_out = {
            "kind": sp.kind,
            "geometry": sp.geometry,
        }
        if distance_m is not None:
            if sp.kind != "distance_within":
                raise QueryViewError(
                    "bad_spatial", f"{sp.kind} 不接受 distance_m（仅 distance_within）")
            if sp.crs != "utm_auto":
                raise QueryViewError(
                    "bad_spatial", "distance_within 必须 crs='utm_auto'（米距离需显式投影）")
            spatial_out["distance_m"] = (
                distance_m if isinstance(distance_m, dict) else float(distance_m))
            spatial_out["crs"] = sp.crs
        elif sp.kind == "distance_within":
            raise QueryViewError("bad_spatial", "distance_within 需要 distance_m")
        elif sp.crs is not None:
            raise QueryViewError(
                "bad_spatial", f"{sp.kind} 不接受 crs（语义固定为 EPSG:4326 平面）")
        warnings.extend(_check_geometry_structure(sp.geometry))
        if sp.kind == "distance_within":
            warnings.append(f"distance_evaluated_in_utm:{_utm_zone_hint(sp.geometry)}")
        else:
            warnings.append("planar_lonlat_semantics")

    # order / fields：复用既有解析真相。
    order_out: Optional[str] = None
    if definition.order:
        try:
            parse_order_param(definition.order)
        except FeaturePageError as e:
            raise QueryViewError("bad_definition", f"order 非法: {e}") from e
        order_out = definition.order
    fields_out: Optional[List[str]] = None
    if definition.fields:
        seen: set = set()
        ordered: List[str] = []
        for f in definition.fields:
            if not isinstance(f, str) or not f or len(f) > FILTER_MAX_FIELD_LEN:
                raise QueryViewError("bad_definition", "fields 每项需 1-64 字符字段名")
            if any(ord(c) < 0x20 or ord(c) == 0x7F for c in f):
                raise QueryViewError("bad_definition", "fields 含控制字符")
            if f not in seen:
                seen.add(f)
                ordered.append(f)
        fields_out = ordered

    canonical = {
        "schema_version": DEFINITION_SCHEMA_VERSION,
        "source_ref": definition.source_ref,
        "source_revision": definition.source_revision,
        "where": where_out,
        "spatial": spatial_out,
        "order": order_out,
        "fields": fields_out,
    }
    return _Bound(
        canonical=canonical,
        where=where_out,
        spatial=spatial_out,
        order=order_out,
        fields=fields_out,
        warnings=warnings,
        fingerprint_value=fingerprint_of(canonical),
    )


def _utm_zone_hint(geometry: Dict[str, Any]) -> str:
    """按谓词几何质心经度提示 UTM 带（执行层实际选定并披露同值）。"""
    bbox = _bbox_of_geometry(geometry)
    if bbox is None:
        return "utm_auto"
    lon = (bbox[0] + bbox[2]) / 2.0
    lat = (bbox[1] + bbox[3]) / 2.0
    zone = int(math.floor((lon + 180.0) / 6.0)) + 1
    zone = min(max(zone, 1), 60)
    epsg = (32700 if lat < 0 else 32600) + zone
    return f"EPSG:{epsg}"


# ─── 字段引用（资格面：unknown field typed receipt） ───────────────────────


def collect_referenced_fields(resolved: ResolvedQuery) -> List[str]:
    """定义引用的全部字段名（where 叶 + order + fields），去重保序。"""
    fields: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            op = node.get("op")
            if op in ("and", "or"):
                for t in node.get("terms", []):
                    walk(t)
                return
            if op == "not":
                walk(node.get("term"))
                return
            field = node.get("field")
            if isinstance(field, str):
                fields.append(field)

    if resolved.where:
        walk(resolved.where)
    if resolved.order:
        name = resolved.order[1:] if resolved.order.startswith("-") else resolved.order
        fields.append(name)
    if resolved.fields:
        fields.extend(resolved.fields)
    seen: set = set()
    ordered = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


def compile_receipt(
    resolved: ResolvedQuery,
    source_fields: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """编译 receipt：fingerprint + 资格面。

    ``source_fields``（字段名→类型）由 inspect/preview 用源 ref descriptor
    或采样构建；未提供时资格面仅结构（字段存在性在执行面 typed 拒绝，
    receipt 会声明 ``field_eligibility: deferred``）。
    """
    receipt = resolved.to_receipt()
    if source_fields is None:
        receipt["field_eligibility"] = "deferred"
        return receipt
    issues: List[Dict[str, Any]] = []
    numeric_ops = {"gte", "gt", "lte", "lt", "between"}
    for field in collect_referenced_fields(resolved):
        if field not in source_fields:
            issues.append({"code": "unknown_field", "field": field})
            continue
    if issues:
        receipt["field_eligibility"] = "rejected"
        receipt["issues"] = issues
    else:
        receipt["field_eligibility"] = "eligible"
    # 数值算子 × 字符串字段：类型错配在编译面给出（保守：字段类型来自采样）。
    if resolved.where:
        _type_walk(resolved.where, source_fields, numeric_ops, issues)
        if issues:
            receipt["field_eligibility"] = "rejected"
            receipt["issues"] = issues
    return receipt


def _type_walk(node: Dict[str, Any], source_fields: Dict[str, str],
               numeric_ops: set, issues: List[Dict[str, Any]]) -> None:
    op = node.get("op")
    if op in ("and", "or"):
        for t in node.get("terms", []):
            _type_walk(t, source_fields, numeric_ops, issues)
        return
    if op == "not":
        term = node.get("term")
        if isinstance(term, dict):
            _type_walk(term, source_fields, numeric_ops, issues)
        return
    field = node.get("field")
    if not isinstance(field, str):
        return
    ftype = source_fields.get(field)
    if ftype == "string" and op in numeric_ops:
        issues.append({
            "code": "type_mismatch",
            "field": field,
            "detail": f"数值算子 {op} 用在字符串字段上（若字段实际为数值请重新 inspect）",
        })


__all__ = [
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
    "canonical_json",
    "collect_referenced_fields",
    "compile_receipt",
    "definition_from_raw",
    "fingerprint_of",
    "resolve_definition",
]
