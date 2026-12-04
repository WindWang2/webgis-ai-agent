#!/usr/bin/env python3
"""xfail 台账与棘轮（P1 基线门禁 2026-12-03）。

tests/ 下所有 ``pytest.mark.xfail(...)`` / ``pytest.xfail(...)`` 必须登记进
``docs/quality/XFAIL_LEDGER.md``（文件:行｜测试｜strict｜reason｜归属）。

棘轮语义（只减不增）：
- 新增 xfail 而不改台账 → ``--check`` 退出码 1（增被拒）；
- 摘除 xfail 后需重跑 ``python scripts/xfail_ledger.py`` 重新生成台账
  （条目数只减不增，重新生成即记账）；
- ``--check`` 对比"台账文件"与"重新扫描结果"的逐行一致性 —— 台账即真相。

已知扫描边界（诚实披露）：别名形态（``from pytest import mark`` →
``mark.xfail``、``import pytest as _pytest`` → ``_pytest.mark.xfail``）与
嵌套类/类级标记的 qualname 可读性不做解析承诺 —— 当前 tests/ 零此形态；
一旦引入，位置行仍会以不同测试名列出，``--check`` 的逐行比对照样拦截。

纯标准库（ast 扫描，不 import 被测模块，不联网）。
"""
from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LEDGER_PATH = REPO_ROOT / "docs" / "quality" / "XFAIL_LEDGER.md"
SCAN_ROOT = REPO_ROOT / "tests"

# 文件所有权（P 线分工）。未列出的路径默认「共享」。
OWNERS: dict[str, str] = {
    "tests/unit/test_pi_native_surface.py": "P5（文件归 P5，台账只读标注）",
}


@dataclass(frozen=True)
class XfailEntry:
    file: str          # 仓库相对路径（posix）
    line: int          # 装饰器/调用所在行（1-based）
    test: str          # 最近宿主函数的限定名（含类前缀）；模块级为 <module>
    strict: str        # "True" / "False"（显式声明；缺省按 pytest 语义 False）
    reason: str        # reason 关键字或首个位置参数；缺失记 "(missing)"
    owner: str         # 归属

    def row(self) -> str:
        reason = self.reason.replace("|", "\\|").replace("\n", " ")
        return (
            f"| `{self.file}:{self.line}` | `{self.test}` "
            f"| {self.strict} | {reason} | {self.owner} |"
        )


def _xfail_chain(node: ast.AST) -> str | None:
    """解析 Name/Attribute 链的点火名字符串（如 pytest.mark.xfail）。"""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _match_xfail_call(node: ast.AST) -> bool:
    """识别 pytest.mark.xfail(...) 与 pytest.xfail(...)。"""
    if not isinstance(node, ast.Call):
        return False
    return _xfail_chain(node.func) in ("pytest.mark.xfail", "pytest.xfail")


def _match_bare_xfail_attr(node: ast.AST) -> bool:
    """识别无括号裸装饰器 ``@pytest.mark.xfail``（Attribute，非 Call）。"""
    return isinstance(node, ast.Attribute) and _xfail_chain(node) == "pytest.mark.xfail"


def _describe(node: ast.AST) -> tuple[str, str]:
    """返回 (strict, reason)。strict 缺省 False（pytest 默认；本仓未开
    xfail_strict）。reason 取关键字或首个位置参数（mark.xfail 首位是
    condition 时取第二个；pytest.xfail 首位即 reason）。
    裸装饰器（Attribute，无参数）取全缺省。"""
    strict = "False"
    reason = "(missing)"
    if not isinstance(node, ast.Call):
        return strict, reason
    for kw in node.keywords:
        if kw.arg == "strict" and isinstance(kw.value, ast.Constant):
            strict = "True" if kw.value.value else "False"
        if kw.arg == "reason" and isinstance(kw.value, ast.Constant):
            reason = str(kw.value.value)
    args = node.args if isinstance(node, ast.Call) else []
    if reason == "(missing)" and args:
        first = args[0]
        if isinstance(first, ast.Constant):
            # pytest.xfail(reason) / mark.xfail(reason) 或 mark.xfail(cond, reason)
            if len(args) >= 2 and isinstance(args[1], ast.Constant):
                reason = str(args[1].value)
            elif isinstance(first.value, bool):
                reason = "(missing)"
            else:
                reason = str(first.value)
    return strict, reason


