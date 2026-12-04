"""Unit tests for PiRpcClient._read_stderr diagnostic-line elevation (v1.6.0).

vendor/packages/coding-agent/src/modes/diagnostics-stderr.ts (v1.6.0) writes
runtime diagnostics to stderr as ``Error: {message}`` / ``Warning: {message}``
after RPC-mode rebind. The host must surface those lines at WARNING (model
fallback / settings alerts) while ordinary stderr noise stays DEBUG.

Tests the pure predicate (``is_stderr_diagnostic_line``) and the reader loop
routing with a fake proc — no subprocesses.
"""
import json
import logging
from unittest.mock import MagicMock

import pytest

from app.services.chat.pi_rpc_client import (
    MODELS_JSON_CATEGORIES,
    PiRpcClient,
    PiStderrDiagnostics,
    classify_stderr_diagnostic,
    is_stderr_diagnostic_line,
)


class _FakeStderr:
    """readline() sequence yielding pre-encoded lines, then EOF (b"")."""

    def __init__(self, lines: list[str]):
        self._lines = [line.encode() + b"\n" for line in lines]

    def readline(self) -> bytes:
        if not self._lines:
            return b""
        return self._lines.pop(0)


def _make_client(tmp_path) -> PiRpcClient:
    return PiRpcClient(pi_rpc_entry=tmp_path / "rpc-entry.js")


# ── pure predicate: vendor format matching ──────────────────────────────────

@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # vendor diagnostics-stderr.ts exact output
        ("Error: model fallback engaged (anthropic -> webgis/openai)", True),
        ("Warning: unknown setting 'pi.webgisMode' in settings.json", True),
        # chalk-wrapped (FORCE_COLOR) — ANSI stripped before matching
        ("\x1b[31mError: quota exhausted\x1b[39m", True),
        ("\x1b[33mWarning: stale extension cache\x1b[39m", True),
        # indented continuation / stack lines are NOT diagnostics
        ("    at writeDiagnosticsToStderr (rpc-mode.ts:321)", False),
        # bare info lines carry no prefix in the vendor format → DEBUG
        ("listening on rpc", False),
        # node-style crash output that doesn't match the diagnostic shape
        ("throw new Error('boom')", False),
        ("", False),
    ],
)
def test_is_stderr_diagnostic_line(line, expected):
    assert is_stderr_diagnostic_line(line) is expected


# ── reader loop routing ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_read_stderr_routes_diagnostics_to_warning(tmp_path, caplog):
    """Diagnostic lines → WARNING; noise stays DEBUG; EOF exits cleanly."""
    proc = MagicMock()
    proc.stderr = _FakeStderr([
        "Error: model fallback engaged (anthropic -> webgis/openai)",
        "listening on rpc",
        "Warning: unknown setting 'pi.webgisMode'",
    ])
    client = _make_client(tmp_path)
    with caplog.at_level(logging.DEBUG, logger="app.services.chat.pi_rpc_client"):
        await client._read_stderr(proc)
    levels = {r.getMessage(): r.levelno for r in caplog.records if "PiStderr" in r.getMessage()}
    fallback_msg = next(m for m in levels if "model fallback" in m)
    noise_msg = next(m for m in levels if "listening on rpc" in m)
    settings_msg = next(m for m in levels if "unknown setting" in m)
    assert levels[fallback_msg] == logging.WARNING
    assert levels[settings_msg] == logging.WARNING
    assert levels[noise_msg] == logging.DEBUG


@pytest.mark.asyncio
async def test_read_stderr_diagnostic_payload_is_bounded(tmp_path, caplog):
    """WARNING 载荷有界（~300 字符）—— 超长诊断不给日志面塞无界负载。"""
    proc = MagicMock()
    proc.stderr = _FakeStderr(["Error: " + "D" * 1000])
    client = _make_client(tmp_path)
    with caplog.at_level(logging.WARNING, logger="app.services.chat.pi_rpc_client"):
        await client._read_stderr(proc)
    warning_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warning_msgs, "diagnostic line must surface at WARNING"
    payload = warning_msgs[0]
    # 300 上界含 ``Error: `` 前缀（7 字符）→ 293 个 D 存活
    assert "D" * 293 in payload
    assert "D" * 294 not in payload


