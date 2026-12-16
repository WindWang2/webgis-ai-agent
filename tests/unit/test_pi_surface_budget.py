"""Pi 激活面 schema 字节预算测试（ADR-0253 D2 / typed-tool-surface M1）。

- apply_surface_byte_budget：native 前门恒保留；动态候选贪心装入；
  超预算记因 byte_budget；schema_size 缺席按 0；预算 0 = 关闭；
- compute_turn_active_tools 集成：预算只裁动态候选、不阻断、
  披露面（disclosure）带 surface_bytes/budget_dropped；
- 默认预算（32KB）下典型 turn 的名单与关闭预算逐位一致或仅裁尾。
"""
import pytest

from app.services.chat.pi_native_surface import (
    NATIVE_TOOL_NAME_SET,
    NATIVE_TOOL_NAMES,
    _surface_byte_budget,
    apply_surface_byte_budget,
)


@pytest.fixture(scope="module")
def registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    return reg


@pytest.fixture(autouse=True)
def _clean_budget_env(monkeypatch):
    monkeypatch.delenv("PI_SURFACE_BYTE_BUDGET", raising=False)


def _dynamic_names(registry, k=40):
    from app.services.chat.pi_native_surface import registered_surface_names

    return [n for n in registered_surface_names(registry) if n not in NATIVE_TOOL_NAME_SET][:k]


def test_budget_default_is_32k_and_env_override(monkeypatch):
    assert _surface_byte_budget() == 32 * 1024
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "4096")
    assert _surface_byte_budget() == 4096
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "0")
    assert _surface_byte_budget() == 0
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "garbage")
    assert _surface_byte_budget() == 32 * 1024
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "-5")
    assert _surface_byte_budget() == 0


def test_front_door_never_dropped_even_when_budget_exceeded(registry, monkeypatch):
    names = [*NATIVE_TOOL_NAMES, *_dynamic_names(registry, 5)]
    # 极小预算（1 字节）：native 前门仍在，动态全部裁掉
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1")
    kept, info = apply_surface_byte_budget(registry, names)
    assert set(NATIVE_TOOL_NAME_SET) <= set(kept)
    assert set(kept) - NATIVE_TOOL_NAME_SET == set()
    assert info["dropped"]
    assert info["bytes_used"] > 0


def test_greedy_fill_keeps_selection_order_prefix(registry, monkeypatch):
    # ADR-0347 WP2：本例钉「贪心前缀」语义本身 —— 关闭保留带隔离变量
    # （保留带的按构造余量语义由 test_surface_headroom_reserve_*.py 钉）。
    monkeypatch.setenv("PI_SURFACE_HEADROOM_RESERVE_KB", "0")
    dynamic = _dynamic_names(registry, 6)
    sizes = [(n, registry.schema_size(n) or 0) for n in dynamic]
    small_budget = 32 * 1024  # 先关预算拿到基线全量
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", str(small_budget))
    kept_full, _info_full = apply_surface_byte_budget(
        registry, [NATIVE_TOOL_NAMES[0], *dynamic]
    )
    assert kept_full[1:] == dynamic, "预算充裕时保持选择序全量"

    # 收紧预算：kept 必须是选择序的一个前缀（贪心装入语义）
    from app.services.chat.pi_native_surface import _PROXY_SCHEMA_BYTES

    front_bytes = registry.schema_size(NATIVE_TOOL_NAMES[0]) or 0
    tight = _PROXY_SCHEMA_BYTES + front_bytes + sum(s for _, s in sizes[:3]) + 1
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", str(tight))
    kept, info = apply_surface_byte_budget(registry, [NATIVE_TOOL_NAMES[0], *dynamic])
    assert kept[1:] == dynamic[:3]
    assert set(info["dropped"]) == set(dynamic[3:])
    assert info["bytes_used"] <= tight


def test_zero_budget_disables_and_returns_identity(registry, monkeypatch):
    names = [NATIVE_TOOL_NAMES[0], *_dynamic_names(registry, 10)]
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "0")
    # P3-16：钉住保留带 env —— 自带该 env 的机器不误红
    monkeypatch.setenv("PI_SURFACE_HEADROOM_RESERVE_KB", "1")
    kept, info = apply_surface_byte_budget(registry, names)
    assert kept == names
    # ADR-0347 WP2：info 加性键 reserve_chars（预算关闭时仍如实披露配置值）
    assert info == {"budget": 0, "bytes_used": 0, "dropped": [],
                    "reserve_chars": 1024}


