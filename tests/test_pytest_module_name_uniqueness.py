"""tests/ 布局守卫（issue #1655 防回归）：pytest 模块名唯一性。

pytest 默认 prepend import 模式下，测试文件的模块名 = 从文件所在目录沿
``__init__.py`` 链向上截取的包路径 + basename；目录链无 ``__init__.py``
时退化为裸 basename。两个不同路径的文件计算出同一模块名，第二次收集
即报 ``import file mismatch`` 硬错误，整个 run 在跑任何用例前退出
（#1655：``gis_harness/interaction_ir/test_contracts.py`` 与
``spatial_events/test_contracts.py`` 均无 ``__init__.py``，撞名
``test_contracts``，Backend Tests lane 零执行、release-gate→build→
deploy 全阻塞）。

三层断言：
1. 真实 tests/ 树 PASS —— 当前全仓测试文件无模块名冲突。
2. 负向 fixture —— tmp 树构造两个无 ``__init__.py`` 目录下的同名
   test_contracts.py，守卫必须报冲突且失败信息点名两个冲突文件。
3. 修复语义 fixture —— 给其中一个目录补 ``__init__.py``（#1655 选项 A
   的修法）后守卫转 PASS，锁住"补 __init__.py 即消冲突"的契约。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_ROOT = REPO_ROOT / "tests"


def _module_name_of(path: Path) -> str:
    """复刻 pytest prepend import 模式的模块名：沿 ``__init__.py`` 链向上截取包路径。"""
    parts = [path.stem]
    parent = path.parent
    while (parent / "__init__.py").exists():
        parts.append(parent.name)
        parent = parent.parent
    return ".".join(reversed(parts))


def _collisions(root: Path) -> dict[str, list[Path]]:
    """按 pytest 模块名分组 root 下全部测试文件，返回冲突组 {模块名: [文件, ...]}。"""
    grouped: dict[str, list[Path]] = {}
    for pattern in ("test_*.py", "*_test.py"):
        for path in sorted(root.rglob(pattern)):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            grouped.setdefault(_module_name_of(path), []).append(path)
    return {name: files for name, files in grouped.items() if len(files) > 1}


def _render(collisions: dict[str, list[Path]]) -> str:
    lines = [
        "tests/ 布局违规：以下测试文件计算出同一 pytest 模块名，"
        "收集期会触发 import file mismatch 硬错误：",
    ]
    for name, files in sorted(collisions.items()):
        lines.append(f"  模块名 {name!r}:")
        lines.extend(f"    {f}" for f in files)
    lines.append("修复：给冲突目录链补 __init__.py 包化（推荐），或重命名为唯一 basename。")
    return "\n".join(lines)


# ── 1. 真实 tests/ 树 ─────────────────────────────────────────────────────────────


def test_real_tests_tree_has_unique_module_names():
    collisions = _collisions(TESTS_ROOT)
    assert not collisions, _render(collisions)


# ── 2. 负向 fixture ───────────────────────────────────────────────────────────────


def test_guard_flags_duplicate_basename_without_init(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    body = "def test_placeholder():\n    pass\n"
    (tmp_path / "a" / "test_contracts.py").write_text(body, encoding="utf-8")
    (tmp_path / "b" / "test_contracts.py").write_text(body, encoding="utf-8")
    collisions = _collisions(tmp_path)
    assert collisions, "两个无 __init__.py 目录下的同名测试文件必须被判冲突"
    rendered = _render(collisions)
    assert "test_contracts" in rendered
    assert str(tmp_path / "a" / "test_contracts.py") in rendered
    assert str(tmp_path / "b" / "test_contracts.py") in rendered


# ── 3. 修复语义：补 __init__.py 即消冲突（#1655 选项 A） ───────────────────────────


def test_guard_passes_once_package_init_added(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    body = "def test_placeholder():\n    pass\n"
    (tmp_path / "a" / "test_contracts.py").write_text(body, encoding="utf-8")
    (tmp_path / "b" / "test_contracts.py").write_text(body, encoding="utf-8")
    (tmp_path / "a" / "__init__.py").write_text("", encoding="utf-8")
    assert not _collisions(tmp_path), "补 __init__.py 包化后不应再判冲突"


@pytest.mark.parametrize("suffix", ["test_*.py", "*_test.py"])
def test_guard_covers_both_pytest_file_patterns(tmp_path, suffix):
    """pytest 默认 python_files = test_*.py *_test.py，两种形态都要纳入守卫。"""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    stem = "test_contracts" if suffix == "test_*.py" else "contracts_test"
    (tmp_path / "a" / f"{stem}.py").write_text("def test_p():\n    pass\n", encoding="utf-8")
    (tmp_path / "b" / f"{stem}.py").write_text("def test_p():\n    pass\n", encoding="utf-8")
    assert _collisions(tmp_path), f"守卫必须覆盖 pytest 文件模式 {suffix}"


# ── dependency_overrides 清理纪律守卫（GOAL-20261210-P3 D6 防回归）──────────
#
# `monkeypatch.setitem(app.dependency_overrides, dep, override)` 的 undo 在
# 用例夹具 pop 与根 conftest TC-09 快照恢复**之后**执行（monkeypatch 的
# 终结器序晚于普通夹具），会把键重新插回进程级 dict → 同 worker 后续用例
# 读到陈旧 override。GOAL-20261210-P3 实测该模式把 editor alice 覆盖泄漏给
# 三个下游文件（envelope/cockpit/composition 翻转红）。纪律：对共享
# dependency_overrides 一律直接赋值（无 undo，由 TC-09 快照恢复兜底）。

_DEP_OVERRIDE_MUTATIONS = (
    # setitem(…, app.dependency_overrides, …) —— undo 在夹具 pop 之后回插 key。
    re.compile(r"setitem\(\s*[^,\n]*\.dependency_overrides\b"),
    # setattr(…, "dependency_overrides", …) —— undo 用旧（污染）dict 整体覆盖
    # 已清理的 dict，同类泄漏。
    re.compile(r"setattr\(\s*[^,\n]+,\s*[\"']dependency_overrides[\"']"),
)


def _override_setitem_offenders(root: Path, *, skip: Path | None = None) -> list[str]:
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts or (skip is not None and path == skip):
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]  # 注释里的模式说明不算违规
            if any(pattern.search(code) for pattern in _DEP_OVERRIDE_MUTATIONS):
                offenders.append(f"{path.relative_to(root)}:{lineno}: {code.strip()}")
    return offenders


def test_no_monkeypatch_setitem_on_shared_dependency_overrides():
    """真实 tests/ 树：不得用 monkeypatch 变异共享 dependency_overrides。"""
    offenders = _override_setitem_offenders(TESTS_ROOT, skip=Path(__file__).resolve())
    assert not offenders, (
        "共享 dependency_overrides 不得用 monkeypatch.setitem/setattr（undo 晚于"
        "夹具 pop，会跨用例回插/覆盖 key）：\n" + "\n".join(offenders)
    )


def test_override_guard_has_teeth(tmp_path):
    """负向 fixture：违规行必须被点名；注释说明与直接赋值不误报。"""
    (tmp_path / "test_bad.py").write_text(
        "def test_x(mp):\n"
        "    mp.setitem(app.dependency_overrides, dep, override)\n"
        "    mp.setattr(app, \"dependency_overrides\", replacement)\n",
        encoding="utf-8",
    )
    (tmp_path / "test_ok.py").write_text(
        "# 不用 monkeypatch.setitem(app.dependency_overrides) —— 注释不违规\n"
        "def test_y():\n"
        "    app.dependency_overrides[dep] = override\n",
        encoding="utf-8",
    )
    offenders = _override_setitem_offenders(tmp_path)
    assert len(offenders) == 2, offenders  # setitem + setattr 两行都要点名
    assert offenders[0].startswith("test_bad.py:2"), offenders
    assert offenders[1].startswith("test_bad.py:3"), offenders
