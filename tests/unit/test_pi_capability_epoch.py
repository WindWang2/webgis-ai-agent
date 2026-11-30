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
        set_tool_registry(saved_registry) if saved_registry is not None else None


def test_load_skills_without_anchor_is_noop(tmp_path):
    """未锚定（缓存 None）→ 刷新 no-op：不把空面指纹提前钉死（#1084 语义）。"""
    from app.lib.gis import runtime_manifest as rm

    registry = _make_registry_with_seed()
    # 不经过 set_tool_registry：若进程缓存恰好为 None，anchored 刷新必须跳过。
    if rm._cached_manifest is None:
        from app.tools.skills import load_skills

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
        set_tool_registry(saved_registry) if saved_registry is not None else None
