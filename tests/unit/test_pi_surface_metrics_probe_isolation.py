"""预算探测流量与生产 pi_surface 指标隔离（ADR-0351 WP5）。

pi_doctor / 观测端点的预算探测使用隔离会话标识（``pi-doctor``）。探测
样本必须单列计数，绝不能覆盖生产口径的 last-wins 面投影。
"""
from __future__ import annotations

import pytest

from app.services.chat import pi_surface_metrics as psm


@pytest.fixture(autouse=True)
def _reset_metrics():
    psm.reset_for_tests()
    yield
    psm.reset_for_tests()


def test_probe_projection_does_not_overwrite_production_projection():
    psm.record_surface_projection(
        surface_bytes=1000, budget=4096, dropped=1, dynamic_count=8,
        session_id="sess-production")
    psm.record_surface_projection(
        surface_bytes=9999, budget=4096, dropped=9, dynamic_count=99,
        session_id="pi-doctor")
    snap = psm.snapshot()
    assert snap["last_surface_projection"]["surface_bytes"] == 1000
    assert snap["last_surface_projection"]["dynamic_count"] == 8
    assert snap["last_probe_surface_projection"]["surface_bytes"] == 9999


def test_probe_samples_are_counted_separately():
    psm.record_surface_projection(
        surface_bytes=10, budget=100, dropped=0, dynamic_count=1,
        session_id="pi-doctor")
    psm.record_surface_projection(
        surface_bytes=11, budget=100, dropped=0, dynamic_count=1,
        session_id="pi-doctor")
    snap = psm.snapshot()
    assert snap["probe_surface_samples"] == 2
    assert snap["last_probe_surface_projection"]["surface_bytes"] == 11


def test_production_projection_after_probe_still_wins():
    psm.record_surface_projection(
        surface_bytes=9999, budget=4096, dropped=9, dynamic_count=99,
        session_id="pi-doctor")
    psm.record_surface_projection(
        surface_bytes=1200, budget=4096, dropped=0, dynamic_count=10,
        session_id="sess-production")
    snap = psm.snapshot()
    assert snap["last_surface_projection"]["surface_bytes"] == 1200
    assert snap["probe_surface_samples"] == 1


def test_non_probe_session_remains_production_even_if_name_contains_probe():
    psm.record_surface_projection(
        surface_bytes=2000, budget=4096, dropped=0, dynamic_count=10,
        session_id="sess-probe-analysis")
    snap = psm.snapshot()
    assert snap["last_surface_projection"]["surface_bytes"] == 2000
    assert snap["probe_surface_samples"] == 0


def test_missing_session_id_is_backward_compatible_production():
    psm.record_surface_projection(
        surface_bytes=3000, budget=4096, dropped=0, dynamic_count=10)
    snap = psm.snapshot()
    assert snap["last_surface_projection"]["surface_bytes"] == 3000
    assert snap["probe_surface_samples"] == 0


def test_native_surface_forwards_session_identity_to_metrics(monkeypatch):
    """生产调用链接线证明：compute_turn_active_tools 的 session_id 必须
    到达指标聚合层；否则探测隔离只是死代码。"""
    from app.agent_pi_bridge import set_tool_registry
    from app.services.chat.pi_native_surface import compute_turn_active_tools
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    seen: list[dict] = []
    original = psm.record_surface_projection

    def _spy(**kwargs):
        seen.append(dict(kwargs))
        original(**kwargs)

    monkeypatch.setattr(psm, "record_surface_projection", _spy)
    registry = ToolRegistry()
    init_tools(registry)
    set_tool_registry(registry)
    compute_turn_active_tools(
        "帮我算一下从 A 到 B 的最短路径，看看开车多久能到",
        session_id="pi-doctor", turn_id="t-probe-isolation")
    assert seen, "compute_turn_active_tools did not record a surface projection"
    assert seen[-1]["session_id"] == "pi-doctor"
    assert psm.snapshot()["probe_surface_samples"] == 1
    assert psm.snapshot()["last_surface_projection"] == {}