def test_disclosure_carries_budget_fields(registry, monkeypatch):
    disclosure = {}
    names = [NATIVE_TOOL_NAMES[0], *_dynamic_names(registry, 30)]
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "20480")
    kept, info = apply_surface_byte_budget(registry, names, disclosure=disclosure)
    if info["dropped"]:
        assert disclosure["surface_budget"] == 20480
        assert disclosure["surface_bytes"] == info["bytes_used"]
        assert disclosure["budget_dropped"] == info["dropped"]
    else:
        assert "budget_dropped" not in disclosure


def test_schema_size_absent_counts_zero_and_bound_stays_hard(registry, monkeypatch):
    # 未注册名字：schema_size=None → 按 0 入账；预算尚有空间时保留
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "8192")
    kept, info = apply_surface_byte_budget(
        registry, [NATIVE_TOOL_NAMES[0], "definitely_not_a_tool"]
    )
    assert "definitely_not_a_tool" in kept
    assert "definitely_not_a_tool" not in info["dropped"]
    # 预算被前门独占耗尽时：0 尺寸也不再新增（硬上界，绝不 fail-open 无界）
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1024")
    kept2, _ = apply_surface_byte_budget(
        registry, [NATIVE_TOOL_NAMES[0], "definitely_not_a_tool"]
    )
    assert "definitely_not_a_tool" not in kept2


def test_compute_turn_active_tools_budget_integration(monkeypatch, registry):
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1")
    disclosure = {}
    names = _compute(monkeypatch, "做一份成都市小学密度热力图", disclosure)
    assert set(NATIVE_TOOL_NAME_SET) <= set(names), "极小预算下前门恒在"
    assert disclosure.get("budget_dropped"), "动态候选被预算裁剪并披露"


def _compute(monkeypatch, message, disclosure):
    from app.services.chat.pi_native_surface import compute_turn_active_tools

    return compute_turn_active_tools(message, disclosure=disclosure)


def test_repinned_distribution_tools_not_reported_as_budget_dropped(
    monkeypatch, registry
):
    """字节预算后重钉回面 → 同一工具不得同时出现在 selected 与 budget_dropped。"""
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1")
    disclosure = {}
    names = _compute(monkeypatch, "做一份成都市小学密度热力图", disclosure)
    dropped = set(disclosure.get("budget_dropped") or ())
    assert dropped, "极小预算应实际裁剪动态候选"
    assert not (dropped & set(names)), "重钉回激活面的工具不得声称被预算逐出"


def test_default_budget_keeps_typical_turn_unchanged(monkeypatch, registry):
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    message = "做一份成都市小学密度热力图并做空间自相关分析"
    baseline = _compute(monkeypatch, message, {})
    assert set(NATIVE_TOOL_NAME_SET) <= set(baseline)
    # 默认预算：激活面字节不超预算（前门独大时除外），且裁剪只发生在尾部
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "196608")  # 192KB：全量必装
    expanded = _compute(monkeypatch, message, {})
    assert set(baseline) <= set(expanded), "更大预算不减少任何工具"


def _select_without_finalize(monkeypatch, *, abstained=False, suppressed=()):
    """让检索「看不见」收尾钩子：选择结果里没有它（名次不影响可达性）。"""
    from app.services.chat import tool_surface_v3 as v3

    def _select(self, ctx):
        return v3.SurfaceSelection(
            names=[n for n in NATIVE_TOOL_NAMES if n != "list_available_tools"]
            + ["heatmap_data", "spatial_aggregate"],
            retriever="lexical", confidence=0.5, abstained=abstained,
            abstain_reason="low_confidence" if abstained else "",
            availability_suppressed=list(suppressed),
        )

    monkeypatch.setattr(v3.DynamicToolSurface, "select", _select)


