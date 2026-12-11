"""ADR-0339 WP2 — provider 故障切换 chaos 用例（goal P5）。

覆盖（任务书 Oracle：≥4 用例；chaos 注入模式与
``test_pi_strict_rejection_chaos.py`` 同款 —— 真实类 + 注入）：

1. 切换：主 provider 连续失败 → 健康表冷却语义开冷却 → fallback 链按
   健康语义切换 → ``provider_switched`` 结构化事件入 decision_log
   （recovery_action 词表 + tool_args.provider_switch 负载）；
2. 披露同源：进程台账（provider_switch_stats）与 decision_log JSONL、
   pi_doctor 跨进程计数器（``_count_provider_switch_events``）三面一致；
3. 回切：恢复（record_success 清冷却）→ 回到主模型 → direction=failback
   + trigger=recovery（恢复回切不是新故障）；
4. kill-switch（MODEL_ROUTER_ENABLED=0）下不切换：路由整体关闭 →
   legacy 路径 decision=None，零切换事件、零 decision_log 记录；
5. capability_mismatch 不开冷却不切换：不自愈类失败标能力位但**不进退避**
   （ADR-0328 语义）→ 主模型保持，零故障切换事件。

不静默降级红线：任何切换事件都必须带非空 reason_codes + 封闭词表的
direction/trigger（用例 1/3 内断言）。
"""
from __future__ import annotations

import json

import pytest

from app.services.chat.model_runtime.descriptors import (
    ModelDescriptor,
    ModelDescriptorRegistry,
)
from app.services.chat.model_runtime.health import LLMProviderHealth
from app.services.chat.model_runtime.routing import (
    ModelRouter,
    RouteRequest,
    provider_switch_stats,
    reset_provider_switch_stats_for_tests,
)

pytest.importorskip("app.services.chat.model_routing_bridge")


@pytest.fixture(autouse=True)
def _reset_switch_state():
    reset_provider_switch_stats_for_tests()
    yield
    reset_provider_switch_stats_for_tests()


def _stack() -> tuple[ModelRouter, ModelDescriptorRegistry, LLMProviderHealth]:
    reg = ModelDescriptorRegistry()
    health = LLMProviderHealth(failure_threshold=2, base_cooldown_s=60.0)
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="main-model", tool_calling=True,
        context_window=128000, fallback_group="default",
    ))
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="cheap-model", tool_calling=True,
        context_window=32000, fallback_group="default", cost_class="low",
    ))
    router = ModelRouter(registry=reg, health=health)
    return router, reg, health


class _Cfg:
    model = "main-model"
    max_tokens = 4096
    temperature = None
    timeout_s = None
    api_key = "k"
    base_url = "http://localhost"
    use_prompt_caching = False


@pytest.fixture
def decision_log_records(monkeypatch, tmp_path) -> list:
    """decision_log 同步捕获（记录对象 + tmp JSONL 双面）。"""
    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "decisions.jsonl")
    records: list = []

    def _sync(record, *, background: bool = False):
        records.append(record)
        dl._append_line(json.dumps(record.to_dict(), ensure_ascii=False))

    monkeypatch.setattr(dl, "log_tool_decision", _sync)
    return records


def _patch_primary(monkeypatch):
    import app.services.chat.model_runtime.routing as _routing

    monkeypatch.setattr(_routing, "resolve_llm_config", lambda *_a, **_k: _Cfg())


# ── 1+2. 切换 + 三面披露同源 ─────────────────────────────────────────────


