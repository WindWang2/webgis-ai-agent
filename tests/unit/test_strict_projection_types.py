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
    GeoJSONArg,
    LevelsArg,
    OptNumListArg,
    PointArg,
    PointLayerArg,
    PointListArg,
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
