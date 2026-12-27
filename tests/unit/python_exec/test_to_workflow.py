"""WP5 整条单元格流另存为工作流（ADR-0348）—— 依赖边推导 / 参数模板化口径。

依赖推导的权威实现是 ``build_steps_from_cells``（纯函数）—— 本文件即
「工作流步骤与依赖边符合单元格间数据依赖」的样例锚点。
"""
from __future__ import annotations

import pytest

from app.services.python_exec import to_workflow
from app.services.python_exec.to_workflow import (
    EmptyFlowError,
    build_steps_from_cells,
)

FLOW_URL = "/api/v1/sessions/{}/python/workflow"


def _steps(steps):
    return {s["step_id"]: s for s in steps}


def test_steps_generated_in_cell_order():
    cells = [
        {"kind": "code", "code": "a = 1\n"},
        {"kind": "code", "code": "b = 2\n"},
        {"kind": "code", "code": "c = a + b\n"},
    ]
    steps, inputs_schema, views, warnings = build_steps_from_cells(cells)
    assert [s["step_id"] for s in steps] == ["step_1", "step_2", "step_3"]
    assert all(s["tool_name"] == "execute_python" for s in steps)
    assert all(s["capability"] == "python_code_execution" for s in steps)
    # 参数模板化口径：代码字面默认进 args_template。
    assert _steps(steps)["step_1"]["args_template"]["code"] == "a = 1\n"
    # 用户原文口径：同字面登记为命名输入参数（step 前缀键）。
    assert inputs_schema["properties"]["step_1.code"]["default"] == "a = 1\n"
    assert views[2].step_id == "step_3"


def test_variable_reference_becomes_dependency_edge_and_binding():
    """样例锚点：cell2 引用 cell1 的赋值 → input_bindings + 依赖边。"""
    cells = [
        {"kind": "code", "code": "import geopandas\ndf = geopandas.read_file('in.geojson')\n"},
        {"kind": "code", "code": "total = df.shape[0]\nprint(total)\n"},
    ]
    steps, _schema, views, warnings = build_steps_from_cells(cells)
    step2 = _steps(steps)["step_2"]
    assert step2["dependencies"] == ["step_1"]
    # cell2 只读 df（geopandas 仅 cell1 内使用，不产生跨格依赖）。
    assert step2["input_bindings"] == {}
    assert step2["input_roles"] == {"df": "step_1.output"}
    assert views[1].dependencies == ["step_1"]
    # 最近上游原则：无 warning（名字有上游产出，不属 unbound）。
    assert warnings == []


def test_no_false_edges_for_independent_cells_and_builtins():
    """无引用不造伪边；内置名（print/len/range）不产生依赖。"""
    cells = [
        {"kind": "code", "code": "import geopandas\ndf = geopandas.read_file('a.geojson')\n"},
        {"kind": "code", "code": "b = max(range(10))\nprint(len([1, 2]))\n"},
    ]
    steps, _schema, _views, _warnings = build_steps_from_cells(cells)
    # cell2 只读内置名，无任何对上游赋值的引用 → 无边、无绑定。
    assert _steps(steps)["step_2"]["dependencies"] == []
    assert _steps(steps)["step_2"]["input_bindings"] == {}


def test_note_cells_are_skipped_from_steps():
    cells = [
        {"kind": "note", "code": "# 说明块\n"},
        {"kind": "code", "code": "x = compute()\n"},
        {"kind": "note", "code": "中间说明\n"},
        {"kind": "code", "code": "y = x + 1\n"},
    ]
    steps, _schema, views, _warnings = build_steps_from_cells(cells)
    assert [s["step_id"] for s in steps] == ["step_1", "step_2"]
    assert _steps(steps)["step_1"]["args_template"]["code"] == "x = compute()\n"
    # 跨越说明块的依赖照常推导（说明块不参与执行）。
    assert _steps(steps)["step_2"]["dependencies"] == ["step_1"]


