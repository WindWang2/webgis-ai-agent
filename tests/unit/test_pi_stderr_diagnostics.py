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


class TestClassifyStderrDiagnostic:
    """#12523 锚点行分类（纯函数）；无锚点行 → None，不发明子类。"""

    def test_models_json_warning_line(self):
        out = classify_stderr_diagnostic(
            "Warning: models.json error: Invalid models.json schema:"
        )
        assert out == {
            "kind": "models_config_invalid",
            "severity": "warning",
            "message": "Invalid models.json schema:",
        }

    def test_models_json_error_line_is_severity_error(self):
        out = classify_stderr_diagnostic("Error: models.json error: bad json")
        assert out == {
            "kind": "models_config_invalid", "severity": "error", "message": "bad json",
        }

    def test_models_json_ansi_wrapped(self):
        out = classify_stderr_diagnostic(
            "\x1b[33mWarning: models.json error: contextWindow must be a number\x1b[39m"
        )
        assert out is not None
        assert out["kind"] == "models_config_invalid"
        assert out["message"] == "contextWindow must be a number"

    def test_models_json_bytes_input(self):
        """真实管道是二进制 —— bytes 形态同样命中。"""
        out = classify_stderr_diagnostic(b"Warning: models.json error: from bytes\n")
        assert out == {
            "kind": "models_config_invalid", "severity": "warning", "message": "from bytes",
        }

    def test_models_json_bare_prefix_no_message(self):
        out = classify_stderr_diagnostic("Warning: models.json error:")
        assert out == {"kind": "models_config_invalid", "severity": "warning", "message": ""}

    def test_message_bounded_at_200_chars(self):
        out = classify_stderr_diagnostic("Warning: models.json error: " + "x" * 500)
        assert out is not None
        assert len(out["message"]) == 200

    def test_multiline_input_is_not_line_anchored(self):
        """行导向：多行输入不是一行 —— 不得把续行吞进首行 message。"""
        assert classify_stderr_diagnostic("Warning: models.json error: first\nsecond") is None

    @pytest.mark.parametrize(
        "line",
        [
            # 其余 vendor 诊断：只计数，不分类（无上游锚点）
            "Error: model fallback engaged (tenant-b-model -> webgis/other)",
            "Warning: unknown setting 'pi.webgisMode' in settings.json",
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


class TestStderrDiagnosticsTypedProjection:
    """typed_projection()：从已脱敏存储行派生的封闭词表投影；原始行不出进程。"""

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
            "models_config": {
                "severity": "warning",
                "message": "Invalid models.json schema:",
                "detail": [
                    "- providers.webgis.models.0.contextWindow: must be number",
                    "File: <path>",
                ],
            },
        }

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
        assert proj["models_config"]["message"] == (
            "Failed to parse models.json: unexpected end"
        )
        assert proj["models_config"]["detail"] == ["File: <path>"]

    def test_block_ends_at_next_diagnostic_or_noise(self):
        """锚点后紧跟扩展噪声/下一条诊断 → 不进 detail（不把任意 stderr
        洗进 models.json 块）；噪声之后的 `- ` 行也不算续行。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: Invalid models.json schema:",
            "[webgis-tools] setActiveTools failed (boom)",
            "- not part of the diagnostic",
            "Warning: No models available.",
        ])
        proj = ring.typed_projection()
        assert proj["models_config"]["detail"] == []
        assert proj["vendor_diagnostic_lines"] == 2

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

    def test_raw_lines_never_leave_process(self):
        """R1-P1-1：环是 worker 进程级累计状态（池默认 1，所有会话共用）。
        他会话 turn 留下的 provider 观测行、模型回退行、扩展文本不得出现在
        投影的任何文本值里（状态码、模型 id 也不行）—— 只留计数与 typed
        配置块；原始环仍完整留在进程内供停机日志使用。"""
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
            "models_config": {
                "severity": "warning",
                "message": "Invalid models.json schema:",
                "detail": ["- providers.webgis.models.0.contextWindow: must be number"],
            },
        }
        recent = ring.snapshot()["recent"]
        assert any("status=401" in line for line in recent)
        assert any("FOREIGN_RAW_MARKER" in line for line in recent)

    def test_projection_redacts_private_urls(self):
        """私有 baseUrl 与其查询串不出投影（入环 sanitize 之后仍残留的
        URL 形态在出投影前整体替换）。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: baseUrl https://private.example/v1?sig=abcdef123456 rejected",
        ])
        message = ring.typed_projection()["models_config"]["message"]
        assert "private.example" not in message
        assert "sig=" not in message
        assert "<url>" in message

    def test_projection_applies_authoritative_secret_scrub(self):
        """仓内唯一权威的秘密形态净化（app/lib/redaction）作为末道防线：
        入环 sanitize 不认识的形态（GitHub token）在出投影前被剥离。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: auth failed for ghp_abcdefgh1234567890",
        ])
        message = ring.typed_projection()["models_config"]["message"]
        assert "ghp_abcdefgh1234567890" not in message
        assert "[REDACTED]" in message

    def test_projection_is_path_redacted(self):
        """存储行经 redact_paths —— typed 投影不泄露内部绝对路径。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, [
            "Warning: models.json error: schema failed File: /home/kevin/secret/models.json",
            "File: C:\\Users\\ops\\webgis\\.pi\\agent\\models.json",
        ])
        block = ring.typed_projection()["models_config"]
        assert "/home/kevin" not in block["message"]
        assert "<path>" in block["message"]
        assert "C:\\Users" not in block["detail"][0]

    def test_snapshot_keeps_raw_ring_for_stop_log(self):
        """snapshot()（进程内停机对账）语义不变：原始（脱敏）行仍在、无 typed 键。"""
        ring = PiStderrDiagnostics()
        _record_lines(ring, ["Warning: models.json error: Invalid models.json schema:"])
        snap = ring.snapshot()
        assert set(snap) == {"total_lines", "recent"}
        assert snap["total_lines"] == 1
