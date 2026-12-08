"""vendor 通道 strict 400 回落信号精化（GOAL-20261206-P5 WP1 → ADR-0335 WP1）。

锁六条路径（ADR-0335 信号精化后）：

1. **分类命中才降级 + 按工具粒度**：400 的 body 文本（vendor
   formatProviderError → AssistantMessage.errorMessage → message_end 扩展
   事件）命中 strict/json schema/tool schema 词表时，**只剥被拒工具**的
   constrainedSampling（registerTool=Map.set 重注册底稿），其余 strict
   工具旗标保持；stderr 行带 ``reason=invalid_tool_schema``。
2. **context_length 不降级 + 进程级不再降级**：上下文长度型 400 → 零剥除、
   零回落行，typed ``[strict-observed] reason=context_too_large`` 观测行；
   下一 turn 旗标原样保持（ADR-0332 的一次性进程级降级语义退役）。
3. **按工具粒度（升级收敛 + 幂等）**：已剥除工具再被拒 → 请求面仍有
   strict 负载 → 整剥剩余活跃 strict 集（收敛 ≤2 turn；direct 通道 P1-1
   级联裁定同款）；已剥除工具不重复上报。
4. **kill-switch 零降级**：``PI_PROVIDER_STRICT_TOOLS=0`` 下 400（含
   strict 文本）零剥除、零上报。
5. **非 strict 目标 / 非 400**：被拒工具不在 strict 上送集 → 不剥除
   （typed 观测 non_strict_tool_rejected）；429/500 走既有观测通道。
6. **宿主侧落账**：``parse_strict_fallback_line`` 新旧格式（reason=可选
   组）+ 垃圾行拒绝 + **上限可配置**（``PI_STRICT_FALLBACK_LINE_CAP``，
   默认 600 —— P2-8「12 名单 × 600 字符」解耦；超限行默认不采信、调高
   上限后可采信）；``parse_strict_observation`` typed 观测；
   ``record_vendor_strict_fallback``（reason 透传 decision_log）与
   ``record_vendor_strict_observation``（precision 分母）。

语义边界（ADR-0335）：剥除决策延迟到 message_end 分类归因（400 剥除不再
由 after_provider_response 直接触发）；「提取不到工具名的 strict 文本」
退回整剥回退闸（向后兼容）；宿主绝不重发 turn（bridge 所有权红线）。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.services.chat.model_runtime.strict_compat import (
    reset_strict_compat_for_tests,
    strict_fallbacks_observed,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTENSION = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"
MANIFEST = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "strict-tool-manifest.json"

_requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="extension fallback lane needs node",
)

_MANIFEST_OVERRIDE = {
    "strict_tool_a": {"strict_clean": True, "bucket": "clean", "strict_upload": True},
    "strict_tool_b": {"strict_clean": True, "bucket": "clean", "strict_upload": True},
    "plain_tool": {"strict_clean": True, "bucket": "clean", "strict_upload": False},
}

# 与 app/services/chat/model_runtime/provider.py 词表同源的样例文本
# （shared fixtures 钉词表一致性；混沌样例见 test_pi_strict_rejection_chaos.py）。
_VLLM_STRICT_TEXT = (
    "400 - {\"error\": {\"message\": \"Invalid 'tools[0].function.parameters': "
    "does not match the JSON schema of tool 'strict_tool_a'; In strict mode, "
    "additionalProperties must be false\"}}"
)
_CONTEXT_LENGTH_TEXT = (
    "400 - {\"error\": {\"message\": \"This model's maximum context length is "
    "8192 tokens. However, your messages resulted in 12000 tokens.\"}}"
)
_OPENAI_STRICT_TEXT_DECLARESTYLE = (
    "400 - Tool 'strict_tool_b' declares strict mode but its schema violates "
    "the constraints: additionalProperties must be false"
)


def _extension_harness(tmp_path: Path, *, manifest: dict | None = None) -> str:
    """node harness：扩展目录整拷贝 + 受控 manifest 覆写，捕获
    on/registerTool/stderr。

    data-URI 方案不可行（扩展有 ``./usage_recorder.mjs`` 相对 import，
    ERR_UNSUPPORTED_RESOLVE_REQUEST）—— 整目录拷到 tmp 后覆写 manifest，
    file:// 直载副本（相对 import 在副本目录内解析）。返回可导入 URI。
    manifest 可注入合成名单（默认合成名单；名单只决定 opt-in 集合，行为
    断言与仓库 manifest 大小解耦）。事件驱动 before_agent_start /
    after_provider_response / message_end 三个扩展入口。
    """
    import shutil as _shutil

    # 同一 tmp_path 多次调用（对照用例）需要唯一子目录。
    run_dir = tmp_path / f"harness-{len(list(tmp_path.iterdir()))}"
    ext_dir = run_dir / "webgis-tools"
    _shutil.copytree(EXTENSION.parent, ext_dir)
    manifest_path = ext_dir / "strict-tool-manifest.json"
    manifest_path.write_text(json.dumps(manifest or _MANIFEST_OVERRIDE), encoding="utf-8")
    dump = {
        "version": 4,
        "tools": [
            {"name": name, "label": name, "description": name,
             "parameters": {"type": "object", "properties": {},
                            "additionalProperties": False}}
            for name in (manifest or _MANIFEST_OVERRIDE)
        ],
        "default_active": [],
        "execute_proxy": "webgis_execute",
    }
    dump_path = tmp_path / "native-tools.json"
    dump_path.write_text(json.dumps(dump), encoding="utf-8")
    return f'''
      const fs = await import("node:fs");
      process.env.WEBGIS_NATIVE_TOOLS_PATH = {json.dumps(str(dump_path))};
      const {{ default: extension }} = await import({json.dumps((ext_dir / "index.mjs").as_uri())});
      const handlers = {{}};
      const registrations = [];
      const pi = {{
        registerTool(reg) {{ registrations.push(reg); }},
        setActiveTools() {{}},
        getActiveTools() {{ return JSON.parse(activeNamesJson); }},
        on(type, fn) {{ handlers[type] = fn; }},
      }};
      const activeNamesJson = process.env.HARNESS_ACTIVE || '["strict_tool_a","strict_tool_b","plain_tool"]';
      extension(pi);
      const stderrLines = [];
      const origErr = console.error;
      console.error = (...args) => {{ stderrLines.push(args.join(" ")); }};
      const events = JSON.parse(process.env.HARNESS_EVENTS || "[]");
      const outcomes = [];
      for (const ev of events) {{
        if (ev.type === "sleep") {{
          await new Promise((r) => setTimeout(r, Number(ev.ms) || 0));
          outcomes.push({{ strictFlags: null, stderr: [] }});
          continue;
        }}
        if (ev.type === "turn") {{ await handlers.before_agent_start({{ systemPrompt: "", prompt: "" }}); }}
        else if (ev.type === "provider") {{ await handlers.after_provider_response({{ status: ev.status, headers: {{}} }}); }}
        else if (ev.type === "message") {{
          await handlers.message_end({{ message: {{
            role: "assistant", stopReason: ev.stopReason || "error",
            errorMessage: ev.errorMessage || "",
          }} }});
        }}
        outcomes.push({{
          strictFlags: Object.fromEntries(registrations
            .filter((r) => r.name !== "webgis_execute")
            .map((r) => [r.name, Boolean(r.constrainedSampling)])),
          stderr: stderrLines.splice(0).filter((line) =>
            line.includes("strict-fallback") || line.includes("strict-observed")
            || line.includes("strict-retry")),
        }});
      }}
      process.stdout.write(JSON.stringify(outcomes));
    '''


def _run_harness(tmp_path: Path, events: list[dict], *, env_extra: dict | None = None,
                 active: list[str] | None = None) -> list[dict]:
    script = _extension_harness(tmp_path)
    env = {
        **{k: v for k, v in __import__("os").environ.items()
           if k != "PI_PROVIDER_STRICT_TOOLS"
           and k != "PI_STRICT_FALLBACK_LINE_CAP"},
        "HARNESS_EVENTS": json.dumps(events),
        **(env_extra or {}),
    }
    if active is not None:
        env["HARNESS_ACTIVE"] = json.dumps(active)
    proc = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env, check=False,
    )
    assert proc.returncode == 0, f"node harness failed: {proc.stderr[-800:]}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


@_requires_node
def test_strict_text_per_tool_fallback(tmp_path):
    """路径 1（分类命中 → 按工具粒度）：vLLM 形态 strict 文本 + 400 → 只剥
    被拒工具 strict_tool_a，strict_tool_b 旗标保持；上报行带
    ``reason=invalid_tool_schema`` 且只含该工具。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _VLLM_STRICT_TEXT},
        ],
    )
    t0 = outcomes[0]["strictFlags"]
    assert t0 == {"strict_tool_a": True, "strict_tool_b": True, "plain_tool": False}
    t1 = outcomes[2]["strictFlags"]
    assert t1["strict_tool_a"] is False, "rejected tool must be stripped"
    assert t1["strict_tool_b"] is True, "other strict tools keep their flag (per-tool)"
    assert t1["plain_tool"] is False
    reported = outcomes[2]["stderr"]
    assert len(reported) == 1, reported
    assert "reason=invalid_tool_schema" in reported[0]
    assert "tools=strict_tool_a" in reported[0]
    assert "strict_tool_b" not in reported[0].split("tools=")[1]


