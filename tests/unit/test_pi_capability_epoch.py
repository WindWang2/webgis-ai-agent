"""能力代际（capability epoch）—— 工具/技能/扩展/模型包变化的权威投影与诚实观测。

GOAL-20261130-01（Pi 原生 GIS 能力代际治理）行为契约：

D1（anchored refresh）：
- ``load_skills`` 后进程 manifest（= registry generation 权威投影）被重算，
  技能驱动的 registry 变化因此可被 turn 边界既有代漂移回收（ADR-0286 D4）
  感知 —— 不新建第二套 recycle 服务，只修"技能注册对 generation 失明"；
- 仅当 manifest 已被 ``set_tool_registry`` 锚定才重算（启动序 no-op，
  杜绝惰性编译递归 compile→init_tools→load_skills→compile）；
- ``PI_CAPABILITY_EPOCH_REFRESH=0`` kill switch → 回 master 行为。
"""
from __future__ import annotations

import hashlib
import json

import pytest


def _write_lock(skills_dir, runtime_skills):
    lock = skills_dir / "skills-lock.json"
    lock.write_text(
        json.dumps({"version": 1, "skills": {},
                    "runtime_skills": runtime_skills}),
        encoding="utf-8",
    )
    return lock


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def _anchor_registry(monkeypatch):
    """注入最小真实 registry 并在测试后恢复全局（tests 互换 set_tool_registry
    是仓库既有模式；本 fixture 只做礼貌恢复）。"""
    monkeypatch.setenv("PI_CAPABILITY_EPOCH_REFRESH", "1")
    yield
    # 恢复在测试体内自行处理（需要 registry 引用）；
    # 这里只保证 env 干净。
    monkeypatch.delenv("PI_CAPABILITY_EPOCH_REFRESH", raising=False)


def _make_registry_with_seed():
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()

    @registry.tool(
        "epoch_seed_tool",
        "seed tool anchoring the manifest",
        tier=2,
        domains=["meta"],
    )
    def epoch_seed(x: int = 1) -> dict:
        return {"x": x}

    return registry


def test_load_skills_refreshes_anchored_registry_generation(tmp_path, monkeypatch):
    """red→green（D1）：技能注册后 registry generation 必须变化。

    当前行为（red）：load_skills 只动 registry，不重算 manifest →
    generation 不变 → turn 边界 recycle_if_surface_stale 对技能漂移失明。
    """
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools.skills import load_skills

    saved_registry = try_get_tool_registry()
    registry = _make_registry_with_seed()
    try:
        set_tool_registry(registry)
        gen_before = current_registry_generation()
        assert gen_before, "锚定后必须有代际事实"

        skill = tmp_path / "epoch_probe.py"
        skill.write_text(
            "def register_skills(registry):\n"
            "    def _epoch_probe(x: int = 1):\n"
            "        return {'x': x}\n"
            "    registry.tool('epoch_probe_tool', 'probe', tier=2)(_epoch_probe)\n",
            encoding="utf-8",
        )
        _write_lock(tmp_path, {"epoch_probe.py": _sha(skill)})

        load_skills(registry, skills_dir=str(tmp_path))

        names = set(registry.list_tools())
        assert "epoch_probe_tool" in names, "技能工具必须真实注册"
        gen_after = current_registry_generation()
        assert gen_after != gen_before, (
            "技能注册后 registry generation 必须重算（否则 native 面"
            "换代检测对技能漂移永久失明）"
        )
    finally:
        set_tool_registry(saved_registry)  # None 亦重置注入点
        if saved_registry is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            # master 默认态 = 缓存失效、下个读者按当下全局源惰性重建
            # （惰性编译依赖当下单例状态，提前刷新会钉住还原时刻指纹）。
            invalidate_runtime_manifest_cache()
        from app.services.chat.pi_capability_epoch import (
            reset_epoch_transitions_for_tests,
        )

        reset_epoch_transitions_for_tests()


def test_load_skills_without_anchor_is_noop(tmp_path):
    """未锚定（缓存 None）→ 刷新 no-op：不把空面指纹提前钉死（#1084 语义）。"""
    from app.lib.gis import runtime_manifest as rm

    registry = _make_registry_with_seed()
    # 不经过 set_tool_registry：若进程缓存恰好为 None，anchored 刷新必须跳过。
    if rm._cached_manifest is None:
        skill = tmp_path / "noop.py"
        skill.write_text("def register_skills(registry):\n    registry.marker = 'x'\n",
                         encoding="utf-8")
        _write_lock(tmp_path, {"noop.py": _sha(skill)})
        assert rm.refresh_runtime_manifest_if_anchored(registry) is None


