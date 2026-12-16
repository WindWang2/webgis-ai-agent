"""Pi 工具面指标 + 回归门测试（ADR-0253 D5 / typed-tool-surface M3/T9）。

- 计数器语义：invalid_tool_name / schema_validation_rejected /
  proxy_wrapped / direct_surface / last surface projection；
- /api/v1/metrics/digest 的 additive ``pi_surface`` 段；
- T9 回归门：golden 任务面质量（必达工具 / tier-3 零泄漏 / 字节预算）
  + gate 快速拒绝（不进 wave 排队路径的可观测证明 = 有界时延）。
"""
import time

import pytest

from app.services.chat import pi_surface_metrics as psm


@pytest.fixture(autouse=True)
def _reset_metrics():
    psm.reset_for_tests()
    yield
    psm.reset_for_tests()


@pytest.fixture(autouse=True)
def _fresh_availability_snapshot():
    """同 worker 隔离：每例前后失效可用性快照进程级缓存。

    根因（CI run 49074182547 shard6 gw3 间歇红的确定性复现）：
    `capability_availability_cache` 的结构键只盖 reg 指纹（name+schema）、
    目录代与 caps/algos 摘要，**不含 descriptor 的 status/lifecycle**。
    同 worker 先序文件把某工具 descriptor 改成 EXTERNAL_UNAVAILABLE（如
    lifecycle/扩展停用类测试）并触发过面计算时，毒快照按同键入缓存；
    本文件随后用全新干净 registry 计算面 → 同键命中旧代 →
    finalize_display 被 availability 投影抑制（scores.pop +
    availability_suppressed）→ compute_turn_active_tools 的「预算后重钉」
    被 skip=avail_suppressed 拦下 → golden 门「把地图导出成图片」必达
    工具不可达。复现探针两例（毒编译 → 干净 registry 命中 → 不可达）
    与 CI 失败形状逐位一致；与 12-12 D7（runtime manifest 缓存残留）
    同族，按同款先例在受害文件加失效夹具。
    """
    from app.lib.gis.capability_availability_cache import (
        invalidate_availability_snapshot,
    )

    invalidate_availability_snapshot()
    yield
    invalidate_availability_snapshot()


@pytest.fixture(scope="module")
def registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    return reg


def test_counter_semantics_and_rate():
    psm.record_invalid_tool_name("nope_tool", reason="unknown")
    psm.record_invalid_tool_name("nope_tool", reason="unknown")
    psm.record_validation_reject("heatmap_data", [{"path": "geojson"}])
    psm.record_surface_call(proxied=True, tool="heatmap_data")
    psm.record_surface_call(proxied=False, tool="webgis_map_intent")
    psm.record_surface_call(proxied=False, tool="query_local_poi")
    snap = psm.snapshot()
    assert snap["invalid_tool_name"] == 2
    assert snap["schema_validation_rejected"] == 1
    assert snap["proxy_wrapped"] == 1
    assert snap["direct_surface"] == 2
    assert snap["surface_calls_total"] == 3
    assert snap["proxy_fallback_rate"] == round(1 / 3, 4)
    assert snap["recent_rejects"][-1]["kind"] == "schema_validation_rejected"
    assert snap["recent_rejects"][-1]["issues"] == ["geojson"]


def test_last_surface_projection_last_wins():
    psm.record_surface_projection(surface_bytes=1000, budget=4096, dropped=2, dynamic_count=12)
    psm.record_surface_projection(surface_bytes=2000, budget=8192, dropped=0, dynamic_count=20)
    snap = psm.snapshot()
    assert snap["last_surface_projection"]["surface_bytes"] == 2000
    assert snap["last_surface_projection"]["dynamic_count"] == 20


def test_metrics_digest_carries_pi_surface_section():
    from fastapi.testclient import TestClient

    from app.core.auth import require_admin
    from app.main import app

    psm.record_surface_call(proxied=True, tool="heatmap_data")
    client = TestClient(app)
    app.dependency_overrides[require_admin] = lambda: {"user_id": "a", "role": "admin"}
    try:
        resp = client.get("/api/v1/metrics/digest")
        assert resp.status_code == 200
        body = resp.json()
        assert "pi_surface" in body
        assert body["pi_surface"]["proxy_wrapped"] == 1
        assert "proxy_fallback_rate" in body["pi_surface"]
    finally:
        app.dependency_overrides.pop(require_admin, None)


# ---------------------------------------------------------------------------
# T9 回归门：golden 任务面质量 + gate 时延上界
# ---------------------------------------------------------------------------

_GOLDEN_SURFACE_CASES = [
    # (query, must_have_any, forbidden_all)
    ("做一份成都市小学密度热力图", {"heatmap_data", "query_local_poi"}, {"create_new_skill"}),
    ("查一下成都的 POI 和行政区划边界", {"query_local_poi", "get_local_admin_boundary"}, set()),
    ("把地图导出成图片", {"finalize_display"}, set()),
]


def test_golden_surface_quality_gate(monkeypatch, registry):
    """面质量门：必达工具可达、tier-3 零泄漏、字节预算内（真实 registry）。"""
    from app.agent_pi_bridge import set_tool_registry

    set_tool_registry(registry)
    monkeypatch.delenv("PI_SURFACE_BYTE_BUDGET", raising=False)
    for query, must_any, forbidden in _GOLDEN_SURFACE_CASES:
        disclosure: dict = {}
        names = set(_compute(monkeypatch, query, disclosure))
        assert names.isdisjoint(forbidden), f"{query}: forbidden leaked {names & forbidden}"
        hit = names & must_any
        assert hit, f"{query}: none of {must_any} reachable (surface={sorted(names)[:8]}...)"
        # tier-3 零泄漏红线
        for n in names:
            assert int(registry.descriptor(n).tier) < 3
        info = disclosure
        if "surface_budget" in info:
            assert info["surface_bytes"] <= info["surface_budget"]


