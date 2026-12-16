"""Pi 系统提示词里的制图配方（视觉闭环 QA）。

实测：回合超时的第一原因是找工具空转（单轮 47 次调用里 22 次是
list_available_tools / tool_search）。Pi 路径的系统提示词由扩展的
``before_agent_start`` 注入（GIS_IDENTITY），这里钉住配方随身份一起下发、
且上游 preamble 仍被替换掉。
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

EXTENSION_PATH = (
    Path(__file__).parents[2] / "app" / "extensions" / "webgis-tools" / "index.mjs"
)

requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node on PATH"
)

_MINIMAL_DUMP = {
    "version": 3,
    "abi": {"version": 1, "policy": "pi_tool_spec.v1"},
    "registry_generation": "gen-t",
    "surface_fingerprint": "fp-t",
    "tools": [
        {
            "name": "webgis_map_intent",
            "label": "Map Intent",
            "description": "parse intent",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
            "spec": {"fingerprint": "fp-map-intent", "version": 1, "policy": "pi_tool_spec.v1"},
        },
    ],
    "default_active": ["webgis_map_intent"],
    "execute_proxy": "webgis_execute",
}

VENDOR_PREAMBLE = (
    "You are a coding assistant running inside pi, a coding agent harness. "
    "Help users inspect files, run commands, and modify code.\n\nTools available: read, bash."
)


def _system_prompt_for(dump_path: Path, vendor_prompt: str) -> str:
    script = f"""
      import webgisExt from {json.dumps(EXTENSION_PATH.as_uri())};
      process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(str(dump_path))};
      const handlers = {{}};
      webgisExt({{ registerTool: () => {{}}, setActiveTools: () => {{}}, on: (e, h) => {{ handlers[e] = h; }} }});
      handlers["session_start"]?.();
      const out = await handlers["before_agent_start"]({{ systemPrompt: {json.dumps(vendor_prompt)}, prompt: "hi" }});
      process.stdout.write("##RESULT##" + JSON.stringify(out));
    """
    res = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=10,
    )
    return json.loads(res.stdout.split("##RESULT##", 1)[1])["systemPrompt"]


@requires_node
def test_identity_and_playbook_replace_the_vendor_preamble(tmp_path):
    dump = tmp_path / "native.json"
    dump.write_text(json.dumps(_MINIMAL_DUMP), encoding="utf-8")

    sp = _system_prompt_for(dump, VENDOR_PREAMBLE)

    assert sp.startswith("You are GeoAgent, a WebGIS spatial analysis agent.")
    assert "coding assistant running inside pi" not in sp, "上游 coding-assistant 身份必须被替换"
    assert "Tools available: read, bash." in sp, "preamble 之后的上游正文保持原样"
    assert "Cartography playbook" in sp
    for needle in (
        "attribute_filter", "clip_layer",                      # 清洗
        "update_layer_appearance", "reorder_layer",            # 叠加出图（顶层调用）
        # 分级设色基础配方（Case 8 实测：按市名查 district 层失败后逐个取 20 个
        # 区边界，再为合并而空转检索）
        "get_local_child_districts(parent_name=<unit>",
        # 不以进度说明结束回合（Case 8 实测：检索完就回一句"我会同时准备…"）
        "Never end a turn on a progress note",
        "size_channel", "point_cluster",                       # 比例符号 / 聚合
        # 多尺度点图配方是固定顺序（Case 6 实测：先 apply 后 inspect / 嵌套
        # 调 mutation 都会被拒）：聚类提交 → inspect 取 revision → 顶层 apply
        "webgis_apply_scale_representation(layer, mode=commit",
        "webgis_thematic_style_inspect(layer)",
        "webgis_thematic_style_apply(layer, expected_revision",
        "scaling:area_sqrt",
        "switch_base_layer(mute=",                             # 底图去饱和
        "Viridis", "presentation",                             # 无障碍
        # 供需（Case 10 实测）：按意图层给出的年鉴指标一次成图；色带名必须是
        # 目录内的名字（OrRd 不在目录 → 被整条替换）；上传详情参数是 upload_id
        "map_local_yearbook_choropleth with exactly those arguments",
        "palette=YlOrRd", "get_upload_info(upload_id)",
        "od_flow_edges", "export_thematic_map",
    ):
        assert needle in sp, needle
    assert "palette=OrRd" not in sp, "OrRd 不在色带目录：会被静默换成 Viridis"
    assert "get_upload_info(id)" not in sp, "get_upload_info 的参数名是 upload_id"


@requires_node
def test_playbook_is_prepended_when_no_preamble_matches(tmp_path):
    dump = tmp_path / "native.json"
    dump.write_text(json.dumps(_MINIMAL_DUMP), encoding="utf-8")

    sp = _system_prompt_for(dump, "Custom host prompt.")

    assert sp.startswith("You are GeoAgent")
    assert "Cartography playbook" in sp
    assert sp.endswith("Custom host prompt.")


def test_legacy_engine_prompt_carries_the_same_playbook():
    """非 Pi 引擎读 prompt.py 的 SYSTEM_PROMPT —— 配方两边同一套，不漂移。"""
    from app.services.chat import prompt

    for needle in (
        "attribute_filter", "clip_layer", "update_layer_appearance", "reorder_layer",
        "size_channel", "point_cluster", "switch_base_layer", "mute=0.5", "Viridis", "PuOr",
        "presentation", "composite", "按其参数只调一次", "YlOrRd",
        "od_flow_edges", "export",
        "webgis_apply_scale_representation", "expected_revision", "scaling:\"area_sqrt\"",
        "get_local_child_districts", "不要以进度说明结束回合",
    ):
        assert needle in prompt.SYSTEM_PROMPT, needle
    assert "（OrRd，" not in prompt.SYSTEM_PROMPT, "OrRd 不在色带目录：会被静默换成 Viridis"