# ── WP3（GOAL-20261128-01）：v1.7.0 models.json 诊断分类与 API typed 投影 ────
#
# 上游事实（vendor fb0fe8235）：writeDiagnosticsToStderr 把整条多行诊断交给
# 一次 console.error，stderr 按行到达 —— 首行带前缀与锚点，续行无锚点。
# 首行 = "models.json error: " + model-runtime.ts getError() 的第一个来源
# （model-config.ts load() 三种失败 / Provider "<id>": … / Availability refresh: …）。

# 六类真实首行形态：前三类经真实 rpc-entry 实测（见契约车道），后两类源码锚定。
_REAL_ANCHOR_LINES = {
    "schema_invalid": "Warning: models.json error: Invalid models.json schema:",
    "parse_error": (
        "Warning: models.json error: Failed to parse models.json: Unexpected token ':', "
        '..." "apiKey":: "TOPSECR"... is not valid JSON'
    ),
    "load_error": (
        "Warning: models.json error: Failed to load models.json: "
        "EISDIR: illegal operation on a directory, read"
    ),
    "provider_composition": 'Warning: models.json error: Provider "webgis": unsupported',
    "availability_refresh": "Warning: models.json error: Availability refresh: offline",
    "unknown": "Warning: models.json error: something no anchor covers",
}


class TestClassifyStderrDiagnostic:
    """#12523 锚点行分类（纯函数，封闭 category 词表）；无锚点行 → None。"""

    def test_category_vocabulary_is_closed_and_matches_anchor_lines(self):
        """R2-P2-1：六类真实首行 → 封闭 category 词表，逐项挂上游字面锚点。"""
        assert MODELS_JSON_CATEGORIES == (
            "schema_invalid", "parse_error", "load_error",
            "provider_composition", "availability_refresh", "unknown",
        )
        for category, line in _REAL_ANCHOR_LINES.items():
            out = classify_stderr_diagnostic(line)
            assert out is not None, line
            assert out["kind"] == "models_config_diagnostic"
            assert out["category"] == category, (category, out)
            assert out["severity"] == "warning"
            assert out["category"] in MODELS_JSON_CATEGORIES

    def test_error_prefix_is_severity_error(self):
        out = classify_stderr_diagnostic("Error: models.json error: Failed to load models.json: x")
        assert out == {
            "kind": "models_config_diagnostic", "category": "load_error",
            "severity": "error", "text": "Failed to load models.json: x",
        }

    def test_ansi_wrapped_and_bytes_input(self):
        """真实管道是二进制；chalk 包裹（FORCE_COLOR）在匹配前剥离。"""
        for line in (
            "\x1b[33mWarning: models.json error: Invalid models.json schema:\x1b[39m",
            b"Warning: models.json error: Invalid models.json schema:\n",
        ):
            out = classify_stderr_diagnostic(line)
            assert out["category"] == "schema_invalid"

    def test_bare_prefix_no_text(self):
        out = classify_stderr_diagnostic("Warning: models.json error:")
        assert out == {
            "kind": "models_config_diagnostic", "category": "unknown",
            "severity": "warning", "text": "",
        }

    def test_text_bounded_at_200_chars(self):
        out = classify_stderr_diagnostic(
            "Warning: models.json error: Failed to parse models.json: " + "x" * 500
        )
        assert out["category"] == "parse_error"
        assert len(out["text"]) == 200

    def test_multiline_input_is_not_line_anchored(self):
        """行导向：多行输入不是一行 —— 不得把续行吞进首行 text。"""
        assert classify_stderr_diagnostic("Warning: models.json error: first\nsecond") is None

    @pytest.mark.parametrize(
        "line",
        [
            # 其余 vendor 诊断：只计数，不分类（无 models.json 锚点）
            "Error: model fallback engaged (tenant-b-model -> webgis/other)",
            "Warning: unknown setting 'pi.webgisMode' in settings.json",
            "Warning: No models available.",
            # provider 观测行的权威视图在路由健康表 —— 不在此重复
            "[webgis-tools][provider-obs] status=429 retry_after=2.5",
            # 块续行（无锚点）
            "- providers.webgis.models.0.contextWindow: must be number",
            "File: /srv/x/models.json",
            # 噪声
            "listening on rpc",
            "    at writeDiagnosticsToStderr (rpc-mode.ts:321)",
            "",
            b"\x1b[31mError: quota exhausted\x1b[39m",
        ],
    )
    def test_unanchored_lines_stay_none(self, line):
        assert classify_stderr_diagnostic(line) is None

    def test_similar_but_not_exact_prefix_rejected(self):
        # 仿真前缀但缺 "models.json" 字面 —— 不得误分类。
        assert classify_stderr_diagnostic("Warning: models error: x") is None
        assert classify_stderr_diagnostic("Warning: settings.json error: x") is None
        # 锚点必须是前缀之后的 message 开头，不得出现在句中。
        assert classify_stderr_diagnostic("Warning: see models.json error: x") is None


