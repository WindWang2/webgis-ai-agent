"""整条单元格流 → Workflow 草稿（ADR-0348 WP5）。

复用 ``workflow_compiler.from_session`` 的投影纪律（只读消费，不发明
第二格式）：
- 用户原文（cell code）→ ``args_template`` 字面默认 + 同名登记进
  ``inputs_schema.properties["{step_id}.code"]``（from_session 的用户原文
  口径 —— 代码字符串一律视为自由文本）；
- 数据依赖 = 单元格间**变量引用**：ast 提取每格 assigned / loaded 名字，
  后格引用最近上游格的赋值 → ``dependencies = [step_i]``；变量→上游输出
  的绑定语义记录在 ``input_roles`` 元数据（运行期不得展开为 execute_python
  的未知工具参数 —— review P1-10）；
- 说明块（note）不生成步骤（文档单元不参与执行）；
- 步数帽 64（超限 typed 拒绝，不静默截断）；产物经
  ``WorkflowEngine.validate_dag`` + ``ProjectService.save_workflow`` 落
  ``workflows`` 表。
"""
from __future__ import annotations

import ast
import builtins
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence, TypedDict

from app.services.workflow_compiler.from_session import compile_fingerprint

logger = logging.getLogger(__name__)

_MAX_STEPS = 64

_BUILTIN_NAMES = frozenset(dir(builtins))


class EmptyFlowError(Exception):
    """单元格流里没有任何可编译的 code 单元。"""


class TooManyStepsError(Exception):
    """代码单元格超过 64 步帽（typed 拒绝，不静默截断）。"""


@dataclass
class FlowStepView:
    """响应投影：步骤 + 依赖边 + 变量绑定。"""

    step_id: str
    dependencies: list[str] = field(default_factory=list)
    bound_variables: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "step_id": self.step_id,
            "dependencies": list(self.dependencies),
            "bound_variables": list(self.bound_variables),
        }


class _FlowGraphNode(TypedDict):
    step_id: str
    label: str
    bound_variables: list[str]
    dependencies: list[str]


class _FlowGraphEdge(TypedDict):
    from_step: str
    to_step: str
    variables: list[str]


class _FlowGraphPreview(TypedDict):
    nodes: list[_FlowGraphNode]
    edges: list[_FlowGraphEdge]
    warnings: list[dict[str, str]]


