"""会话轨迹 → Workflow 草稿（ADR-0317）。

数据源（只读）：
- 成功序列：turn journal（ADR-0268）``tool_succeeded`` 事实，因果序，
  ``causal_id`` = tool_call_id，``detail`` 携带 ``tool`` / ``ref`` /
  ``capabilities``（journal detail 不含参数——参数权威源是 assistant
  消息的 ``tool_calls`` JSON，按 call_id 精确配对）。
- 失败 / 取消 / 迟到的调用不进配方（只编译成功事实）。

投影纪律（与 gis_harness.workflow_promotion 同款）：
- 产物是既有 ``WorkflowCreate/WorkflowGraphSpec/WorkflowStepSpec`` 面，
  不发明第二格式；会话绑定键不进 args_template；
- ``ref:`` 参数值 → 上游步骤输出的 input_bindings + 依赖边（无 ref 关系
  的步骤保持独立节点，不造伪边）；
- 用户原文 → ``inputs_schema.properties`` 命名输入参数（args_template
  保留字面默认，运行语义零改动）；
- 步数帽 64，截断即诚实 warning；
- 估验复用 workflow_runtime（纯同步零 IO），失败 fail-open。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.schemas.project_schema import (
    WorkflowCreate,
    WorkflowGraphSpec,
    WorkflowStepSpec,
)
from app.services.governor.contract import Dimension

logger = logging.getLogger(__name__)

_MAX_STEPS = 64
_MAX_MESSAGE_ROWS = 500
_MAX_JOURNAL_ROWS = 200
#: journal detail 无参数——参数从 assistant 消息 tool_calls JSON 配对。
_SESSION_BOUND_ARG_KEYS = ("bound_ref", "status", "resolved_tool", "resolved_algorithm")
_SUCCESS_KIND = "tool_succeeded"
_JOURNAL_KINDS = ("tool_started", "tool_succeeded", "tool_failed", "tool_late")

_FREE_TEXT_RE = re.compile(r"\s")
_CJK_RANGE = ("\u4e00", "\u9fff")


class EmptyTraceError(Exception):
    """会话轨迹里没有可编译的成功工具调用（或账本不可读）。"""


class MissingToolCallArgsError(ValueError):
    """成功调用缺少记录的参数（tool_calls 消息缺失/不可读）→ 拒绝编译落库。"""

    code = "WORKFLOW_COMPILE_MISSING_ARGS"

    def __init__(self, call_ids: Sequence[str]) -> None:
        self.call_ids = list(call_ids)
        detail = ", ".join(str(cid) for cid in self.call_ids[:8])
        more = f" (+{len(self.call_ids) - 8} more)" if len(self.call_ids) > 8 else ""
        super().__init__(
            "successful tool calls have no recorded arguments; "
            f"refusing to compile a workflow with empty args: {detail}{more}"
        )


@dataclass
class CompiledCall:
    """一次成功工具调用的编译视图。"""

    tool_name: str
    tool_call_id: str
    turn_id: str
    args: Dict[str, Any] = field(default_factory=dict)
    produced_ref: str = ""
    capability: Optional[str] = None


@dataclass
class CompileTrace:
    calls: List[CompiledCall]
    warnings: List[Dict[str, str]] = field(default_factory=list)
    missing_args_call_ids: List[str] = field(default_factory=list)


@dataclass
class SessionCompileResult:
    workflow: Any  # Workflow ORM 行（ProjectService.save_workflow 产物）
    estimate: Dict[str, Any]
    warnings: List[Dict[str, str]]
    fingerprint: str


def _warn(warnings: List[Dict[str, str]], code: str, message: str,
          step_id: str = "") -> None:
    entry: Dict[str, str] = {"code": code, "message": message[:200]}
    if step_id:
        entry["step_id"] = step_id
    warnings.append(entry)


def _is_user_text(value: Any) -> bool:
    """用户原文启发式：含空白/CJK 或超长字符串视为自由文本（确定性）。"""
    if not isinstance(value, str):
        return False
    if len(value) > 64:
        return True
    if _FREE_TEXT_RE.search(value):
        return True
    lo, hi = _CJK_RANGE
    return any(lo <= ch <= hi for ch in value)


def extract_successful_calls(
    events: Sequence[Dict[str, Any]],
    *,
    turn_ids: Optional[Sequence[str]] = None,
    args_by_call_id: Optional[Dict[str, Dict[str, Any]]] = None,
) -> CompileTrace:
    """journal 事件 → 成功调用序列（纯函数）。

    只保留 ``kind == tool_succeeded``（失败/取消/迟到自然排除）；
    ``turn_ids`` 给定时只保留这些 turn；参数按 ``causal_id`` 从
    ``args_by_call_id`` 配对，缺失降级为空 args + warning。
    """
    warnings: List[Dict[str, str]] = []
    wanted_turns = set(turn_ids or [])
    args_index = args_by_call_id or {}
    calls: List[CompiledCall] = []
    missing_args_call_ids: List[str] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        if str(event.get("kind") or "") != _SUCCESS_KIND:
            continue
        detail = event.get("detail") or {}
        if not isinstance(detail, dict):
            continue
        tool = str(detail.get("tool") or "").strip()
        if not tool:
            continue
        turn_id = str(event.get("turn_id") or "")
        if wanted_turns and turn_id not in wanted_turns:
            continue
        call_id = str(event.get("causal_id") or "")
        args: Dict[str, Any] = {}
        if call_id and call_id in args_index and isinstance(args_index[call_id], dict):
            args = dict(args_index[call_id])
        elif call_id:
            missing_args_call_ids.append(call_id)
            _warn(warnings, "missing_args",
                  f"tool call {call_id} has no recorded arguments; "
                  f"compiled with empty args", step_id=tool)
        caps = detail.get("capabilities")
        capability = str(caps[0]) if isinstance(caps, list) and caps else None
        calls.append(CompiledCall(
            tool_name=tool, tool_call_id=call_id, turn_id=turn_id,
            args=args, produced_ref=str(detail.get("ref") or ""),
            capability=capability))
    if not calls:
        raise EmptyTraceError("no successful tool calls in session trace")
    return CompileTrace(
        calls=calls,
        warnings=warnings,
        missing_args_call_ids=missing_args_call_ids,
    )


def dedupe_consecutive(
    calls: Sequence[CompiledCall],
) -> Tuple[List[CompiledCall], List[Dict[str, str]]]:
    """同工具同参数的**连续**重复合并为一（纯函数，非连续保留）。"""
    out: List[CompiledCall] = []
    warnings: List[Dict[str, str]] = []
    for call in calls:
        prev = out[-1] if out else None
        if (prev is not None and prev.tool_name == call.tool_name
                and prev.args == call.args):
            _warn(warnings, "deduped_repeat",
                  f"consecutive identical call of {call.tool_name} merged")
            continue
        out.append(call)
    return out, warnings


def build_steps(
    trace: CompileTrace,
) -> Tuple[List[WorkflowStepSpec], Dict[str, Any], List[Dict[str, str]]]:
    """成功调用序列 → (steps, inputs_schema, warnings)（纯函数，确定性）。

    - ``ref:`` 值 → 上游步骤输出的 input_bindings + 依赖边；找不到上游
      保留字面 + warning（unbound_ref）；
    - 用户原文 → inputs_schema.properties 命名输入参数（默认值字面保留）；
    - 其余参数保留字面默认；会话绑定键剔除；
    - 无 ref 关系的步骤保持独立节点（不造伪边），调用顺序 = 列表序。
    """
    warnings = list(trace.warnings)
    steps: List[WorkflowStepSpec] = []
    ref_producer: Dict[str, str] = {}
    inputs_properties: Dict[str, Any] = {}
    for call in trace.calls:
        if len(steps) >= _MAX_STEPS:
            _warn(warnings, "steps_truncated",
                  f"trace truncated at {_MAX_STEPS} steps")
            break
        step_id = f"step_{len(steps) + 1}"
        args_template: Dict[str, Any] = {}
        input_bindings: Dict[str, str] = {}
        dependencies: List[str] = []
        step_properties: Dict[str, Any] = {}
        for raw_key, raw_value in call.args.items():
            key = str(raw_key)
            if key in _SESSION_BOUND_ARG_KEYS:
                continue
            value = raw_value
            if isinstance(value, str) and value.startswith("ref:"):
                upstream = ref_producer.get(value)
                if upstream:
                    input_bindings[key] = f"{upstream}.output"
                    if upstream not in dependencies:
                        dependencies.append(upstream)
                    continue
                _warn(warnings, "unbound_ref",
                      f"arg {key} of {call.tool_name} references "
                      f"{value[:64]} but no upstream step produced it; "
                      f"kept literal", step_id=step_id)
            if _is_user_text(value):
                # 命名输入参数：schema 记录默认值；args_template 保留同一
                # 字面默认——运行语义零改动，编辑器按 schema 渲染可编辑字段。
                # 键带 step_id 前缀：跨步骤同名参数不互相覆盖（review P2-1）。
                step_properties[f"{step_id}.{key}"] = {
                    "type": "string", "default": value,
                    "step_id": step_id, "arg": key,
                }
            args_template[key] = value
        if step_properties:
            inputs_properties.update(step_properties)
        if call.produced_ref:
            ref_producer.setdefault(call.produced_ref, step_id)
        steps.append(WorkflowStepSpec(
            step_id=step_id,
            tool_name=call.tool_name,
            args_template=args_template,
            input_bindings=input_bindings,
            dependencies=dependencies,
            output_names=["output"],
            capability=call.capability,
            description=(
                f"Compiled from session call "
                f"{call.tool_call_id or call.tool_name}"),
        ))
    inputs_schema: Dict[str, Any] = {"type": "object"}
    if inputs_properties:
        inputs_schema["properties"] = inputs_properties
    return steps, inputs_schema, warnings


def compile_fingerprint(steps: Sequence[WorkflowStepSpec]) -> str:
    """步骤指纹（sha256，不含时间戳/元数据）——同会话两次编译必须一致。"""
    canonical = [
        {
            "step_id": s.step_id,
            "tool_name": s.tool_name,
            "args_template": s.args_template,
            "input_bindings": s.input_bindings,
            "dependencies": list(s.dependencies),
            "input_roles": dict(s.input_roles),
        }
        for s in steps
    ]
    payload = json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _dim_expected(est: Any, dim: Dimension) -> Optional[float]:
    try:
        d = est.dim(dim)
    except Exception:  # noqa: BLE001 — 估算缺维诚实留空
        return None
    expected = getattr(d, "expected", None)
    return float(expected) if expected is not None else None


def estimate_payload(
    steps: Sequence[WorkflowStepSpec],
    *,
    limits: Optional[Dict[Any, float]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """workflow_runtime 估验投影（只读消费；失败 fail-open + warning）。"""
    warnings: List[Dict[str, str]] = []
    nodes = [
        {"node_id": s.step_id, "kind": "transform",
         "capability": s.capability, "optional": False}
        for s in steps
    ]
    edges = [
        {"from_node": dep, "to_node": s.step_id}
        for s in steps for dep in s.dependencies
    ]
    dag = {
        "nodes": nodes,
        "edges": edges,
        "primary_output": steps[-1].step_id if steps else "",
    }
    node_estimates: List[Dict[str, Any]] = []
    try:
        from app.services.workflow_runtime.estimate import (
            execution_priority_for_node,
            resource_estimate_for_workflow_node,
        )
        for node in nodes:
            est = resource_estimate_for_workflow_node(node)
            node_estimates.append({
                "node_id": node["node_id"],
                "priority": str(execution_priority_for_node(node)),
                "wall_exp_s": _dim_expected(est, Dimension.WALL_TIME_S),
                "peak_mem_exp_bytes": _dim_expected(
                    est, Dimension.MEMORY_BYTES),
            })
    except Exception as exc:  # noqa: BLE001 — fail-open（driver.py 先例）
        logger.warning("[workflow_compiler] node estimate failed: %s", exc)
        _warn(warnings, "estimate_failed",
              f"per-node estimate failed: {exc}")
    admission: Dict[str, Any] = {"mode": "off", "violations": []}
    try:
        from app.services.workflow_runtime.plan_feasibility import (
            evaluate_plan,
            workflow_plan_limits,
        )
        feasibility = evaluate_plan(
            dag, max_parallel=1,
            limits=limits if limits is not None else workflow_plan_limits())
        admission = dict(feasibility.to_bounded_dict())
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workflow_compiler] plan feasibility failed: %s", exc)
        _warn(warnings, "estimate_failed",
              f"plan feasibility check failed: {exc}")
    return {"nodes": node_estimates, "admission": admission}, warnings


async def _read_journal(
    session_id: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """turn journal **尾部**事实读（latest_first 尾窗再反转为因果序；有界）。

    >200 事件的会话编译最近 200 条（叠加 64 步帽 = 最近 64 个调用），
    触发 ``journal_truncated`` warning——绝不静默丢弃用户新完成的工作
    （review P1-1；与 ledger 自身尾读语义同源）。
    """
    from app.services.turn_journal.ledger import MAX_JOURNAL_QUERY, TurnEventLedger

    ledger = TurnEventLedger()
    warnings: List[Dict[str, str]] = []
    limit = min(_MAX_JOURNAL_ROWS, MAX_JOURNAL_QUERY)
    try:
        events = await ledger.list_events(
            session_id, kinds=list(_JOURNAL_KINDS),
            limit=limit, latest_first=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[workflow_compiler] journal unavailable for %s: %s",
            session_id, exc)
        raise EmptyTraceError("session trace journal unavailable") from exc
    if len(events) >= limit:
        _warn(warnings, "journal_truncated",
              f"session trace capped at the most recent {limit} events; "
              f"older calls were not compiled")
    return events, warnings


def _load_tool_call_args(db: Any, session_id: str) -> Dict[str, Dict[str, Any]]:
    """assistant 消息 tool_calls JSON → {call_id: arguments}（同步、有界）。

    F228：读取**最近** ``_MAX_MESSAGE_ROWS`` 条带 tool_calls 的消息（倒序
    LIMIT 后反转回因果序），而非最早的 500 条 —— 长会话里 journal 选中的
    最近调用必须能配对到参数。
    """
    from sqlalchemy import select

    from app.models.db_model import Message

    rows = list(
        db.execute(
            select(Message.tool_calls)
            .where(
                Message.conversation_id == session_id,
                Message.role == "assistant",
                Message.tool_calls.isnot(None),
            )
            .order_by(Message.id.desc())
            .limit(_MAX_MESSAGE_ROWS)
        ).scalars().all()
    )
    index: Dict[str, Dict[str, Any]] = {}
    for payload in reversed(rows):
        if not isinstance(payload, list):
            continue
        for call in payload:
            if not isinstance(call, dict):
                continue
            call_id = str(call.get("id") or "")
            if not call_id or call_id in index:
                continue
            function = call.get("function")
            arguments = (
                function.get("arguments")
                if isinstance(function, dict) else None)
            if isinstance(arguments, dict):
                index[call_id] = dict(arguments)
            elif isinstance(arguments, str):
                try:
                    parsed = json.loads(arguments)
                except ValueError:
                    parsed = {}
                index[call_id] = parsed if isinstance(parsed, dict) else {}
    return index


class ProjectNotWritableError(Exception):
    """项目不存在或当前用户不可写（与姊妹路由语义一致 → HTTP 404）。"""


def _validate_and_save(
    *,
    project_id: str,
    create: WorkflowCreate,
    user_id: Optional[str],
    org_id: Any,
    db: Any,
) -> Any:
    """DAG 校验 + 落库（save_workflow：version=1 + 首修订同事务）。"""
    from app.services.project_service import ProjectService
    from app.services.workflow_engine import WorkflowEngine

    WorkflowEngine.validate_dag(create.graph_spec.steps)
    workflow = ProjectService.save_workflow(
        db=db, project_id=project_id, workflow_data=create,
        user_id=user_id, org_id=org_id)
    if workflow is None:
        raise ProjectNotWritableError("project not found or not writable")
    return workflow


async def compile_session_to_workflow(
    *,
    session_id: str,
    project_id: str,
    db: Any,
    user_id: Optional[str],
    org_id: Any = None,
    turn_ids: Optional[Sequence[str]] = None,
    name: Optional[str] = None,
) -> SessionCompileResult:
    """会话轨迹 → Workflow 草稿（version=1）+ 估验（编排入口）。"""
    events, journal_warnings = await _read_journal(session_id)
    args_index = await asyncio.to_thread(_load_tool_call_args, db, session_id)
    trace = extract_successful_calls(
        events, turn_ids=turn_ids, args_by_call_id=args_index)
    # F228：缺参不再仅告警后落一个 args_template={} 的坏工作流 —— 阻断保存。
    if trace.missing_args_call_ids:
        raise MissingToolCallArgsError(trace.missing_args_call_ids)
    calls, dedup_warnings = dedupe_consecutive(trace.calls)
    trace = CompileTrace(calls=calls, warnings=trace.warnings + dedup_warnings)
    steps, inputs_schema, warnings = build_steps(trace)
    warnings = journal_warnings + warnings
    fingerprint = compile_fingerprint(steps)
    estimate, estimate_warnings = estimate_payload(steps)
    warnings = warnings + estimate_warnings
    metadata = {
        "compilation": {
            "source": "session_trace",
            "draft": True,
            "session_id": session_id,
            "fingerprint": fingerprint,
            "source_calls": len(trace.calls),
        },
    }
    display_name = (name or "").strip() or f"Session workflow {session_id[:12]}"
    create = WorkflowCreate(
        name=display_name[:255],
        description=f"Compiled from successful session trace ({session_id}).",
        graph_spec=WorkflowGraphSpec(steps=steps, metadata=metadata),
        inputs_schema=inputs_schema,
        created_from_session=session_id,
    )
    workflow = await asyncio.to_thread(
        _validate_and_save, project_id=project_id, create=create,
        user_id=user_id, org_id=org_id, db=db)
    return SessionCompileResult(
        workflow=workflow, estimate=estimate, warnings=warnings,
        fingerprint=fingerprint)