@_requires_node
def test_context_length_400_no_fallback_and_process_stays_strict(tmp_path):
    """路径 2（context_length 不降级 + 进程级不再降级）：上下文长度型 400 →
    零剥除、零回落行、``[strict-observed] reason=context_too_large`` 观测
    行；下一 turn 旗标原样保持（一次性进程级降级语义退役）。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _CONTEXT_LENGTH_TEXT},
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _CONTEXT_LENGTH_TEXT},
        ],
    )
    t0 = outcomes[0]["strictFlags"]
    for idx in (2, 5):
        assert outcomes[idx]["strictFlags"] == t0, "context-length 400 must never strip"
        fallback_lines = [ln for ln in outcomes[idx]["stderr"] if "strict-fallback" in ln]
        assert fallback_lines == []
        assert any(
            "strict-observed" in ln and "reason=context_too_large" in ln
            for ln in outcomes[idx]["stderr"]
        ), outcomes[idx]["stderr"]


@_requires_node
def test_declares_strict_text_per_tool(tmp_path):
    """路径 1b（OpenAI ``Tool 'x' declares strict`` 形态）：同样只剥被拒
    工具（strict_tool_b），strict_tool_a 保持。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _OPENAI_STRICT_TEXT_DECLARESTYLE},
        ],
    )
    t1 = outcomes[2]["strictFlags"]
    assert t1["strict_tool_b"] is False
    assert t1["strict_tool_a"] is True
    assert "tools=strict_tool_b" in outcomes[2]["stderr"][0]


