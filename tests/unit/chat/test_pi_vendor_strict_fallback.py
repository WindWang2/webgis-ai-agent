"""vendor 通道 strict 400 单次回落（GOAL-20261206-P5 WP1，ADR-0332）。

锁四条路径：

1. **扩展行为（node 子进程，真实 index.mjs）**：活跃 strict 工具收到上游
   400 → 一次性整剥（重注册无 constrainedSampling）→ stderr 上报行；同
   turn 第二个 400 不再回落（一次性闸）；新 turn 复位后可对余量再回落。
2. **kill-switch**：``PI_PROVIDER_STRICT_TOOLS=0`` 下 400 零回落（strict
   从未上送，回落无意义）。
3. **非 400 不回落**：429/500 走既有观测/健康通道，注册面不动。
4. **宿主侧落账**：``parse_strict_fallback_line`` 词表解析 + 垃圾行拒绝；
   ``record_vendor_strict_fallback`` → 进程台账计数 + decision_log 结构化
   事件（tool/reason/attempt=2/channel=vendor，recovery_action=
   strict_fallback_non_strict_retry）。

语义边界（ADR-0332）：扩展只对 400 整剥活跃 strict 集（AfterProviderResponse
事件无 body/tool 名 —— per-tool 归因不可行，与 direct 通道 P1-1「整剥是
唯一单次可靠回落语义」裁定一致）；进程内即焚；宿主绝不重发 turn（prompt
命令在 bridge，引入宿主重试会破坏 attempt 链记账）。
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


def _extension_harness(tmp_path: Path, *, manifest: dict | None = None) -> str:
    """node harness：扩展目录整拷贝 + 受控 manifest 覆写，捕获
    on/registerTool/stderr。

    data-URI 方案不可行（扩展有 ``./usage_recorder.mjs`` 相对 import，
    ERR_UNSUPPORTED_RESOLVE_REQUEST）—— 整目录拷到 tmp 后覆写 manifest，
    file:// 直载副本（相对 import 在副本目录内解析）。返回可导入 URI。
    manifest 可注入合成名单（默认合成名单；名单只决定 opt-in 集合，行为
    断言与仓库 manifest 大小解耦）。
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
        if (ev.type === "turn") {{ await handlers.before_agent_start({{ systemPrompt: "", prompt: "" }}); }}
        else if (ev.type === "provider") {{ await handlers.after_provider_response({{ status: ev.status, headers: {{}} }}); }}
        outcomes.push({{
          strictFlags: Object.fromEntries(registrations
            .filter((r) => r.name !== "webgis_execute")
            .map((r) => [r.name, Boolean(r.constrainedSampling)])),
          stderr: stderrLines.splice(0).filter((l) => l.includes("strict-fallback")),
        }});
      }}
      process.stdout.write(JSON.stringify(outcomes));
    '''


def _run_harness(tmp_path: Path, events: list[dict], *, env_extra: dict | None = None,
                 active: list[str] | None = None) -> list[dict]:
    script = _extension_harness(tmp_path)
    env = {
        **{k: v for k, v in __import__("os").environ.items()
           if k != "PI_PROVIDER_STRICT_TOOLS"},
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
def test_strict_400_single_fallback_then_success(tmp_path):
    """路径 1（验收 Oracle：strict 400 → 单次回落 → 成功）：首个 400 → 活跃
    strict 工具一次性剥除 constrainedSampling（重注册替换）+ stderr 上报行；
    同 turn 第二个 400 不再回落（一次性闸 = 第二次失败走既有降级路径）。"""
    outcomes = _run_harness(
        tmp_path,
        [
            {"type": "turn"},
            {"type": "provider", "status": 400},   # 首试 strict 400 → 回落
            {"type": "provider", "status": 400},   # 重试仍 400 → 不二次回落
            {"type": "turn"},                       # 新 turn 复位
            {"type": "provider", "status": 400},   # 无余量（已全部剥除）→ 无回落
        ],
    )
    t0 = outcomes[0]["strictFlags"]   # 注册面初态：strict_upload 工具带旗标
    assert t0 == {"strict_tool_a": True, "strict_tool_b": True, "plain_tool": False}
    t1 = outcomes[1]["strictFlags"]   # 回落后：活跃 strict 工具全部剥除
    assert t1 == {"strict_tool_a": False, "strict_tool_b": False, "plain_tool": False}
    reported = outcomes[1]["stderr"]
    assert len(reported) == 1 and "tools=strict_tool_a,strict_tool_b" in reported[0], reported
    t2 = outcomes[2]["strictFlags"]   # 同 turn 第二个 400：无二次回落、无重复上报
    assert t2 == t1 and outcomes[2]["stderr"] == []
    t3 = outcomes[3]["strictFlags"]   # 新 turn + 无余量：保持剥除态（进程内即焚）
    assert t3 == t1 and outcomes[3]["stderr"] == []


@_requires_node
def test_fallback_per_turn_reset_and_kill_switch(tmp_path):
    """路径 2：kill-switch（``PI_PROVIDER_STRICT_TOOLS=0``）下 400 零回落
    （无 strict 上送 → 回落无意义）；新 turn 复位后新活跃 strict 工具可再
    进入一次回落（对照组）。"""
    off = _run_harness(tmp_path, [{"type": "turn"}, {"type": "provider", "status": 400}],
                       env_extra={"PI_PROVIDER_STRICT_TOOLS": "0"})
    assert off[1]["strictFlags"]["strict_tool_a"] is True, "kill-switch must not strip flags"
    assert off[1]["stderr"] == []

    on = _run_harness(tmp_path, [{"type": "turn"}, {"type": "provider", "status": 400}],
                      active=["strict_tool_a"])  # 只活跃一个 → 只剥一个
    assert on[0]["strictFlags"]["strict_tool_a"] is True
    assert on[1]["strictFlags"]["strict_tool_a"] is False
    assert on[1]["strictFlags"]["strict_tool_b"] is True, "inactive tool must stay strict"
    assert "tools=strict_tool_a" in on[1]["stderr"][0]


@_requires_node
def test_non_400_never_engages_fallback(tmp_path):
    """路径 3：429/500/503 走既有 provider-obs 观测与 auto_retry 分类/健康
    表通道 —— 注册面零改动（strict 旗标保持）。"""
    outcomes = _run_harness(
        tmp_path,
        [{"type": "turn"}, {"type": "provider", "status": 429},
         {"type": "provider", "status": 500}, {"type": "provider", "status": 503}],
    )
    for outcome in outcomes[1:]:
        assert outcome["strictFlags"] == outcomes[0]["strictFlags"]
        assert outcome["stderr"] == []


# ── 宿主侧：stderr 行解析 + 台账/decision_log 落账 ──────────────────────────

def test_parse_strict_fallback_line_wordlist():
    from app.services.chat.pi_rpc_client import parse_strict_fallback_line

    assert parse_strict_fallback_line(
        "[webgis-tools][strict-fallback] tools=buffer_analysis,clip_layer") == [
            "buffer_analysis", "clip_layer"]
    assert parse_strict_fallback_line(
        "\x1b[31m[webgis-tools][strict-fallback] tools=add_marker\x1b[0m") == ["add_marker"]
    # 垃圾行/越界字符 → None（诊断面不透传自由文本）。
    assert parse_strict_fallback_line("[webgis-tools][strict-fallback] tools=bad name!") is None
    assert parse_strict_fallback_line("Error: models.json error: nope") is None
    assert parse_strict_fallback_line("") is None


def test_vendor_fallback_record_updates_ledger_and_decision_log(monkeypatch):
    """路径 4：record_vendor_strict_fallback → strict_fallbacks_observed 跨
    通道计数 + decision_log 结构化事件（channel=vendor / attempt=2 /
    strict_fallback_non_strict_retry；写盘失败不影响主流程）。"""
    reset_strict_compat_for_tests()
    events: list = []
    from app.services.chat import decision_log

    monkeypatch.setattr(decision_log, "log_tool_decision", lambda r, **k: events.append(r))
    from app.services.chat.model_runtime.strict_compat import record_vendor_strict_fallback

    record_vendor_strict_fallback("buffer_analysis,clip_layer")
    record_vendor_strict_fallback("buffer_analysis", exhausted=True)
    assert strict_fallbacks_observed() == 2
    assert [r.tool_args["strict_fallback"]["channel"] for r in events] == ["vendor", "vendor"]
    assert events[0].tool_args["strict_fallback"] == {
        "tool": "buffer_analysis,clip_layer", "reason": "invalid_tool_schema",
        "attempt": 2, "outcome": "applied", "channel": "vendor",
    }
    assert events[0].recovery_action == "strict_fallback_non_strict_retry"
    assert events[1].recovery_action == "strict_fallback_exhausted"
    reset_strict_compat_for_tests()
