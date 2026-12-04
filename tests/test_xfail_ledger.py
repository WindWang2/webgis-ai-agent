"""xfail 台账棘轮（scripts/xfail_ledger.py）的回归测试（P1 2026-12-03）。

钉三件事：
1. 台账与 tests/ 重扫逐行一致（``--check`` 退出码 0）—— 新增 xfail 不登记即红；
2. 台账条目数 == 实际扫描数（防手改台账造成假棘轮）；
3. 台账里不允许缺 strict / 缺 reason 的条目（台账机制按 pytest 语义缺省记
   False；本仓政策：新标必须显式 strict=True，strict=False 必须写摘标条件）。

纯标准库 + tmp_path 样本，不触碰真实台账，``--no-cov`` 友好。
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import xfail_ledger as ledger  # noqa: E402


def test_ledger_matches_rescan() -> None:
    """台账文件 == 重扫渲染结果（--check 的进程内等价，逐字节）。"""
    entries = ledger.scan_tests()
    assert entries, "扫描面出现 0 条 xfail —— 棘轮失去意义，请核查扫描器"
    rendered = ledger.render_ledger(entries)
    assert ledger.LEDGER_PATH.exists(), "台账缺失，先跑 python scripts/xfail_ledger.py"
    assert ledger.LEDGER_PATH.read_text(encoding="utf-8") == rendered


def test_ledger_entry_count_equals_scan(tmp_path, monkeypatch, capsys) -> None:
    """`--check` 退出码 0，且台账条目数 = 扫描到的 xfail 数。"""
    entries = ledger.scan_tests()
    listed = sum(
        1 for ln in ledger.LEDGER_PATH.read_text(encoding="utf-8").splitlines()
        if ln.startswith("| `tests/"))
    assert listed == len(entries), f"台账 {listed} 条 vs 扫描 {len(entries)} 条"

    # CLI 形态再钉一遍（CI 同款调用）
    target = tmp_path / "XFAIL_LEDGER.md"
    target.write_text(ledger.render_ledger(entries), encoding="utf-8")
    monkeypatch.setattr(ledger, "LEDGER_PATH", target)
    assert ledger.main(["--check"]) == 0
    assert f"OK: xfail 台账一致（{len(entries)} 条）" in capsys.readouterr().out


def test_ratchet_rejects_untracked_addition(tmp_path, monkeypatch, capsys) -> None:
    """新增 xfail 而不重生成台账 → --check 退出码 1（只减不增棘轮）。"""
    entries = ledger.scan_tests()
    target = tmp_path / "XFAIL_LEDGER.md"
    target.write_text(ledger.render_ledger(entries), encoding="utf-8")
    # 模拟"有人新增了一条 xfail 但没登记"：台账少一条 → 重扫渲染不一致
    stale = ledger.render_ledger(entries[:-1])
    target.write_text(stale, encoding="utf-8")
    monkeypatch.setattr(ledger, "LEDGER_PATH", target)
    assert ledger.main(["--check"]) == 1
    assert "台账与扫描不一致" in capsys.readouterr().err


def test_every_entry_has_strict_and_reason() -> None:
    """不允许缺 strict/缺 reason；strict=False 的条目必须写摘标条件。"""
    for entry in ledger.scan_tests():
        assert entry.strict in ("True", "False"), f"{entry.file}:{entry.line}"
        assert entry.reason != "(missing)", (
            f"{entry.file}:{entry.line} 缺 reason —— 台账口径禁止裸 xfail")
        if entry.strict == "False":
            assert "摘标条件" in entry.reason, (
                f"{entry.file}:{entry.line} strict=False 未写摘标条件")


def test_p5_owned_file_is_labelled() -> None:
    """tests/unit/test_pi_native_surface.py 的条目必须标注 P5（文件归 P5）。"""
    for entry in ledger.scan_tests():
        if entry.file == "tests/unit/test_pi_native_surface.py":
            assert entry.owner.startswith("P5"), entry


def test_bare_xfail_decorator_is_caught(tmp_path) -> None:
    """裸装饰器 ``@pytest.mark.xfail``（无括号）必须被扫描器捕获 ——
    对抗 review P2-1：裸形态漏报会让棘轮静默失明。"""
    sample = tmp_path / "test_bare.py"
    sample.write_text(
        "import pytest\n\n"
        "@pytest.mark.xfail\ndef test_bare():\n"
        "    assert False\n",
        encoding="utf-8")
    entries = ledger._scan_file(sample)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.test == "test_bare"
    assert entry.strict == "False"
    assert entry.reason == "(missing)"


def test_alias_form_is_disclosed_boundary(tmp_path) -> None:
    """别名形态（import pytest as _pytest）是披露的扫描边界（docstring）：
    本测试钉住『当前不被捕获』——若未来扫描器支持别名，此测试红即提示
    同步更新 docstring 边界声明。"""
    sample = tmp_path / "test_alias.py"
    sample.write_text(
        "import pytest as _pytest\n\n"
        "@_pytest.mark.xfail(reason='alias', strict=True)\n"
        "def test_alias():\n"
        "    assert False\n",
        encoding="utf-8")
    assert ledger._scan_file(sample) == []