def _assigned_names(code_text: str) -> set[str]:
    """本格绑定的名字（保守闭集：Assign/AnnAssign/AugAssign/For/With/def/class/import）。"""
    assigned: set[str] = set()
    try:
        tree = ast.parse(code_text)
    except (SyntaxError, ValueError):
        return assigned

    def _bind_target(node: ast.AST) -> None:
        if isinstance(node, ast.Name):
            assigned.add(node.id)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for element in node.elts:
                _bind_target(element)
        elif isinstance(node, ast.Starred):
            _bind_target(node.value)
        # Attribute / Subscript 目标绑定的是对象成员而非名字，不进集合。

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                _bind_target(target)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            _bind_target(node.target)
        elif isinstance(node, ast.For):
            _bind_target(node.target)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    _bind_target(item.optional_vars)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            assigned.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assigned.add(alias.asname or alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assigned.add(alias.asname or alias.name)
    return assigned


def _loaded_names(code_text: str) -> set[str]:
    """本格读取的名字（ast.Load 上下文；排除内置名 —— 内置引用不产生依赖）。"""
    loaded: set[str] = set()
    try:
        tree = ast.parse(code_text)
    except (SyntaxError, ValueError):
        return loaded
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            name = node.id
            if name not in _BUILTIN_NAMES:
                loaded.add(name)
    return loaded


def build_steps_from_cells(
    cells: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[FlowStepView], list[dict[str, str]]]:
    """工作台单元格流 → (steps 原始 dict 列表, inputs_schema, 投影, warnings)。

    纯函数（无 IO / 无落库）—— 依赖边推导的权威实现，测试锚点在此。
    """
    steps: list[dict[str, Any]] = []
    views: list[FlowStepView] = []
    warnings: list[dict[str, str]] = []
    inputs_properties: dict[str, Any] = {}
    assigned_by_step: list[set[str]] = []

    code_cells = [c for c in cells if isinstance(c, dict) and c.get("kind") != "note"]
    if not code_cells:
        raise EmptyFlowError("no executable (code) cells in the workbench flow")
    if len(code_cells) > _MAX_STEPS:
        raise TooManyStepsError(f"flow has {len(code_cells)} code cells (max {_MAX_STEPS})")

    for cell in cells:
        if not isinstance(cell, dict) or cell.get("kind") == "note":
            continue
        code_text = cell.get("code")
        if not isinstance(code_text, str):
            raise ValueError("cell code must be a string")
        index = len(steps) + 1
        step_id = f"step_{index}"

        dependencies: list[str] = []
        # 变量绑定是编辑器元数据；运行期 input_bindings 会展开成工具参数，
        # execute_python 不接受 df/out 等未知参数，故必须保持为空。
        input_roles: dict[str, str] = {}
        bound_variables: list[str] = []
        loaded = _loaded_names(code_text)
        # 最近上游优先：同名字多次绑定时，数据语义取最近的赋值格。
        for upstream_index in range(len(assigned_by_step) - 1, -1, -1):
            upstream_id = f"step_{upstream_index + 1}"
            hits = sorted(loaded & assigned_by_step[upstream_index])
            if not hits:
                continue
            still_unbound = [name for name in hits if name not in input_roles]
            if not still_unbound:
                continue
            if upstream_id not in dependencies:
                dependencies.append(upstream_id)
            for name in still_unbound:
                input_roles[name] = f"{upstream_id}.output"
                bound_variables.append(name)
        # input_roles 已命中的名字不再被更早的上游重复绑定（就近原则）。

        steps.append({
            "step_id": step_id,
            "tool_name": "execute_python",
            "args_template": {"code": code_text},
            "input_bindings": {},
            "input_roles": input_roles,
            "dependencies": dependencies,
            "execution_policy": {"timeout_s": 150},
            "output_names": ["stdout", "artifacts"],
            "retry_policy": {},
            "capability": "python_code_execution",
            "description": f"Compiled from workbench cell {index}",
        })
        views.append(FlowStepView(
            step_id=step_id,
            dependencies=list(dependencies),
            bound_variables=bound_variables,
        ))
        # 用户原文口径（from_session）：代码字面默认进 args_template 的同时
        # 命名输入参数（键带 step 前缀防跨步骤覆盖）。
        inputs_properties[f"{step_id}.code"] = {
            "type": "string",
            "default": code_text,
            "step_id": step_id,
            "arg": "code",
        }
        assigned_by_step.append(_assigned_names(code_text))

    inputs_schema: dict[str, Any] = {"type": "object"}
    if inputs_properties:
        inputs_schema["properties"] = inputs_properties
    return steps, inputs_schema, views, warnings


async def save_flow_as_workflow(
    *,
    session_id: str,
    project_id: str,
    db: Any,
    user_id: Optional[str],
    org_id: Any = None,
    name: Optional[str] = None,
    cells: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """单元格流 → DAG 校验 + 落库（workflows 表，version=1）→ 响应投影。"""
    steps, inputs_schema, views, warnings = build_steps_from_cells(cells)
    from app.schemas.project_schema import WorkflowCreate, WorkflowGraphSpec, WorkflowStepSpec
    from app.services.workflow_engine import WorkflowEngine

    # build_steps_from_cells 产出 dict；落库/指纹/校验统一既有 WorkflowStepSpec
    # 形状（compile_fingerprint 消费属性，不能直接吃 dict）。
    step_specs = [WorkflowStepSpec(**step) for step in steps]
    WorkflowEngine.validate_dag(step_specs)
    fingerprint = compile_fingerprint(step_specs)
    metadata: dict[str, object] = {
        "compilation": {
            "source": "python_workbench_flow",
            "draft": True,
            "session_id": session_id,
            "fingerprint": fingerprint,
            "source_cells": len(views),
        },
    }
    display_name = (name or "").strip() or f"Workbench flow {session_id[:12]}"
    create = WorkflowCreate(
        name=display_name[:255],
        description=f"Compiled from python workbench cell flow ({session_id}).",
        graph_spec=WorkflowGraphSpec(steps=step_specs, metadata=metadata),
        inputs_schema=inputs_schema,
        created_from_session=session_id,
    )
    # db 是同步 Session（路由 get_db）—— ProjectService.save_workflow 是
    # 同步 ORM 路径；不能丢进 to_thread（session 非线程安全）。
    workflow = _save(
        db=db, project_id=project_id, create=create, user_id=user_id, org_id=org_id,
    )
    return {
        "workflow_id": str(workflow.id),
        "project_id": str(project_id),
        "name": display_name[:255],
        "fingerprint": fingerprint,
        "steps": [view.to_dict() for view in views],
        "warnings": warnings,
    }


class ProjectNotWritableError(Exception):
    """项目不存在或当前用户不可写（与 from_session 同语义 → HTTP 404）。"""


def _save(*, db: Any, project_id: str, create: Any, user_id: Optional[str], org_id: Any) -> Any:
    from app.services.project_service import ProjectService

    workflow = ProjectService.save_workflow(
        db=db, project_id=project_id, workflow_data=create,
        user_id=user_id, org_id=org_id)
    if workflow is None:
        raise ProjectNotWritableError("project not found or not writable")
    return workflow


def preview_flow_graph(cells: Sequence[dict[str, object]]) -> _FlowGraphPreview:
    """单元格流 → ``{nodes, edges, warnings}``（ADR-0358 WP5 依赖图数据面）。

    与 ``save_flow_as_workflow`` 共用 ``build_steps_from_cells``（另存工作流
    的步骤与依赖边推导权威）—— preview 是其**只读**投影：不校验 DAG、
    不落库、不建工作流。动态 globals / eval 无法静态捕获的既有口径不变。
    """
    steps, _schema, views, warnings = build_steps_from_cells(cells)
    nodes: list[_FlowGraphNode] = [
        {
            "step_id": view.step_id,
            "label": f"step {view.step_id.split('_', 1)[-1]}",
            "bound_variables": list(view.bound_variables),
            "dependencies": list(view.dependencies),
        }
        for view in views
    ]
    edges: list[_FlowGraphEdge] = []
    for step in steps:
        roles: dict[str, str] = step.get("input_roles") or {}
        by_upstream: dict[str, list[str]] = {}
        for name, role in roles.items():
            upstream = str(role).split(".", 1)[0]
            by_upstream.setdefault(upstream, []).append(name)
        for upstream, names in sorted(by_upstream.items()):
            edges.append({
                "from_step": upstream,
                "to_step": step["step_id"],
                "variables": sorted(names),
            })
    return {"nodes": nodes, "edges": edges, "warnings": warnings}


__all__ = [
    "EmptyFlowError",
    "TooManyStepsError",
    "ProjectNotWritableError",
    "FlowStepView",
    "build_steps_from_cells",
    "save_flow_as_workflow",
    "preview_flow_graph",
]
