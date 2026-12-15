"""``event_table`` 产物类型的登记链契约（Quality V2 ARTIFACT_TYPE_UNTESTED 清账）。

该类型此前只被 capability / 算法描述符**引用**、词表登记一度缺席 ——
方法学图对悬空的 output artifact 类型 fail-closed（``GraphBuildError``），
GOAL-20261205-P1 WP6 才补登记。这里把整条声明链钉死：

    artifact 词表  ←  capability[region_events].output_artifact_types
                     ←  moving_object.region_events.output_artifact_type
                     ←  trajectory_build 的能力声明
    并断言方法学图里真实存在 ``region_events --produces_artifact--> event_table``
    边（登记缺席时建图即抛，这条测试会第一时间红）。
"""

import pytest


def test_event_table_is_registered_as_table_artifact():
    from app.lib.gis.artifacts import get_artifact_type_registry

    art = get_artifact_type_registry().get("event_table")
    assert art is not None, "event_table 必须登记在产物类型词表"
    assert art.id == "event_table"
    # 弱几何行集：逐事件一行（时间戳/位置引用/事件属性）。
    assert art.geometry_kind == "table"
    assert art.category == "table"
    assert "event_table" in get_artifact_type_registry().all_ids  # 属性，非方法


def test_region_events_declares_event_table_end_to_end():
    from app.lib.gis.algorithm_registry import get_algorithm_registry
    from app.lib.gis.capability_registry import get_capability_registry

    cap = get_capability_registry().get("region_events")
    assert cap is not None
    assert cap.output_artifact_types == ["event_table"]

    algo = get_algorithm_registry().get("moving_object.region_events")
    assert algo is not None
    assert algo.output_artifact_type == "event_table"
    # 能力 ↔ 算法 ↔ 工具三面互指，不出现「能力声明了但无人产出」。
    assert "region_events" in algo.capabilities
    assert "trajectory_build" in algo.tool_candidates


def test_trajectory_build_tool_advertises_region_events():
    from app.tools.moving_object_tools import register_moving_object_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    register_moving_object_tools(registry)
    desc = registry.descriptor("trajectory_build")
    assert "region_events" in desc.capabilities


def test_methodology_graph_has_region_events_to_event_table_edge():
    from app.lib.gis.methodology.graph import get_knowledge_graph

    graph = get_knowledge_graph()
    node = "artifact_type:event_table"
    assert any(n.key == node for n in graph.nodes), "产物类型节点缺席"
    produced_by = graph.neighbors(node, relation="produces_artifact", direction="in")
    assert "capability:region_events" in produced_by
    # 事件表是决策表：必须有下游可消费的表格类产物语义。
    outgoing = graph.neighbors(
        "capability:region_events", relation="produces_artifact")
    assert outgoing == [node]


@pytest.mark.parametrize(
    "artifact_type",
    ["event_table", "stats_table", "line_feature_set"],
)
def test_registered_output_types_of_region_chain_resolve(artifact_type):
    """区域事件链路上声明的每个产物类型都能在词表里解析（无悬空引用）。"""
    from app.lib.gis.artifacts import get_artifact_type_registry
    from app.lib.gis.capability_registry import get_capability_registry

    reg = get_artifact_type_registry()
    for cap_id in ("trajectory_build", "trajectory_dwell", "region_events"):
        cap = get_capability_registry().get(cap_id)
        assert cap is not None, cap_id
        for at in cap.output_artifact_types:
            assert reg.get(at) is not None, f"capability[{cap_id}] → {at} 悬空"
    assert reg.get(artifact_type) is not None
