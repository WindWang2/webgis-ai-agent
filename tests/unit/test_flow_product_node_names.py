"""OD 行自带的名称列 → 节点标注用名称而不是业务 id（视觉闭环 QA Case 9 r17）。

缺陷现场：上传的 OD 表每行都带 origin_name / destination_name（片区名、校名），
但节点名称只认单独的节点表；没有节点表就回落成业务 id —— 图上 69 个节点顶着
"R016" / "B0FFGKQADM" 一类的 id。
"""
from app.services.flow_product import FlowProductConfig, build_flow_product


def _row(o_id, o_name, d_id, d_name, w, **extra):
    r = {
        "origin_id": o_id, "origin_lng": 104.0, "origin_lat": 30.0,
        "destination_id": d_id, "destination_lng": 104.1, "destination_lat": 30.1,
        "weight": w,
    }
    if o_name is not None:
        r["origin_name"] = o_name
    if d_name is not None:
        r["destination_name"] = d_name
    r.update(extra)
    return r


def _build(rows, nodes=None, **cfg_kw):
    return build_flow_product(
        {"type": "od_table", "rows": rows},
        FlowProductConfig(**cfg_kw),
        source_scope="test-scope",
        source_revision=1,
        node_payload=nodes,
    )


def _names(res):
    return {f["properties"]["legacy_id"]: f["properties"]["name"] for f in res.node_fc["features"]}


def test_row_names_label_nodes_without_a_node_table():
    rows = [
        _row("R016", "新都区·方营路片区", "B0FFHX58VG", "新都区北星小学", 120),
        _row("R045", "双流区·葛陌路片区", "B0FFHX58VG", "新都区北星小学", 80),
    ]
    assert _names(_build(rows)) == {
        "R016": "新都区·方营路片区",
        "R045": "双流区·葛陌路片区",
        "B0FFHX58VG": "新都区北星小学",
    }


def test_first_non_empty_row_name_wins_and_conflicts_do_not_error():
    # 同一节点的名称列不一致：取首次出现的非空名称（确定性），不报错。
    rows = [
        _row("A", "甲片区", "B", "乙小学", 10),
        _row("A", "甲片区（别名）", "B", "", 5),
        _row("A", None, "B", "丙小学", 2),
    ]
    assert _names(_build(rows)) == {"A": "甲片区", "B": "乙小学"}


def test_rows_without_name_columns_still_fall_back_to_ids():
    rows = [_row("A", None, "B", None, 10)]
    assert _names(_build(rows)) == {"A": "A", "B": "B"}


def test_name_fields_are_configurable_and_unknown_columns_are_ignored():
    rows = [{
        "origin_id": "A", "origin_lng": 104.0, "origin_lat": 30.0,
        "destination_id": "B", "destination_lng": 104.1, "destination_lat": 30.1,
        "weight": 10, "o_label": "起点甲", "d_label": "终点乙",
    }]
    res = _build(rows, origin_name_field="o_label", destination_name_field="d_label")
    assert _names(res) == {"A": "起点甲", "B": "终点乙"}
    # 声明了但列不存在：不报错，回落成 id。
    assert _names(_build(rows)) == {"A": "A", "B": "B"}
    # 显式关闭名称列。
    assert _names(_build(rows, origin_name_field=None, destination_name_field=None)) == {"A": "A", "B": "B"}


def test_explicit_node_table_name_wins_over_row_name():
    nodes = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature", "id": "B",
            "geometry": {"type": "Point", "coordinates": [104.1, 30.1]},
            "properties": {"node_id": "B", "name": "节点表里的名称"},
        }],
    }
    rows = [_row("A", "行内起点名", "B", "行内终点名", 10)]
    assert _names(_build(rows, nodes=nodes)) == {"A": "行内起点名", "B": "节点表里的名称"}


def test_derived_coordinate_nodes_use_row_names_too():
    # 无业务 id、仅坐标的节点：名称来自行内列，而不是 6 位小数坐标。
    rows = [{
        "origin_lng": 104.0, "origin_lat": 30.0,
        "destination_lng": 104.1, "destination_lat": 30.1,
        "weight": 10, "origin_name": "甲片区", "destination_name": "乙小学",
    }]
    res = _build(rows)
    assert sorted(f["properties"]["name"] for f in res.node_fc["features"]) == ["乙小学", "甲片区"]