def test_empty_flow_rejected_and_imports_not_confused_with_vars():
    cells = [{"kind": "note", "code": "只有说明\n"}]
    with pytest.raises(EmptyFlowError):
        build_steps_from_cells(cells)
    # import 绑定的名字（pd）也是名字赋值 —— 下游引用 pd 时取最近上游。
    steps, _s, _v, _w = build_steps_from_cells([
        {"kind": "code", "code": "import json\n"},
        {"kind": "code", "code": "json.dumps({})\n"},
    ])
    assert _steps(steps)["step_2"]["dependencies"] == ["step_1"]


async def test_route_save_flow_persists_and_projects(
    pyexec_env, owned_headers, new_session_id, monkeypatch
):
    """路由面：DAG 校验 + save 落库（mock）→ 响应投影含步骤与依赖边。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))

    class _FakeWorkflow:
        id = "wf-123"

    async def fake_save(*, session_id, project_id, db, user_id, org_id, name, cells):
        steps, inputs_schema, views, warnings = build_steps_from_cells(cells)
        return {
            "workflow_id": "wf-123",
            "project_id": str(project_id),
            "name": name or "Workbench flow",
            "fingerprint": "f" * 64,
            "steps": [view.to_dict() for view in views],
            "warnings": warnings,
        }

    monkeypatch.setattr(to_workflow, "save_flow_as_workflow", fake_save)
    resp = await client.post(
        FLOW_URL.format(sid), headers=owned_headers,
        json={
            "project_id": "proj-1",
            "name": "我的流程",
            "cells": [
                {"kind": "code", "code": "df = load()\n"},
                {"kind": "code", "code": "out = df.head()\n"},
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["workflow_id"] == "wf-123"
    assert body["name"] == "我的流程"
    assert body["steps"][1]["dependencies"] == ["step_1"]
    assert body["steps"][1]["bound_variables"] == ["df"]


async def test_route_empty_flow_and_unwritable_project_typed(
    pyexec_env, owned_headers, new_session_id, monkeypatch
):
    """空 code 流 → 400；项目不可写 → 404（typed）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))

    async def fake_save_empty(**kwargs):
        raise to_workflow.EmptyFlowError("no executable (code) cells")

    monkeypatch.setattr(to_workflow, "save_flow_as_workflow", fake_save_empty)
    empty = await client.post(
        FLOW_URL.format(sid), headers=owned_headers,
        json={"project_id": "p", "cells": [{"kind": "note", "code": "# 仅说明\n"}]},
    )
    assert empty.status_code == 400

    async def fake_save_unwritable(**kwargs):
        raise to_workflow.ProjectNotWritableError("project not found or not writable")

    monkeypatch.setattr(to_workflow, "save_flow_as_workflow", fake_save_unwritable)
    unwritable = await client.post(
        FLOW_URL.format(sid), headers=owned_headers,
        json={"project_id": "p", "cells": [{"kind": "code", "code": "x=1\n"}]},
    )
    assert unwritable.status_code == 404


async def test_save_flow_builds_workflow_specs_and_fingerprint(monkeypatch):
    """真实编排路径（mock 落库）：dict 步骤先转 WorkflowStepSpec，再校验/指纹/save。"""
    from types import SimpleNamespace

    from app.schemas.project_schema import WorkflowStepSpec

    captured: dict = {}

    def fake_save(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id="wf-real-path")

    monkeypatch.setattr(to_workflow, "_save", fake_save)
    result = await to_workflow.save_flow_as_workflow(
        session_id="s-real",
        project_id="p-real",
        db=object(),
        user_id="u-real",
        name="real path",
        cells=[
            {"kind": "code", "code": "df = load()\n"},
            {"kind": "code", "code": "other = load_other()\n"},
        ],
    )
    create = captured["create"]
    assert all(isinstance(step, WorkflowStepSpec) for step in create.graph_spec.steps)
    # 跨格内存变量流已改为 typed 拒绝（R4 F162），正向编排路径用无跨格引用的单元格。
    assert create.graph_spec.steps[1].dependencies == []
    assert create.graph_spec.steps[1].input_bindings == {}
    assert create.graph_spec.steps[1].input_roles == {}
    assert result["workflow_id"] == "wf-real-path"
    assert len(result["fingerprint"]) == 64


def test_more_than_64_code_cells_is_typed_rejected():
    with pytest.raises(to_workflow.TooManyStepsError):
        build_steps_from_cells([{"kind": "code", "code": "x = 1"} for _ in range(65)])


