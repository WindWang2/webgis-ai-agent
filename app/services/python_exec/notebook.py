"""Notebook (.ipynb) 导入导出（ADR-0348 WP3）—— 纯函数映射层。

映射规则（ADR-0348 D6）：
- 导入：``code`` 单元 → 工作台 code 单元格；``markdown`` / ``raw`` 单元 →
  说明块（note，不参与执行）；``outputs`` 忽略并计数提示（工作台输出由
  运行产生，不搬运历史输出）；其余单元类型按 raw 处理。
- 导出：合法 nbformat 4.5 文档 —— code 单元带 ``execution_count: null`` +
  ``outputs: []`` 占位（工作台运行时回填自己的输出）；note → markdown 单元。
- 往返：导入 → 导出 → 再导入，code 单元格源码序列一致（测试锚点）。

上限（typed 拒绝）：文件 2 MiB / 单元数 200 —— ``NotebookLimitError``。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MAX_NOTEBOOK_BYTES = 2 * 1024 * 1024
MAX_NOTEBOOK_CELLS = 200
MAX_NOTEBOOK_CELL_CODE_BYTES = 256 * 1024
_NBFORMAT_MAJOR = 4
_NBFORMAT_MINOR = 5

_CODE_KIND = "code"
_NOTE_KIND = "note"


class NotebookError(Exception):
    """形状错误（malformed）—— 路由层翻译为 400 typed。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NotebookLimitError(NotebookError):
    """尺寸 / 单元数超限 —— 路由层翻译为 413 typed。"""


@dataclass
class WorkbenchCellDraft:
    """导入产物：工作台单元格草稿（kind ∈ code|note）。"""

    kind: str
    code: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "code": self.code}


@dataclass
class NotebookImportResult:
    cells: list[WorkbenchCellDraft] = field(default_factory=list)
    #: 被忽略的输出单元计数（诚实提示，不静默）。
    ignored_output_cells: int = 0
    #: 非 code 单元转说明块的计数。
    note_cells: int = 0


def _cell_source_text(cell: dict[str, Any]) -> str:
    """nbformat source 字段：字符串或按行数组（保留换行）。"""
    source = cell.get("source")
    if isinstance(source, str):
        return source
    if isinstance(source, list):
        parts: list[str] = []
        for line in source:
            if isinstance(line, str):
                parts.append(line)
            elif isinstance(line, (bytes, bytearray)):
                parts.append(bytes(line).decode("utf-8", errors="replace"))
        return "".join(parts)
    return ""


def import_notebook(notebook: Any) -> NotebookImportResult:
    """nbformat 文档（dict）→ 工作台单元格流。

    顶层形状 / cells 形状 / 单元类型校验 fail-closed（typed
    ``NOTEBOOK_MALFORMED``）；单元数超帽 ``NOTEBOOK_TOO_MANY_CELLS``。
    """
    if not isinstance(notebook, dict):
        raise NotebookError("NOTEBOOK_MALFORMED", "Notebook payload must be a JSON object")
    major = notebook.get("nbformat")
    if major is not None and not isinstance(major, int):
        raise NotebookError("NOTEBOOK_MALFORMED", "nbformat must be an integer")
    if isinstance(major, int) and major > _NBFORMAT_MAJOR:
        raise NotebookError(
            "NOTEBOOK_MALFORMED",
            f"Unsupported nbformat major version {major} (supported: <= {_NBFORMAT_MAJOR})",
        )
    raw_cells = notebook.get("cells")
    if not isinstance(raw_cells, list):
        raise NotebookError("NOTEBOOK_MALFORMED", "Notebook is missing a 'cells' array")
    if len(raw_cells) > MAX_NOTEBOOK_CELLS:
        raise NotebookLimitError(
            "NOTEBOOK_TOO_MANY_CELLS",
            f"Notebook has {len(raw_cells)} cells (max {MAX_NOTEBOOK_CELLS})",
        )
    result = NotebookImportResult()
    for index, cell in enumerate(raw_cells):
        if not isinstance(cell, dict):
            raise NotebookError(
                "NOTEBOOK_MALFORMED", f"cell[{index}] must be an object")
        cell_type = str(cell.get("cell_type") or "")
        source = _cell_source_text(cell)
        if len(source.encode("utf-8")) > MAX_NOTEBOOK_CELL_CODE_BYTES:
            raise NotebookLimitError(
                "NOTEBOOK_CELL_TOO_LARGE",
                f"cell[{index}] source exceeds {MAX_NOTEBOOK_CELL_CODE_BYTES} bytes",
            )
        if cell_type == _CODE_KIND:
            result.cells.append(WorkbenchCellDraft(kind=_CODE_KIND, code=source))
            if isinstance(cell.get("outputs"), list) and cell["outputs"]:
                result.ignored_output_cells += 1
        elif cell_type in ("markdown", "raw"):
            # 非代码单元 → 说明块（不执行；导出回 markdown）。
            result.cells.append(WorkbenchCellDraft(kind=_NOTE_KIND, code=source))
            result.note_cells += 1
        else:
            # 未知类型按 raw 兜底（诚实降级，不静默丢弃）。
            result.cells.append(WorkbenchCellDraft(kind=_NOTE_KIND, code=source))
            result.note_cells += 1
    return result


