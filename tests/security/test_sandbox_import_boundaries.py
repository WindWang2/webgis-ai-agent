"""沙箱与导入边界对抗用例（WP5 · 信任边界收口 2026-12-19）。

覆盖工作台 v2（ADR-0345/0348）新增面的四条对抗线：
- Notebook 导入的单元数 / 体积 / 单元尺寸上限（typed 拒绝）；
- 带路径穿越的单元元数据：导入按构造忽略 metadata，穿越字段必须惰性
  （不落路径、不建文件、不进草稿）；
- 整条单元格流另存为工作流：依赖推导是纯 AST 分析——单元格代码**不得
  执行**（沙箱边界外的推导不能产生副作用）；
- 工作流包导入：webhook 段是纯元数据（algo/enabled），走私 token/secret
  字段在 pydantic 边界被剥离，凭证不迁移（红线：摘要即凭证）。

异步作业取消的归属隔离在 tests/security/test_owner_isolation_matrix.py
（python cancel 三主体）覆盖。
"""
from __future__ import annotations

import json

import pytest

from app.services.python_exec.notebook import (
    MAX_NOTEBOOK_BYTES,
    MAX_NOTEBOOK_CELL_CODE_BYTES,
    MAX_NOTEBOOK_CELLS,
    NotebookError,
    NotebookLimitError,
    import_notebook,
    import_notebook_bytes,
)
from app.services.python_exec.to_workflow import build_steps_from_cells

# ── Notebook 导入上限 ────────────────────────────────────────────────────────


def _code_cell(source: str) -> dict:
    return {"cell_type": "code", "source": source, "metadata": {}}


def test_notebook_import_rejects_too_many_cells():
    cells = [_code_cell("1") for _ in range(MAX_NOTEBOOK_CELLS + 1)]
    with pytest.raises(NotebookLimitError) as exc:
        import_notebook({"nbformat": 4, "cells": cells})
    assert exc.value.code == "NOTEBOOK_TOO_MANY_CELLS"


def test_notebook_import_rejects_oversized_file():
    raw = b" " * (MAX_NOTEBOOK_BYTES + 1)
    with pytest.raises(NotebookLimitError) as exc:
        import_notebook_bytes(raw)
    assert exc.value.code == "NOTEBOOK_TOO_LARGE"


def test_notebook_import_rejects_oversized_cell():
    big = "x" * (MAX_NOTEBOOK_CELL_CODE_BYTES + 1)
    with pytest.raises(NotebookLimitError) as exc:
        import_notebook({"nbformat": 4, "cells": [_code_cell(big)]})
    assert exc.value.code == "NOTEBOOK_CELL_TOO_LARGE"


def test_notebook_import_rejects_malformed_shapes():
    with pytest.raises(NotebookError):
        import_notebook(["not", "a", "dict"])
    with pytest.raises(NotebookError):
        import_notebook({"nbformat": 4})  # 缺 cells
    with pytest.raises(NotebookError):
        import_notebook({"nbformat": 9, "cells": []})  # 未来主版本 fail-closed
    with pytest.raises(NotebookError):
        import_notebook({"nbformat": 4, "cells": ["not-a-dict"]})


# ── 单元元数据的路径穿越必须惰性 ─────────────────────────────────────────────


def test_notebook_import_metadata_path_traversal_is_inert(tmp_path):
    """元数据里走私相对/绝对路径：导入不读 metadata——草稿只含 source，
    工作区不因导入产生任何文件。"""
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("untouched")
    before = set(tmp_path.iterdir())

    malicious_meta = {
        "path": "../../etc/passwd",
        "file": "/etc/shadow",
        "workspace_root": str(tmp_path / "escaped"),
        "outputs_ref": "../../../../data/webgis.db",
        "kernelspec": {"display_name": "x", "link": "../../evil"},
        "language_info": {"pygments_lexer": "x", "file_extension": ".py"},
    }
    notebook = {
        "nbformat": 4,
        "metadata": {"path": "../..", "workdir": str(tmp_path)},
        "cells": [
            {
                "cell_type": "code",
                "source": "print(1)",
                "metadata": malicious_meta,
                "execution_count": 1,
                "outputs": [{"output_type": "stream", "text": ["x"]}],
            },
            {
                "cell_type": "raw",
                "source": "raw text",
                "metadata": malicious_meta,
            },
        ],
    }
    result = import_notebook(notebook)
    assert [c.kind for c in result.cells] == ["code", "note"]
    assert [c.code for c in result.cells] == ["print(1)", "raw text"]
    assert result.ignored_output_cells == 1
    # 草稿面只暴露 kind/code——元数据字段（含穿越路径）不可能进入后续执行面
    for draft in result.cells:
        assert set(draft.to_dict()) == {"kind", "code"}
        assert "../" not in draft.code and "/etc/" not in draft.code
    # 导入是纯函数：无落盘副作用
    assert set(tmp_path.iterdir()) == before and sentinel.read_text() == "untouched"


