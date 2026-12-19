"""map_intent 的 next_action 必须让模型直接执行计划，而非继续找工具。"""
from types import SimpleNamespace

import pytest

from app.services.gis_harness.tool_map_intent import _recommended_next_action


def test_unbound_od_starts_with_upload_discovery():
    plan = {"analysis_steps": [{
        "capability": "od_flow_mapping", "resolved_tool": "od_flow_edges",
        "status": "pending", "bound_ref": "", "optional": False,
    }]}
    action = _recommended_next_action(plan)
    assert action["tool"] == "list_uploaded_data"
    assert "get_upload_info" in action["instruction"]
    assert "不要重复检索" in action["instruction"]


def test_other_required_step_uses_resolved_tool():
    plan = {"analysis_steps": [
        {"resolved_tool": "get_local_admin_boundary", "optional": True, "status": "pending"},
        {"resolved_tool": "query_local_poi", "optional": False, "status": "pending"},
    ]}
    assert _recommended_next_action(plan)["tool"] == "query_local_poi"


def test_completed_or_empty_plan_has_no_next_action():
    assert _recommended_next_action({}) is None
    assert _recommended_next_action({"analysis_steps": [
        {"resolved_tool": "od_flow_edges", "status": "completed"},
    ]}) is None


# --- 行政区统计且年鉴覆盖该主体：第一步直接给年鉴专题图工具（QA Case 10） ---

def _intent(task="administrative_statistic", scope=("成都市", "city"), category="小学"):
    from types import SimpleNamespace
    return SimpleNamespace(
        task=task,
        scope=SimpleNamespace(name=scope[0], level=scope[1]),
        subject=SimpleNamespace(type="poi", category=category),
    )


def _panel(monkeypatch, coverage):
    import app.services.local_yearbook as yb
    monkeypatch.setattr(yb, "match_panel_indicators", lambda term, cap=4: coverage.get(term, []))
    monkeypatch.setattr(yb, "latest_complete_panel_year", lambda region, level, indicators: 2023)


def test_admin_statistic_covered_by_yearbook_starts_with_panel(monkeypatch):
    """POI → 聚合 → 手工连接的长路径耗尽回合预算；年鉴面板已按区县连好边界。"""
    from app.services.gis_harness.tool_map_intent import _yearbook_panel_first_action

    _panel(monkeypatch, {"小学": ["普通小学在校生数(人)", "普通小学学校数(个)"]})
    action = _yearbook_panel_first_action(_intent())
    assert action["tool"] == "map_local_yearbook_choropleth"
    assert action["arguments"] == {
        "region": "成都市", "region_level": "city",
        "indicator": ["普通小学在校生数(人)", "普通小学学校数(个)"],
        "year": 2023,
    }
    assert "field_compute_preview" in action["instruction"]
    assert "不要 query_local_poi" in action["instruction"]
    # 参数已按年鉴目录解析：明确要求原样传入（r7 实测模型自拟指标名失败）
    assert "原样" in action["instruction"]


def test_yearbook_first_action_requires_data_backed_eligibility(monkeypatch):
    from app.services.gis_harness.tool_map_intent import _yearbook_panel_first_action

    _panel(monkeypatch, {"小学": ["普通小学学校数(个)"]})
    # 年鉴没有的主体：沿用 POI 计划
    assert _yearbook_panel_first_action(_intent(category="咖啡馆")) is None
    # 非行政区统计/公平性任务（点位分布概览）：不插队
    assert _yearbook_panel_first_action(_intent(task="distribution_overview")) is None
    # 区级范围没有下辖区县的面板：不适用
    assert _yearbook_panel_first_action(_intent(scope=("锦江区", "district"))) is None
    # 范围未解析：不能替用户猜 region
    assert _yearbook_panel_first_action(_intent(scope=("", "unknown"))) is None
    # 公平性评价同样是按区县的供需口径 → 适用
    assert _yearbook_panel_first_action(_intent(task="spatial_equity"))["arguments"]["region"] == "成都市"


def test_yearbook_first_action_survives_missing_catalogue(monkeypatch):
    import app.services.local_yearbook as yb
    from app.services.gis_harness.tool_map_intent import _yearbook_panel_first_action

    def _boom(term, cap=4):
        raise RuntimeError("sqlite locked")

    monkeypatch.setattr(yb, "match_panel_indicators", _boom)
    # 目录读取失败按「未覆盖」处理：意图解析绝不因此阻断
    assert _yearbook_panel_first_action(_intent()) is None


