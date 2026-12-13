"""ADR-0342 WP1 — provider 切换事件会话归属（≥4 用例）。

覆盖（任务书 Oracle：流式 / 非流式 / 无法归属计数 / kill-switch）：

1. 流式路径：RuntimeContext 绑定（chat_stream / HTTP 入口语义）→
   fallback 披露事件携带 session_id，attributed 计数 +1；
2. 非流式路径：``bind_out_of_band_scope`` 带外作用域绑定（工具直调 /
   runtime / 调度等非 HTTP 通道的会话归属通道）→ 事件携带 session_id
   （归属链：显式参数 > RuntimeContext > 带外作用域）；
3. 无法归属：两条通道皆缺席 → session_id=""（不编造）→ unattributed
   计数 +1，attributed_ratio 反映通道覆盖（failback 的设计性不归属单列
   unattributed_by_design，不进分母）；
4. kill-switch（MODEL_ROUTER_ENABLED=0）：零切换事件，台账诚实空态
   （total=0 → attributed_ratio=None，不写假值）。
"""
from __future__ import annotations

import pytest

from app.services.chat.model_runtime.routing import (
    ModelRouter,
    RouteRequest,
    provider_switch_stats,
    record_provider_switch,
    reset_provider_switch_stats_for_tests,
)

pytest.importorskip("app.services.chat.model_routing_bridge")


@pytest.fixture(autouse=True)
def _reset_switch_state(monkeypatch, tmp_path):
    import time

    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "attr-decisions.jsonl")
    reset_provider_switch_stats_for_tests()
    yield
    deadline = time.time() + 5
    while time.time() < deadline:
        with dl._bg_lock:
            if dl._bg_inflight == 0:
                break
        time.sleep(0.01)
    reset_provider_switch_stats_for_tests()


def _stack() -> tuple[ModelRouter, object, object]:
    from app.services.chat.model_runtime.descriptors import (
        ModelDescriptor,
        ModelDescriptorRegistry,
    )
    from app.services.chat.model_runtime.health import LLMProviderHealth

    reg = ModelDescriptorRegistry()
    health = LLMProviderHealth(failure_threshold=2, base_cooldown_s=60.0)
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="main-model", tool_calling=True,
        context_window=128000, fallback_group="default",
    ))
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="cheap-model", tool_calling=True,
        context_window=128000, fallback_group="default",
    ))
    return ModelRouter(registry=reg, health=health), reg, health


class _Cfg:
    model = "main-model"
    max_tokens = 4096
    temperature = None
    timeout_s = None
    api_key = "k"
    base_url = "http://localhost"
    use_prompt_caching = False


def _patch_primary(monkeypatch) -> None:
    """主模型钉到合成 main-model（与 chaos 文件同款 —— 排除 settings 依赖）。"""
    import app.services.chat.model_runtime.routing as _routing

    monkeypatch.setattr(_routing, "resolve_llm_config",
                        lambda *_a, **_k: _Cfg())


def _force_fallback(router: ModelRouter) -> None:
    """主模型冷却 + 健康降级痕迹 → route() 披露 fallback 切换。"""
    router._health.record_failure(
        "webgis", "main-model", kind="server_error")
    router._health.record_failure(
        "webgis", "main-model", kind="server_error")


def _fallback_event() -> dict:
    events = provider_switch_stats()["recent"]
    assert events, "expected a fallback disclosure event"
    return events[-1]


# ── 1. 流式路径（RuntimeContext） ──────────────────────────────────────────

def test_stream_path_attributes_via_runtime_context(monkeypatch):
    router, _reg, _health = _stack()
    _patch_primary(monkeypatch)
    _force_fallback(router)
    from app.lib.runtime.context import bind_runtime_context

    with bind_runtime_context(request_id="req-stream-1", session_id="sess-stream"):
        decision = router.route(RouteRequest(role="execution"))
    assert decision.model_id != "main-model"  # 冷却切换确实发生
    event = _fallback_event()
    assert event["session_id"] == "sess-stream"
    stats = provider_switch_stats()
    assert stats["attributed"] == 1
    assert stats["unattributed"] == 0
    assert stats["attributed_ratio"] == 1.0