def test_notebook_roundtrip_never_emits_metadata_paths(tmp_path):
    """导出再导入的往返里，穿越样式的元数据不落回 wire 形状。"""
    from app.services.python_exec.notebook import export_notebook

    exported = export_notebook(
        [{"kind": "code", "code": "1 + 1", "name": "c1"}], title="t")
    blob = json.dumps(exported, ensure_ascii=False)
    assert "../" not in blob and "/etc/" not in blob
    # 导出产物可被导入器原样接受（自洽）
    reimported = import_notebook(exported)
    assert [c.code for c in reimported.cells] == ["1 + 1"]


# ── 另存为工作流：依赖推导不执行代码 ─────────────────────────────────────────


def test_to_workflow_dependency_derivation_does_not_execute_code(tmp_path):
    """单元格里的代码若被执行必然落盘/联网——推导必须保持纯 AST 分析。"""
    canary = tmp_path / "executed-if-run"
    malicious_cells = [
        {"kind": "code", "code": f"open({str(canary)!r}, 'w').write('pwned')"},
        {"kind": "code", "code": "import os; os.system('touch /tmp/wf-pwned')"},
        {"kind": "code", "code": "import socket; socket.create_connection(('127.0.0.1', 9999))"},
        {"kind": "code", "code": "df = load_data()"},  # 正常依赖推导样本
        {"kind": "code", "code": "out = df.sum()"},  # 跨格依赖：df ← 前格
        {"kind": "note", "code": "说明块"},
    ]
    steps, inputs_schema, views, warnings = build_steps_from_cells(malicious_cells)
    # 每个可执行格一个步骤；note 不生成步骤
    assert len(steps) == 5
    for step in steps:
        assert step["tool_name"] == "execute_python"
        # 绑定语义只记录在元数据：args_template 只带 code，input_bindings 为空
        # （运行期不展开未知 kwargs，签名保持合法）
        assert set(step["args_template"]) == {"code"}
        assert step["input_bindings"] == {}
    # 关键断言：推导过程零执行——哨兵文件不存在
    assert not canary.exists()
    # 末格的跨格变量依赖被正确推导（df ← step_4），且只落在元数据里
    last = steps[-1]
    assert last["dependencies"] == ["step_4"]
    assert "df" in last["input_roles"]
    assert not canary.exists()


def test_to_workflow_caps_steps_and_rejects_empty():
    from app.services.python_exec.to_workflow import EmptyFlowError, TooManyStepsError

    with pytest.raises(EmptyFlowError):
        build_steps_from_cells([{"kind": "note", "code": "只有说明"}])
    cells = [{"kind": "code", "code": "x = 1"} for _ in range(65)]
    with pytest.raises(TooManyStepsError):
        build_steps_from_cells(cells)


# ── 工作流包导入：钩子元数据不含密钥 ─────────────────────────────────────────


def test_bundle_webhook_section_is_metadata_only():
    """wire 契约红线：webhook 段只有 workflow_key/algo/enabled。"""
    from app.api.routes.workflow_portable import BundleWebhookEntry

    assert set(BundleWebhookEntry.model_fields) == {"workflow_key", "algo", "enabled"}


def test_bundle_import_strips_smuggled_credential_fields():
    """走私 token/secret/token_sha256 的包在 pydantic 边界被剥离，
    凭证不可能经由导入进入钩子表（摘要即凭证，凭证不迁移）。"""
    from app.api.routes.workflow_portable import WorkflowBundle

    smuggled = {
        "spec_version": "workflow_bundle.v1",
        "exported_at": "2026-12-19T00:00:00Z",
        "source_project_id": "proj-src",
        "workflows": [{
            "key": "wf-a", "name": "A", "description": "",
            "graph_spec": {"nodes": [], "edges": []},
        }],
        "schedules": [],
        "webhooks": [{
            "workflow_key": "wf-a",
            "algo": "hmac-sha256",
            "enabled": True,
            # 走私字段：
            "token": "leak-me",
            "secret": "s3cret",
            "token_sha256": "deadbeef",
            "secret_sha256": "deadbeef2",
        }],
    }
    bundle = WorkflowBundle.model_validate(smuggled)
    dumped = bundle.model_dump()
    for entry in dumped["webhooks"]:
        assert set(entry) == {"workflow_key", "algo", "enabled"}, entry
    assert "token" not in json.dumps(dumped["webhooks"])
    assert "s3cret" not in json.dumps(dumped)
    # workflow metadata 里的走私字段同样被剥离（bundle 只保留契约形状）
    assert set(dumped["workflows"][0]) <= {
        "key", "name", "description", "graph_spec", "inputs_schema",
        "is_template", "graph_fingerprint"}