def _compute(monkeypatch, message, disclosure):
    from app.services.chat.pi_native_surface import compute_turn_active_tools

    return compute_turn_active_tools(message, disclosure=disclosure)


def test_gate_reject_latency_bounded(registry):
    """闸快速拒绝：非法参数在有界时延内被拒（未进 wave 排队/ref 解析）。"""
    from app.services.chat.pi_input_gate import validate_pi_tool_arguments

    big_args = {
        "geojson": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [i * 0.001, i * 0.002]},
             "properties": {"id": i}} for i in range(2000)
        ]},
        "hallucinated_param": True,
    }
    t0 = time.perf_counter()
    report = validate_pi_tool_arguments(registry, "heatmap_data", big_args)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert report is not None, "unknown-field 应被闸拦截"
    assert elapsed_ms < 250, f"gate took {elapsed_ms:.0f}ms — 应远低于 wave 排队成本"


def test_gate_accept_latency_bounded_small_args(registry):
    from app.services.chat.pi_input_gate import validate_pi_tool_arguments

    t0 = time.perf_counter()
    for _ in range(50):
        assert validate_pi_tool_arguments(
            registry, "query_local_poi",
            {"district": "成都市", "subtype": "小学", "hallucinated": 1},
        ) is not None  # unknown-field 拒绝路径
        assert validate_pi_tool_arguments(
            registry, "query_local_poi", {"district": "成都市", "subtype": "小学"}
        ) is None  # 通过路径
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 2000, f"100 次 gate 共 {elapsed_ms:.0f}ms — 单次应亚毫秒级"


# ---------------------------------------------------------------------------
# 同 worker 快照残留隔离守卫（_fresh_availability_snapshot 的回归证明）
# ---------------------------------------------------------------------------

def _golden_export_reachable(registry) -> bool:
    from app.agent_pi_bridge import set_tool_registry
    from app.services.chat.pi_native_surface import compute_turn_active_tools

    set_tool_registry(registry)
    names = set(compute_turn_active_tools("把地图导出成图片", disclosure={}))
    return "finalize_display" in names


def test_snapshot_poison_reproduces_unreachable(registry, monkeypatch):
    """先序文件形状：status 突变期间编译的可用性快照按同结构键入缓存。

    registry_fingerprint 只盖 (name, schema)，status 突变不改键 —— 毒快照
    与干净 registry 同键。本例断言：毒化后同进程内**不带夹具保护**的面计算
    确实不可达（缺陷真实存在，不是空守卫）。隔离效果由下一例断言，
    两例须按文件默认序相邻运行（见下一例 docstring 的顺序耦合说明）。
    """
    from app.lib.gis.capability_availability_cache import get_availability_snapshot
    from app.tools.descriptor import ToolStatus

    cached_descriptor = registry._descriptor_cache.get("finalize_display")
    monkeypatch.setitem(
        registry._metadata["finalize_display"], "status",
        ToolStatus.EXTERNAL_UNAVAILABLE.value)
    registry._descriptor_cache.pop("finalize_display", None)
    assert registry.descriptor("finalize_display").status is ToolStatus.EXTERNAL_UNAVAILABLE
    # 触发毒快照编译（select 内部 get_availability_snapshot 同一路径）
    assert not _golden_export_reachable(registry), (
        "前提失效：毒状态下 finalize_display 仍可达，缺陷无法复现")
    get_availability_snapshot(registry=registry)  # 确保毒快照已入缓存
    # 自愈：毒状态下 descriptor() 会把毒描述符写回 _descriptor_cache，
    # monkeypatch 只还原 _metadata —— 这里把原缓存条目放回（毒状态期间
    # 执行；_descriptor_fp_cache 条目同步清除，与 register 路径三缓存
    # 同清口径一致，registry.py:814/945/986），使 undo 后本例触碰恢复到
    # 进例时状态（模块级 registry 对象本身跨文件共享，不在此还原；
    # set_tool_registry 的全局值由 conftest autouse 在每例前后复位）。
    if cached_descriptor is not None:
        registry._descriptor_cache["finalize_display"] = cached_descriptor
    else:
        registry._descriptor_cache.pop("finalize_display", None)
    registry._descriptor_fp_cache.pop("finalize_display", None)


def test_golden_gate_survives_same_worker_snapshot_residue(registry):
    """受害文件形状：上一例入缓存的同键毒快照在本例被夹具隔离兜底必达。

    顺序耦合（显式登记）：本例是 module 级 `registry` 夹具的同一实例，
    且必须在 `test_snapshot_poison_reproduces_unreachable` 之后按文件
    默认序运行——单跑本例（-k）时无毒快照可命中，守卫真空通过。
    若移除 autouse 的 `_fresh_availability_snapshot`，上一例入缓存的毒
    快照会在本例按同结构键命中 → finalize_display 被 availability 投影
    抑制且预算后重钉被 skip 拦下 → 本例红（CI run 49074182547 gw3 的
    失败形状）。跨文件真实场景由上一例之后的夹具失效半边承重（本文件
    首例即受益于 setup 前失效），两例共同证明整夹具在位。
    """
    assert _golden_export_reachable(registry), (
        "同 worker 可用性快照残留未被隔离：finalize_display 不可达"
        "（见 _fresh_availability_snapshot docstring 的根因链）")
