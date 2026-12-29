"""Tests for generate_chart tool"""
import json

import pytest

from app.tools.chart import generate_chart


def test_bar_chart():
    data = json.dumps([{"name": "海淀", "value": 45}, {"name": "朝阳", "value": 38}])
    result = generate_chart(chart_type="bar", title="学校数量", data=data)
    assert "chart" in result
    chart = result["chart"]
    assert chart["type"] == "bar"
    assert chart["title"] == "学校数量"
    assert len(chart["data"]) == 2
    assert chart["data"][0]["name"] == "海淀"
    assert chart["data"][0]["value"] == 45


def test_pie_chart():
    data = json.dumps([{"name": "学校", "value": 30}, {"name": "医院", "value": 20}])
    result = generate_chart(chart_type="pie", title="POI分布", data=data)
    assert result["chart"]["type"] == "pie"
    assert len(result["chart"]["data"]) == 2


def test_scatter_chart():
    data = json.dumps([{"name": "A", "x": 1.5, "y": 3.2}, {"name": "B", "x": 2.1, "y": 4.8}])
    result = generate_chart(chart_type="scatter", title="分布", data=data)
    assert result["chart"]["type"] == "scatter"
    assert result["chart"]["data"][0]["x"] == 1.5


def test_line_chart():
    data = json.dumps([{"name": "1月", "value": 10}, {"name": "2月", "value": 20}])
    result = generate_chart(chart_type="line", title="趋势", data=data)
    assert result["chart"]["type"] == "line"


def test_optional_labels():
    data = json.dumps([{"name": "A", "value": 1}])
    result = generate_chart(chart_type="bar", title="T", data=data, x_label="X轴", y_label="Y轴")
    assert result["chart"]["x_label"] == "X轴"
    assert result["chart"]["y_label"] == "Y轴"


def test_invalid_chart_type():
    data = json.dumps([{"name": "A", "value": 1}])
    # V4：radar 已入 native kind 词表（原 V3 用例）；真正未知的类型仍拒绝
    result = generate_chart(chart_type="hologram", title="T", data=data)
    assert "error" in result


def test_v4_native_chart_kinds_accepted():
    data = json.dumps([{"name": "A", "value": 1}, {"name": "B", "value": 2}])
    for kind in ("radar", "donut", "horizontal_bar", "stacked_bar"):
        result = generate_chart(chart_type=kind, title="T", data=data)
        assert "error" not in result, f"{kind}: {result}"
        assert result["chart"]["type"] == kind


def test_v4_planned_chart_kind_honest_rejection():
    data = json.dumps([{"name": "A", "value": 1}])
    result = generate_chart(chart_type="violin", title="T", data=data)
    assert "error" in result
    assert "planned" in result["error"]
    assert "box_plot" in result["error"]


def test_v4_chart_kind_alias_resolved():
    data = json.dumps([{"name": "A", "value": 1}])
    result = generate_chart(chart_type="hbar", title="T", data=data)
    assert "error" not in result
    assert result["chart"]["type"] == "horizontal_bar"


def test_invalid_data_json():
    result = generate_chart(chart_type="bar", title="T", data="not json")
    assert "error" in result


def test_empty_data():
    result = generate_chart(chart_type="bar", title="T", data="[]")
    assert "error" in result


# ─── GeoJSON / ref / 字段映射契约（2026-08-25 会话：LLM 传 ref + x_field/y_field 被旧契约拒绝）───

def _fc():
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"ct_name": "武侯区", "primary_school_count": 88}},
            {"type": "Feature", "properties": {"ct_name": "锦江区", "primary_school_count": 62}},
        ],
    }


def test_geojson_fc_with_field_mapping():
    result = generate_chart(chart_type="bar", title="成都市各区县小学数量分布",
                            data=_fc(), x_field="ct_name", y_field="primary_school_count")
    assert "chart" in result, result
    assert result["chart"]["data"] == [
        {"name": "武侯区", "value": 88.0},
        {"name": "锦江区", "value": 62.0},
    ]


