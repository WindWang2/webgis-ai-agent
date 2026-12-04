"""Strict 投影类型别名（goal P5 WP2：schema strict 注解收尾）。

工具参数面的可复用注解别名：每个别名 = 真实运行时输入面的 typed union +
``WithJsonSchema`` **等价投影**（上游 Pi strict 拒绝谓词对单节点 ``type``
数组不触发 anyOf 结构化联合拒绝 —— ``constrained-sampling.ts`` 的
``isObjectSchema`` 仅匹配 ``type === "object"`` 字面量，type 数组跳过对象
闸；``items`` 只约束数组实例）。**投影只重排 schema 形状，不改运行时
校验语义** —— 接受面等价性由 ``tests/unit/test_strict_projection_types.py``
对抗用例锁定（含 []/混合深度/元素类型越界等放宽负例）。

纪律（与 PI_UPSTREAM_COMPAT_MATRIX C20 一致）：
- 注解保持合法输入面不变（lax coercion 覆盖数字字符串等 LLM 常见形态）；
- 「旧接受但必然无意义」的形状（如 None/裸标量进 geojson）校验期即响错，
  按模块惯例如实披露；
- 无法等价投影的真实异构语义（开放字典 / 混合深度嵌套数组 union）保持
  生成 anyOf，归 ``typed_non_strict``，fallout 逐桶记录。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

from pydantic.json_schema import WithJsonSchema
from typing_extensions import Annotated

#: GeoJSON 三栖输入（``safe_parse`` 合同：JSON 文本字符串/ref 名 | GeoJSON
#: dict | 要素 dict 列表）。投影：``items`` 逐元素要求 dict，与
#: ``List[Dict[str, Any]]`` 全元素 dict 语义逐项等价。
GeoJSONArg = Annotated[
    Union[str, Dict[str, Any], List[Dict[str, Any]]],
    WithJsonSchema({"type": ["string", "object", "array"],
                    "items": {"type": "object"}}),
]

#: 单点位输入：``[lng, lat]`` 坐标数组 | GeoJSON Point/Feature dict（地址
#: 字符串不在运行时合同内 —— ``NetworkGraphEngine._parse_point`` 只接受
#: 数组/dict，描述文本中的 address 是既存文档漂移，schema 不撒谎）。
PointArg = Annotated[
    Union[Dict[str, Any], List[Union[int, float]]],
    WithJsonSchema({"type": ["object", "array"],
                    "items": {"type": "number"}}),
]

#: 点列表元素：GeoJSON 要素 dict | ``[lng, lat]`` 坐标数组（引擎
#: ``_parse_point`` 合同）。
_PointElem = Union[Dict[str, Any], List[Union[int, float]]]

#: 点/要素列表。元素节点不设 ``minItems``：原 union 对空数组是空认可
#: （``List[Union[int, float]]`` 空列表 vacuous 通过），投影不得收紧。
PointListArg = Annotated[
    List[_PointElem],
    WithJsonSchema({"type": "array",
                    "items": {"type": ["object", "array"],
                              "items": {"type": "number"}}}),
]

#: 图层级输入：FeatureCollection dict（开放字典，要素合并语义必需）|
#: 要素/点位列表。
PointLayerArg = Annotated[
    Union[Dict[str, Any], List[_PointElem]],
    WithJsonSchema({"type": ["object", "array"],
                    "items": {"type": ["object", "array"],
                              "items": {"type": "number"}}}),
]

#: 可选数值列表（``[xmin, ymin, xmax, ymax]`` 边界/距离序列）。
#: ``Optional[List[float]]`` 的生成 anyOf 含数组变体（结构化联合拒绝），
#: 投影为 ``type: ["array","null"]`` 单节点 —— null 与数组都不经 anyOf。
OptNumListArg = Annotated[
    Optional[List[float]],
    WithJsonSchema({"type": ["array", "null"],
                    "items": {"type": "number"}}),
]

#: 可选字符串列表（要素 id 选择集等）。
OptStrListArg = Annotated[
    Optional[List[str]],
    WithJsonSchema({"type": ["array", "null"],
                    "items": {"type": "string"}}),
]

#: 可选开放对象列表（barrier 点/面等：Dict[str, Any] 开放 dict 等价投影
#: 为 ``items: {type: object}`` —— JSON Schema 对象默认允许附加属性）。
OptBarrierListArg = Annotated[
    Optional[List[Dict[str, Any]]],
    WithJsonSchema({"type": ["array", "null"],
                    "items": {"type": "object"}}),
]

#: 多边形输入（``search_poi_polygon`` 合同）：GeoJSON（str/dict）| 坐标列表
#: —— 列表元素为 4 元素 bbox 数值、坐标点（数值/字符串标量，工具体自校验
#: 并给 typed「坐标点」错误）或内层坐标环。**点级合法性校验住工具体**
#: （``test_chinese_maps_split`` 钉定该错误通道），故标量/缺分量点必须能
#: 穿透校验层到达工具体。混合深度 union **不可**等价投影（同
#: ``query_local_poi.polygon``）→ 保持生成 anyOf，归 ``typed_non_strict``。
#: smart union 下字符串不向数值强转（``"39.0"`` 保持 str → 工具体按非数值
#: 点拒绝），与注解前行为一致。
PolygonArg = Union[str, Dict[str, Any],
                   List[Union[int, float, str,
                              List[Union[int, float, str]]]]]

#: 等值面级数：整数级数 | 显式数值等级列表。
LevelsArg = Annotated[
    Union[int, List[float]],
    WithJsonSchema({"type": ["integer", "array"],
                    "items": {"type": "number"}}),
]