def test_failover_switch_writes_structured_disclosure(
    monkeypatch, decision_log_records,
):
    """主模型冷却 → fallback 切换，provider_switched 三面披露不静默。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    snap = health.snapshot()["webgis/main-model"]
    assert snap["cooldown_remaining_s"] > 0  # 冷却语义真实开启

    cfg, decision = router.resolve_config(RouteRequest(role="execution"))

    assert cfg.model == "cheap-model"  # 切换生效
    assert "fallback_first_capable" in decision.reason_codes
    assert provider_switch_stats()["total"] == 1
    event = provider_switch_stats()["recent"][0]
    assert event["direction"] == "fallback"
    assert event["trigger"] == "cooldown"
    assert event["from_model"] == "main-model"
    assert event["to_model"] == "cheap-model"
    assert event["reason_codes"]  # 不静默：理由码非空
    # decision_log 面：recovery_action=provider_switched + 结构化负载
    assert len(decision_log_records) == 1
    record = decision_log_records[0]
    assert record.recovery_action == "provider_switched"
    assert record.tool_args["provider_switch"]["to_model"] == "cheap-model"
    # pi_doctor 跨进程计数器与 JSONL 同源（读到的是 monkeypatch 后的路径）
    from scripts.pi_doctor import _count_provider_switch_events

    assert _count_provider_switch_events() == 1


# ── 3. 恢复回切（failback） ──────────────────────────────────────────────


def test_recovery_failback_records_direction_and_trigger(
    monkeypatch, decision_log_records,
):
    """恢复后回切：主模型成功清冷却 → 回主模型 → failback/recovery 事件。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    cfg, _ = router.resolve_config(RouteRequest(role="execution"))
    assert cfg.model == "cheap-model"
    assert provider_switch_stats()["recent"][0]["direction"] == "fallback"

    health.record_success("webgis", "main-model", latency_s=0.2)
    assert health.snapshot()["webgis/main-model"]["cooldown_remaining_s"] == 0

    cfg2, decision2 = router.resolve_config(RouteRequest(role="execution"))
    assert cfg2.model == "main-model"  # 回切生效
    assert "primary_configured" in decision2.reason_codes or decision2.reason_codes
    stats = provider_switch_stats()
    assert stats["total"] == 2
    failback = stats["recent"][1]
    assert failback["direction"] == "failback"
    assert failback["trigger"] == "recovery"
    assert failback["from_model"] == "cheap-model"
    assert failback["to_model"] == "main-model"
    assert len(decision_log_records) == 2
    assert decision_log_records[1].recovery_action == "provider_switched"


# ── 4. kill-switch 下不切换 ──────────────────────────────────────────────


def test_kill_switch_disables_routing_and_switching(
    monkeypatch, decision_log_records,
):
    """MODEL_ROUTER_ENABLED=0 → legacy 路径（decision=None），零切换事件。"""
    import app.services.chat.model_routing_bridge as bridge

    _stack()  # 健康表/注册表就绪 —— kill-switch 必须压过它们
    _patch_primary(monkeypatch)
    monkeypatch.setattr(bridge, "_MODEL_ROUTER_ENABLED", False)

    cfg, decision = bridge.resolve_routed_config("execution")
    assert decision is None  # legacy：无 decision 无观测（历史行为不变）
    assert provider_switch_stats()["total"] == 0
    assert decision_log_records == []  # 零披露 = 零切换（不是静默切换）


# ── 5. capability_mismatch 不开冷却不切换 ────────────────────────────────


def test_capability_mismatch_no_cooldown_no_switch(monkeypatch):
    """不自愈类失败：标能力位但不进退避（capability_mismatch 不开冷却）→
    主模型保持，零故障切换事件（ADR-0328 冷却语义的 failover 面复核）。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(4):  # 远超 threshold —— 也不得开冷却
        health.record_failure("webgis", "main-model", kind="invalid_tool_schema")
    snap = health.snapshot()["webgis/main-model"]
    assert snap["capability_mismatch"] is True
    assert snap["consecutive_failures"] == 0  # 不自愈失败不进退避计数
    assert snap["cooldown_remaining_s"] == 0

    cfg, decision = router.resolve_config(RouteRequest(role="execution"))
    assert cfg.model == "main-model"  # 主模型保持（不因能力位切换）
    assert provider_switch_stats()["total"] == 0


# ── 6. 会话归属经 runtime context 绑定（面板会话过滤的前提） ─────────────


def test_switch_event_binds_session_from_runtime_context(
    monkeypatch, decision_log_records,
):
    from app.lib.runtime.context import bind_runtime_context

    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    with bind_runtime_context(session_id="sess-chaos-1"):
        router.resolve_config(RouteRequest(role="execution"))

    event = provider_switch_stats()["recent"][0]
    assert event["session_id"] == "sess-chaos-1"
    assert decision_log_records[0].session_id == "sess-chaos-1"
