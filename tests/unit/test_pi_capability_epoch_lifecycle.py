"""扩展生命周期 → 能力代际证据（GOAL-20261130-01 WP4）。

受控测试扩展走**真实** ExtensionHost 状态机（同 test_host_lifecycle 的
合成扩展模式），投影变化钩子（make_projection_refresher）在激活/停用时
重算权威 manifest 并把变更记入有界变更历史 ring：

- 激活：generation 位移 + ring 记录 ``extension:<id>.activate`` 与 added 工具；
- 停用：ring 记录 removed 工具 —— 撤销有证据、可审计；
- ring 只含工具名与指纹前缀（无凭据/路径/会话）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

TOOL_EXT_MAIN = '''
from app.extensions_platform.sdk import ToolExtensionSpec


def _run(x: float) -> dict:
    return {"doubled": x * 2}


def activate(ctx):
    ctx.register_tool(ToolExtensionSpec(
        name="epoch_synth_double",
        description="Double a number.",
        func=_run,
        side_effect="pure",
        deterministic=True,
        param_descriptions={"x": "number to double"},
    ))
'''


def _write_extension(root: Path, ns: str, name: str) -> Path:
    ext_dir = root / f"{ns}-{name}"
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "manifest.json").write_text(json.dumps({
        "id": f"{ns}.{name}", "name": name, "namespace": ns,
        "version": "1.0.0", "entry_point": "main",
        "description": "epoch lifecycle probe",
        "tools": [{"name": "epoch_synth_double", "description": "declared"}],
    }))
    (ext_dir / "main.py").write_text(TOOL_EXT_MAIN)
    return ext_dir


@pytest.mark.asyncio
async def test_extension_activation_records_epoch_transition(
    tmp_path, monkeypatch,
):
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.extensions_platform.host import ExtensionHost, ExtensionState, HostPolicy
    from app.extensions_platform.refresh import make_projection_refresher
    from app.services.chat.pi_capability_epoch import (
        epoch_transitions_snapshot,
        reset_epoch_transitions_for_tests,
    )
    from app.services.chat.pi_tool_spec import current_registry_generation
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reset_epoch_transitions_for_tests()
    saved = try_get_tool_registry()
    registry = ToolRegistry()
    init_tools(registry)  # 真实全量注册面（含 list_available_tools 装饰面）
    try:
        set_tool_registry(registry)
        gen1 = current_registry_generation()

        _write_extension(tmp_path, "acme", "epoch")
        host = ExtensionHost(
            tool_registry=registry,
            policy=HostPolicy(roots=(tmp_path,),
                              builtin_ids=frozenset({"acme.builtin"})),
        )
        host.set_projection_change_hook(make_projection_refresher(registry))
        host.discover()
        host.activate("acme.epoch")

        record = host.get_record("acme.epoch")
        assert record is not None and record.state is ExtensionState.ACTIVE
        assert registry.has("acme_epoch_synth_double")

        gen2 = current_registry_generation()
        assert gen2 != gen1, "扩展激活必须翻 generation（投影钩子重算权威）"

        transitions = epoch_transitions_snapshot()
        ext_entries = [t for t in transitions
                       if t["reason"].startswith("extension:acme.epoch.")]
        assert ext_entries, "扩展投影变化必须留有界变更证据"
        assert "acme_epoch_synth_double" in ext_entries[0]["added"]

        # 停用 → removed 证据（撤销可审计）
        host.deactivate("acme.epoch")
        transitions = epoch_transitions_snapshot()
        deact = [t for t in transitions
                 if t["reason"].startswith("extension:acme.epoch.")]
        assert any("acme_epoch_synth_double" in t["removed"] for t in deact), (
            "停用必须把工具面移除记录入证据 ring"
        )
        assert not registry.has("acme_epoch_synth_double")
    finally:
        reset_epoch_transitions_for_tests()
        set_tool_registry(saved)  # None 亦重置注入点
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            invalidate_runtime_manifest_cache()