# ── 2. 非流式路径（带外作用域） ────────────────────────────────────────────

def test_non_stream_path_attributes_via_out_of_band_scope():
    router, _reg, _health = _stack()
    _force_fallback(router)
    from app.services.chat.pi_decision_assist_transport import (
        bind_out_of_band_scope,
    )

    # 无 RuntimeContext（非 HTTP 通道直调语义）+ 带外作用域绑定
    with bind_out_of_band_scope("sess-oob"):
        record_provider_switch(
            role="execution", from_model="main-model",
            to_model="cheap-model", direction="fallback",
            trigger="cooldown", reason_codes=("health_skip:main-model:cooldown",),
        )
    event = _fallback_event()
    assert event["session_id"] == "sess-oob"
    stats = provider_switch_stats()
    assert stats["attributed"] == 1
    assert stats["unattributed"] == 0


def test_attribution_chain_prefers_runtime_context_over_scope():
    """归属链优先级：显式参数 > RuntimeContext > 带外作用域。"""
    from app.lib.runtime.context import bind_runtime_context
    from app.services.chat.pi_decision_assist_transport import (
        bind_out_of_band_scope,
    )

    with bind_out_of_band_scope("sess-oob"), \
            bind_runtime_context(request_id="req-1", session_id="sess-rt"):
        record_provider_switch(
            role="execution", from_model="a", to_model="b",
            direction="fallback", trigger="cooldown",
            reason_codes=("health_skip:a:cooldown",),
        )
    assert _fallback_event()["session_id"] == "sess-rt"
    # 显式参数最高
    record_provider_switch(
        role="execution", from_model="a", to_model="b",
        direction="fallback", trigger="cooldown",
        reason_codes=("health_skip:a:cooldown",), session_id="sess-explicit",
    )
    assert _fallback_event()["session_id"] == "sess-explicit"


# ── 3. 无法归属计数 ────────────────────────────────────────────────────────

def test_unattributed_counted_and_ratio_reflects_channel(monkeypatch):
    router, _reg, _health = _stack()
    _patch_primary(monkeypatch)
    _force_fallback(router)
    # 两条归属通道皆缺席（无 RuntimeContext / 无带外绑定）
    decision = router.route(RouteRequest(role="execution"))
    assert decision.model_id != "main-model"
    event = _fallback_event()
    assert event["session_id"] == ""
    stats = provider_switch_stats()
    assert stats["attributed"] == 0
    assert stats["unattributed"] == 1
    assert stats["attributed_ratio"] == 0.0
    # failback（设计性不归属）单列，不进分母、不拉低归属率
    record_provider_switch(
        role="execution", from_model="cheap-model", to_model="main-model",
        direction="failback", trigger="recovery",
        reason_codes=(), attribute_session=False,
    )
    stats2 = provider_switch_stats()
    assert stats2["unattributed_by_design"] == 1
    assert stats2["attributed_ratio"] == 0.0  # 分母仍只含 fallback 事件


# ── 4. kill-switch ─────────────────────────────────────────────────────────

def test_kill_switch_zero_events_and_honest_empty_stats(monkeypatch):
    """MODEL_ROUTER_ENABLED=0：路由整体关闭 → 零事件，台账诚实空态。"""
    import app.services.chat.model_routing_bridge as bridge

    monkeypatch.setattr(bridge, "_MODEL_ROUTER_ENABLED", False)
    cfg, decision = bridge.resolve_routed_config(
        __import__("app.services.chat.model_runtime.routing",
                   fromlist=["RouteRequest"]).RouteRequest(role="execution"))
    assert decision is None  # legacy 路径：无 RouteDecision
    stats = provider_switch_stats()
    assert stats["total"] == 0
    assert stats["attributed"] == 0
    assert stats["unattributed"] == 0
    assert stats["unattributed_by_design"] == 0
    assert stats["attributed_ratio"] is None  # 分母 0 → None（不写假值）
