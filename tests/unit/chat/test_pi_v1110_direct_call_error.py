"""ToolDefinition.directCallError 宿主消费（ADR-0362，v1.11.0 正式面）。

锁定 index.mjs 的四条语义（vendor 合约：首个非 undefined 的 active 工具
获胜；全部 undefined → 上游默认 ``Tool <name> not found``）：

1. **挂点位置**：只有常驻 active 的前门 ``exposure:"direct"`` 注册携带
   ``directCallError``；deferred 长尾不挂（本轮不 active 的工具不会被
   上游询问，挂了也是死代码）。
2. **回答面**：dump 内 ``exposure:"deferred"`` 的注册工具 + 本轮未声明
   → 指引文本（tool_search 先激活，装载后按名直呼 —— 与 webgis_execute
   ``native_wrap_rejected`` 拒绝路径的 QA Case 6 r11 实测文案同源）。
3. **回合中装载让位**：工具已在 ``loadout.declared`` → undefined（按
   v1.11.0 ToolDefinition.directCallError 的 API 契约，被 tool_search
   装载的工具仍在 declared 里）。
4. **零外溢**：非宿主注册面（vendor 内置/幻觉名）与空名 → undefined =
   上游默认文本，宿主语义不出注册表。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTENSION = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"

_requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="extension harness lane needs node",
)

_DUMP = {
    "version": 4,
    "tools": [
        {"name": "front_a", "label": "front_a", "description": "front door",
         "exposure": "direct",
         "parameters": {"type": "object", "properties": {},
                        "additionalProperties": False}},
        {"name": "long_tail_x", "label": "long_tail_x", "description": "tail",
         "exposure": "deferred",
         "parameters": {"type": "object", "properties": {},
                        "additionalProperties": False}},
        # review P2-b：替身名不用 webgis_execute —— 生产 dump 从不含该
        # 条目（execute_proxy 是独立键），fixture 形状与生产面一致。
        {"name": "fixture_only_tail", "label": "fixture_only_tail",
         "description": "tail", "exposure": "deferred",
         "parameters": {"type": "object", "properties": {},
                        "additionalProperties": False}},
    ],
    "default_active": [],
    "execute_proxy": "webgis_execute",
}


def _run_harness(tmp_path: Path, calls: list[dict]) -> list[dict]:
    """真实 index.mjs + stub ``pi``；对 registrations 上的 directCallError
    逐调用取答案。``loadout`` 由用例给（形状 = v1.11.0 ToolLoadout）。"""
    run_dir = tmp_path / "harness"
    ext_dir = run_dir / "webgis-tools"
    shutil.copytree(EXTENSION.parent, ext_dir)
    dump_path = run_dir / "native-tools.json"
    dump_path.write_text(json.dumps(_DUMP), encoding="utf-8")
    script = f'''
      const fs = await import("node:fs");
      process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(str(dump_path))};
      const {{ default: extension }} = await import(
        {json.dumps((ext_dir / "index.mjs").as_uri())});
      const registrations = [];
      const pi = {{
        registerTool(reg) {{ registrations.push(reg); }},
        setActiveTools() {{}},
        getActiveTools() {{ return []; }},
        on() {{}},
      }};
      extension(pi);
      const calls = JSON.parse(process.env.HARNESS_CALLS);
      const out = calls.map((c) => {{
        const reg = registrations.find((r) => r.name === c.reg);
        const hook = reg ? reg.directCallError : undefined;
        return {{
          reg: c.reg,
          has_hook: typeof hook === "function",
          answer: typeof hook === "function" ? (hook(c.tool, c.loadout) ?? null) : null,
        }};
      }});
      process.stdout.write(JSON.stringify(out));
    '''
    env = {**os.environ, "HARNESS_CALLS": json.dumps(calls)}
    proc = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env, check=False,
    )
    assert proc.returncode == 0, f"node harness failed: {proc.stderr[-800:]}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


_EMPTY_LOADOUT = {"declared": [], "callable": [], "registered": []}


@_requires_node
def test_hook_lives_on_direct_exposure_only(tmp_path):
    out = _run_harness(tmp_path, [
        {"reg": "front_a", "tool": "long_tail_x", "loadout": _EMPTY_LOADOUT},
        {"reg": "long_tail_x", "tool": "long_tail_x", "loadout": _EMPTY_LOADOUT},
    ])
    assert out[0]["has_hook"] is True, "前门 direct 工具必须携带 directCallError"
    assert out[1]["has_hook"] is False, "deferred 长尾不携带（本轮不 active 不被询问）"


@_requires_node
def test_answer_points_to_tool_search_activation(tmp_path):
    out = _run_harness(tmp_path, [
        {"reg": "front_a", "tool": "long_tail_x", "loadout": _EMPTY_LOADOUT},
    ])
    text = out[0]["answer"]
    assert isinstance(text, str) and text
    # 指引 = tool_search 先激活 → 装载后按名直呼（webgis_execute 代理拒绝
    # 已注册工具，native_wrap_rejected —— 不得把模型往代理路径上引）。
    assert "tool_search" in text
    assert "long_tail_x" in text
    assert "webgis_execute" not in text


@_requires_node
def test_declared_mid_turn_tool_yields_undefined(tmp_path):
    declared = {"declared": [{"name": "long_tail_x"}], "callable": [],
                "registered": []}
    out = _run_harness(tmp_path, [
        {"reg": "front_a", "tool": "long_tail_x", "loadout": declared},
    ])
    assert out[0]["answer"] is None, (
        "回合中被 tool_search 装载的工具已在 declared —— 按 API 契约让位"
    )


@_requires_node
def test_unknown_and_empty_names_stay_undefined(tmp_path):
    out = _run_harness(tmp_path, [
        {"reg": "front_a", "tool": "vendor_builtin_tool", "loadout": _EMPTY_LOADOUT},
        {"reg": "front_a", "tool": "", "loadout": _EMPTY_LOADOUT},
    ])
    assert out[0]["answer"] is None, "非宿主注册面 → 上游默认 not found 文本"
    assert out[1]["answer"] is None