def test_refresh_during_compile_is_nonblocking_noop():
    """编译进行中（_lock 被持有）→ 非阻塞 no-op，绝不自死锁。

    compile_runtime_manifest 在 _lock 内执行，其惰性路径 init_tools→
    load_skills→refresh_if_anchored 若阻塞取锁 = threading.Lock 自死锁。
    """
    from app.lib.gis import runtime_manifest as rm

    if not rm._lock.acquire(blocking=False):
        pytest.skip("manifest lock held by another test thread")
    try:
        assert rm.refresh_runtime_manifest_if_anchored(None) is None
    finally:
        rm._lock.release()


def test_same_name_schema_change_flips_generation(monkeypatch):
    """D2（red→green）：同名工具契约变化（schema）必翻 generation。

    v4 投影盲区（red 已证）：input schema/权限/副作用变化不进指纹 →
    generation 不变 → turn 边界换代检测对同名契约漂移失明。v5 投影含
    descriptor_fingerprint（registry 全契约摘要）。
    """
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.lib.gis.runtime_manifest import (
        MANIFEST_VERSION,
        refresh_runtime_manifest_if_anchored,
    )
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools.registry import ToolRegistry

    assert MANIFEST_VERSION == 5, "D2 语义要求 v5 投影"
    saved = try_get_tool_registry()
    registry = ToolRegistry()
    try:

        @registry.tool("epoch_contract_tool", "probe", tier=2, domains=["meta"])
        def _v1(x: int = 1):
            return {"x": x}

        set_tool_registry(registry)
        gen1 = current_registry_generation()

        # 同名替换（unregister+register = 既有扩展/技能重注册语义）：schema 变化
        assert registry.unregister("epoch_contract_tool") is True

        @registry.tool("epoch_contract_tool", "probe", tier=2, domains=["meta"])
        def _v2(x: int = 1, y: str = "a"):
            return {"x": x, "y": y}

        refresh_runtime_manifest_if_anchored(registry)
        assert current_registry_generation() != gen1, (
            "同名 schema 变化必须翻 generation（否则 worker 永远看到旧 schema）"
        )
    finally:
        set_tool_registry(saved)  # None 亦重置注入点
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            # master 默认态 = 缓存失效、下个读者按当下全局源惰性重建
            # （惰性编译依赖当下单例状态，提前刷新会钉住还原时刻指纹）。
            invalidate_runtime_manifest_cache()
        from app.services.chat.pi_capability_epoch import (
            reset_epoch_transitions_for_tests,
        )

        reset_epoch_transitions_for_tests()


def test_same_name_permission_change_flips_generation(monkeypatch):
    """D2：同名工具 required_permission 收紧必翻 generation —— 权限披露
    旧面必须可被换代检测感知（写/危险权限变更 fail-closed 的投影前提）。"""
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.lib.gis.runtime_manifest import refresh_runtime_manifest_if_anchored
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools.registry import ToolRegistry

    saved = try_get_tool_registry()
    registry = ToolRegistry()
    try:

        @registry.tool("epoch_perm_tool", "probe", tier=2, domains=["meta"])
        def _p1(x: int = 1):
            return {"x": x}

        set_tool_registry(registry)
        gen1 = current_registry_generation()
        assert registry.unregister("epoch_perm_tool") is True

        @registry.tool(
            "epoch_perm_tool", "probe", tier=2, domains=["meta"],
            required_permission="admin",
        )
        def _p2(x: int = 1):
            return {"x": x}

        refresh_runtime_manifest_if_anchored(registry)
        assert current_registry_generation() != gen1, (
            "权限变化必须翻 generation（旧权限披露必须可感知）"
        )
    finally:
        set_tool_registry(saved)  # None 亦重置注入点
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            # master 默认态 = 缓存失效、下个读者按当下全局源惰性重建
            # （惰性编译依赖当下单例状态，提前刷新会钉住还原时刻指纹）。
            invalidate_runtime_manifest_cache()
        from app.services.chat.pi_capability_epoch import (
            reset_epoch_transitions_for_tests,
        )

        reset_epoch_transitions_for_tests()


# ── D3：闭词表状态与有界观测面 ────────────────────────────────────────────


def test_epoch_state_vocabulary_matrix():
    """状态判定纯函数：全矩阵按契约词表落位。"""
    from app.services.chat.pi_capability_epoch import (
        EPOCH_BLOCKED,
        EPOCH_PENDING,
        EPOCH_STALE,
        EPOCH_UNAVAILABLE,
        EPOCH_UNKNOWN,
        EPOCH_UP_TO_DATE,
        epoch_state,
    )

    assert epoch_state("g1", "g1", auto_recycle_armed=True) == EPOCH_UP_TO_DATE
    assert epoch_state("g1", "g2", auto_recycle_armed=True) == EPOCH_STALE
    assert epoch_state(
        "g1", "g2", auto_recycle_armed=True, turn_in_flight=True,
    ) == EPOCH_PENDING
    assert epoch_state(
        "g1", "g2", auto_recycle_armed=False,
    ) == EPOCH_BLOCKED
    assert epoch_state("", "g2", auto_recycle_armed=True) == EPOCH_UNKNOWN
    assert epoch_state("g1", "", auto_recycle_armed=True) == EPOCH_UNKNOWN
    assert epoch_state(
        "g1", "g2", auto_recycle_armed=True, worker_alive=False,
    ) == EPOCH_UNAVAILABLE


