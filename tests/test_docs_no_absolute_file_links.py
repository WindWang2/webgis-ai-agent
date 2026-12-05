"""docs/ 与 planning/ 禁止 file:/// 绝对链接守卫（2026-12-04）。

历史文档里出现过 26 处 `file:///home/kevin/...` 形态的绝对路径链接
（docs/adr/0319、docs/PI_UPSTREAM_SENTINEL.md、planning 各线 REVIEW 等），
只在作者本机可点，GitHub 与其他机器上是死链。2026-12-04 全部改为仓库
相对链接；本守卫防止回流：

- ``docs/**`` 全部文本文件不允许出现 ``file:///``；
- ``planning/**/*.md`` 不允许出现 ``file:///``（planning 的 ``.log`` 等
  证据附件是构建原始产物，同口径清理过一次，不纳入常驻守卫以避免
  「证据文件被守卫倒逼改写」的纪律冲突）。
"""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"
PLANNING = REPO / "planning"
TEXT_SUFFIXES = {".md", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml"}


def test_docs_have_no_absolute_file_links():
    offenders: list[str] = []
    for path in sorted(DOCS.rglob("*")):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        rel = path.relative_to(REPO)
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1
        ):
            if "file:///" in line:
                offenders.append(f"{rel}:{lineno}")
    assert not offenders, (
        "docs/ 出现 file:/// 绝对链接（本机死链，请改仓库相对路径）：\n"
        + "\n".join(offenders)
    )


def test_planning_markdown_has_no_absolute_file_links():
    offenders: list[str] = []
    for path in sorted(PLANNING.rglob("*.md")):
        rel = path.relative_to(REPO)
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1
        ):
            if "file:///" in line:
                offenders.append(f"{rel}:{lineno}")
    assert not offenders, (
        "planning/**/*.md 出现 file:/// 绝对链接（本机死链，请改仓库相对路径）：\n"
        + "\n".join(offenders)
    )
