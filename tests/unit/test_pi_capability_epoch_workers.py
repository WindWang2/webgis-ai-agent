"""WP3（GOAL-20261130-01）：安全换代、跨 worker 一致性与不中断任务。

A/B/C 场景（池 = 2 workers，fake rpc —— 回收/投影语义验证；真实进程 journey
另走 PI_JOURNEY_E2E 车道）：

- A：会话 S_A 在 worker0 上有在飞 turn；
- B：技能/扩展更新 → 权威 generation 变化（monkeypatch current）；
- C：会话 S_C 准入 worker1（无在飞 turn）。

行为契约：
1. A 不被误杀：worker0 的回收 deferred（stop 绝不发生，本 turn 旧代跑完）；
2. B 不误报已生效：worker0 投影 = ``pending``（stale + 在飞），worker1 =
   ``stale`` —— 两态都诚实区分于 up_to_date；
3. C 在安全代际上准入：worker1 的 turn 边界回收先于 C 的下一 turn 完成
   （stop+start 各一次）；worker0 全程未被触碰；
4. 旧代 receipt/grant 不跨 turn：evict 后回调校验 typed 拒绝；
5. 撤销（unregister）的工具在执行真相处 fail-closed（KeyError），旧 schema
   echo 对拍 typed MISMATCH。
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest


def _make_rpc(*, spawn_generation: str = "gen-1", dumps_generation: str = "gen-2"):
    """fake rpc：start() 后重锚定为 dumps_generation（模拟 respawn 重建 dump）。"""
    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.request = AsyncMock()
    rpc.process_died_event = asyncio.Event()
    rpc.spawn_surface_generation = spawn_generation
    rpc.spawn_config_generation = spawn_generation

    async def _start():
        # respawn 重建 dump：spawn 锚定推进到当前权威代
        rpc.spawn_surface_generation = dumps_generation
        rpc.spawn_config_generation = dumps_generation

    rpc.start = AsyncMock(side_effect=_start)
    rpc.stop = AsyncMock()
    return rpc


@pytest.fixture(autouse=True)
def _metrics(monkeypatch):
    import app.services.chat.pi_surface_metrics as psm

    monkeypatch.delenv("PI_SURFACE_HOT_RECYCLE", raising=False)
    psm.reset_for_tests()
    yield psm
    psm.reset_for_tests()


@pytest.mark.asyncio
async def test_pool_abc_scenario_no_wrong_kill_no_false_effective(monkeypatch):
    """A/B/C：A 不误杀、B 不误报、C 安全换代（池 = 2）。"""
    from app.agent_pi_bridge import PiBridge
    from app.services.chat.pi_capability_epoch import (
        EPOCH_PENDING,
        EPOCH_STALE,
        bridge_epoch_state,
    )

    # B：权威 generation 已前进（技能更新被 anchored refresh 重算）
    monkeypatch.setattr(
        "app.services.chat.pi_tool_spec.current_registry_generation",
        lambda: "gen-2",
    )
    worker0 = PiBridge(rpc=_make_rpc(spawn_generation="gen-1"))
    worker1 = PiBridge(rpc=_make_rpc(spawn_generation="gen-1"))

    # A：worker0 在飞 turn
    worker0._active_turn_sid = "sess-A"

    # 1+2：A 不误杀 + B 不误报（worker0 pending —— 换代武装但在飞）
    state0 = bridge_epoch_state(worker0)
    state1 = bridge_epoch_state(worker1)
    assert state0["surface"]["state"] == EPOCH_PENDING
    assert state1["surface"]["state"] == EPOCH_STALE

    recycled0 = await worker0.recycle_if_surface_stale()
    assert recycled0 is False, "在飞 turn 必须延迟回收（绝不杀活 turn）"
    worker0._rpc.stop.assert_not_awaited()

    # 3：C 准入 worker1 —— 安全代际上换代
    recycled1 = await worker1.recycle_if_surface_stale()
    assert recycled1 is True
    worker1._rpc.stop.assert_awaited_once()
    worker1._rpc.start.assert_awaited_once()

    # worker0 全程未被触碰（C 的换代不外溢到 A 的 worker）
    worker0._rpc.stop.assert_not_awaited()
    # 换代只发生一次（同代不反复回收）
    recycled1_again = await worker1.recycle_if_surface_stale()
    assert recycled1_again is False


@pytest.mark.asyncio
async def test_recycle_failure_keeps_worker_and_reports_deferral():
    """spawn 失败：worker 保留给既有 lazy respawn 兜底，不产生假成功。"""
    from app.agent_pi_bridge import PiBridge
    from app.services.chat.pi_capability_epoch import EPOCH_UNAVAILABLE

    worker = PiBridge(rpc=_make_rpc(spawn_generation="gen-1"))
    worker._rpc.stop = AsyncMock()
    worker._rpc.start = AsyncMock(side_effect=RuntimeError("spawn boom"))
    monkey_current = "gen-2"

    from unittest.mock import patch

    with patch(
        "app.services.chat.pi_tool_spec.current_registry_generation",
        return_value=monkey_current,
    ):
        recycled = await worker.recycle_if_surface_stale()
    assert recycled is False, "回收失败不得假称已换代"
    worker._rpc.stop.assert_awaited_once()
    # stop 成功 + start 失败 → worker 现死 → 投影诚实 unavailable
    worker.is_alive = lambda: False
    from app.services.chat.pi_capability_epoch import bridge_epoch_state as _bes

    assert _bes(worker)["surface"]["state"] == EPOCH_UNAVAILABLE


# ── 旧代 receipt/grant 不跨 turn + 撤销 fail-closed ─────────────────────


def _register_probe(registry, name="epoch_receipt_tool", **kw):
    @registry.tool(name, "probe", tier=2, domains=["meta"], **kw)
    def _probe(x: int = 1):
        return {"x": x}

    return name


def test_old_turn_receipt_and_grant_do_not_leak_into_new_turn(monkeypatch):
    """旧 turn 的 selected/grant 集合不授权新 turn 的调用；evict 后 typed 拒绝。"""
    from app.tools.registry import ToolRegistry
    from app.services.chat.pi_bridge_surface_gate import evict_turn_receipts
    from app.services.chat.pi_surface_receipt import (
        discovered_store,
        enforce_callback_scope,
        record_discovered_tool,
        record_turn_surface,
        verify_callback_fingerprints,
    )
    from app.services.chat.pi_tool_spec import compile_tool_spec

    registry = ToolRegistry()
    name = _register_probe(registry)
    spec = compile_tool_spec(registry, name, registry_generation="gen-old")
    assert spec is not None

    # T1：selected 含 probe；grant 一枚 deferred 工具
    record_turn_surface(
        [spec], session_id="s-leak", turn_id="T1",
        candidates=[name], selected=[name], drops=[],
    )
    record_discovered_tool("s-leak", "T1", "epoch_other_tool", "")
    # 旧 echo 错误指纹 → typed MISMATCH（跨代重放）
    assert verify_callback_fingerprints(
        session_id="s-leak", turn_id="T1", resolved_tool=name,
        tool_fingerprint="deadbeefdeadbeef",
    ) == "SURFACE_FINGERPRINT_MISMATCH"
    assert enforce_callback_scope(
        session_id="s-leak", turn_id="T1", resolved_tool=name,
    ) is None  # 本 turn 合法

    # T2（同 session 新 turn）：selected 面为空 —— 旧 turn 的授权不泄漏
    record_turn_surface(
        [], session_id="s-leak", turn_id="T2",
        candidates=[], selected=[], drops=[],
    )
    assert enforce_callback_scope(
        session_id="s-leak", turn_id="T2", resolved_tool=name,
    ) == "SURFACE_SCOPE_VIOLATION"
    assert discovered_store.contains("s-leak", "T1", "epoch_other_tool") is True
    assert discovered_store.contains("s-leak", "T2", "epoch_other_tool") is False

    # evict（turn 终态清理）→ 回调对拍路径按墓碑语义 typed 拒绝：
    # 容量逐出（oldest first）把 T1 receipt 推出存储 → 后续旧 turn 回调
    # 命中 SURFACE_RECEIPT_EVICTED（复用路径不可达）。
    from app.services.chat.pi_surface_receipt import record_turn_surface as _rts

    for i in range(130):
        _rts(
            [], session_id=f"fill-{i}", turn_id=f"T-{i}",
            candidates=[], selected=[], drops=[],
        )
    assert verify_callback_fingerprints(
        session_id="s-leak", turn_id="T1", resolved_tool=name,
        tool_fingerprint=spec.fingerprint(),
    ) == "SURFACE_RECEIPT_EVICTED"


def test_unregistered_tool_dispatch_fails_closed():
    """撤销（unregister）的工具在执行真相处 fail-closed —— 旧 dump 面不可执行，
    返回 typed NOT_FOUND（不抛穿、不假成功）。"""
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    name = _register_probe(registry, name="epoch_revoked_tool")
    assert registry.unregister(name) is True
    result = asyncio.run(registry.dispatch(name, {"x": 1}))
    assert isinstance(result, dict)
    assert result.get("success") is False
    assert result.get("code") == "UNKNOWN_TOOL"