def test_transition_ring_is_bounded_and_ordered():
    """变更历史：有界（32）、新→旧、名字清单截断如实披露。"""
    from app.services.chat.pi_capability_epoch import (
        _RING_CAPACITY,
        epoch_transitions_snapshot,
        record_capability_transition,
        reset_epoch_transitions_for_tests,
    )

    reset_epoch_transitions_for_tests()
    try:
        for i in range(_RING_CAPACITY + 8):
            record_capability_transition(
                reason="test", before_fingerprint=f"f{i:06d}", after_fingerprint="g",
                added=[f"tool_{j}" for j in range(20)],  # 超上限 → 截断
            )
        snap = epoch_transitions_snapshot()
        assert len(snap) == _RING_CAPACITY
        assert snap[0]["after_fp"] == "g"  # 最新在前
        assert len(snap[0]["added"]) == 16
        assert snap[0]["truncated"]["added"] is True
        # 无凭据/路径/会话字段（高基数隐私纪律）
        for entry in snap:
            assert set(entry.keys()) <= {
                "at_unix", "reason", "before_fp", "after_fp",
                "added", "removed", "changed", "truncated",
            }
    finally:
        reset_epoch_transitions_for_tests()


def test_diff_tool_projections_buckets():
    from app.services.chat.pi_capability_epoch import diff_tool_projections

    before = {"a": {"descriptor_fingerprint": "x"}, "b": {"v": 1}, "c": {"v": 2}}
    after = {"a": {"descriptor_fingerprint": "y"}, "c": {"v": 2}, "d": {"v": 3}}
    diff = diff_tool_projections(before, after)
    assert diff["added"] == ["d"]
    assert diff["removed"] == ["b"]
    assert diff["changed"] == ["a"]  # 同名内容变化（v5 含契约摘要）


def test_bridge_epoch_state_defensive_against_absent_facts():
    """worker 侧无 spawn 代际事实（v2 dump）→ unknown，绝不假装。"""
    from unittest.mock import MagicMock

    from app.services.chat.pi_capability_epoch import (
        EPOCH_UNKNOWN,
        bridge_epoch_state,
    )

    rpc = MagicMock()
    rpc.spawn_surface_generation = ""
    rpc.spawn_config_generation = ""
    bridge = MagicMock()
    bridge._rpc = rpc
    bridge.is_alive.return_value = True
    bridge._active_turn_sid = None
    state = bridge_epoch_state(bridge)
    assert state["surface"]["state"] == EPOCH_UNKNOWN
    assert state["config"]["state"] == EPOCH_UNKNOWN
    assert state["alive"] is True


def test_pool_epoch_snapshot_never_creates_pool():
    """池未初始化 → 空 workers（绝不为观测而构建进程）。"""
    from app.services.chat.pi_capability_epoch import pool_epoch_snapshot

    snap = pool_epoch_snapshot(bridges=[])
    assert snap["workers"] == []
    assert snap["worker_count"] == 0
    assert isinstance(snap["hot_recycle_enabled"], bool)
    assert isinstance(snap["anchored_refresh_enabled"], bool)


def test_metrics_digest_carries_capability_epoch_section():
    """digest（admin）包含有界 pi_capability_epoch 段（pool + 变更历史）。"""
    from fastapi.testclient import TestClient

    from app.core.auth import require_admin
    from app.main import app
    from app.services.chat.pi_capability_epoch import (
        record_capability_transition,
        reset_epoch_transitions_for_tests,
    )

    reset_epoch_transitions_for_tests()
    record_capability_transition(
        reason="test", before_fingerprint="a" * 64, after_fingerprint="b" * 64,
        added=["some_tool"],
    )
    client = TestClient(app)
    app.dependency_overrides[require_admin] = lambda: {"user_id": "a", "role": "admin"}
    try:
        resp = client.get("/api/v1/metrics/digest")
        assert resp.status_code == 200
        body = resp.json()
        section = body.get("pi_capability_epoch") or {}
        assert "pool" in section
        assert "worker_count" in section["pool"]
        assert section["pool"]["worker_count"] <= 16
        transitions = section.get("recent_transitions") or []
        assert transitions and transitions[0]["reason"] == "test"
        assert transitions[0]["before_fp"] == "a" * 16  # 指纹只出前缀
        assert transitions[0]["after_fp"] == "b" * 16
    finally:
        app.dependency_overrides.pop(require_admin, None)
        reset_epoch_transitions_for_tests()