def import_notebook_bytes(raw: bytes) -> NotebookImportResult:
    """字节流 → 解析导入（大小帽 ``NOTEBOOK_TOO_LARGE`` / JSON 坏 ``NOTEBOOK_MALFORMED``）。"""
    if len(raw) > MAX_NOTEBOOK_BYTES:
        raise NotebookLimitError(
            "NOTEBOOK_TOO_LARGE",
            f"Notebook is {len(raw)} bytes (max {MAX_NOTEBOOK_BYTES})",
        )
    try:
        notebook = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NotebookError("NOTEBOOK_MALFORMED", f"Notebook is not valid JSON: {exc}") from exc
    return import_notebook(notebook)


def export_notebook(cells: list[dict[str, Any]], *, title: str = "Python Workbench") -> dict[str, Any]:
    """工作台单元格流 → 合法 nbformat 4.5 文档（code 单元输出为占位）。"""
    if len(cells) > MAX_NOTEBOOK_CELLS:
        raise NotebookLimitError(
            "NOTEBOOK_TOO_MANY_CELLS",
            f"Notebook has {len(cells)} cells (max {MAX_NOTEBOOK_CELLS})",
        )
    out_cells: list[dict[str, Any]] = []
    for index, cell in enumerate(cells):
        if not isinstance(cell, dict):
            raise NotebookError("NOTEBOOK_MALFORMED", f"cells[{index}] must be an object")
        kind = str(cell.get("kind") or _CODE_KIND)
        code = cell.get("code")
        if not isinstance(code, str):
            raise NotebookError("NOTEBOOK_MALFORMED", f"cells[{index}].code must be a string")
        if len(code.encode("utf-8")) > MAX_NOTEBOOK_CELL_CODE_BYTES:
            raise NotebookLimitError(
                "NOTEBOOK_CELL_TOO_LARGE",
                f"cells[{index}] code exceeds {MAX_NOTEBOOK_CELL_CODE_BYTES} bytes",
            )
        source_lines = code.splitlines(keepends=True)
        if kind == _NOTE_KIND:
            out_cells.append({
                "cell_type": "markdown",
                "metadata": {},
                "source": source_lines,
            })
        else:
            out_cells.append({
                "cell_type": "code",
                # 执行计数 / 输出为占位：工作台的输出由运行产生，导出不伪造。
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": source_lines,
            })
    notebook = {
        "cells": out_cells,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3 (webgis sandbox)",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python"},
            "title": title[:200],
        },
        "nbformat": _NBFORMAT_MAJOR,
        "nbformat_minor": _NBFORMAT_MINOR,
    }
    if len(json.dumps(notebook, ensure_ascii=False).encode("utf-8")) > MAX_NOTEBOOK_BYTES:
        raise NotebookLimitError(
            "NOTEBOOK_TOO_LARGE",
            f"Exported notebook exceeds {MAX_NOTEBOOK_BYTES} bytes",
        )
    return notebook


def roundtrip_code_sequence(cells: list[dict[str, Any]]) -> list[str]:
    """工作台 code 序列 → 导出 → 再导入后的 code 序列（往返一致性锚点）。"""
    notebook = export_notebook(cells)
    result = import_notebook(notebook)
    return [cell.code for cell in result.cells if cell.kind == _CODE_KIND]


__all__ = [
    "NotebookError",
    "NotebookLimitError",
    "NotebookImportResult",
    "WorkbenchCellDraft",
    "MAX_NOTEBOOK_BYTES",
    "MAX_NOTEBOOK_CELLS",
    "MAX_NOTEBOOK_CELL_CODE_BYTES",
    "import_notebook",
    "import_notebook_bytes",
    "export_notebook",
    "roundtrip_code_sequence",
]