@_requires_node
def test_repeat_rejection_escalates_to_remaining(tmp_path):
    """路径 3（升级收敛 + 幂等）：strict_tool_a 剥除后被再次点名 → 请求面
    仍有 strict 负载 → 整剥剩余活跃 strict 集（strict_tool_b），上报行只
    含剩余工具；已剥除工具不重复上报。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _VLLM_STRICT_TEXT},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _VLLM_STRICT_TEXT},
        ],
    )
    t1 = outcomes[2]["strictFlags"]
    assert t1["strict_tool_a"] is False and t1["strict_tool_b"] is True
    t2 = outcomes[4]["strictFlags"]
    assert t2["strict_tool_b"] is False, "escalation must strip remaining strict tools"
    second_line = outcomes[4]["stderr"]
    assert len(second_line) == 1 and "tools=strict_tool_b" in second_line[0], second_line


@_requires_node
def test_kill_switch_zero_degradation(tmp_path):
    """路径 4（kill-switch 零降级）：``PI_PROVIDER_STRICT_TOOLS=0`` 下 strict
    文本 400 零剥除、零上报（strict 从未上送，回落无意义）。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _VLLM_STRICT_TEXT},
        ],
        env_extra={"PI_PROVIDER_STRICT_TOOLS": "0"},
    )
    assert outcomes[2]["strictFlags"] == outcomes[0]["strictFlags"]
    assert outcomes[2]["stderr"] == []