def _scan_file(path: Path) -> list[XfailEntry]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    try:
        rel = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        # 仓库外文件（tmp_path 单测样本）：用绝对路径，保住可测性。
        rel = path.resolve().as_posix()
    owner = OWNERS.get(rel, "共享")

    entries: list[XfailEntry] = []
    stack: list[tuple[str | None, str | None]] = [(None, None)]  # (class, func)

    def _record(call_node: ast.AST, qual: str) -> None:
        strict, reason = _describe(call_node)
        entries.append(XfailEntry(
            file=rel, line=call_node.lineno, test=qual,
            strict=strict, reason=reason, owner=owner))

    def _visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # 装饰器先扫（parametrize marks / mark.xfail 都挂在宿主函数上）；
            # 裸装饰器 @pytest.mark.xfail 无括号调用，单独识别。
            for dec in node.decorator_list:
                qual = _qualname(stack, node.name)
                if _match_xfail_call(dec):
                    _record(dec, qual)
                elif _match_bare_xfail_attr(dec):
                    _record(dec, qual)
                else:
                    for sub in ast.walk(dec):
                        if _match_xfail_call(sub):
                            _record(sub, qual)
            stack.append((stack[-1][0], node.name))
            # 只下探 body —— decorator_list 已在上面扫过，避免双重计数。
            for child in node.body:
                _visit(child)
            stack.pop()
            return
        if isinstance(node, ast.ClassDef):
            stack.append((node.name, stack[-1][1]))
            for child in ast.iter_child_nodes(node):
                _visit(child)
            stack.pop()
            return
        if _match_xfail_call(node):
            # 函数体内的 pytest.xfail(...) 运行时调用
            _record(node, _qualname(stack, stack[-1][1] or "<module>"))
        for child in ast.iter_child_nodes(node):
            _visit(child)

    _visit(tree)
    return entries


def _qualname(stack: list[tuple[str | None, str | None]],
              leaf: str | None) -> str:
    cls = stack[-1][0]
    func = leaf or ""
    if cls:
        return f"{cls}::{func}" if func else cls
    return func or "<module>"


def scan_tests(root: Path = SCAN_ROOT) -> list[XfailEntry]:
    entries: list[XfailEntry] = []
    for path in sorted(root.rglob("*.py")):
        entries.extend(_scan_file(path))
    entries.sort(key=lambda e: (e.file, e.line))
    return entries


def render_ledger(entries: list[XfailEntry]) -> str:
    lines = [
        "# XFAIL 台账（棘轮：只减不增）",
        "",
        "<!-- 本文件由 scripts/xfail_ledger.py 生成，勿手改；",
        "     变更后重跑 python scripts/xfail_ledger.py 重新生成。 -->",
        "",
        f"条目数：{len(entries)}"
        f"（扫描面 tests/**/*.py；`--check` 断言本文件与重扫结果逐行一致 ——"
        " 新增 xfail 不登记即红，摘除后重新生成本文件记账）。",
        "",
        "| 位置 | 测试 | strict | reason | 归属 |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines.extend(e.row() for e in entries)
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="xfail 台账生成与棘轮检查")
    parser.add_argument(
        "--check", action="store_true",
        help="对比台账与重新扫描结果，不一致退出码 1（CI 棘轮）")
    parser.add_argument(
        "--count", action="store_true", help="只打印扫描到的 xfail 条数")
    args = parser.parse_args(argv)

    entries = scan_tests()
    if args.count:
        print(len(entries))
        return 0

    rendered = render_ledger(entries)
    if args.check:
        if not LEDGER_PATH.exists():
            print(f"FAIL: 台账缺失：{LEDGER_PATH}", file=sys.stderr)
            return 1
        actual = LEDGER_PATH.read_text(encoding="utf-8")
        if actual != rendered:
            scanned = len(entries)
            listed = sum(
                1 for ln in actual.splitlines() if ln.startswith("| `tests/"))
            print(
                f"FAIL: 台账与扫描不一致（台账 {listed} 条 vs 扫描 {scanned} 条）。"
                "摘除/新增 xfail 后重跑 python scripts/xfail_ledger.py 重新生成。",
                file=sys.stderr)
            return 1
        print(f"OK: xfail 台账一致（{len(entries)} 条）")
        return 0

    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_PATH.write_text(rendered, encoding="utf-8")
    print(f"wrote {LEDGER_PATH} ({len(entries)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
