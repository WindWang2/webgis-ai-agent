"""Pi 上游哨兵解析语义（ADR-0355 WP6）。"""
from __future__ import annotations

from pathlib import Path

from scripts import pi_upstream_sentinel as sentinel


def test_main_resolves_origin_main_before_stale_local_branch(monkeypatch):
    """`--to main` 是**上游**主干：本地陈旧 main 不得抢先解析。"""
    calls: list[str] = []

    def fake_run(cmd, *, cwd, env=None, timeout=120.0):
        refspec = cmd[-1]
        calls.append(refspec)
        if refspec.startswith("origin/main"):
            return 0, "c7b378863ce470e8224c479f6f8eb3f8df391dc1\n", "", 0.0
        if refspec.startswith("main"):
            return 0, "ab8c4924274829eadad7d0187ba53a4b66b47bac\n", "", 0.0
        return 1, "", "unknown", 0.0

    monkeypatch.setattr(sentinel, "_run", fake_run)
    assert sentinel._resolve_rev(Path("/tmp/vendor-pi"), "main") == (
        "c7b378863ce470e8224c479f6f8eb3f8df391dc1")
    assert calls[0].startswith("origin/main")


def test_release_ref_keeps_exact_local_tag_precedence(monkeypatch):
    """正式版本锚点不因 main 修复而改变：本地 tag/release ref 仍优先。"""
    def fake_run(cmd, *, cwd, env=None, timeout=120.0):
        refspec = cmd[-1]
        if refspec.startswith("origin/v1.10.0"):
            return 0, "c7b378863ce470e8224c479f6f8eb3f8df391dc1\n", "", 0.0
        if refspec.startswith("v1.10.0"):
            return 0, "23b38e60d3506a7fefc2b31db65e680f4d7a8350\n", "", 0.0
        return 1, "", "unknown", 0.0

    monkeypatch.setattr(sentinel, "_run", fake_run)
    assert sentinel._resolve_rev(Path("/tmp/vendor-pi"), "v1.10.0") == (
        "23b38e60d3506a7fefc2b31db65e680f4d7a8350")
