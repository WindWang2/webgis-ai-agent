"""WP3 Notebook 导入导出（ADR-0348）—— 映射规则 / 往返一致 / 上限 typed 拒绝。

纯函数域（notebook.py），无 DB / 无路由。
"""
from __future__ import annotations

import json

import pytest

from app.services.python_exec.notebook import (
    MAX_NOTEBOOK_BYTES,
    MAX_NOTEBOOK_CELLS,
    NotebookError,
    NotebookLimitError,
    export_notebook,
    import_notebook,
    import_notebook_bytes,
    roundtrip_code_sequence,
)


def _nb(cells):
    return {"cells": cells, "metadata": {}, "nbformat": 4, "nbformat_minor": 5}


def _code_cell(src, outputs=None):
    cell = {"cell_type": "code", "execution_count": 1, "metadata": {}, "source": src}
    if outputs is not None:
        cell["outputs"] = outputs
    return cell


def test_import_code_cells_map_in_order():
    nb = _nb([_code_cell("a = 1\n"), _code_cell("b = a + 1\n")])
    result = import_notebook(nb)
    assert [(c.kind, c.code) for c in result.cells] == [
        ("code", "a = 1\n"), ("code", "b = a + 1\n")]
    assert result.ignored_output_cells == 0
    assert result.note_cells == 0


def test_markdown_cells_become_note_blocks():
    nb = _nb([
        {"cell_type": "markdown", "metadata": {}, "source": "# 说明\n"},
        _code_cell("x = 1\n"),
        {"cell_type": "raw", "metadata": {}, "source": "raw text"},
    ])
    result = import_notebook(nb)
    assert [c.kind for c in result.cells] == ["note", "code", "note"]
    assert result.note_cells == 2


def test_outputs_ignored_and_counted():
    nb = _nb([
        _code_cell("print(1)\n", outputs=[{"output_type": "stream", "text": "1\n"}]),
        _code_cell("print(2)\n", outputs=[]),
    ])
    result = import_notebook(nb)
    assert result.ignored_output_cells == 1
    assert result.cells[0].code == "print(1)\n"


def test_unknown_cell_type_degrades_to_note():
    nb = _nb([{"cell_type": "slide", "metadata": {}, "source": "?"}])
    result = import_notebook(nb)
    assert result.cells[0].kind == "note"


def test_source_list_form_joined():
    nb = _nb([_code_cell(["line1\n", "line2\n"])])
    result = import_notebook(nb)
    assert result.cells[0].code == "line1\nline2\n"


def test_export_produces_valid_nbformat_with_placeholders():
    cells = [
        {"kind": "code", "code": "a = 1\n"},
        {"kind": "note", "code": "# 说明\n"},
    ]
    nb = export_notebook(cells)
    assert nb["nbformat"] == 4
    assert isinstance(nb["cells"], list) and len(nb["cells"]) == 2
    code_cell = nb["cells"][0]
    assert code_cell["cell_type"] == "code"
    assert code_cell["execution_count"] is None
    assert code_cell["outputs"] == []
    assert "".join(code_cell["source"]) == "a = 1\n"
    assert nb["cells"][1]["cell_type"] == "markdown"


def test_roundtrip_code_sequence_stable():
    cells = [
        {"kind": "note", "code": "# 头说明\n"},
        {"kind": "code", "code": "import json\n"},
        {"kind": "code", "code": "df = load()\nprint(df)\n"},
        {"kind": "note", "code": "尾说明\n"},
        {"kind": "code", "code": "RESULT = df\n"},
    ]
    seq = roundtrip_code_sequence(cells)
    assert seq == ["import json\n", "df = load()\nprint(df)\n", "RESULT = df\n"]
    # 再导入导出仍稳定（二次往返）。
    assert roundtrip_code_sequence(
        [{"kind": "code", "code": s} for s in seq]) == seq


def test_roundtrip_via_bytes_and_json_serializable():
    cells = [{"kind": "code", "code": "v = 42\n"}]
    nb = export_notebook(cells)
    raw = json.dumps(nb).encode("utf-8")
    result = import_notebook_bytes(raw)
    assert result.cells[0].code == "v = 42\n"


def test_too_many_cells_typed_rejected():
    nb = _nb([_code_cell("x=1\n") for _ in range(MAX_NOTEBOOK_CELLS + 1)])
    with pytest.raises(NotebookLimitError) as excinfo:
        import_notebook(nb)
    assert excinfo.value.code == "NOTEBOOK_TOO_MANY_CELLS"


def test_too_large_payload_typed_rejected():
    huge = b'{"cells": [], "padding": "' + b"x" * (MAX_NOTEBOOK_BYTES + 1) + b'"}'
    with pytest.raises(NotebookLimitError) as excinfo:
        import_notebook_bytes(huge)
    assert excinfo.value.code == "NOTEBOOK_TOO_LARGE"


def test_malformed_shapes_typed_rejected():
    with pytest.raises(NotebookError):
        import_notebook("not-a-dict")
    with pytest.raises(NotebookError) as excinfo:
        import_notebook({"metadata": {}})
    assert excinfo.value.code == "NOTEBOOK_MALFORMED"
    with pytest.raises(NotebookError):
        import_notebook(_nb(["not-a-dict-cell"]))
    with pytest.raises(NotebookError):
        import_notebook_bytes(b"{broken json")


def test_newer_nbformat_major_rejected():
    with pytest.raises(NotebookError) as excinfo:
        import_notebook({"cells": [], "nbformat": 5, "nbformat_minor": 0})
    assert excinfo.value.code == "NOTEBOOK_MALFORMED"


def test_export_pure_function_enforces_cell_and_code_caps():
    with pytest.raises(NotebookLimitError) as excinfo:
        export_notebook([{"kind": "code", "code": "x"} for _ in range(MAX_NOTEBOOK_CELLS + 1)])
    assert excinfo.value.code == "NOTEBOOK_TOO_MANY_CELLS"
    with pytest.raises(NotebookLimitError) as excinfo:
        export_notebook([{"kind": "code", "code": "x" * (256 * 1024 + 1)}])
    assert excinfo.value.code == "NOTEBOOK_CELL_TOO_LARGE"


def test_export_pure_function_enforces_aggregate_size_cap():
    with pytest.raises(NotebookLimitError) as excinfo:
        export_notebook([{"kind": "code", "code": "x" * 20_000} for _ in range(200)])
    assert excinfo.value.code == "NOTEBOOK_TOO_LARGE"
