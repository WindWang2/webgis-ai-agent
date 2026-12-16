"""import 边界门禁测试（ADR-0216，issues #1541/#1542 防回归）。

三层断言：
1. 真实仓树 PASS —— gate 对当前 app/ 无违规（本文件同时是 ci-local.sh
   contract tier 成员，构成"一条命令"本地门禁）。
2. 负向 fixture —— tmp 树构造 core→services / contracts→services /
   lib/cartography→services / 函数级懒导入违规，gate 必须逐条 FAIL；
   #1678 起另覆盖 tools→api / services→api / agent_pi_bridge→api 回潮边。
3. 豁免语义 —— TYPE_CHECKING 守护 import 与 ``# h01:allow`` 行内注释
   被正确豁免；``h01:allow`` 只许出现在下方 ``REGISTERED_H01_ALLOWS``
   登记清单内（文件 + 次数全等；防逃生口滥用）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
GATE = REPO_ROOT / "scripts" / "check_import_boundaries.py"


def _run_gate(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GATE), str(root)],
        capture_output=True,
        text=True,
        timeout=120,
    )


def _make_pkg(root: Path, dotted: str, init: str = '"""pkg"""\n') -> Path:
    pkg_dir = root.joinpath(*dotted.split("."))
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(init, encoding="utf-8")
    return pkg_dir


# ── 1. 真实仓树 ──────────────────────────────────────────────────────────────


def test_real_tree_has_no_boundary_violations():
    result = _run_gate(REPO_ROOT)
    assert result.returncode == 0, (
        f"import 边界违规（ADR-0216）:\n{result.stderr}"
    )
    assert "[import-boundaries] OK" in result.stdout


ALLOW_MARK = "h01:allow"

#: 已登记的 ``# h01:allow`` 逃生口：仓内相对路径 → 该文件内标记出现次数。
#: 门文档程序（ADR-0216 D3）：用了必须在 PR 说明并同步此清单；清单外的
#: 任何使用即红。下沉共享形状/改上层注入后应回推清零。
REGISTERED_H01_ALLOWS = {
    # P5 9488259cd（ADR-0337 portable session）：doctor 探针函数级惰性
    # introspect 路由表 path 在场性（零写副作用）。路由表是 api 层事实，
    # 改上层注入需调整调用契约 —— 按 ADR-0216 D3 登记逃生口，待模块所有者
    # 裁决（GOAL-20261212-P2 跨波同步请求，可 revert 单 hunk）。
    "app/services/chat/portable_session.py": 1,
}


def test_allow_escape_hatch_closed_to_registered_uses():
    """``# h01:allow`` 逃生口只许出现在登记清单内（文件 + 次数全等）——
    用了必须在 PR 说明并同步 ``REGISTERED_H01_ALLOWS``；清单外的使用、
    登记后消失或次数漂移即红。"""
    hits = {
        p.relative_to(REPO_ROOT).as_posix(): p.read_text(encoding="utf-8").count(ALLOW_MARK)
        for p in sorted((REPO_ROOT / "app").rglob("*.py"))
        if ALLOW_MARK in p.read_text(encoding="utf-8")
    }
    assert hits == REGISTERED_H01_ALLOWS, (
        "h01:allow 逃生口登记不一致: "
        f"未登记/新增 {sorted(set(hits) - set(REGISTERED_H01_ALLOWS))}；"
        f"已登记但消失 {sorted(set(REGISTERED_H01_ALLOWS) - set(hits))}；"
        f"实际 {hits}"
    )


def test_registered_escape_hatch_is_load_bearing():
    """登记的逃生口必须真在其位：把登记文件的标记摘掉后，gate 必须对该
    import 报违规（防止标记被挪去沉默无关代码、或原违规已被别的改动消除
    而登记成为僵尸豁免）。"""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel in REGISTERED_H01_ALLOWS:
            src = REPO_ROOT / rel
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            # 只保留登记文件里带标记的行（去标记、去缩进——函数级惰性 import
            # 单独成文件需在模块顶层才是合法语法）—— gate 按路径归属判定
            # 受治理层，不需要包结构；其余语句不参与扫描。
            lines = src.read_text(encoding="utf-8").splitlines()
            kept = [
                line.replace(ALLOW_MARK, "").strip()
                for line in lines if ALLOW_MARK in line
            ]
            assert kept, f"{rel}: 登记文件内找不到带标记的行"
            dst.write_text("\n".join(kept) + "\n", encoding="utf-8")
        result = _run_gate(root)
        assert result.returncode == 1, (
            f"摘除 h01:allow 标记后 gate 仍未报违规（僵尸豁免）:\n{result.stdout}"
        )
        assert "app.api" in result.stderr, result.stderr


# ── 2. 负向 fixture ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("module_path", "import_stmt"),
    [
        # core → services（模块级）
        ("app/core/violator.py", "from app.services.history_service_async import AsyncHistoryService\n"),
        # core → services（函数级懒导入 —— #1541/#1542 的真实形态）
        (
            "app/core/violator_lazy.py",
            "def f():\n    from app.services import chat_engine\n    return chat_engine\n",
        ),
        # contracts → services（kernel 依赖上层，禁止）
        ("app/contracts/violator.py", "from app.services.governor import render_budget\n"),
        # lib/cartography → services（#1541 原形）
        (
            "app/lib/cartography/violator.py",
            "from app.services.mapspec import lifecycle_engine\n",
        ),
        # lib/cartography → api
        (
            "app/lib/cartography/violator_api.py",
            "from app.api.routes import chat\n",
        ),
        # core → api
        ("app/core/violator_api.py", "from app.api.routes import health\n"),
        # #1678：下层反向 import 路由层的回潮边（tools→api / services→api /
        # agent_pi_bridge→api），FORBIDDEN 表补边后必须逐条 FAIL。
        (
            "app/tools/violator_api.py",
            "def f():\n    from app.api.routes import raster\n    return raster\n",
        ),
        (
            "app/services/violator_api.py",
            "from app.api.routes import chat\n",
        ),
        (
            "app/agent_pi_bridge.py",
            "from app.api.routes import pi_tools\n",
        ),
    ],
)
def test_gate_fails_on_violation(tmp_path, module_path, import_stmt):
    pkg = _make_pkg(tmp_path, ".".join(module_path.split("/")[:-1]))
    (pkg / module_path.split("/")[-1]).write_text(import_stmt, encoding="utf-8")
    result = _run_gate(tmp_path)
    assert result.returncode == 1, "gate 必须对违规边 FAIL"
    assert module_path.replace("/", ".") in result.stderr.replace("/", ".") or (
        module_path in result.stderr
    )


def test_gate_violation_message_contains_rule_reason(tmp_path):
    pkg = _make_pkg(tmp_path, "app.core")
    (pkg / "bad.py").write_text(
        "from app.services.history_service_async import AsyncHistoryService\n",
        encoding="utf-8",
    )
    result = _run_gate(tmp_path)
    assert "app.core" in result.stderr
    assert "app.services.history_service_async" in result.stderr
    assert "ADR-0216" in result.stderr


def test_gate_passes_on_clean_tree(tmp_path):
    _make_pkg(tmp_path, "app.core")
    _make_pkg(tmp_path, "app.services")
    (tmp_path / "app" / "core" / "ok.py").write_text(
        "from app.core.config import settings\n", encoding="utf-8"
    )
    result = _run_gate(tmp_path)
    assert result.returncode == 0
    assert "[import-boundaries] OK" in result.stdout


# ── 3. 豁免语义 ──────────────────────────────────────────────────────────────


def test_type_checking_imports_exempt(tmp_path):
    pkg = _make_pkg(tmp_path, "app.core")
    (pkg / "typed.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "\n"
        "if TYPE_CHECKING:\n"
        "    from app.services.chat_engine import ChatEngine\n"
        "\n"
        "\n"
        "def build() -> 'ChatEngine':  # noqa: F821\n"
        "    raise NotImplementedError\n",
        encoding="utf-8",
    )
    result = _run_gate(tmp_path)
    assert result.returncode == 0, result.stderr


def test_type_checking_attribute_imports_exempt(tmp_path):
    pkg = _make_pkg(tmp_path, "app.core")
    (pkg / "typed_attr.py").write_text(
        "import typing\n"
        "\n"
        "if typing.TYPE_CHECKING:\n"
        "    from app.services.chat_engine import ChatEngine\n"
        "\n"
        "\n"
        "def build() -> 'ChatEngine':  # noqa: F821\n"
        "    raise NotImplementedError\n",
        encoding="utf-8",
    )
    result = _run_gate(tmp_path)
    assert result.returncode == 0, result.stderr


def test_allow_comment_exempts_and_is_visible(tmp_path):
    pkg = _make_pkg(tmp_path, "app.core")
    (pkg / "waived.py").write_text(
        "from app.services.chat_engine import ChatEngine  # h01:allow 遗留豁免\n",
        encoding="utf-8",
    )
    result = _run_gate(tmp_path)
    assert result.returncode == 0, result.stderr
