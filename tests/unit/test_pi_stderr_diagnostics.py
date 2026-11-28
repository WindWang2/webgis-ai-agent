"""Unit tests for PiRpcClient._read_stderr diagnostic-line elevation (v1.6.0).

vendor/packages/coding-agent/src/modes/diagnostics-stderr.ts (v1.6.0) writes
runtime diagnostics to stderr as ``Error: {message}`` / ``Warning: {message}``
after RPC-mode rebind. The host must surface those lines at WARNING (model
fallback / settings alerts) while ordinary stderr noise stays DEBUG.

Tests the pure predicate (``is_stderr_diagnostic_line``) and the reader loop
routing with a fake proc — no subprocesses.
"""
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


# ── WP3（GOAL-20261128-01）：v1.7.0 models.json 诊断 typed 分类 ──────────────

class TestClassifyStderrDiagnostic:
    """#12523 锚点行分类（封闭词表）；无锚点行 → None，不发明子类。"""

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
        assert out is not None
        assert out["severity"] == "error"
        assert out["message"] == "bad json"

    def test_models_json_ansi_wrapped(self):
        out = classify_stderr_diagnostic(
            "\x1b[33mWarning: models.json error: contextWindow must be a number\x1b[39m"
        )
        assert out is not None
        assert out["kind"] == "models_config_invalid"
        assert out["message"] == "contextWindow must be a number"

    def test_models_json_bare_prefix_no_message(self):
        out = classify_stderr_diagnostic("Warning: models.json error:")
        assert out == {"kind": "models_config_invalid", "severity": "warning", "message": ""}

    def test_message_bounded_at_200_chars(self):
        out = classify_stderr_diagnostic("Warning: models.json error: " + "x" * 500)
        assert out is not None
        assert len(out["message"]) == 200

    def test_provider_status_line_maps_to_provider_status(self):
        out = classify_stderr_diagnostic(
            "[webgis-tools][provider-obs] status=429 retry_after=2.5"
        )
        assert out == {
            "kind": "provider_status", "severity": "info",
            "status": 429, "retry_after": 2.5,
        }

    @pytest.mark.parametrize(
        "line",
        [
            "Error: model fallback engaged (anthropic -> webgis/openai)",
            "Warning: unknown setting 'pi.webgisMode' in settings.json",
            "listening on rpc",
            "    at writeDiagnosticsToStderr (rpc-mode.ts:321)",
            "",
            b"\x1b[31mError: quota exhausted\x1b[39m",
        ],
    )
    def test_unanchored_lines_stay_none(self, line):
        """通用 vendor 诊断/噪声不进 typed 词表（诚实未知，走原始环）。"""
        assert classify_stderr_diagnostic(line) is None

    def test_similar_but_not_exact_prefix_rejected(self):
        # 仿真前缀但缺 "models.json" 字面 —— 不得误分类。
        assert classify_stderr_diagnostic("Warning: models error: x") is None
        assert classify_stderr_diagnostic("Warning: settings.json error: x") is None


class TestStderrDiagnosticsSnapshotBuckets:
    """snapshot() typed 分桶：存储行已脱敏，分类从中派生（无第二状态）。"""

    def test_buckets_count_and_last_message(self):
        ring = PiStderrDiagnostics()
        ring.record("Warning: models.json error: Invalid models.json schema:")
        ring.record("  - providers.webgis.models[0].contextWindow: expected number")
        ring.record("Warning: models.json error: second failure")
        ring.record("[webgis-tools][provider-obs] status=503 retry_after=-")
        ring.record("listening on rpc")
        snap = ring.snapshot()
        assert snap["total_lines"] == 5
        assert snap["kinds"] == {
            "models_config_invalid": 2,
            "provider_status": 1,
        }
        assert snap["models_config"]["severity"] == "warning"
        assert snap["models_config"]["message"] == "second failure"
        # 原始环保持完整（续行也在，供运维定位）。
        assert any("contextWindow" in line for line in snap["recent"])

    def test_unclassified_only_ring_has_no_buckets(self):
        ring = PiStderrDiagnostics()
        ring.record("Error: model fallback engaged")
        snap = ring.snapshot()
        assert "kinds" not in snap and "models_config" not in snap
        assert snap["total_lines"] == 1

    def test_snapshot_projection_is_path_redacted(self):
        """存储行经 redact_paths —— typed 投影不泄露内部绝对路径。"""
        ring = PiStderrDiagnostics()
        ring.record(
            "Warning: models.json error: schema failed File: /home/kevin/secret/models.json"
        )
        snap = ring.snapshot()
        assert "/home/kevin" not in snap["models_config"]["message"]
        assert all("/home/kevin" not in line for line in snap["recent"])