def test_generated_dependency_metadata_does_not_pollute_runtime_tool_args():
    """P1-10：变量绑定只进 input_roles 元数据，运行期工具参数仍只有 code。"""
    from app.schemas.project_schema import WorkflowStepSpec
    from app.services.workflow_engine import WorkflowEngine

    steps, _schema, _views, _warnings = build_steps_from_cells([
        {"kind": "code", "code": "df = load()"},
        {"kind": "code", "code": "out = df.head()"},
    ])
    specs = [WorkflowStepSpec(**step) for step in steps]
    resolved = WorkflowEngine._resolve_step_args(
        specs[1], {"step_1": {"output": {"rows": 1}}}, {},
    )
    assert resolved == {"code": "out = df.head()"}


def test_repeated_import_and_function_param_shadow_are_not_cross_cell():
    """F227 误拒修复：重复 import 与函数参数遮蔽上游同名变量不算跨格依赖。"""
    steps, _schema, views, _warnings = build_steps_from_cells([
        {"kind": "code", "code": "import os\n"},
        {"kind": "code", "code": "import os\nprint(os.getcwd())\n"},
    ])
    assert steps[1]["dependencies"] == []
    assert views[1].bound_variables == []

    steps2, _schema2, views2, _warnings2 = build_steps_from_cells([
        {"kind": "code", "code": "x = 1\n"},
        {"kind": "code", "code": "def f(x):\n    return x\n"},
    ])
    assert steps2[1]["dependencies"] == []
    assert views2[1].bound_variables == []


def test_walrus_match_and_except_as_bindings_are_detected_cross_cell():
    """F227 漏拒修复：walrus / MatchAs / except as 绑定被上游识别 → 跨格引用检出。"""
    walrus = build_steps_from_cells([
        {"kind": "code", "code": "if (flag := True):\n    pass\n"},
        {"kind": "code", "code": "print(flag)\n"},
    ])
    assert walrus[0][1]["dependencies"] == ["step_1"]
    assert walrus[2][1].bound_variables == ["flag"]

    matched = build_steps_from_cells([
        {"kind": "code", "code": "match {'a': 1}:\n    case {'a': value}:\n        pass\n"},
        {"kind": "code", "code": "print(value)\n"},
    ])
    assert matched[0][1]["dependencies"] == ["step_1"]
    assert matched[2][1].bound_variables == ["value"]

    caught = build_steps_from_cells([
        {"kind": "code", "code": "try:\n    pass\nexcept ValueError as err:\n    pass\n"},
        {"kind": "code", "code": "print(err)\n"},
    ])
    assert caught[0][1]["dependencies"] == ["step_1"]
    assert caught[2][1].bound_variables == ["err"]


def test_self_reassignment_still_references_upstream_variable():
    """F227：``df = df.dropna()`` 先读后写，仍应检出对上游 df 的依赖。"""
    steps, _schema, views, _warnings = build_steps_from_cells([
        {"kind": "code", "code": "df = load()\n"},
        {"kind": "code", "code": "df = df.dropna()\n"},
    ])
    assert steps[1]["dependencies"] == ["step_1"]
    assert views[1].bound_variables == ["df"]


def test_comprehension_target_is_local_but_iterable_is_free():
    """F227：推导式循环变量为局部绑定，不误报；最外层可迭代对象仍算自由引用。"""
    steps, _schema, views, _warnings = build_steps_from_cells([
        {"kind": "code", "code": "rows = load()\n"},
        {"kind": "code", "code": "out = [row.upper() for row in rows]\n"},
    ])
    assert steps[1]["dependencies"] == ["step_1"]
    assert views[1].bound_variables == ["rows"]

    # 循环变量与上游同名但仅用于推导式内部 → 不是跨格依赖。
    steps2, _schema2, views2, _warnings2 = build_steps_from_cells([
        {"kind": "code", "code": "row = 1\n"},
        {"kind": "code", "code": "out = [row.upper() for row in ['a']]\n"},
    ])
    assert steps2[1]["dependencies"] == []
    assert views2[1].bound_variables == []