def test_geojson_scatter_mapping():
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"name": "a", "pop": 100, "area": 5}},
            {"type": "Feature", "properties": {"name": "b", "pop": 300, "area": 9}},
        ],
    }
    result = generate_chart(chart_type="scatter", title="相关性", data=fc,
                            x_field="area", y_field="pop", name_field="name")
    assert "chart" in result, result
    assert result["chart"]["data"][0] == {"name": "a", "x": 5.0, "y": 100.0}


def test_type_alias():
    data = json.dumps([{"name": "A", "value": 1}])
    result = generate_chart(type="bar", title="T", data=data)
    assert "chart" in result
    assert result["chart"]["type"] == "bar"


def test_geojson_without_y_field_errors():
    result = generate_chart(chart_type="bar", title="T", data=_fc())
    assert "error" in result
    assert "y_field" in result["error"]


def test_geojson_non_numeric_value_errors():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "a", "n": "abc"}},
    ]}
    result = generate_chart(chart_type="bar", title="T", data=fc, y_field="n")
    assert "error" in result


def test_numeric_string_values_coerced():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "a", "n": "42"}},
    ]}
    result = generate_chart(chart_type="bar", title="T", data=fc, y_field="n")
    assert result["chart"]["data"][0]["value"] == 42.0


def test_unresolved_ref_string_errors():
    result = generate_chart(chart_type="bar", title="T", data="ref:geojson-doesnotexist")
    assert "error" in result
    assert "解引用" in result["error"]


def test_plain_records_with_field_mapping():
    """会话实录形态：裸记录数组（无 Feature 包装）+ 字段映射。"""
    records = [
        {"ct_name": "武侯区", "primary_school_count": 88},
        {"ct_name": "锦江区", "primary_school_count": 62},
    ]
    result = generate_chart(chart_type="bar", title="成都市各区县小学数量分布",
                            data=records, x_field="ct_name", y_field="primary_school_count")
    assert "chart" in result, result
    assert result["chart"]["data"] == [
        {"name": "武侯区", "value": 88.0},
        {"name": "锦江区", "value": 62.0},
    ]


def test_records_json_string_with_fields():
    result = generate_chart(chart_type="bar", title="T",
                            data='[{"name":"a","n":1},{"name":"b","n":2}]',
                            y_field="n")
    assert result["chart"]["data"][0] == {"name": "a", "value": 1.0}


def test_name_value_points_without_fields_unchanged():
    """不带映射字段的既有 {name,value} 形态维持原校验路径。"""
    result = generate_chart(chart_type="bar", title="T",
                            data=[{"name": "A", "value": 3}])
    assert result["chart"]["data"] == [{"name": "A", "value": 3}]


def test_geojson_fc_samples_before_mapping():
    """#1388 P02: 超大 FeatureCollection 先采样再映射，而不是扫完全部再报错。"""
    from app.tools.chart import MAX_DATA_POINTS

    n = MAX_DATA_POINTS + 100
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"name": f"n{i}", "n": i}}
            for i in range(n)
        ],
    }
    result = generate_chart(chart_type="bar", title="T", data=fc, y_field="n")
    assert "chart" in result, result
    assert len(result["chart"]["data"]) == MAX_DATA_POINTS
    assert result["chart"]["data"][0]["value"] == 0.0
    assert result["chart"]["data"][-1]["value"] == float(MAX_DATA_POINTS - 1)
    assert result["sampled_from"] == n
    assert result["sampled_to"] == MAX_DATA_POINTS


def test_too_many_name_value_points_still_errors():
    """已是 {name,value} 的超长数组仍走点数上限错误（无需字段映射）。"""
    from app.tools.chart import MAX_DATA_POINTS

    data = [{"name": str(i), "value": i} for i in range(MAX_DATA_POINTS + 1)]
    result = generate_chart(chart_type="bar", title="T", data=data)
    assert "error" in result
    assert "Too many data points" in result["error"]


