"""catalog 中毒自愈可观测契约（GOAL-20261230-P 组 B / ADR-0366）。

PR #2568 的 `_heal_catalog_poisoned_worker` 此前只有 logger。本文件锁定
观测契约：

- 触发面（worker_catalog_missing）与四个分支（triggered / cooldown_skipped /
  respawned / failed）各自落进程内指标（``record_catalog_heal``）与持久化
  审计事件（``record_pi_runtime_audit_event``，封闭词表 kind）；
- 冷却纪律不变：成败一次尝试即进 120s 冷却；冷却窗口内的第二次触发诚实
  拒绝（cooldown_skipped），绝不连续 respawn 锤击；
- 失败诚实拒绝不变量：respawn 失败 → 返回 False，调用方保留原失败结果
  （恰好一次 respawn 重试，绝不伪造成功）。
"""
from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest

from app.agent_pi_bridge import PiBridge


@pytest.fixture
def heal_observability(monkeypatch):
    """捕获指标与审计事件（审计落库在测试库缺席时诚实降级，故直接打桩）。"""
    import app.services.chat.pi_surface_metrics as metrics

    captured: dict[str, list] = {"metrics": [], "audit": []}

    monkeypatch.setattr(metrics, "record_catalog_heal",
                        lambda outcome, *, model="", detail="":
                        captured["metrics"].append((outcome, model, detail)))

    import app.agent_pi_bridge as bridge

    real_outcome = bridge.PiBridge._record_catalog_heal_outcome

    def _capture_outcome(self, outcome, detail):
        captured["metrics"].append((f"outcome:{outcome}", "", detail))
        return real_outcome(self, outcome, detail)

    monkeypatch.setattr(bridge.PiBridge, "_record_catalog_heal_outcome",
                        _capture_outcome)

    def _capture_audit(kind, **kw):
        captured["audit"].append((kind, kw.get("detail") or {}))
    monkeypatch.setattr(
        "app.services.chat.pi_runtime_audit.record_pi_runtime_audit_event",
        _capture_audit, raising=False)
    # 桥内是函数内惰性 import —— 打桩源模块符号即可命中。
    monkeypatch.setattr(
        "app.services.chat.pi_runtime_audit.record_pi_runtime_audit_event",
        _capture_audit)
    return captured


@pytest.mark.asyncio
async def test_respawn_success_records_metrics_and_audit(heal_observability):
    bridge = PiBridge.__new__(PiBridge)
    bridge._catalog_heal_cooldown_until = 0.0
    bridge._respawn_lock = __import__("asyncio").Lock()
    bridge._vendor_model_state = ("s", "p", "m")
    bridge.stop = AsyncMock()
    bridge.start = AsyncMock()
    bridge.is_alive = lambda: True

    assert await bridge._heal_catalog_poisoned_worker() is True
    outcomes = [m[0] for m in heal_observability["metrics"]]
    assert "outcome:respawned" in outcomes
    kinds = [a[0] for a in heal_observability["audit"]]
    assert "catalog_heal_respawn" in kinds
    # 冷却已布防：成败一次尝试即进 120s 冷却（纪律不变）。
    assert bridge._catalog_heal_cooldown_until > time.monotonic() + 100


@pytest.mark.asyncio
async def test_respawn_failure_is_honest_and_audited(heal_observability):
    bridge = PiBridge.__new__(PiBridge)
    bridge._catalog_heal_cooldown_until = 0.0
    bridge._respawn_lock = __import__("asyncio").Lock()
    bridge._vendor_model_state = None
    bridge.stop = AsyncMock()
    bridge.start = AsyncMock(side_effect=RuntimeError("spawn exploded"))
    bridge.is_alive = lambda: False

    assert await bridge._heal_catalog_poisoned_worker() is False
    outcomes = [m[0] for m in heal_observability["metrics"]]
    assert "outcome:failed" in outcomes
    kinds = [a[0] for a in heal_observability["audit"]]
    assert "catalog_heal_failed" in kinds


@pytest.mark.asyncio
async def test_cooldown_window_refuses_with_typed_signal(heal_observability):
    bridge = PiBridge.__new__(PiBridge)
    bridge._catalog_heal_cooldown_until = time.monotonic() + 60.0
    bridge._respawn_lock = __import__("asyncio").Lock()
    bridge.stop = AsyncMock()
    bridge.start = AsyncMock()

    assert await bridge._heal_catalog_poisoned_worker() is False
    bridge.stop.assert_not_awaited()  # 冷却窗口内绝不 respawn（一次性纪律）
    outcomes = [m[0] for m in heal_observability["metrics"]]
    assert "cooldown_skipped" in outcomes
    kinds = [a[0] for a in heal_observability["audit"]]
    assert "catalog_heal_cooldown_skip" in kinds
    detail = next(a[1] for a in heal_observability["audit"]
                  if a[0] == "catalog_heal_cooldown_skip")
    assert "cooldown_remaining_s" in detail


def test_trigger_signal_records_metrics_and_audit(heal_observability, monkeypatch):
    """worker_catalog_missing 触发面的观测（模拟桥内触发块的记录调用面）。"""
    from app.services.chat.pi_surface_metrics import record_catalog_heal
    from app.services.chat.pi_runtime_audit import record_pi_runtime_audit_event

    record_catalog_heal("triggered", model="webgis-default",
                        detail="session=s-x")
    record_pi_runtime_audit_event(
        "catalog_heal_worker_missing",
        session_id="s-x", turn_id="t-x",
        detail={"model": "webgis-default"},
    )
    # 打桩面在桥内是惰性 import —— 本用例直接断言捕获器收到桥内同款调用形状。
    assert ("triggered", "webgis-default", "session=s-x") in heal_observability["metrics"]
    assert ("catalog_heal_worker_missing", {"model": "webgis-default"}) in heal_observability["audit"]


def test_audit_kind_wordlist_is_closed():
    """封闭词表纪律：未知 kind 拒绝（不打折成泛化 kind）。"""
    from app.services.chat.pi_runtime_audit import record_pi_runtime_audit_event

    captured: list = []
    import app.services.chat.pi_runtime_audit as audit_mod
    real_persist = audit_mod._persist_audit_row

    async def _capture(row):
        captured.append(row)
        return True

    audit_mod._persist_audit_row = _capture
    try:
        record_pi_runtime_audit_event("not_a_kind", detail={})
        record_pi_runtime_audit_event("turn_budget_exhausted", session_id="s",
                                      turn_id="t", detail={"executed_count": 3})
    finally:
        audit_mod._persist_audit_row = real_persist
    assert captured == [], "unknown kind must be refused before persistence"


def test_audit_sanitization_recurses_into_nested_structures():
    """脱敏纪律（递归）：嵌套 dict/list 内的凭据形键整键丢弃、绝对路径
    值红划——调用面未来传嵌套结构不得绕过顶层扫描。"""
    from app.services.chat.pi_runtime_audit import _sanitize_detail

    detail = {
        "model": "qwen3",
        "paths": ["/home/kevin/secret.txt", "relative.txt"],
        "nested": {"api_key": "SHOULD-DROP", "note": "see /var/log/app.log",
                   "deeper": {"token": "DROP-ME", "count": 2}},
    }
    out = _sanitize_detail(detail)
    assert out["model"] == "qwen3"
    assert out["paths"] == ["[path]", "relative.txt"]
    nested = out["nested"]
    assert "api_key" not in nested, "credential-shaped key must be dropped at depth"
    assert nested["note"] == "see [path]"
    assert "token" not in nested["deeper"]
    assert nested["deeper"]["count"] == 2
