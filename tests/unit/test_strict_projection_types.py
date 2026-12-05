"""strict 投影类型别名等价性锁定（goal P5 WP2）。

每个别名的 ``WithJsonSchema`` 投影必须与原 typed union 运行时接受面**逐项
等价**：合法输入直通、放宽负例（[]/混合深度/元素类型越界/标量进容器）全部
拒绝。同时锁定投影后的 schema 通过上游完整 strict 拒绝谓词（复用
``test_pi_native_surface`` 的移植）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

import pytest
from pydantic import BaseModel, Field

from app.tools.strict_schema_types import (
    AnyJsonArg,
    BareListArg,
    BboxArg,
    DatasetArg,
    DictArg,
    DictListArg,
    GeoJSONArg,
    LevelsArg,
    NumArrayArg,
    NumListArg,
    OptAnyListArg,
    OptBareListArg,
    OptDictArg,
    OptDictListArg,
    OptIntListArg,
    OptNumArrayArg,
    OptNumListArg,
    OptNumMatrixArg,
    OptStrDictArg,
    PointArg,
    PointLayerArg,
    PointListArg,
    StrDictArg,
    StrOrListArg,
    StrOrNumListArg,
)
from tests.unit.test_pi_native_surface import _strict_reject_nodes

# 原始 union（无投影）—— 等价性的「基准面」。
_RawGeoJSON = Union[str, Dict[str, Any], List[Dict[str, Any]]]
_RawPoint = Union[Dict[str, Any], List[Union[int, float]]]
_RawPointElem = Union[Dict[str, Any], List[Union[int, float]]]
_RawPointList = List[_RawPointElem]
_RawPointLayer = Union[Dict[str, Any], List[_RawPointElem]]
_RawOptNumList = Optional[List[float]]
_RawLevels = Union[int, List[float]]
# P4 波次新增别名的基准面。
_RawDict = Dict[str, Any]
_RawOptDict = Optional[Dict[str, Any]]
_RawDictList = List[Dict[str, Any]]
_RawOptDictList = Optional[List[Dict[str, Any]]]
_RawOptIntList = Optional[List[int]]
_RawOptNumMatrix = Optional[List[List[float]]]
_RawDataset = Union[Dict[str, Any], List[Any]]
_RawStrDict = Union[str, Dict[str, Any]]
_RawOptStrDict = Optional[Union[str, Dict[str, Any]]]
_RawAny = Any
_RawNumList = List[float]
_RawNumArray = Any          # NumArrayArg 运行时保持 Any（engine _as_array 裁决）
_RawOptNumArray = Optional[Any]
_RawStrOrNumList = Optional[Union[str, List[float]]]
_RawStrOrList = Union[list, str]
_RawBareList = list
_RawOptBareList = Optional[list]
_RawOptAnyList = Optional[List[Any]]
_RawBbox = Union[str, List[float]]

_CASES = {
    "GeoJSONArg": (_RawGeoJSON, GeoJSONArg, [
        ('{"type":"FeatureCollection"}', True),
        ('ref:dataset-1', True),
        ({"type": "Feature"}, True),
        ([{"type": "Feature"}, {"type": "Feature"}], True),
        ([], True),                                # safe_parse 接受空列表
        ([1, 2], False),                           # 元素非 dict
        ([{"a": 1}, 2], False),                    # 混合元素
        (42, False), (None, False), ({"a": {"deep": [1]}}, True),
    ]),
    "PointArg": (_RawPoint, PointArg, [
        ([104.0, 30.6], True),
        ([104, 30], True),
        ({"coordinates": [104.0, 30.6]}, True),
        ({"type": "Feature", "geometry": {"coordinates": [1.0, 2.0]}}, True),
        ("成都市", False),                          # 地址串不在运行时合同
        ([104.0, "x"], False),
        ([104.0, 30.6, 5.0], True),                # _parse_point 接受 ≥2
        ([], True),                                # List[...] 空列表空认可（运行期报点位格式）
        (42, False), (None, False),
    ]),
    "PointListArg": (_RawPointList, PointListArg, [
        ({"coordinates": [1.0, 2.0]}, False),      # dict 不自动包成列表
        ([[104.0, 30.6], [104.2, 30.8]], True),
        ([{"a": 1}, [104.0, 30.6]], True),
        ([], True),                                # 空点列表 vacuous 通过
        ([[]], True),                              # 元素 [] 经 List[num] 空认可
        ([[104.0], ["x"]], False),                 # 元素混合类型
        ([["a", "b"]], False),                     # 坐标元素含字符串
        (["成都市"], False),                        # 元素字符串越界
        ([[1, [2]]], False),                       # 元素嵌套越界
        ([42], False),
    ]),
    "PointLayerArg": (_RawPointLayer, PointLayerArg, [
        ({"type": "FeatureCollection", "features": []}, True),
        ([{"type": "Feature"}], True),
        ([[104.0, 30.6]], True),
        ({"type": "Feature"}, True),
        ([], True), ([[]], True),                  # 空列表/空元素 vacuous
        ([[1, 2], "x"], False),
        ("ref:layer", False),                      # 图层串不在引擎 _layer_items 合同
        (None, False),
    ]),
    "OptNumListArg": (_RawOptNumList, OptNumListArg, [
        (None, True),
        ([100.0, 200.0], True),
        ([100, 200], True),
        ([100, "200"], True),                      # lax coercion：数字字符串
        (["abc"], False),
        ([100, [200]], False),
        (100, False),
    ]),
    "LevelsArg": (_RawLevels, LevelsArg, [
        (8, True),
        ([100.0, 200.0], True),
        ([100, 200], True),
        (8.5, False),                              # 非整数标量越界
        ([100, "x"], False),
        ("8", True),                               # lax coercion：整数字符串
    ]),
    # ── P4 波次（GOAL-20261204-P4）新增别名 ──────────────────────────────
    "DictArg": (_RawDict, DictArg, [
        ({}, True),
        ({"a": 1}, True),
        ({"a": {"deep": [1, {"x": None}]}}, True),
        ([{"a": 1}], False),                       # 列表不是 dict
        ("payload", False),
        (42, False), (None, False),
        ({"a": "1"}, True),                        # 值 Any：任意形状放行
    ]),
    "OptDictArg": (_RawOptDict, OptDictArg, [
        (None, True),
        ({}, True),
        ({"options": {"style": "dark"}}, True),
        ("options", False),
        ([], False),
    ]),
    "DictListArg": (_RawDictList, DictListArg, [
        ([], True),
        ([{"a": 1}], True),
        ([{"a": 1}, {"b": 2}], True),
        ([{"a": 1}, 2], False),                    # 混合元素
        ({"a": 1}, False),                         # dict 不自动包列表
        ([["a"]], False),                          # 元素是列表
    ]),
    "OptDictListArg": (_RawOptDictList, OptDictListArg, [
        (None, True),
        ([{"a": 1}], True),
        ([], True),
        ([1], False),
    ]),
    "OptIntListArg": (_RawOptIntList, OptIntListArg, [
        (None, True),
        ([1, 2], True),
        ([1, "2"], True),                          # lax coercion：整数字符串
        ([1.0], True),                             # 整值 float lax 通过
        ([1.5], False),                            # 非整 float 越界
        (["x"], False),
        (1, False),                                # 标量不是列表
    ]),
    "OptNumMatrixArg": (_RawOptNumMatrix, OptNumMatrixArg, [
        (None, True),
        ([[1.0, 2.0], [3.0, 4.0]], True),
        ([[1, 2]], True),
        ([["1.0", 2]], True),                      # lax coercion
        ([[1, [2]]], False),                       # 混合深度越界
        ([[]], True),                              # 空内层 vacuous（运行期再校验形状）
        ([1.0], False),                            # 元素是标量
        ([1, 2], False),                           # 顶层元素非列表
    ]),
    "DatasetArg": (_RawDataset, DatasetArg, [
        ({"features": []}, True),
        ({"rows": [{"v": 1}]}, True),
        ([], True),
        ([{"a": 1}, [1, 2], "mixed"], True),       # List[Any]：元素任意
        ("dataset-name", False),                   # 引擎合同不收 str
        (42, False), (None, False),
    ]),
    "StrDictArg": (_RawStrDict, StrDictArg, [
        ('{"type":"LayerSymbol"}', True),
        ("ref:layer-symbol", True),
        ({"kind": "symbol"}, True),
        ([{"kind": "symbol"}], False),
        (42, False), (None, False),
    ]),
    "OptStrDictArg": (_RawOptStrDict, OptStrDictArg, [
        (None, True),
        ("source-profile.json", True),
        ({"profile": "default"}, True),
        ([], False),
    ]),
    "AnyJsonArg": (_RawAny, AnyJsonArg, [
        (None, True),
        (42, True),
        ("text", True),
        (True, True),
        ([1, [2, {"deep": None}]], True),
        ({"a": {"b": [1]}}, True),
        (object(), True),                          # Any 无 JSON 约束（运行时 passthrough）
    ]),
    # ── P2-1 清偿：P4 新增别名等价用例补齐（7 + BboxArg） ────────────────
    "NumListArg": (_RawNumList, NumListArg, [
        ([104.0, 30.6, 105.0, 31.0], True),
        ([1, 2, 3], True),
        (["104.0", "30.6"], True),                 # lax coercion（与 np.asarray 数字串一致）
        ([104.0, "x"], False),
        ("104.0,30.6", False),                     # 字符串不在 NumList 合同（见 BboxArg）
        (104.0, False),
        ([], True),                                # 空列表 vacuous（运行期再校验）
    ]),
    "NumArrayArg": (_RawNumArray, NumArrayArg, [
        ([[[1.0, 2.0], [3.0, 4.0]]], True),        # T×H×W 立方（多深度）
        ([1, 2, 3], True),
        ([1, "2.5", [3]], True),                   # Any：任意嵌套/混合放行
        ("not-array", True),                       # 运行时 Any —— engine 以 typed 错误裁决
        ({"k": 1}, True),
        (None, True),
    ]),
    "OptNumArrayArg": (_RawOptNumArray, OptNumArrayArg, [
        (None, True),
        ([[1.0], [2.0, 3.0]], True),
        (42, True),                                # 同上：运行时 Any
        ("x", True),
    ]),
    "StrOrNumListArg": (_RawStrOrNumList, StrOrNumListArg, [
        (None, True),
        ("0,45,90,135", True),                     # azimuths 逗号分隔串（工具体解析）
        ([0.0, 45.0, 90.0], True),
        ([0, 45], True),
        ([0, "x"], False),                         # 列表分支元素越界
        ({"az": 1}, False),
        ([], True),
    ]),
    "StrOrListArg": (_RawStrOrList, StrOrListArg, [
        ([[104.0, 30.6], [105.0, 31.2]], True),    # 裸列表（元素任意，工具体解析）
        ("POLYGON((1 1, 2 2))", True),
        ([{"v": 1}, 2, "mixed"], True),            # list 无元素约束
        ({"a": 1}, False),                         # dict 不在合同
        (42, False), (None, False),
    ]),
    "BareListArg": (_RawBareList, BareListArg, [
        ([], True),
        ([{"a": 1}, 2, "x"], True),                # 元素任意（原 list 注解无约束）
        (("a", "b"), True),                        # pydantic 裸 list lax 收元组（raw 同认可）
        ("records", False),
        ({}, False),
    ]),
    "OptBareListArg": (_RawOptBareList, OptBareListArg, [
        (None, True),
        ([1, "mixed"], True),
        ([{"k": "v"}], True),
        ("list", False),
        (0, False),
    ]),
    "OptAnyListArg": (_RawOptAnyList, OptAnyListArg, [
        # P4 第三波（GOAL-20261205-P4）：Optional[List[Any]] 的 anyOf 结构化
        # 联合 + 空 items → 单节点 ["array","null"]；接受面逐项等价。
        (None, True),
        ([1, "mixed", {"k": "v"}], True),
        ([], True),
        ([[1, [2]]], True),                        # 任意嵌套（raw 同认可）
        ("list", False),
        (0, False),
        ({}, False),
    ]),
    "BboxArg": (_RawBbox, BboxArg, [
        # P1-2 清偿：字符串 bbox 是服务层 _parse_bbox 的合法输入（_BBOX_RE）
        ("104.0,30.6,105.0,31.0", True),
        ("[104.0, 30.6, 105.0, 31.0]", True),      # 可选方括号形态
        ([104.0, 30.6, 105.0, 31.0], True),
        ([104, 30, 105, 31], True),
        ([104.0, "30.6", 105.0, 31.0], True),      # lax coercion
        ("104.0,30.6,105.0", True),               # 注解层 str 分支放行；非 4 数由服务层 _BBOX_RE typed 拒（错误通道不变）
        ([104.0, 30.6, 105.0], True),              # 长度约束住 schema 声明；运行时长度校验在服务 _parse_bbox（raw 同认可）
        ([104.0, 30.6, 105.0, 31.0, 32.0], True),   # 同上：运行时无长度闸（服务层裁决），schema 声明 4 项
        ([104.0, "x", 105.0, 31.0], False),
        ({"minx": 104.0}, False),
        (None, False),
    ]),
}


@pytest.mark.parametrize("alias_name", sorted(_CASES))
def test_projection_acceptance_equivalence(alias_name: str):
    raw_type, projected_type, cases = _CASES[alias_name]

    class Raw(BaseModel):
        v: raw_type = Field(default=None)

    class Projected(BaseModel):
        v: projected_type = Field(default=None)

    for value, expected in cases:
        try:
            Raw.model_validate({"v": value})
            raw_ok = True
        except Exception:
            raw_ok = False
        try:
            Projected.model_validate({"v": value})
            proj_ok = True
        except Exception:
            proj_ok = False
        assert proj_ok == raw_ok == expected, (
            f"{alias_name}({value!r}): raw={raw_ok} projected={proj_ok} "
            f"expected={expected}"
        )


@pytest.mark.parametrize("alias_name", sorted(_CASES))
def test_projection_schemas_are_strict_clean(alias_name: str):
    raw_type, projected_type, _cases = _CASES[alias_name]

    class Projected(BaseModel):
        v: projected_type = Field(default=None)

    schema = Projected.model_json_schema()["properties"]["v"]
    rejects = _strict_reject_nodes(schema)
    assert not rejects["bare"], f"{alias_name}: bare {rejects['bare']}"
    assert not rejects["keyword"], f"{alias_name}: keyword {rejects['keyword']}"
    assert not rejects["other"], f"{alias_name}: other {rejects['other']}"