def test_finalize_hook_stays_callable_regardless_of_rank_or_budget(
    monkeypatch, registry
):
    """收尾钩子每轮必达：不靠检索名次进面，也不被字节预算裁掉（预算后重钉）。

    视觉闭环 QA Case 3 实测：多轮改底图/改样式的 query 上 finalize_display
    排在 top-30 之外（基线即如此）或被 32KB 预算裁掉，而 SYSTEM_PROMPT 要求
    每轮以它收口 —— 钩子调不到，往轮成果层的保留语义就无从执行。
    """
    from app.agent_pi_bridge import set_tool_registry

    from app.services.chat.pi_native_surface import FINALIZE_HOOK_TOOLS

    set_tool_registry(registry)
    hook = "finalize_display"
    assert hook in FINALIZE_HOOK_TOOLS

    _select_without_finalize(monkeypatch)
    disclosure = {}
    names = _compute(monkeypatch, "保持当前数据不变，把底图换成深色", disclosure)
    assert hook in names, "检索名次落选不得让每轮必调的收尾钩子失联"
    assert "finalize_display" not in disclosure.get("budget_dropped", ())

    # 预算耗尽：钩子仍在面上，且披露不得同时声称它被预算逐出
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1")
    disclosure = {}
    names = _compute(monkeypatch, "保持当前数据不变，把底图换成深色", disclosure)
    assert disclosure.get("budget_dropped"), "极小预算应实际裁剪动态候选"
    assert hook in names
    assert hook not in set(disclosure["budget_dropped"])


def test_finalize_hook_survives_abstain_but_not_availability_suppression(
    monkeypatch, registry
):
    """弃权回合只留前门 + 必达钉 → 钩子在；可用性投影抑制的钩子不得被钉回。"""
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    _select_without_finalize(monkeypatch, abstained=True)
    disclosure = {}
    names = _compute(monkeypatch, "随便看看", disclosure)
    assert disclosure.get("abstained") is True
    assert "finalize_display" in names

    _select_without_finalize(monkeypatch, suppressed=["finalize_display"])
    names = _compute(monkeypatch, "保持当前数据不变，把底图换成深色", {})
    assert "finalize_display" not in names


def test_view_navigation_followup_keeps_camera_tools_callable(
    monkeypatch, registry
):
    """视图/取景类追问必须能直接调到相机工具（视觉闭环 QA Case 3 R3）。

    实测：「聚焦放大到高新区和武侯区…」带着上一轮会话计划的能力锚
    （poi_query / admin_aggregation…），检索面被数据工具占满，
    webgis_view_set / fly_to_location 全部落选 —— 模型在推理里反复写
    「要用 webgis_view_set」，实际能发出的函数里没有它，只能误发
    webgis_map_intent 直到被判空转，相机一步没动。
    """
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    # 检索「看不见」任何相机工具（选择结果只有前门 + 两个数据工具）。
    _select_without_finalize(monkeypatch)
    message = "聚焦放大到高新区和武侯区，同时保留全局缩略视角或清晰的比例尺与图例。"
    names = _compute(monkeypatch, message, {})
    for tool in ("webgis_view_set", "fly_to_location", "zoom_to_layer"):
        assert tool in names, tool

    # 非取景消息不钉（除非检索自己选中）
    plain = _compute(monkeypatch, "保持当前数据不变，把底图换成深色", {})
    assert "fly_to_location" not in plain
    assert "zoom_to_layer" not in plain

    # 极小预算：相机工具仍在面上，披露不得同时声称它被预算逐出
    monkeypatch.setenv("PI_SURFACE_BYTE_BUDGET", "1")
    disclosure = {}
    names = _compute(monkeypatch, message, disclosure)
    assert disclosure.get("budget_dropped"), "极小预算应实际裁剪动态候选"
    assert "webgis_view_set" in names
    assert "webgis_view_set" not in set(disclosure["budget_dropped"])

    # 弃权回合：前门 + 必达钉，取景钉同样在
    monkeypatch.delenv("PI_SURFACE_BYTE_BUDGET")
    _select_without_finalize(monkeypatch, abstained=True)
    names = _compute(monkeypatch, message, {})
    assert "webgis_view_set" in names

    # 可用性投影抑制的相机工具不得被钉回
    _select_without_finalize(monkeypatch, suppressed=["fly_to_location"])
    names = _compute(monkeypatch, message, {})
    assert "fly_to_location" not in names
    assert "webgis_view_set" in names
