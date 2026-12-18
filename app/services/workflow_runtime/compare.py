"""Workflow Run Compare —— 步骤级运行差异（ADR-0324，additive）。

``diff_runs(run_a, run_b)`` 是**纯函数**：输入两个 WorkflowRun 投影
（``app/models/project.py::WorkflowRun`` ORM 行、SimpleNamespace 或同形
dict 均可），输出 typed ``RunDiff``（pydantic）。不触 DB、不依赖引擎，
确定性保证：同一对输入无论调用多少次，``model_dump()`` 逐字节相等
（全部列表按键/索引排序，dict 键排序后比较）。

数据面（字段可得性审计见 planning BASELINE）：
- 步骤全集 = ``graph_snapshot.steps``（声明序）∪ ``run_manifest.steps``
  ∪ ``execution_trace[].step_id``；
- 状态：trace status → manifest step status 兜底；
- 耗时：trace ``duration_seconds``（float 秒）→ 整数毫秒（×1000 四舍五入）；
- 产物指纹：``run_manifest.artifacts`` 按 ``producing_step`` 聚合
  ``content_fingerprint``；
- 参数：manifest step ``args``（已脱敏）→ graph ``args_template`` 兜底；
- 输入绑定：graph 步骤 ``input_bindings``（``{arg: "step_id.output"}``）。
- 字段缺失 → 该维度 ``unavailable``（诚实降级，不编造）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

from pydantic import BaseModel, Field

#: 单 run 步骤数上界（与 typed DAG cap 一致；防御畸形快照）。
_MAX_STEPS = 64
#: 字符串字段投影截断（指纹/工具名等；响应体有界）。
_MAX_STR = 96


# ── 投影访问（ORM 行 / Namespace / dict 三态兼容）────────────────────────


def _get(run: Any, name: str, default: Any = None) -> Any:
    if run is None:
        return default
    if isinstance(run, Mapping):
        return run.get(name, default)
    return getattr(run, name, default)


def _as_dict(value: Any) -> Dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _clean_str(value: Any) -> str:
    return str(value)[:_MAX_STR] if value is not None else ""


# ── typed 契约 ───────────────────────────────────────────────────────────


class StepReorder(BaseModel):
    """共同步骤在两 run 声明序中的位次变化。"""

    step_id: str
    index_a: int
    index_b: int


class StepChange(BaseModel):
    """单步骤的差异（逐维度；未变化维度为 None / 空表）。"""

    step_id: str
    tool_a: Optional[str] = None
    tool_b: Optional[str] = None
    status_a: Optional[str] = None
    status_b: Optional[str] = None
    #: 整数毫秒（trace duration_seconds × 1000，四舍五入）。
    duration_ms_a: Optional[int] = None
    duration_ms_b: Optional[int] = None
    duration_delta_ms: Optional[int] = None
    #: 产物 content_fingerprint（manifest artifacts 聚合）。
    fingerprint_a: Optional[str] = None
    fingerprint_b: Optional[str] = None
    #: 参数（脱敏 args / args_template）变化的键（排序）。
    params_changed: List[str] = Field(default_factory=list)
    #: 输入绑定变化的键（排序）。
    bindings_changed: List[str] = Field(default_factory=list)
    #: 数据不可得的维度（诚实降级；命名与 StepChange 字段对应）。
    unavailable: List[str] = Field(default_factory=list)

    @property
    def has_change(self) -> bool:
        return bool(
            (self.status_a != self.status_b)
            or (self.duration_delta_ms not in (None, 0))
            or (self.fingerprint_a != self.fingerprint_b)
            or self.params_changed
            or self.bindings_changed
            or (self.tool_a != self.tool_b)
        )


class RunDiffSummary(BaseModel):
    counts_added: int = 0
    counts_removed: int = 0
    counts_reordered: int = 0
    counts_changed: int = 0
    counts_unchanged: int = 0
    status_a: str = ""
    status_b: str = ""
    graph_fingerprint_same: Optional[bool] = None
    run_fingerprint_same: Optional[bool] = None
    #: 本对比中不可得的维度名（排序去重；诚实降级，不编造数值）。
    unavailable_fields: List[str] = Field(default_factory=list)
    identical: bool = False


class RunDiff(BaseModel):
    run_a_id: str
    run_b_id: str
    same_workflow: Optional[bool] = None
    steps_added: List[str] = Field(default_factory=list)
    steps_removed: List[str] = Field(default_factory=list)
    steps_reordered: List[StepReorder] = Field(default_factory=list)
    step_changes: List[StepChange] = Field(default_factory=list)
    #: run 级 input_bindings 差异键（排序）。
    inputs_changed: List[str] = Field(default_factory=list)
    summary: RunDiffSummary = Field(default_factory=RunDiffSummary)


# ── 内部投影 ─────────────────────────────────────────────────────────────


def _graph_steps(run: Any) -> List[Dict[str, object]]:
    """声明序步骤（graph_snapshot.steps）。"""
    snapshot = _get(run, "graph_snapshot")
    steps = _as_list(_as_dict(snapshot).get("steps")) if isinstance(snapshot, Mapping) else []
    out: List[Dict[str, object]] = []
    for step in steps[:_MAX_STEPS]:
        if isinstance(step, Mapping) and step.get("step_id"):
            out.append(dict(step))
    return out


def _manifest(run: Any) -> Dict[str, object]:
    manifest = _get(run, "run_manifest")
    return _as_dict(manifest) if isinstance(manifest, Mapping) else {}


def _trace_steps(run: Any) -> Dict[str, Dict[str, object]]:
    """execution_trace 按 step_id 聚合（同 id 取最后一条）。"""
    out: Dict[str, Dict[str, object]] = {}
    for entry in _as_list(_get(run, "execution_trace")):
        if isinstance(entry, Mapping) and entry.get("step_id"):
            out[str(entry["step_id"])[:64]] = dict(entry)
    return out


def _manifest_steps(manifest: Dict[str, object]) -> Dict[str, Dict[str, object]]:
    out: Dict[str, Dict[str, object]] = {}
    for step in _as_list(manifest.get("steps")):
        if isinstance(step, Mapping) and step.get("step_id"):
            out[str(step["step_id"])[:64]] = dict(step)
    return out


def _artifact_fingerprints(manifest: Dict[str, object]) -> Dict[str, str]:
    """producing_step → content_fingerprint（同步骤多产物取排序后拼接的
    稳定投影——任一产物变化即指纹不同）。"""
    by_step: Dict[str, List[str]] = {}
    for art in _as_list(manifest.get("artifacts")):
        if not isinstance(art, Mapping):
            continue
        producer = art.get("producing_step")
        fp = art.get("content_fingerprint")
        if producer and fp:
            by_step.setdefault(str(producer)[:64], []).append(str(fp))
    return {k: ",".join(sorted(v)) for k, v in by_step.items()}


def _duration_ms(entry: Optional[Dict[str, object]]) -> Optional[int]:
    if not entry:
        return None
    seconds = entry.get("duration_seconds")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
        return None
    return int(round(seconds * 1000))


def _sorted_keys(diff: Mapping[str, Tuple[Any, Any]]) -> List[str]:
    return sorted(key for key, (a, b) in diff.items() if a != b)


# ── 纯函数 ───────────────────────────────────────────────────────────────


def diff_runs(run_a: Any, run_b: Any) -> RunDiff:
    """两 run 的步骤级差异（纯函数、确定性；语义见模块 docstring）。"""
    graph_a = _graph_steps(run_a)
    graph_b = _graph_steps(run_b)
    trace_a = _trace_steps(run_a)
    trace_b = _trace_steps(run_b)
    manifest_a = _manifest(run_a)
    manifest_b = _manifest(run_b)
    msteps_a = _manifest_steps(manifest_a)
    msteps_b = _manifest_steps(manifest_b)
    fps_a = _artifact_fingerprints(manifest_a)
    fps_b = _artifact_fingerprints(manifest_b)

    order_a = {s["step_id"]: i for i, s in enumerate(graph_a)}
    order_b = {s["step_id"]: i for i, s in enumerate(graph_b)}
    ids_a = set(order_a) | set(trace_a) | set(msteps_a)
    ids_b = set(order_b) | set(trace_b) | set(msteps_b)

    added = sorted(ids_b - ids_a)
    removed = sorted(ids_a - ids_b)
    common = sorted(ids_a & ids_b)

    reordered = sorted(
        (
            StepReorder(step_id=sid, index_a=order_a[sid], index_b=order_b[sid])
            for sid in common
            if sid in order_a and sid in order_b and order_a[sid] != order_b[sid]
        ),
        key=lambda r: r.step_id,
    )

    changes: List[StepChange] = []
    unchanged = 0
    unavailable_dims: set[str] = set()
    graph_by_id_a = {s["step_id"]: s for s in graph_a}
    graph_by_id_b = {s["step_id"]: s for s in graph_b}
    manifest_present = bool(manifest_a) and bool(manifest_b)
    trace_present = bool(trace_a) and bool(trace_b)

    for sid in common:
        g_a = graph_by_id_a.get(sid, {})
        g_b = graph_by_id_b.get(sid, {})
        t_a = trace_a.get(sid)
        t_b = trace_b.get(sid)
        m_a = msteps_a.get(sid, {})
        m_b = msteps_b.get(sid, {})
        unavailable: List[str] = []

        status_a = _clean_str(t_a.get("status") if t_a else m_a.get("status")) or None
        status_b = _clean_str(t_b.get("status") if t_b else m_b.get("status")) or None
        if not trace_present and not (m_a.get("status") or m_b.get("status")):
            unavailable.append("status")

        dur_a = _duration_ms(t_a)
        dur_b = _duration_ms(t_b)
        delta = (dur_b - dur_a) if (dur_a is not None and dur_b is not None) else None
        if dur_a is None or dur_b is None:
            unavailable.append("duration")

        fp_a = fps_a.get(sid)
        fp_b = fps_b.get(sid)
        if not manifest_present and not (fp_a or fp_b):
            unavailable.append("fingerprint")

        params_a = _as_dict(m_a.get("args")) or _as_dict(g_a.get("args_template"))
        params_b = _as_dict(m_b.get("args")) or _as_dict(g_b.get("args_template"))
        params_changed = _sorted_keys({
            k: (params_a.get(k), params_b.get(k)) for k in set(params_a) | set(params_b)
        })

        bind_a = _as_dict(g_a.get("input_bindings"))
        bind_b = _as_dict(g_b.get("input_bindings"))
        bindings_changed = _sorted_keys({
            k: (bind_a.get(k), bind_b.get(k)) for k in set(bind_a) | set(bind_b)
        })

        change = StepChange(
            step_id=sid,
            tool_a=_clean_str(m_a.get("tool_name") or g_a.get("tool_name")) or None,
            tool_b=_clean_str(m_b.get("tool_name") or g_b.get("tool_name")) or None,
            status_a=status_a,
            status_b=status_b,
            duration_ms_a=dur_a,
            duration_ms_b=dur_b,
            duration_delta_ms=delta,
            fingerprint_a=fp_a,
            fingerprint_b=fp_b,
            params_changed=params_changed,
            bindings_changed=bindings_changed,
            unavailable=unavailable,
        )
        if change.has_change:
            changes.append(change)
        else:
            unchanged += 1
        unavailable_dims.update(change.unavailable)

    inputs_a = _as_dict(_get(run_a, "input_bindings"))
    inputs_b = _as_dict(_get(run_b, "input_bindings"))
    inputs_changed = _sorted_keys({
        k: (inputs_a.get(k), inputs_b.get(k)) for k in set(inputs_a) | set(inputs_b)
    })

    gf_a = _clean_str(manifest_a.get("graph_fingerprint")) or None
    gf_b = _clean_str(manifest_b.get("graph_fingerprint")) or None
    rf_a = _clean_str(_get(run_a, "run_fingerprint")) or None
    rf_b = _clean_str(_get(run_b, "run_fingerprint")) or None
    identical = not (added or removed or reordered or changes or inputs_changed)
    summary = RunDiffSummary(
        counts_added=len(added),
        counts_removed=len(removed),
        counts_reordered=len(reordered),
        counts_changed=len(changes),
        counts_unchanged=unchanged,
        status_a=_clean_str(_get(run_a, "status")),
        status_b=_clean_str(_get(run_b, "status")),
        graph_fingerprint_same=(gf_a == gf_b) if (gf_a or gf_b) else None,
        run_fingerprint_same=(rf_a == rf_b) if (rf_a or rf_b) else None,
        unavailable_fields=sorted(unavailable_dims),
        identical=identical,
    )

    return RunDiff(
        run_a_id=_clean_str(_get(run_a, "id")),
        run_b_id=_clean_str(_get(run_b, "id")),
        same_workflow=(
            _clean_str(_get(run_a, "workflow_id")) == _clean_str(_get(run_b, "workflow_id"))
            if (_get(run_a, "workflow_id") or _get(run_b, "workflow_id"))
            else None
        ),
        steps_added=added,
        steps_removed=removed,
        steps_reordered=reordered,
        step_changes=changes,
        inputs_changed=inputs_changed,
        summary=summary,
    )