def test_refresh_evidence_vocabulary():
    """refresh_evidence：闭词表 native_mode + 指纹前缀。"""
    from app.services.chat.pi_capability_epoch import refresh_evidence

    ev = refresh_evidence("a" * 64, "b" * 64)
    assert ev["generation_changed"] is True
    assert ev["generation_before"] == "a" * 16
    assert ev["generation_after"] == "b" * 16
    assert ev["native_mode"] in {"pending", "blocked"}
    assert refresh_evidence("a" * 64, "a" * 64)["native_mode"] == "up_to_date"
    assert refresh_evidence("", "b" * 64)["native_mode"] == "unknown"
    assert refresh_evidence("a" * 64, "")["generation_changed"] is False


def test_capability_epoch_refresh_kill_switch(tmp_path, monkeypatch):
    """PI_CAPABILITY_EPOCH_REFRESH=0 → 完全回到 master 行为（不重算）。"""
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools.skills import load_skills

    monkeypatch.setenv("PI_CAPABILITY_EPOCH_REFRESH", "0")
    saved_registry = try_get_tool_registry()
    registry = _make_registry_with_seed()
    try:
        set_tool_registry(registry)
        gen_before = current_registry_generation()
        skill = tmp_path / "switch_probe.py"
        skill.write_text(
            "def register_skills(registry):\n"
            "    def _switch_probe(x: int = 1):\n"
            "        return {'x': x}\n"
            "    registry.tool('epoch_switch_tool', 'probe', tier=2)(_switch_probe)\n",
            encoding="utf-8",
        )
        _write_lock(tmp_path, {"switch_probe.py": _sha(skill)})
        load_skills(registry, skills_dir=str(tmp_path))
        assert "epoch_switch_tool" in set(registry.list_tools())
        assert current_registry_generation() == gen_before, (
            "kill switch 关闭时不得重算（回滚路径必须真实存在）"
        )
    finally:
        set_tool_registry(saved_registry)  # None 亦重置注入点
        if saved_registry is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            # master 默认态 = 缓存失效、下个读者按当下全局源惰性重建
            # （惰性编译依赖当下单例状态，提前刷新会钉住还原时刻指纹）。
            invalidate_runtime_manifest_cache()
        from app.services.chat.pi_capability_epoch import (
            reset_epoch_transitions_for_tests,
        )

        reset_epoch_transitions_for_tests()


def test_refresh_skill_surface_blocked_branch_when_recycle_off(
    monkeypatch,
):
    """C1（R1-C）/D4：blocked 分支确定性覆盖 —— 锚定 registry + 强制
    generation 位移 + PI_SURFACE_HOT_RECYCLE=0 → mode 必为 blocked，
    requires/note 内容被钉住（不再有批序敏感的条件断言）。"""
    import asyncio

    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.lib.gis.runtime_manifest import (
        invalidate_runtime_manifest_cache,
    )
    from app.services.chat.pi_capability_epoch import (
        reset_epoch_transitions_for_tests,
    )
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools.registry import ToolRegistry, confirm_tier3
    from app.tools.skill_surface_refresh import register_skill_surface_refresh

    monkeypatch.setenv("PI_SURFACE_HOT_RECYCLE", "0")
    monkeypatch.setenv("PI_CAPABILITY_EPOCH_REFRESH", "1")
    reset_epoch_transitions_for_tests()
    saved = try_get_tool_registry()
    reg = ToolRegistry()
    try:
        set_tool_registry(reg)
        gen_before = current_registry_generation()
        assert gen_before, "锚定后必须有代际事实"
        register_skill_surface_refresh(reg)

        # 同 registry 强制 generation 位移（注册新工具）
        @reg.tool("epoch_blocked_probe", "probe", tier=2, domains=["meta"])
        def _probe(x: int = 1):
            return {"x": x}

        async def call():
            with confirm_tier3():
                return await reg.dispatch(
                    "refresh_skill_surface", {"reason": "blocked-branch"})

        result = asyncio.run(call())
        layer = (result.get("layers") or {}).get("native_schema_layer") or {}
        assert layer.get("mode") == "blocked", (
            f"kill switch 下必须如实报 blocked（实际 {layer.get('mode')}）"
        )
        assert layer.get("refreshed") is False
        assert layer.get("generation_changed") is True
        assert "respawn" in layer.get("requires", "")
        assert "PI_SURFACE_HOT_RECYCLE" in layer.get("note", "")
        assert result["capability_epoch"]["mode"] == "blocked"
    finally:
        set_tool_registry(saved)  # None 亦重置注入点
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            invalidate_runtime_manifest_cache()
        from app.services.chat.pi_capability_epoch import (
            reset_epoch_transitions_for_tests,
        )

        reset_epoch_transitions_for_tests()
