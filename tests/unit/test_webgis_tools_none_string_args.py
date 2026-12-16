"""可选参数的 None 样字符串在宿主 schema 校验之前归一（视觉闭环 QA Case 10 r18）。

缺陷现场：模型把可选参数写成字符串 ``"None"``（照抄签名默认值的写法）。
后端注册表的 ``coerce_none_strings`` 会把它折成 null，但 Pi 宿主在派发前
先按 JSON Schema 校验参数 —— ``update_layer_appearance`` 的
``point_size: "None"`` 被拒（``expected number, got string``），后端归一化
没机会运行，模型得重发一次。宿主给工具定义留了校验前的
``prepareArguments`` 钩子；扩展在注册面上挂同一份归一。

测试以子进程加载生产扩展模块（app/extensions/webgis-tools/index.mjs），与
test_g29_runtime_interaction / test_strict_tool_manifest 同一口径。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.tools.argument_normalization import _NONE_STRINGS

_EXT = Path(__file__).resolve().parents[2] / "app" / "extensions" / "webgis-tools" / "index.mjs"
_VALIDATOR = Path(__file__).resolve().parents[2] / "vendor" / "pi" / "packages" / "ai" / "dist" / "utils" / "validation.js"

_requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="extension is JavaScript; needs node"
)
_requires_validator = pytest.mark.skipif(
    not _VALIDATOR.is_file(), reason="vendored pi validator dist not built",
)

#: 与 native-tools.json 里 update_layer_appearance 的实况同形（anyOf + default null）。
PARAMETERS = {
    "type": "object",
    "properties": {
        "point_size": {"anyOf": [{"type": "number"}, {"type": "null"}], "default": None},
        "dash_array": {"anyOf": [{"type": "string"}, {"items": {}, "type": "array"}, {"type": "null"}], "default": None},
        "label_template": {"type": ["string", "null"], "default": None},
        "layer_ref": {"type": "string"},
        "mode": {"type": "string", "enum": ["none", "all"]},
    },
    "required": ["layer_ref"],
}


def _run_node(script: str) -> dict:
    proc = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30, check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


@_requires_node
def test_normalize_follows_schema_nullability():
    payload = _run_node(f'''
      const {{normalizeNoneStringArgs}} = await import({_EXT.as_uri()!r});
      const parameters = {json.dumps(PARAMETERS)};
      const raw = {{point_size: "None", dash_array: " null ", label_template: "nan",
                    layer_ref: "result-call_x", mode: "none", unknown_key: "None",
                    nested: {{point_size: "None"}}}};
      const out = normalizeNoneStringArgs(raw, parameters);
      const untouched = {{layer_ref: "result-call_x"}};
      process.stdout.write(JSON.stringify({{
        out,
        sameWhenUntouched: normalizeNoneStringArgs(untouched, parameters) === untouched,
        noSchema: normalizeNoneStringArgs({{point_size: "None"}}, undefined).point_size,
        notObject: normalizeNoneStringArgs("None", parameters),
        fillBoolean: normalizeNoneStringArgs({{point_size: 0, layer_ref: "x"}}, parameters).point_size,
      }}));
    ''')
    # schema 允许 null 的字段：None 样字符串 → null（大小写 / 首尾空白不敏感）。
    assert payload["out"] == {
        "point_size": None, "dash_array": None, "label_template": None,
        "layer_ref": "result-call_x", "mode": "none", "unknown_key": "None",
        "nested": {"point_size": "None"},
    }
    assert payload["sameWhenUntouched"] is True, "无改动必须返回原对象（宿主按引用判断是否改写）"
    assert payload["noSchema"] == "None" and payload["notObject"] == "None"
    assert payload["fillBoolean"] == 0


@_requires_node
def test_registered_native_tools_prepare_arguments_before_validation(tmp_path):
    """注册循环产出的工具对象带 prepareArguments，且与宿主校验器衔接：原始
    实参被拒，经钩子归一后被接受。"""
    dump = {
        "version": 2,
        "tools": [{
            "name": "update_layer_appearance", "label": "Appearance",
            "description": "update appearance", "parameters": PARAMETERS,
        }],
        "default_active": ["update_layer_appearance"],
        "execute_proxy": "webgis_execute",
    }
    dump_path = tmp_path / "native-tools.json"
    dump_path.write_text(json.dumps(dump), encoding="utf-8")
    validator_import = (
        f"const {{validateToolArguments}} = await import({_VALIDATOR.as_uri()!r});"
        if _VALIDATOR.is_file() else "const validateToolArguments = null;"
    )
    payload = _run_node(f'''
      {validator_import}
      const {{default: extension}} = await import({_EXT.as_uri()!r});
      process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(str(dump_path))};
      console.log = () => {{}}; console.error = () => {{}};
      let registered = null; let proxyHasShim = null;
      extension({{
        registerTool(reg) {{
          if (reg?.name === "webgis_execute") proxyHasShim = typeof reg?.prepareArguments === "function";
          else if (reg?.name === "update_layer_appearance") registered = reg;
        }},
        setActiveTools() {{}},
        on() {{}},
      }});
      if (!registered) throw new Error("native tool was not registered from the dump");
      const call = (arguments_) => ({{type: "toolCall", id: "c1", name: registered.name, arguments: arguments_}});
      const raw = {{point_size: "None", dash_array: "None", layer_ref: "result-call_x"}};
      let rawRejected = null; let accepted = null;
      if (validateToolArguments) {{
        try {{ validateToolArguments(registered, call(raw)); rawRejected = false; }}
        catch (err) {{ rawRejected = String(err.message).split("\\n").slice(0, 2).join(" | "); }}
      }}
      const prepared = registered.prepareArguments(raw);
      accepted = validateToolArguments
        ? validateToolArguments(registered, call(prepared))
        : prepared;
      process.stdout.write(JSON.stringify({{
        hasShim: typeof registered.prepareArguments === "function",
        proxyHasShim, rawRejected, accepted,
      }}));
    ''')
    assert payload["hasShim"] is True
    # 长尾代理的 arguments 是开放对象，不经宿主逐字段校验：不需要也不挂钩子。
    assert payload["proxyHasShim"] is False
    assert payload["accepted"] == {
        "point_size": None, "dash_array": None, "layer_ref": "result-call_x",
    }
    if _VALIDATOR.is_file():
        assert payload["rawRejected"] and "point_size" in payload["rawRejected"], payload


def test_none_vocabulary_matches_the_backend_normalizer():
    """扩展与后端 ``coerce_none_strings`` 用同一词表（两处各写一份，测试钉住）。"""
    m = re.search(r"NONE_LIKE_STRINGS = new Set\(\[([^\]]*)\]\)", _EXT.read_text(encoding="utf-8"))
    assert m, "NONE_LIKE_STRINGS not found in extension"
    js_words = set(re.findall(r'"([^"]+)"', m.group(1)))
    assert js_words == set(_NONE_STRINGS)