# --- 会话计划的下一调用：工具发现与重复拦截后把模型带回计划（QA Case 9 r7） ---

def _plan(chapter, progress=()):
    from types import SimpleNamespace
    return SimpleNamespace(gis_chapter=chapter, progress=list(progress))


@pytest.mark.asyncio
async def test_session_plan_next_action_reads_first_pending_chapter_step(monkeypatch):
    from app.services.gis_harness.tool_map_intent import session_plan_next_action
    import app.services.session_plan as sp

    plan = _plan({"analysis_steps": [
        {"capability": "od_flow_mapping", "resolved_tool": "od_flow_edges",
         "status": "pending", "bound_ref": "", "optional": False},
    ]})
    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(plan))
    action = await session_plan_next_action("sess-1")
    assert action["tool"] == "list_uploaded_data"


@pytest.mark.asyncio
async def test_session_plan_next_action_never_invents_a_tool(monkeypatch):
    """章节行没带 resolved_tool 时如实返回 None，不按能力名编造工具。"""
    from app.services.gis_harness.tool_map_intent import session_plan_next_action
    import app.services.session_plan as sp

    plan = _plan(
        {"data_requirements": [
            {"capability": "poi_query", "status": "done"},
            {"capability": "admin_boundary_query", "status": "pending"},
        ]},
        progress=[SimpleNamespace(capability="admin_boundary_query", status="pending",
                                  bound_ref="")],
    )
    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(plan))
    # 没有任何行可解析出工具：如实返回 None，不编造
    assert await session_plan_next_action("sess-1") is None


@pytest.mark.asyncio
async def test_session_plan_next_action_is_absent_without_plan(monkeypatch):
    from app.services.gis_harness.tool_map_intent import session_plan_next_action
    import app.services.session_plan as sp

    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(None))
    assert await session_plan_next_action("sess-1") is None
    assert await session_plan_next_action("") is None


async def _coro(value):
    return value


@pytest.mark.asyncio
async def test_repeat_block_and_discovery_carry_the_plan_step(monkeypatch):
    """重复拦截与工具发现都把计划的下一步带回模型（QA Case 9 r7）。"""
    import app.services.session_plan as sp
    from app.services.gis_harness.tool_map_intent import plan_steer_hint

    plan = _plan({"analysis_steps": [
        {"capability": "admin_boundary_query", "resolved_tool": "get_local_admin_boundary",
         "status": "pending", "bound_ref": "", "optional": False},
    ]})
    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(plan))
    hint = await plan_steer_hint("sess-1")
    assert "get_local_admin_boundary" in hint
    assert await plan_steer_hint("") == ""
    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(None))
    assert await plan_steer_hint("sess-1") == ""


@pytest.mark.asyncio
async def test_list_available_tools_puts_next_action_before_the_listing(monkeypatch):
    from app.tools.meta_tools import register_meta_tools, refresh_list_available_tools_args
    from app.tools.registry import ToolRegistry, tool
    import app.services.session_plan as sp

    registry = ToolRegistry()
    register_meta_tools(registry)

    @tool(registry, name="probe_query", description="probe", domains=["probe"], tier=1)
    def _probe() -> dict:
        return {}

    refresh_list_available_tools_args(registry)
    plan = _plan({"analysis_steps": [
        {"capability": "poi_query", "resolved_tool": "query_local_poi",
         "status": "pending", "bound_ref": "", "optional": False},
    ]})
    monkeypatch.setattr(sp, "load_session_plan", lambda sid, store=None: _coro(plan))
    fn = registry._tools["list_available_tools"]
    out = await fn("probe", "sess-1")
    # D09（8af8ff3e7）在 listing 前新增 pi_activation 披露；完整 envelope 顺序
    # 契约同步为 domain/count/pi_activation/next_action，且 next_action 仍先于
    # tools listing（保留并加强原排序断言）。
    keys = list(out)
    assert keys[:4] == ["domain", "count", "pi_activation", "next_action"]
    assert keys.index("next_action") < keys.index("tools")
    assert out["next_action"]["tool"] == "query_local_poi"
    assert [t["name"] for t in out["tools"]] == ["probe_query"]
    # 无会话（或无计划）：不编造
    assert "next_action" not in await fn("probe")