@_requires_node
def test_unrelated_and_transport_failures_never_strip(tmp_path):
    """路径 5：被拒工具不在 strict 上送集（plain_tool 点名）→ 不剥除（typed
    观测 non_strict_tool_rejected）；429/500/503 走既有观测通道，注册面
    零改动。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage":
                "Invalid 'tools[2].function.parameters': does not match the JSON "
                "schema of tool 'plain_tool'"},
            {"type": "provider", "status": 429},
            {"type": "provider", "status": 500},
        ],
    )
    t1 = outcomes[2]["strictFlags"]
    assert t1 == outcomes[0]["strictFlags"], "non-strict target must not strip"
    assert any(
        "strict-observed" in ln and "reason=non_strict_tool_rejected" in ln
        for ln in outcomes[2]["stderr"]
    ), outcomes[2]["stderr"]
    for idx in (3, 4):
        assert outcomes[idx]["strictFlags"] == outcomes[0]["strictFlags"]
        assert outcomes[idx]["stderr"] == []


@_requires_node
def test_whole_strip_fallback_without_tool_name(tmp_path):
    """向后兼容路径：strict 文本命中但提取不到工具名（无名字的 index 形态）
    → 退回活跃 strict 集整剥（旧行为），上报行带 reason。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage":
                "400 - Invalid 'tools[0].function.parameters': In strict mode, "
                "additionalProperties must be false"},
        ],
    )
    t1 = outcomes[2]["strictFlags"]
    assert t1 == {"strict_tool_a": False, "strict_tool_b": False, "plain_tool": False}
    line = outcomes[2]["stderr"]
    assert len(line) == 1 and "reason=invalid_tool_schema" in line[0], line


# ── 宿主侧：stderr 行解析（新格式 + 上限可配置）+ 台账/precision 落账 ────────

def test_parse_strict_fallback_line_new_and_old_formats():
    """路径 6a：新行格式（reason= 组）、ADR-0322 旧行格式（reason 缺席 →
    invalid_tool_schema 默认）、垃圾行/越界字符拒绝。"""
    from app.services.chat.pi_rpc_client import parse_strict_fallback_line

    parsed = parse_strict_fallback_line(
        "[webgis-tools][strict-fallback] reason=invalid_tool_schema "
        "tools=buffer_analysis,clip_layer")
    assert parsed == {"tools": ["buffer_analysis", "clip_layer"],
                      "reason": "invalid_tool_schema"}
    old = parse_strict_fallback_line(
        "[webgis-tools][strict-fallback] tools=add_marker")
    assert old == {"tools": ["add_marker"], "reason": "invalid_tool_schema"}
    assert parse_strict_fallback_line(
        "\x1b[31m[webgis-tools][strict-fallback] tools=add_marker\x1b[0m"
    ) == {"tools": ["add_marker"], "reason": "invalid_tool_schema"}
    # 垃圾行/越界字符/越界 reason → None（诊断面不透传自由文本）。
    assert parse_strict_fallback_line(
        "[webgis-tools][strict-fallback] reason=BAD_REASON tools=a") is None
    assert parse_strict_fallback_line(
        "[webgis-tools][strict-fallback] tools=bad name!") is None
    assert parse_strict_fallback_line("Error: models.json error: nope") is None
    assert parse_strict_fallback_line("") is None


def test_parse_line_cap_configurable(monkeypatch):
    """路径 6b（P2-8 解耦）：默认 600 上限下超长名单整行不采信；env 调高
    上限后同一行可采信；非法 env 值回落默认。"""
    from app.services.chat.pi_rpc_client import (
        parse_strict_fallback_line,
        strict_fallback_line_cap,
    )

    names = ",".join(f"tool_{i:02d}_analysis_buffer" for i in range(40))  # ≈ 900 chars
    line = f"[webgis-tools][strict-fallback] reason=invalid_tool_schema tools={names}"
    assert strict_fallback_line_cap() == 600
    assert parse_strict_fallback_line(line) is None, "over-cap line must be refused by default"
    monkeypatch.setenv("PI_STRICT_FALLBACK_LINE_CAP", "2000")
    parsed = parse_strict_fallback_line(line)
    assert parsed is not None and len(parsed["tools"]) == 40
    monkeypatch.setenv("PI_STRICT_FALLBACK_LINE_CAP", "not-a-number")
    assert strict_fallback_line_cap() == 600
    monkeypatch.setenv("PI_STRICT_FALLBACK_LINE_CAP", "999999999")
    assert strict_fallback_line_cap() == 600, "over-bound env must fall back to default"