def _record_lines(ring: PiStderrDiagnostics, lines: list[str]) -> None:
    """镜像读循环（_read_stderr）的真实入环形态：strip 后非空才 record。"""
    for line in lines:
        line = line.strip()
        if line:
            ring.record(line)


def _schema_invalid_block(detail: list[str]) -> dict:
    return {"category": "schema_invalid", "severity": "warning", "detail": detail}


class TestStderrDiagnosticsTypedProjection:
    """typed_projection()：封闭词表投影；原始行与锚点自由文本都不出进程。"""

    def test_block_with_typebox_detail_and_file_line(self):
        """上游 #12523 的真实 stderr 形状（启动时机）→ typed 块可定位。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "  - providers.webgis.models.0.contextWindow: must be number",
            "",
            "File: /srv/private/webgis/.pi/agent/models.json",
            "Warning: No models available. Use /login to log into a provider",
            "[webgis-tools] active surface (default(session_start)): 11 tools",
        ])
        assert ring.typed_projection() == {
            "window_lines": 5,
            "vendor_diagnostic_lines": 2,
            "models_config": _schema_invalid_block([
                "- providers.webgis.models.0.contextWindow: must be number",
                "File: <path>",
            ]),
        }

    @pytest.mark.parametrize("category", sorted(_REAL_ANCHOR_LINES))
    def test_every_category_projects_typed_block(self, category):
        """R2-P2-1：六类锚点行各自出 typed 块；锚点行自由文本不出面。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            _REAL_ANCHOR_LINES[category],
            "File: /srv/private/webgis/.pi/agent/models.json",
        ])
        block = ring.typed_projection()["models_config"]
        assert block["category"] == category
        assert set(block) == {"category", "severity", "detail"}
        assert block["detail"][-1] == "File: <path>"
        blob = json.dumps(ring.typed_projection(), ensure_ascii=False)
        for anchor_free_text in (
            "Invalid models.json schema", "Failed to parse models.json",
            "Failed to load models.json", "unsupported", "offline",
            "something no anchor covers",
        ):
            assert anchor_free_text not in blob, anchor_free_text

    def test_parse_error_keeps_position_token_drops_source_snippet(self):
        """R2-P3-1：Node JSON.parse 报错内嵌 ~20 字符源码片段（可带出
        models.json 字面值）—— 只投影位置 token，其余锚点文本全部丢弃。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [_REAL_ANCHOR_LINES["parse_error"]])
        assert ring.typed_projection()["models_config"] == {
            "category": "parse_error", "severity": "warning", "detail": [],
        }
        for text, token in (
            ("Failed to parse models.json: Unexpected end of JSON input (line 3 column 5)",
             "at line 3 column 5"),
            ("Failed to parse models.json: Unexpected token in JSON at position 42",
             "at position 42"),
        ):
            ring = PiStderrDiagnostics()
            ring.record("Warning: models.json error: " + text)
            assert ring.typed_projection()["models_config"]["detail"] == [token], text

    def test_load_error_keeps_errno_token_only(self):
        ring = PiStderrDiagnostics()
        _record_lines(ring, [_REAL_ANCHOR_LINES["load_error"]])
        assert ring.typed_projection()["models_config"]["detail"] == ["errno EISDIR"]
        # 无 errno 码的加载失败：不编造 token
        ring = PiStderrDiagnostics()
        ring.record("Warning: models.json error: Failed to load models.json: boom")
        assert ring.typed_projection()["models_config"]["detail"] == []

    def test_provider_composition_keeps_identifier_id_only(self):
        ring = PiStderrDiagnostics()
        ring.record('Warning: models.json error: Provider "webgis": https://x.example/v1?k=SECRET')
        assert ring.typed_projection()["models_config"]["detail"] == ["provider webgis"]
        # 非严格标识符（含空白/路径/URL 形态）→ 不出 id
        for odd in ('Provider "a b": y', 'Provider "/etc/passwd": y', 'Provider "": y'):
            ring = PiStderrDiagnostics()
            ring.record("Warning: models.json error: " + odd)
            assert ring.typed_projection()["models_config"]["detail"] == [], odd

    def test_last_anchor_wins_when_startup_and_rebind_both_report(self):
        """启动与 session rebind 各报一次（rpc-mode setRebindSession）→ 取
        最后一条；计数如实为 2（不吞掉）。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "  - providers.webgis.models.0.contextWindow: must be number",
            "[webgis-tools] active surface (default(session_start)): 11 tools",
            "Warning: models.json error: Failed to parse models.json: unexpected end",
            "File: /srv/private/webgis/.pi/agent/models.json",
        ])
        proj = ring.typed_projection()
        assert proj["vendor_diagnostic_lines"] == 2
        assert proj["models_config"] == {
            "category": "parse_error", "severity": "warning", "detail": ["File: <path>"],
        }

    def test_block_ends_at_next_diagnostic_or_noise(self):
        """锚点后紧跟扩展噪声/下一条诊断 → 不进 detail。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "[webgis-tools] setActiveTools failed (boom)",
            "- providers.webgis.models.0.id: must be string",
            "Warning: No models available.",
        ])
        proj = ring.typed_projection()
        assert proj["models_config"]["detail"] == []
        assert proj["vendor_diagnostic_lines"] == 2

    def test_foreign_dash_and_file_lines_do_not_enter_block(self):
        """R2-P3-3：续行按形态校验，不是按"- "/"File: "前缀放行。
        - 非 schema_invalid 块不接纳 typebox 形态的条目，外来 `- ` 行终止块
          （其后的 File 行也随之不进块）；
        - File 行只出常量 —— 路径文本（哪怕不是本诊断的文件）不出面。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Failed to load models.json: EACCES: permission denied",
            "- FOREIGN list item from some other stderr writer",
            "File: /srv/private/other/session-A.txt",
        ])
        assert ring.typed_projection()["models_config"]["detail"] == ["errno EACCES"]
        # 单 token 路径 + ": " 的条目形态才会被 schema_invalid 块接纳（有界、净化）
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "  - spaced path item: looks like a list but is not typebox",
            "- providers.webgis.models.0.id: must be string",
        ])
        assert ring.typed_projection()["models_config"]["detail"] == []

    def test_file_line_projects_constant_only(self):
        ring = PiStderrDiagnostics()
        ring.record("Warning: models.json error: Invalid models.json schema:")
        ring.record("File: relative/other/session-B.txt")  # 未被路径脱敏命中的形态
        assert ring.typed_projection()["models_config"]["detail"] == ["File: <path>"]

    def test_typebox_item_messages_are_redacted(self):
        """typebox 条目的 message 经 URL 替换与权威秘密形态净化后出面；
        条目里的绝对路径在入环时已被 redact_paths。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "  - providers.webgis.models.0.baseUrl: must match https://private.example/v1?sig=abcdef123456",
            "  - providers.webgis.api: expected ghp_abcdefgh1234567890",
            "  - providers.webgis.auth: must be a file under /home/kevin/secret/keys.json",
        ])
        detail = ring.typed_projection()["models_config"]["detail"]
        blob = "\n".join(detail)
        assert "private.example" not in blob and "sig=" not in blob
        assert "<url>" in blob
        assert "ghp_abcdefgh1234567890" not in blob and "[REDACTED]" in blob
        assert "/home/kevin" not in blob and "<path>" in blob
        assert detail[0] == "- providers.webgis.models.0.baseUrl: must match <url>"

    def test_detail_bounded_at_8_lines(self):
        ring = PiStderrDiagnostics()
        _record_lines(
            ring,
            ["Warning: models.json error: Invalid models.json schema:"]
            + [f"  - providers.webgis.models.{i}.id: must be string" for i in range(12)],
        )
        block = ring.typed_projection()["models_config"]
        assert len(block["detail"]) == PiStderrDiagnostics.MODELS_CONFIG_MAX_DETAIL == 8
        assert block["detail_truncated"] is True
        assert block["detail"][0] == "- providers.webgis.models.0.id: must be string"
        assert block["detail"][7] == "- providers.webgis.models.7.id: must be string"

    def test_no_models_config_when_ring_has_only_other_lines(self):
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "[webgis-tools][provider-obs] status=503 retry_after=-",
            "Error: model fallback engaged (a -> b)",
        ])
        assert ring.typed_projection() == {
            "window_lines": 2, "vendor_diagnostic_lines": 1,
        }

    def test_empty_ring(self):
        assert PiStderrDiagnostics().typed_projection() == {
            "window_lines": 0, "vendor_diagnostic_lines": 0,
        }

    def test_force_color_lines_are_unwrapped(self):
        """R2-P3-2：FORCE_COLOR 下 chalk 逐行包裹，空行变成纯 ANSI 行 ——
        剥离后照常解析；纯 ANSI 行不计入 window_lines；投影里无转义码。"""
        ring = PiStderrDiagnostics()
        for raw in (
            "\x1b[33mWarning: models.json error: Invalid models.json schema:\x1b[39m",
            "\x1b[33m  - providers.webgis.models.0.contextWindow: must be number\x1b[39m",
            "\x1b[33m\x1b[39m",  # 被 chalk 包裹的空行
            "\x1b[33mFile: /srv/private/webgis/.pi/agent/models.json\x1b[39m",
        ):
            ring.record(raw.strip())
        proj = ring.typed_projection()
        assert proj["window_lines"] == 3
        assert proj["models_config"] == _schema_invalid_block([
            "- providers.webgis.models.0.contextWindow: must be number",
            "File: <path>",
        ])
        assert "\x1b" not in json.dumps(proj)

    def test_raw_lines_never_leave_process(self):
        """R1-P1-1：环是 worker 进程级累计状态（池默认 1，所有会话共用）。
        他会话 turn 留下的 provider 观测行、模型回退行、扩展文本不得出现在
        投影的任何值里（状态码、模型 id 也不行）—— 只留计数与 typed 配置块；
        原始环仍完整留在进程内供停机日志使用。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "[webgis-tools][provider-obs] status=401 retry_after=-",
            "Error: model fallback engaged (tenant-b-gpt -> webgis/tenant-b-other)",
            "[webgis-tools] setActiveTools failed (FOREIGN_RAW_MARKER)",
            "Warning: models.json error: Invalid models.json schema:",
            "  - providers.webgis.models.0.contextWindow: must be number",
        ])
        proj = ring.typed_projection()
        blob = json.dumps(proj, ensure_ascii=False)
        for marker in (
            "status=401", "provider-obs", "tenant-b-gpt", "tenant-b-other",
            "FOREIGN_RAW_MARKER", "setActiveTools",
        ):
            assert marker not in blob, marker
        assert proj == {
            "window_lines": 5,
            "vendor_diagnostic_lines": 2,  # 模型回退行 + models.json 锚点行
            "models_config": _schema_invalid_block([
                "- providers.webgis.models.0.contextWindow: must be number",
            ]),
        }
        recent = ring.snapshot()["recent"]
        assert any("status=401" in line for line in recent)
        assert any("FOREIGN_RAW_MARKER" in line for line in recent)

    def test_snapshot_keeps_raw_ring_for_stop_log(self):
        """snapshot()（进程内停机对账）语义不变：原始（脱敏）行仍在、无 typed 键。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, ["Warning: models.json error: Invalid models.json schema:"])
        snap = ring.snapshot()
        assert set(snap) == {"total_lines", "recent"}
        assert snap["total_lines"] == 1
