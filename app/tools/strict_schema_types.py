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
#: ``List[Dict[str, Any]]`` 全元素 dict 语义逐项等价。ADR-0335 WP2：items
#: 写作**单元素 type 数组** ``["object"]``（JSON Schema 2020-12 §6.1.1 与
#: 单值 type 语义全等）—— vendor makeStrictJsonSchema 的对象闭合闸是
#: ``type === "object"`` 字面量全等（constrained-sampling.ts L97），单值
#: 裸对象会被闭合为只接受 ``{}``（D6/P0），type 数组原样透传（37 个既有
#: eligible 工具同款先例）。
GeoJSONArg = Annotated[
    Union[str, Dict[str, Any], List[Dict[str, Any]]],
    WithJsonSchema({"type": ["string", "object", "array"],
                    "items": {"type": ["object"]}}),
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
#: 为 ``items: {type: ["object"]}`` —— JSON Schema 对象默认允许附加属性；
#: 单元素 type 数组避开 vendor 裸对象闭合闸，ADR-0335 WP2，见 GeoJSONArg 注）。
OptBarrierListArg = Annotated[
    Optional[List[Dict[str, Any]]],
    WithJsonSchema({"type": ["array", "null"],
                    "items": {"type": ["object"]}}),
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

# ── P4 波次（GOAL-20261204-P4，ADR-0325）新增别名 ─────────────────────────
# 机制与 P5 相同：WithJsonSchema 只重排 schema 形状，运行时 core schema 不变。
# 关键事实（上游谓词 + RFC 6901 语义）：pydantic 对 Dict[str, Any]/dict 生成
# ``additionalProperties: true``，上游 strict 谓词把**任何**非 false 的
# additionalProperties 拒之门外；而 JSON Schema 里该键缺席 = 默认允许附加
# 属性 —— 删除该键是语义 no-op（P5 OptBarrierListArg 注释同款背书）。
# 对 ``Dict[str, X]``（值类型已知）删除 additionalProperties 则会从公告契约
# 抹掉值类型 = 真「删约束」（C20 禁止）→ 这类保持 typed_non_strict。
# ⚠️ wire 面警示（ADR-0328 review P0；ADR-0335 WP2 修订；ADR-0337 WP1 收尾）：
# 开放字典投影的**单值裸对象节点**（``{"type":"object"}`` 无 properties）在上
# 游 strict **变换**（vendor makeJsonSchemaNodeStrict 末尾 required=[] +
# additionalProperties=false）下会被闭合为只接受 ``{}``。本文件 items 位已
# 全部改写为**单元素 type 数组** ``{"type":["object"]}``（JSON Schema 语义
# 全等、vendor 对象闸字面量全等不命中 → 原样透传，127 工具由此恢复 strict
# 上送资格）；**根位** ``DictArg`` 同款投影（ADR-0337 WP1：52 工具全量翻转
# ——50 根位 + 2 深层，模拟验证 0 新谓词违规、0 残留闭合面；optout_transform_
# _unsafe 清零）。strict 上送（PI_PROVIDER_STRICT_TOOLS 缺省启用）对真实
# 后端的 type 数组接受度与 37 个既有 eligible 先例同风险类，ADR-0328 单次
# 去 strict 回落兜底。

#: 单点开放对象（payload/manifest/options 型 ``Dict[str, Any]``）。
#: ADR-0337 WP1：单值裸对象 → 单元素 type 数组（§6.1.1 语义全等；vendor
#: 对象闸字面量全等不命中 → 透传，不闭合）；运行时 ``Dict[str, Any]`` lax
#: 校验不变（WithJsonSchema 只重排生成 schema）。
DictArg = Annotated[
    Dict[str, Any],
    WithJsonSchema({"type": ["object"]}),
]

#: 可选开放对象。
OptDictArg = Annotated[
    Optional[Dict[str, Any]],
    WithJsonSchema({"type": ["object", "null"]}),
]

#: 开放对象列表（``List[Dict[str, Any]]``；Optional 版直接复用 OptBarrierListArg）。
DictListArg = Annotated[
    List[Dict[str, Any]],
    WithJsonSchema({"type": "array", "items": {"type": ["object"]}}),
]

#: 可选开放对象列表。
#: 键型披露：原 ``list[dict]`` 裸注解对非字符串键（如 ``{1: 'v'}``）lax
#: 接受；投影按 JSON 工具调用面键恒为 str 收窄为 ``Dict[str, Any]``
#: （JSON 序列化面不可达的形态，运行时 JSON 工具调用无法产生非 str 键）。
OptDictListArg = Annotated[
    Optional[List[Dict[str, Any]]],
    WithJsonSchema({"type": ["array", "null"], "items": {"type": ["object"]}}),
]

#: 可选整数列表（id/索引序列等）。
OptIntListArg = Annotated[
    Optional[List[int]],
    WithJsonSchema({"type": ["array", "null"], "items": {"type": "integer"}}),
]

#: 可选数值矩阵（``Optional[List[List[float]]]`` —— sar lut / 点集 / 框集）。
OptNumMatrixArg = Annotated[
    Optional[List[List[float]]],
    WithJsonSchema({"type": ["array", "null"],
                    "items": {"type": "array", "items": {"type": "number"}}}),
]

#: 数据集输入（temporal 引擎合同：``_parse`` 只收 dict / 裸列表，不收 str）。
DatasetArg = Annotated[
    Union[Dict[str, Any], List[Any]],
    WithJsonSchema({"type": ["object", "array"]}),
]

#: 字符串 | 开放对象（文件本地解析器：JSON 文本或已解析 dict）。
StrDictArg = Annotated[
    Union[str, Dict[str, Any]],
    WithJsonSchema({"type": ["string", "object"]}),
]

#: 可选字符串 | 开放对象。
OptStrDictArg = Annotated[
    Optional[Union[str, Dict[str, Any]]],
    WithJsonSchema({"type": ["string", "object", "null"]}),
]

#: 真 passthrough：任意 JSON 值（schema 等价 Any 的七类型枚举，零收窄）。
#: 供工具体原样透传给解释器的 body 类参数使用（parent_value/expression）。
AnyJsonArg = Annotated[
    Any,
    WithJsonSchema({"type": ["string", "number", "integer", "boolean",
                             "array", "object", "null"]}),
]

#: 一维数值数组（``List[float]`` 实校验；lax 与 np.asarray(dtype=float) 的
#: 数字字符串收窄一致）。engine 侧 ``_as_array`` 语义的 1-D 形态。
NumListArg = Annotated[
    List[float],
    WithJsonSchema({"type": "array", "items": {"type": "number"}}),
]

#: 含缺口的一维数值序列（``ts_smooth_gapfill.values``：元素级 null = 缺口）。
#: JSON 无法表达 NaN/±Inf，而算法库以 NaN/None/±Inf 识别缺口 —— 收紧成
#: ``List[float]`` 会让「缺口填补」在 dispatch 面不可达（null 被参数模型
#: 拒绝）。元素 ``type`` 用数组单节点 ``["number","null"]``（ADR-0325：
#: 不经 anyOf；typed 节点，strict 卫生谓词不判 bare）。
NullableNumListArg = Annotated[
    List[Optional[float]],
    WithJsonSchema({"type": "array", "items": {"type": ["number", "null"]}}),
]

#: 任意深度数值数组声明（``np.asarray(x, dtype=float)`` 合同；T×H×W 立方
#: 等）。**运行时仍是 Any**（schema 只声明 array 形状）—— 深度/元素类型由
#: engine 的 ``_as_array`` 以 typed 错误通道裁决，pydantic 不重复收紧。
NumArrayArg = Annotated[
    Any,
    WithJsonSchema({"type": "array"}),
]

#: 可选任意深度数值数组声明。
OptNumArrayArg = Annotated[
    Optional[Any],
    WithJsonSchema({"type": ["array", "null"]}),
]

#: 逗号分隔数值字符串 | 数值列表（``str | list[float]`` 双栖参数，
#: azimuths 型；字符串解析在工具体）。
StrOrNumListArg = Annotated[
    Optional[Union[str, List[float]]],
    WithJsonSchema({"type": ["string", "array", "null"],
                    "items": {"type": "number"}}),
]

#: 裸列表 | 字符串（``list | str`` 双栖：工具体自行解析元素；列表元素
#: 不收紧 —— 原 ``list`` 注解对元素无约束）。
StrOrListArg = Annotated[
    Union[list, str],
    WithJsonSchema({"type": ["array", "string"]}),
]

#: 裸列表（原 ``list`` 注解；元素不收紧，只声明数组形状）。
BareListArg = Annotated[
    list,
    WithJsonSchema({"type": "array"}),
]

#: 可选裸列表（原 ``Optional[list]`` 注解）。
OptBareListArg = Annotated[
    Optional[list],
    WithJsonSchema({"type": ["array", "null"]}),
]

#: 可选任意元素列表（原 ``Optional[List[Any]]`` —— pydantic 对它生成
#: anyOf[数组, null] 结构化联合 + 空 items（#12049 裸节点），投影为单节点
#: ``type: ["array","null"]``：键删除是语义 no-op（缺席 items = 任意元素，
#: 与空 schema items 等价）。逐元素校验住工具体（与 NumArrayArg 同纪律）。
OptAnyListArg = Annotated[
    Optional[List[Any]],
    WithJsonSchema({"type": ["array", "null"]}),
]

#: 边界框（``[minx, miny, maxx, maxy]`` 数值列表 | 逗号分隔数字字符串
#: —— 服务层 ``_parse_bbox`` 双栖合同；P1-2 清偿：原裸 ``bbox`` 注解的
#: 字符串形态是合法输入，必须保留）。长度 4 随 schema 声明。
BboxArg = Annotated[
    Union[str, List[float]],
    WithJsonSchema({"type": ["string", "array"],
                    "items": {"type": "number"},
                    "minItems": 4, "maxItems": 4}),
]
