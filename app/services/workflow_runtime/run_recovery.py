"""WorkflowRun 失败续跑 / 对比差异重跑编排（ADR-0334 WP4/WP5）。

引擎面（``workflow_engine``）已具备全部执行语义：
- ``resume_run``：从失败处继续（completed 步种子复用 + 输入漂移拒绝）；
- ``rerun_steps``：从指定节点集增量重跑（节点+后代失效、上游指纹复用、
  可选 arg_overrides——WP5 差异重跑的参数注入点）。

本模块只做**编排与守卫**：typed 错误（422 词表）、run 状态守卫
（仅 failed 可续跑）、from_node 存在性 / DAG 无环校验、幂等（同一
(parent_run_id, resume_from_node) 的非 failed 子 run 直接返回——
双击/重试不产生第二条血缘）、peer 参数提取与受影响集计算。

复用口径（DECISIONS D4）：种子复用 = 引擎既有 fingerprint 门
（输入数据集指纹相等 + capability re-resolution 一致 + 产物可重建），
与 12-06 P2 修复后的复用行为同源——本模块不引入第二条复用路径。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import WorkflowRun
from app.services.workflow_runtime.compare import diff_runs

if TYPE_CHECKING:
    from app.schemas.project_schema import WorkflowStepSpec

logger = logging.getLogger(__name__)


class RunRecoveryError(Exception):
    """typed 续跑/差异重跑错误（路由映射见 ``HTTP_STATUS``）。"""

    HTTP_STATUS = {
        "RUN_NOT_FOUND": 404,
        "NODE_NOT_FOUND": 422,
        "CYCLE_DETECTED": 422,
        "WORKFLOW_MISMATCH": 422,
        "STEP_NOT_IN_DIFF": 422,
        "PEER_PARAMS_UNAVAILABLE": 422,
        "EMPTY_STEP_IDS": 422,
        # 前置条件冲突（非 failed run 等）沿用引擎面 409 语义。
        "RUN_NOT_RESUMABLE": 409,
        "RESUME_PRECONDITION_FAILED": 409,
    }

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.status = self.HTTP_STATUS.get(code, 400)


@dataclass(frozen=True)
class GraphFacts:
    """from_node 校验的纯数据结论（路由在 worker 线程内消费）。"""

    ok: bool
    code: str = ""
    detail: str = ""
    topo_order: Tuple[str, ...] = ()


def inspect_resume_target(
    graph_snapshot: Optional[Dict[str, Any]],
    from_node: str,
    *,
    validate_dag_fn: Callable[[List[WorkflowStepSpec]], List[str]],
) -> GraphFacts:
    """from_node 存在性 + 全图无环（纯函数，供 offloaded 校验调用）。

    ``validate_dag_fn`` = ``WorkflowEngine.validate_dag``（注入避免循环
    import）：环/缺失依赖 → CYCLE_DETECTED / NODE_NOT_FOUND（typed 422）。
    """
    steps = list((graph_snapshot or {}).get("steps", []))
    step_ids = {s.get("step_id") for s in steps if isinstance(s, dict)}
    if from_node not in step_ids:
        return GraphFacts(ok=False, code="NODE_NOT_FOUND",
                          detail=f"node '{from_node}' not in run graph")
    try:
        from app.schemas.project_schema import WorkflowStepSpec

        specs = [WorkflowStepSpec(**s) for s in steps]
        topo = validate_dag_fn(specs)
    except ValueError as exc:
        text = str(exc)
        if "Cycle" in text:
            return GraphFacts(ok=False, code="CYCLE_DETECTED", detail=text)
        return GraphFacts(ok=False, code="NODE_NOT_FOUND", detail=text)
    return GraphFacts(ok=True, topo_order=tuple(topo))


def find_idempotent_resume_child(
    db: Session,
    parent_run_id: str,
    resume_from_node: Optional[str],
) -> Optional[WorkflowRun]:
    """幂等查找：同 (parent, from_node) 且非 failed 的子 run。

    completed → 复用返回（重放语义）；pending/running → 返回在途子 run
    （双击不双跑）；failed/cancelled → None（cancelled 是用户显式放弃——
    绝不当幂等命中阻塞重试；新一次可续跑请求允许创建新子 run）。
    created_at 倒序取最新一条。
    """
    rows = list(
        db.execute(
            select(WorkflowRun)
            .where(
                WorkflowRun.parent_run_id == parent_run_id,
                WorkflowRun.resume_from_node == resume_from_node,
            )
            .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
        ).scalars().all()
    )
    for row in rows:
        if row.status not in ("failed", "cancelled"):
            return row
    return None


def extract_peer_step_args(
    peer: WorkflowRun,
    step_ids: List[str],
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """peer run 的 manifest 步骤参数提取（WP5 差异重跑的参数来源）。

    返回 (可用参数 {step_id: args}, 不可用 step_ids)。口径与
    ``compare._manifest_steps`` 一致：manifest.steps[].args；manifest
    缺失/该步无 args → 不可用（诚实降级，不编造参数）。
    """
    manifest = peer.run_manifest or {}
    steps = manifest.get("steps") if isinstance(manifest, dict) else None
    available: Dict[str, Dict[str, Any]] = {}
    for entry in steps or []:
        if not isinstance(entry, dict):
            continue
        sid = entry.get("step_id")
        if sid in step_ids and isinstance(entry.get("args"), dict):
            available[sid] = dict(entry["args"])
    missing = [sid for sid in step_ids if sid not in available]
    return available, missing


def diff_selected_steps(
    run: WorkflowRun,
    peer: WorkflowRun,
    step_ids: List[str],
) -> List[str]:
    """校验选中步骤确实在两 run 的差异集内（WP5 合同：从差异生成重跑）。"""
    diff = diff_runs(run, peer)
    changed = {c.step_id for c in diff.step_changes}
    unknown = [sid for sid in step_ids if sid not in changed]
    return unknown


__all__ = [
    "GraphFacts",
    "RunRecoveryError",
    "diff_selected_steps",
    "extract_peer_step_args",
    "find_idempotent_resume_child",
    "inspect_resume_target",
]