def test_strict_observation_parse_and_precision_stats():
    """路径 6c：[strict-observed] typed 解析（白名单外拒绝）；
    record_vendor_strict_observation → precision 分母；回落发生 → 分子；
    无数据 → precision=None（诚实 unavailable）。"""
    from app.services.chat.model_runtime.strict_compat import (
        fallback_signal_stats,
        record_vendor_strict_fallback,
        record_vendor_strict_observation,
    )
    from app.services.chat.pi_rpc_client import parse_strict_observation

    assert parse_strict_observation(
        "[webgis-tools][strict-observed] reason=context_too_large"
    ) == {"reason_code": "context_too_large"}
    assert parse_strict_observation(
        "[webgis-tools][strict-observed] reason=BAD CODE") is None
    assert parse_strict_observation("") is None

    reset_strict_compat_for_tests()
    assert fallback_signal_stats()["precision"] is None
    record_vendor_strict_observation("context_too_large")
    record_vendor_strict_observation("other")
    record_vendor_strict_observation("context_too_large")
    stats = fallback_signal_stats()
    assert stats["strict_400_total"] == 3 and stats["fallback_applied"] == 0
    assert stats["precision"] == 0.0
    record_vendor_strict_fallback("buffer_analysis")
    stats = fallback_signal_stats()
    assert stats["strict_400_total"] == 4 and stats["fallback_applied"] == 1
    assert stats["precision"] == pytest.approx(0.25)
    reset_strict_compat_for_tests()


def test_vendor_fallback_record_updates_ledger_and_decision_log(monkeypatch):
    """路径 6d：record_vendor_strict_fallback → strict_fallbacks_observed 跨
    通道计数 + decision_log 结构化事件（channel=vendor / attempt=2 /
    strict_fallback_non_strict_retry；reason 透传；写盘失败不影响主流程）。"""
    reset_strict_compat_for_tests()
    events: list = []
    from app.services.chat import decision_log

    monkeypatch.setattr(decision_log, "log_tool_decision", lambda r, **k: events.append(r))
    from app.services.chat.model_runtime.strict_compat import record_vendor_strict_fallback

    record_vendor_strict_fallback("buffer_analysis,clip_layer")
    record_vendor_strict_fallback("buffer_analysis", exhausted=True)
    record_vendor_strict_fallback("buffer_analysis", reason="context_too_large")
    assert strict_fallbacks_observed() == 3
    assert [r.tool_args["strict_fallback"]["channel"] for r in events] == ["vendor"] * 3
    assert events[0].tool_args["strict_fallback"] == {
        "tool": "buffer_analysis,clip_layer", "reason": "invalid_tool_schema",
        "attempt": 2, "outcome": "applied", "channel": "vendor",
    }
    assert events[0].recovery_action == "strict_fallback_non_strict_retry"
    assert events[1].recovery_action == "strict_fallback_exhausted"
    assert events[2].tool_args["strict_fallback"]["reason"] == "context_too_large"
    reset_strict_compat_for_tests()


@_requires_node
def test_suppressed_strict_ttl_retries_after_expiry(tmp_path):
    """#2390 M5: after TTL, before_agent_start re-registers constrainedSampling."""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},
            {"type": "message", "errorMessage": _VLLM_STRICT_TEXT},
            {"type": "sleep", "ms": 1100},
            {"type": "turn"},
        ],
        env_extra={"PI_SUPPRESSED_STRICT_TTL_MS": "1000"},
    )
    stripped = outcomes[2]["strictFlags"]
    assert stripped["strict_tool_a"] is False
    restored = outcomes[4]["strictFlags"]
    assert restored["strict_tool_a"] is True, "TTL expiry must restore strict prefer"
    assert any("strict-retry" in ln for ln in outcomes[4]["stderr"]), outcomes[4]["stderr"]
