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

对抗 review（P1-1/P1-3、P2-1/P2-9）清偿用例：
6. 持续故障去重：同一 fallback 态下重复 resolve_config 不刷事件；
7. no_capable_fallback 回落主模型**不是恢复**：整链不可用 → 零 failback；
8. 跨角色隔离：failback from_model 取该角色自己的 fallback 落点（他角色
   事件不串）；operator prefer_model 换型零披露；
9. failback 不归属会话（进程级恢复事实，attribute_session=False）；
10. 披露点下沉 route()：turn_strategy 的 Pi inherit 直调路径同面覆盖。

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
def _reset_switch_state(monkeypatch, tmp_path):
    # decision_log 全文件级重定向：本文件任何用例的披露事件绝不落真实
    # logs/tool_decisions.jsonl（pi_doctor 扫描面——此前两轮污染的教训）。
    import time

    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "chaos-decisions.jsonl")
    reset_provider_switch_stats_for_tests()
    yield
    # background=True 写盘在单工作线程异步落账——teardown（monkeypatch
    # 撤除）前必须等队列排空，否则补写会打到恢复后的真实路径。
    deadline = time.time() + 5
    while time.time() < deadline:
        with dl._bg_lock:
            if dl._bg_inflight == 0:
                break
        time.sleep(0.01)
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
    assert decision2.reason_codes == ("primary_configured",)  # 健康主模型
    stats = provider_switch_stats()
    assert stats["total"] == 2
    failback = stats["recent"][1]
    assert failback["direction"] == "failback"
    assert failback["trigger"] == "recovery"
    assert failback["from_model"] == "cheap-model"
    assert failback["to_model"] == "main-model"
    assert len(decision_log_records) == 2
    assert decision_log_records[1].recovery_action == "provider_switched"


# ── 6. 持续故障去重（review P2-1） ───────────────────────────────────────


def test_ongoing_failure_does_not_spam_events(monkeypatch, decision_log_records):
    """同一 fallback 态下重复 resolve_config（每次 LLM 调用都会走路由）
    → 台账与 decision_log 均不重复刷事件。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    router.resolve_config(RouteRequest(role="execution"))
    assert provider_switch_stats()["total"] == 1
    for _ in range(5):
        cfg, _ = router.resolve_config(RouteRequest(role="execution"))
        assert cfg.model == "cheap-model"
    stats = provider_switch_stats()
    assert stats["total"] == 1  # 去重：不刷屏
    assert len(decision_log_records) == 1


# ── 7. no_capable_fallback 回落主模型不是恢复（review P1-1c） ────────────


def test_no_capable_fallback_does_not_record_failback(monkeypatch):
    """fallback 后主模型仍在冷却、整链也打冷 → route 走
    no_capable_fallback **回落主模型**——回落不是恢复（主模型健康恢复
    与整链不可用是两件事），primary_cooldown 码在场 → 零 failback。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    router.resolve_config(RouteRequest(role="execution"))
    assert provider_switch_stats()["recent"][0]["direction"] == "fallback"

    # 整链打冷（主模型冷却未恢复 + cheap 也进入冷却）→ 链空
    for _ in range(3):
        health.record_failure("webgis", "cheap-model", kind="transport")

    cfg, decision = router.resolve_config(RouteRequest(role="execution"))
    assert cfg.model == "main-model"  # 回落主模型（诚实单次尝试）
    assert "no_capable_fallback" in decision.reason_codes
    assert any(c.startswith("primary_cooldown:") for c in decision.reason_codes)
    stats = provider_switch_stats()
    assert stats["total"] == 1  # 只有 fallback，无 failback
    assert stats["recent"][0]["direction"] == "fallback"


# ── 8. 跨角色隔离 + operator 偏好零披露（review P1-1b） ──────────────────


def test_failback_from_model_is_role_scoped_and_prefer_not_disclosed(monkeypatch):
    """他角色事件不串 failback 的 from_model；operator prefer_model 换型
    零披露、不进状态机。"""
    from app.services.chat.model_runtime.routing import record_provider_switch

    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    router.resolve_config(RouteRequest(role="execution"))  # execution → cheap

    # 他角色（planner）经直接记录落一个事件（deque 尾部被污染）
    record_provider_switch(
        role="planner", from_model="m-x", to_model="m-y",
        direction="fallback", trigger="cooldown", session_id="",
    )
    assert provider_switch_stats()["total"] == 2

    # operator 偏好：healthy primary 上显式 prefer cheap-model → 换型不披露
    cfg_prefer, _ = router.resolve_config(
        RouteRequest(role="planner", prefer_model="cheap-model")
    )
    assert cfg_prefer.model == "cheap-model"  # 偏好生效（组装面）
    total_after_prefer = provider_switch_stats()["total"]
    assert total_after_prefer == 2  # operator 换型不进披露

    # execution 恢复 → failback from_model 必须是 execution 自己的落点
    health.record_success("webgis", "main-model", latency_s=0.1)
    router.resolve_config(RouteRequest(role="execution"))
    stats = provider_switch_stats()
    failback = [e for e in stats["recent"] if e["direction"] == "failback"]
    assert len(failback) == 1
    assert failback[0]["from_model"] == "cheap-model"  # 不是 planner 的 m-y
    assert failback[0]["to_model"] == "main-model"


# ── 9. failback 不归属会话（review P1-1a） ───────────────────────────────


def test_failback_is_unattributed_to_observing_session(
    monkeypatch, decision_log_records,
):
    """failback 是进程级健康事实：观察会话的 runtime context 不给它背书
    （session_id=""），fallback 事件仍归属触发会话。"""
    from app.lib.runtime.context import bind_runtime_context

    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    with bind_runtime_context(session_id="sess-fallback-owner"):
        router.resolve_config(RouteRequest(role="execution"))
    assert provider_switch_stats()["recent"][0]["session_id"] == "sess-fallback-owner"

    health.record_success("webgis", "main-model", latency_s=0.1)
    with bind_runtime_context(session_id="sess-unlucky-observer"):
        router.resolve_config(RouteRequest(role="execution"))

    failback = provider_switch_stats()["recent"][1]
    assert failback["direction"] == "failback"
    assert failback["session_id"] == ""  # 不归属观察会话
    assert decision_log_records[1].session_id == ""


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


# ── 10. 披露点下沉 route()：turn_strategy Pi inherit 直调路径同面覆盖 ────


def test_turn_strategy_inherit_path_discloses_via_route(monkeypatch):
    """turn_strategy 直接调 route()（不经 resolve_config）——披露点在
    route() 内，该路径的切换同样进台账（review P1-3）。"""
    router, _, health = _stack()
    _patch_primary(monkeypatch)
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")

    # turn_strategy 同款：直接 route()，不 resolve_config
    decision = router.route(RouteRequest(role="execution"))
    assert decision.model_id == "cheap-model"
    assert provider_switch_stats()["total"] == 1
    assert provider_switch_stats()["recent"][0]["direction"] == "fallback"