# ─── P3: 预解析 list/dict（含 registry 解引用的 ref 本体）也必须过 100KB 载荷门 ───

def test_pre_parsed_list_over_payload_limit_errors():
    """预解析 list 不得绕过 MAX_DATA_PAYLOAD_SIZE：点名长度无界即 DoS。"""
    from app.tools.chart import MAX_DATA_PAYLOAD_SIZE

    # 单点名 ~200KB：点数远低于 500 上限，未修复时直接生成图表
    big = "x" * (MAX_DATA_PAYLOAD_SIZE * 2)
    result = generate_chart(
        chart_type="bar", title="T", data=[{"name": big, "value": 1}],
    )
    assert "error" in result
    assert "too large" in result["error"]


def test_pre_parsed_dict_over_payload_limit_errors():
    """预解析 dict（FeatureCollection 本体，ref 解引用形态）同受 100KB 门约束。"""
    from app.tools.chart import MAX_DATA_PAYLOAD_SIZE

    big = "y" * (MAX_DATA_PAYLOAD_SIZE * 2)
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"name": "a", "n": 1, "blob": big}},
        ],
    }
    result = generate_chart(chart_type="bar", title="T", data=fc, y_field="n")
    assert "error" in result
    assert "too large" in result["error"]


@pytest.mark.asyncio
async def test_generate_chart_tool_samples_large_fc_off_loop():
    """#1388 P02: async 注册面同样先采样；映射在 to_thread 中执行。"""
    from app.tools.chart import MAX_DATA_POINTS, generate_chart_tool

    n = MAX_DATA_POINTS + 50
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"name": f"n{i}", "n": i}}
            for i in range(n)
        ],
    }
    result = await generate_chart_tool(
        chart_type="bar", title="T", data=fc, y_field="n",
    )
    assert "chart" in result, result
    assert len(result["chart"]["data"]) == MAX_DATA_POINTS
    assert result["sampled_from"] == n


# ── QA-25 Case-07/24：多序列嵌套 data 输入（平台缺口#5 修复）────────────


def test_multi_series_nested_data_produces_series_field():
    """多序列嵌套 [{name, data:[{name,value}]}] → chart.series 透出，data 置空。

    QA-25 两案死因：潮位双曲线/多年对比等天然多序列场景，agent 按直觉嵌套
    传入却被逐点校验误杀（series 对象缺 value → Invalid data point）。
    """
    payload = json.dumps([
        {"name": "实测水位", "data": [{"name": "00:00", "value": 0.5}, {"name": "01:00", "value": 0.9}]},
        {"name": "天文潮预报", "data": [{"name": "00:00", "value": 0.6}, {"name": "01:00", "value": 1.0}]},
    ])
    result = generate_chart(chart_type="line", title="潮位", data=payload)
    assert "error" not in result, result.get("error")
    chart = result["chart"]
    assert chart["type"] == "line"
    assert isinstance(chart.get("series"), list) and len(chart["series"]) == 2
    assert chart["series"][0]["name"] == "实测水位"
    assert chart["series"][0]["data"][0] == {"name": "00:00", "value": 0.5}
    assert chart["data"] == []


def test_multi_series_rejects_missing_inner_data():
    payload = json.dumps([{"name": "A"}, {"name": "B", "data": []}])
    result = generate_chart(chart_type="line", title="T", data=payload)
    assert "error" in result


def test_multi_series_rejects_bad_point():
    payload = json.dumps([
        {"name": "A", "data": [{"name": "x"}]},
    ])
    result = generate_chart(chart_type="line", title="T", data=payload)
    assert "error" in result


def test_single_series_shape_unchanged():
    """既有单序列 [{name,value}] 路径零漂移。"""
    data = json.dumps([{"name": "1月", "value": 10}])
    result = generate_chart(chart_type="line", title="趋势", data=data)
    assert "error" not in result
    assert result["chart"]["data"][0]["value"] == 10
    assert not result["chart"].get("series")
