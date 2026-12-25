"""Workflow Runtime V5 —— 服务门面（API 与 chat 集成的唯一入口）。

职责（架构 §8/§9/§11）：编译→注册→实例化→驱动→变更→取消→投影。
事实源纪律：

- 注册时 re-emit 比对指纹（包内容事实源 = V4 编译器）；
- ``record_tool_result`` 是 chat 路径唯一写入口：会话锁外、fail-open、
  单次 CAS（锁内长事务回归向量已消除 [R1-C3/M5]）；
- data 角色绑定复用 ``workflow_instance._derive_bound_refs`` 同一规则
  （不新造 role→ref 语义 [R1-M5]）。
"""
from __future__ import annotations

from app.contracts.workflow import (
    CancelNodesResult,
    CancelResult,
    ChangeResult,
    CloneResult,
    InstanceRecord,
    NodeSpec,
    RecomputePreview,
    RetryNodeResult,
    RetryResult,
    RunResult,
    WorkflowDAG,
    WorkflowNode,
)


import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, cast

from app.services.workflow_runtime import contracts as C
from app.services.workflow_runtime import machine as M
from app.services.workflow_runtime.recompute import ChangeApplier
from app.services.workflow_runtime.registry import PackageRegistry
from app.services.workflow_runtime.store import InstanceStore
from app.services.workflow_runtime.store import new_run_token

logger = logging.getLogger(__name__)

#: 总开关（chat 集成面；默认开 —— 注册/实例化/记录是 fail-open 附加事实）。
#: driver 的自动启动由 AUTORUN 独立控制（默认关：执行只走显式 API）。
def runtime_enabled() -> bool:
    return os.getenv("GIS_WORKFLOW_RUNTIME", "1") not in ("0", "false", "False")


def autorun_enabled() -> bool:
    return os.getenv("GIS_WORKFLOW_RUNTIME_AUTORUN", "0") in (
        "1", "true", "True")


class WorkflowRuntimeError(Exception):
    """typed 错误（code 机器可读）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class InstanceBusy(WorkflowRuntimeError):
    def __init__(self, instance_id: str, detail: str = ""):
        super().__init__("INSTANCE_BUSY", detail or instance_id)


def owner_scope_for(caller: Optional[Dict[str, Any]],
                    session_id: Optional[str] = None) -> str:
    """owner 域（复用 geocompute 同一实现 —— 单一哈希域纪律）。"""
    from app.services.geocompute.executor import owner_scope_for as _osf

    return _osf(caller, session_id)


def _resolve_owner_org(store: InstanceStore, owner_scope: str) -> str:
    """owner 域 → org（ADR-0139 内部兜底链：既有实例行 → default 桶）。"""
    from app.core import tenancy

    try:
        org = store.resolve_org_for_owner(owner_scope)
    except Exception:  # noqa: BLE001 - 兜底链绝不阻断实例化
        org = None
    if org:
        return str(org)
    from app.services.workflow_runtime.store import session_factory

    with session_factory() as db:
        return tenancy.get_or_create_default_org_id_sync(db)


class WorkflowRuntimeService:
    """门面（方法同步/异步与 I/O 对齐；store 经 to_thread 卸载）。"""

    def __init__(self, *, store: Optional[InstanceStore] = None,
                 registry: Optional[PackageRegistry] = None,
                 reuse_index: Any = None):
        self.store = store or InstanceStore()
        self.registry = registry or PackageRegistry()
        if reuse_index is None:
            from app.services.workflow_runtime.reuse import ReuseIndex

            reuse_index = ReuseIndex()
        self.reuse_index = reuse_index

    # ── 编译 → 注册 → 实例化 ─────────────────────────────────────────

    def compile_and_register(
        self, query: str, *, owner_scope: str, recipe_id: str = "",
        profile: Optional[Dict[str, Any]] = None, project_id: str = "",
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """确定性编译 + 包注册（draft）。返回 {package, compilation 摘要}。

        ``org_id``（ADR-0139）：REST 路径必传（effective org）；缺席时
        registry.register 内部按 owner 域锚定 + default 兜底。
        """
        from app.services.gis_harness.workflow_v4.compiler_v4 import (
            compile_workflow_v4,
        )
        from app.services.gis_harness.workflow_v4.package import (
            emit_workflow_package,
        )
        from app.services.workflow_runtime.fingerprints import (
            environment_fingerprint,
        )

        compilation = compile_workflow_v4(
            query, recipe_id=recipe_id or "", profile=profile)
        if not compilation.methodology_family:
            raise WorkflowRuntimeError(
                "METHODOLOGY_FAMILY_UNMAPPED", query[:120])
        package = emit_workflow_package(compilation)
        env_fp = environment_fingerprint(
            compiler_version=package.compiler_version,
            execution_plan_version=_plan_version(),
            methodology_fingerprint=package.methodology_fingerprint)
        row = self.registry.register(
            package, owner_scope=owner_scope,
            environment_fingerprint=env_fp, project_id=project_id,
            org_id=org_id)
        return {"package": row, "package_fingerprint": package.fingerprint,
                "methodology_family": package.methodology_family,
                "compiler_version": package.compiler_version}

    def instantiate(
        self, package_id: str, *, owner_scope: str, session_id: str = "",
        version: str = "", project_id: str = "",
        parent_instance_id: str = "", parent_node_id: str = "",
        batch_job_id: str = "", batch_child_key: str = "",
        visited_packages: Optional[List[str]] = None,
        org_id: Optional[str] = None, allow_validation: bool = False,
    ) -> InstanceRecord:
        """包 → 运行实例（全节点 PENDING；data 节点绑定由 attach/record 补齐）。

        ``org_id``（ADR-0139）：REST/子工作流/克隆路径必传（effective org
        或父实例 org）；缺席时按 owner 域锚定 + default 兜底。
        """
        from app.services.gis_harness.workflow_v4.package import (
            check_compatibility,
        )
        from app.services.gis_harness.workflow_v4.package import (
            WorkflowPackage,
        )

        row = self.registry.resolve(
            package_id, owner_scope=owner_scope, version=version,
            allow_validation=allow_validation, project_id=project_id)
        if row is None:
            raise WorkflowRuntimeError("PACKAGE_NOT_FOUND", package_id)
        pkg = WorkflowPackage(
            package_id=row["package_id"], version=row["version"],
            schema_version=row["schema_version"],
            compiler_version=row["compiler_version"],
            methodology_family=row["methodology_family"],
            recipe_fingerprint=row["recipe_fingerprint"],
            methodology_fingerprint=row["methodology_fingerprint"],
            compiled_form=row.get("compiled_form") or {},
            fingerprint=row["fingerprint"],
        )
        compat = check_compatibility(pkg)
        if not compat.compatible:
            raise WorkflowRuntimeError(
                compat.reason_code, compat.migration_hint or compat.detail)
        dag = (pkg.compiled_form or {}).get("typed_dag") or {}
        nodes: list[NodeSpec] = [
            {"node_id": str(n.get("node_id", "")),
             "optional": bool(n.get("optional", False))}
            for n in dag.get("nodes") or [] if n.get("node_id")
        ]
        if not nodes:
            raise WorkflowRuntimeError("EMPTY_DAG", package_id)
        # 同 plan 活实例 → superseded（防幽灵 RUNNING [R1-M6]；CAS：
        # revision 冲突 = 他写手已动，留待其终态语义，不覆盖）
        if session_id and not parent_instance_id:
            for old in self.store.list_session_instances(
                    session_id, owner_scope=owner_scope, active_only=True):
                if old["package_id"] == package_id:
                    self.store.update_instance(
                        old["instance_id"], owner_scope=owner_scope,
                        expected_revision=old["revision"],
                        fields={"status": C.InstanceStatus.SUPERSEDED,
                                "error_code": "SUPERSEDED_BY_NEW_INSTANCE"})
        inst = self.store.create_instance(
            package_id=row["package_id"],
            package_version=row["version"],
            package_fingerprint=row["fingerprint"],
            owner_scope=owner_scope,
            org_id=org_id or _resolve_owner_org(self.store, owner_scope),
            session_id=session_id,
            project_id=project_id, node_specs=nodes,
            parent_instance_id=parent_instance_id,
            parent_node_id=parent_node_id,
            batch_job_id=str(batch_job_id or "")[:64],
            batch_child_key=str(batch_child_key or "")[:96])
        if visited_packages:
            self.store.update_instance(
                inst["instance_id"], owner_scope=owner_scope,
                fields={"visited_packages": list(visited_packages)[:8]})
        return inst

    # ── 驱动 / 取消 / 变更 ───────────────────────────────────────────

    async def run_instance(
        self, instance_id: str, *, owner_scope: str,
        caller: Optional[Dict[str, Any]] = None,
        deadline_s: float = 60.0,
        node_params: Optional[Dict[str, Dict[str, Any]]] = None,
        node_timeout_s: Optional[float] = None,
        retry_policy: Optional[Any] = None,
        allow_validation: bool = False,
    ) -> RunResult:
        """显式执行入口（chat 路径绝不自动调用 —— AUTORUN 默认关）。

        V6：``node_timeout_s``（per-node 超时；None = 仅 run deadline 兜底）
        与 ``retry_policy``（RetryPolicy；None = 环境默认）经 driver 生效。
        """
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        from app.services.workflow_runtime.registry import is_validation_package

        if is_validation_package(inst.get("package_id")) and not allow_validation:
            raise WorkflowRuntimeError(
                "VALIDATION_PACKAGE_PRIVATE", "validation instances are private")
        if inst["status"] in (C.InstanceStatus.CANCELLED,
                              C.InstanceStatus.SUPERSEDED):
            raise InstanceBusy(instance_id, f"status={inst['status']}")
        if inst["status"] == C.InstanceStatus.FAILED:
            raise WorkflowRuntimeError("RETRY_REQUIRED", "Call retry_failed_nodes before rerunning a failed instance")
        if inst["status"] == C.InstanceStatus.SUCCEEDED:
            # 终态实例重驱（增量重算）：复位 running（CAS；竞争失败 = 他
            # driver 先行 → busy）
            reset = await asyncio.to_thread(
                self.store.update_instance, instance_id,
                owner_scope=owner_scope,
                expected_revision=inst["revision"],
                fields={"status": C.InstanceStatus.RUNNING,
                        "error_code": "", "error_detail": "",
                        # 残留取消旗标会把重驱立即打成 cancelled（R1-M3）
                        "cancel_requested": False,
                        "terminal_at": None})
            if reset is None:
                raise InstanceBusy(instance_id, "concurrent rerun")
        dag = await self._instance_dag(inst)
        from app.services.workflow_runtime.driver import Driver
        from app.services.workflow_runtime.dispatch import build_dispatcher
        from app.services.workflow_runtime.subworkflow import (
            SubworkflowExecutor,
        )

        driver = Driver(
            self.store, reuse_index=self.reuse_index,
            deadline_s=deadline_s, owner_scope=owner_scope, caller=caller,
            subworkflow_executor=SubworkflowExecutor(
                self, owner_scope=owner_scope, caller=caller,
                deadline_s=deadline_s,
                org_id=inst.get("org_id") or None),
            node_timeout_s=node_timeout_s, retry_policy=retry_policy,
            dispatcher=build_dispatcher(owner_scope=owner_scope,
                                        caller=caller))
        run_token = new_run_token()
        effective = node_params if node_params is not None \
            else await self._node_params(inst, dag)
        summary = await driver.run(
            instance_id, dag,
            node_params=effective,
            session_id=inst["session_id"], run_token=run_token,
            package_fingerprint=inst["package_fingerprint"],
            package_id=inst["package_id"])
        # 完成边界：drain pending changes（[R1-C3 修复] 门控为「非
        # RUNNING」—— drain 自身在仍有 RUNNING 节点时 no-op，唯一能生效
        # 的静止场景必须放行；实例终态由 driver 落库，run 单写者）。
        if summary.get("status") != C.InstanceStatus.RUNNING:
            applier = ChangeApplier(self.store, owner_scope=owner_scope)
            await applier.drain_pending(instance_id, dag)
        final = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        return {"run": summary,
                "instance": _safe_instance(final)}

    async def cancel_instance(
        self, instance_id: str, *, owner_scope: str,
    ) -> CancelResult:
        for _ in range(3):
            inst = await asyncio.to_thread(
                self.store.get_instance, instance_id, owner_scope)
            if inst is None:
                raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
            if inst["status"] in C.INSTANCE_TERMINAL_STATUSES:
                return {"cancelled": False, "status": inst["status"]}
            updated = await asyncio.to_thread(
                self.store.update_instance, instance_id, owner_scope=owner_scope,
                expected_revision=inst["revision"], fields={"cancel_requested": True})
            if updated is None:
                continue
            await asyncio.to_thread(
                self.store.append_event, instance_id,
                kind=C.EventKind.INSTANCE_CANCEL_REQUESTED,
                reason="INSTANCE_CANCEL", actor="api")
            return {"cancelled": True, "status": updated["status"]}
        raise InstanceBusy(instance_id, "concurrent cancellation; retry")

    async def cancel_nodes(
        self, instance_id: str, node_ids: List[str], *,
        owner_scope: str, actor: str = "api",
        include_descendants: bool = True,
    ) -> CancelNodesResult:
        """节点级取消（V6）：目标 + 后代闭包置持久取消旗标。

        - queued（PENDING/READY/STALE/BLOCKED）→ 旗标即取消事实（本进程
          driver 波界消费；恢复清扫兜底消费）；
        - running → 旗标经波界点燃在飞 cancel token（协作中止）；
        - 终态节点不追改（既成事实）。
        返回 {requested, flagged}（flagged = 实际置位成功的节点）。
        """
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        targets = [str(n) for n in node_ids if n]
        if not targets:
            raise WorkflowRuntimeError("NO_TARGET_NODES", "empty node_ids")
        known = {str(n.get("node_id", ""))
                 for n in (await self._instance_dag(inst)).get("nodes") or []}
        unknown = [t for t in targets if t not in known]
        if unknown:
            raise WorkflowRuntimeError(
                "NODE_NOT_IN_DAG", ",".join(unknown[:6])[:200])
        closure = set(targets)
        if include_descendants:
            closure |= M.downstream_closure(
                await self._instance_dag(inst), set(targets))
        flagged = await asyncio.to_thread(
            self.store.request_node_cancel, instance_id, sorted(closure),
            actor=actor)
        return {"requested": sorted(closure), "flagged": flagged}

    # ── clone / 重排（Phase E：partial rerun 正门）───────────────────

    async def clone_run(
        self, instance_id: str, *, owner_scope: str,
        session_id: Optional[str] = None,
        only_nodes: Optional[List[str]] = None,
        skip_nodes: Optional[List[str]] = None,
    ) -> CloneResult:
        """克隆运行（V6 Phase E）：同包同版本新实例（全 PENDING 起步）。

        - **skip unchanged 是复用索引的自由结论**：同 session + 同包指纹 +
          同参数 → 成功节点复用命中（零重算）；克隆不改写任何上游状态
          （诚实：复用 miss 就真算）；
        - ``only_nodes``：白名单（闭包外节点转 SKIPPED = 分支工作流）；
        - ``skip_nodes``：黑名单（转 SKIPPED，下游按依赖规则结算）；
        - 参数覆盖走 run_instance 的 node_params 入口（参数是执行输入，
          实例行不内嵌）；
        - clone 溯源经 journal CLONE 事件（payload 携带源实例 id）。
        """
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        if inst["status"] not in C.INSTANCE_TERMINAL_STATUSES:
            # 克隆 RUNNING 源会触发 instantiate 的 supersede 纪律（同
            # session+package 只留一个活实例）—— 反向杀死源实例。克隆
            # 只对终态实例开放（failed/cancelled 克隆 = 恢复语义主场景）。
            raise WorkflowRuntimeError(
                "INSTANCE_NOT_TERMINAL",
                f"status={inst['status']}; wait or cancel first")
        dag = await self._instance_dag(inst)
        known = {str(n.get("node_id", "")) for n in (dag.get("nodes") or [])}
        only = [n for n in (only_nodes or []) if n in known]
        skip = [n for n in (skip_nodes or []) if n in known]
        unknown = [n for n in (only_nodes or []) + (skip_nodes or [])
                   if n not in known]
        if unknown:
            raise WorkflowRuntimeError(
                "NODE_NOT_IN_DAG", ",".join(unknown[:6])[:200])
        clone = await asyncio.to_thread(
            self.instantiate, inst["package_id"],
            owner_scope=owner_scope,
            session_id=session_id if session_id is not None
            else inst["session_id"],
            version=inst["package_version"],
            project_id=inst.get("project_id") or "",
            org_id=inst.get("org_id") or None)
        cid = clone["instance_id"]
        await asyncio.to_thread(
            self.store.append_event, cid, kind=C.EventKind.CLONE,
            reason="CLONE_RUN", actor="api",
            payload={"source_instance_id": instance_id,
                     "only_nodes": only[:16], "skip_nodes": skip[:16]})
        # data 角色绑定继承（绑定是会话事实，非计算结果 —— 同会话克隆
        # 诚实继承；PENDING→READY + bound_ref 与 attach 同路径）
        src_nodes = {n["node_id"]: n for n in
                     await asyncio.to_thread(self.store.get_nodes,
                                             instance_id)}
        dag_nodes = {str(n.get("node_id", "")): n
                     for n in (dag.get("nodes") or [])}
        states = await asyncio.to_thread(self.store.get_node_states, cid)
        for nid, src in src_nodes.items():
            node_def = dag_nodes.get(nid) or {}
            if str(node_def.get("kind", "")) != "data_input":
                continue
            if not src.get("bound_ref"):
                continue
            if states.get(nid) != C.NodeState.PENDING:
                continue
            r = await asyncio.to_thread(
                self.store.transition_node, cid, nid, C.NodeState.READY,
                expected_from=C.NodeState.PENDING, reason="CLONE_BOUND",
                event="clone", patch={"bound_ref": src["bound_ref"][:96]})
            if r.ok:
                states[nid] = C.NodeState.READY
        for nid in skip:
            if states.get(nid) in (C.NodeState.PENDING,):
                r = await asyncio.to_thread(
                    self.store.transition_node, cid, nid,
                    C.NodeState.SKIPPED, reason="CLONE_SKIP",
                    event="clone")
                if r.ok:
                    states[nid] = C.NodeState.SKIPPED
        if only:
            # keep-set = 祖先闭包（必需输入）∪ 白名单 ∪ 后代闭包（受影响
            # 分支）；闭包外节点 SKIPPED（分支工作流：无关分支不参与调度）
            keep = M.upstream_closure(dag, set(only)) | set(only) \
                | M.downstream_closure(dag, set(only))
            for nid in states:
                if nid not in keep and states.get(nid) == \
                        C.NodeState.PENDING:
                    r = await asyncio.to_thread(
                        self.store.transition_node, cid, nid,
                        C.NodeState.SKIPPED, reason="CLONE_ONLY_EXCLUDED",
                        event="clone")
                    if r.ok:
                        states[nid] = C.NodeState.SKIPPED
        return {"instance": clone, "only_nodes": only, "skip_nodes": skip}

    async def retry_failed_nodes(
        self, instance_id: str, *, owner_scope: str,
    ) -> RetryResult:
        """失败节点重排（V6 Phase E）：FAILED→READY（预算内）。

        预算耗尽的节点诚实拒绝（FAILED 保终态语义）；全无重排对象 →
        typed NOTHING_TO_RETRY。调用方随后 run_instance 完成重驱。
        """
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        if inst.get("cancel_requested") or inst["status"] in (
                C.InstanceStatus.CANCELLED, C.InstanceStatus.SUPERSEDED):
            raise InstanceBusy(instance_id, "cancelled or superseded; clone to retry")
        from datetime import datetime, timezone

        lease = inst.get("run_lease_expires_at")
        if lease:
            expiry = datetime.fromisoformat(lease)
            expiry = expiry.replace(tzinfo=expiry.tzinfo or timezone.utc)
            if expiry > datetime.now(timezone.utc):
                raise InstanceBusy(instance_id, "driver lease still active")
        from app.services.workflow_runtime.retry import default_policy

        policy = default_policy()
        nodes = await asyncio.to_thread(self.store.get_nodes, instance_id)
        requeued: List[str] = []
        exhausted: List[str] = []
        for row in nodes:
            if row["state"] != C.NodeState.FAILED:
                continue
            if policy.attempts_exhausted(int(row.get("attempts", 0))):
                exhausted.append(row["node_id"])
                continue
            r = await asyncio.to_thread(
                self.store.transition_node, instance_id, row["node_id"],
                C.NodeState.READY, expected_from=C.NodeState.FAILED,
                reason="RERUN_REQUEUE", event="rerun",
                patch={"next_ready_at": None})
            if r.ok:
                requeued.append(row["node_id"])
        if not requeued and not exhausted:
            raise WorkflowRuntimeError("NOTHING_TO_RETRY", instance_id)
        await asyncio.to_thread(
            self.store.append_event, instance_id,
            kind=C.EventKind.NODES_REQUEUED, reason="RERUN_REQUEUE",
            actor="api",
            payload={"requeued": requeued[:32],
                     "exhausted": exhausted[:32]})
        if requeued:
            for _ in range(3):
                fresh = await asyncio.to_thread(self.store.get_instance, instance_id, owner_scope)
                if fresh is None:
                    raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
                if fresh.get("cancel_requested") or fresh["status"] == C.InstanceStatus.CANCELLED:
                    raise InstanceBusy(instance_id, "cancellation won; clone to retry")
                # A concurrent driver may have finalized a newer run. Only reopen
                # the failed run we inspected, or preserve an existing RUNNING run.
                if fresh["status"] not in (C.InstanceStatus.FAILED, C.InstanceStatus.RUNNING):
                    raise InstanceBusy(instance_id, "instance finalized concurrently")
                updated = await asyncio.to_thread(
                    self.store.update_instance, instance_id, owner_scope=owner_scope,
                    expected_revision=fresh["revision"],
                    fields={"status": C.InstanceStatus.RUNNING,
                            "error_code": "", "error_detail": "", "terminal_at": None})
                if updated is not None:
                    break
            else:
                raise InstanceBusy(instance_id, "concurrent retry; retry again")
        return {"requeued": requeued, "exhausted": exhausted}

    async def retry_node(
        self, instance_id: str, node_id: str, *, owner_scope: str,
        force: bool = False,
    ) -> RetryNodeResult:
        """单节点重试（Inspector action）：FAILED/STALE→READY。

        - 预算内（attempts < policy.max_attempts）→ 重排；
        - ``force=True``：预算耗尽也重排（显式人工兜底 —— journal 留
          FORCE 证据）；
        - 同时清除节点取消旗标（旗标在则重排会被波界立即取消）；
        - 终态实例复活（running 化，与 run_instance 重驱同规则）；
        - CANCELLED/SUPERSEDED 节点与实例均**不可**复活（absorbing 不变量；
          恢复语义走 clone_run —— 全新实例不携带取消/取代事实）。
        """
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        if inst.get("cancel_requested") or inst["status"] in (
                C.InstanceStatus.CANCELLED, C.InstanceStatus.SUPERSEDED):
            raise InstanceBusy(instance_id, "cancelled or superseded; clone to retry")
        dag = await self._instance_dag(inst)
        known = {str(n.get("node_id", "")) for n in (dag.get("nodes") or [])}
        if node_id not in known:
            raise WorkflowRuntimeError("NODE_NOT_IN_DAG", node_id)
        from app.services.workflow_runtime.retry import default_policy

        policy = default_policy()
        row = await asyncio.to_thread(self.store.get_node, instance_id,
                                      node_id)
        if row is None:
            raise WorkflowRuntimeError("NODE_NOT_FOUND", node_id)
        state = row["state"]
        if state not in (C.NodeState.FAILED, C.NodeState.STALE):
            raise WorkflowRuntimeError("NODE_NOT_RETRYABLE",
                                       f"state={state}")
        attempts = int(row.get("attempts", 0))
        if not force and policy.attempts_exhausted(attempts):
            raise WorkflowRuntimeError(
                "RETRY_EXHAUSTED", f"attempts={attempts}")
        # 终态实例复活（CAS；竞争失败 = 他写手先行 → busy）。
        # CANCELLED/SUPERSEDED 已在入口吸收拒绝；仅 FAILED 需要显式复位
        # RUNNING（SUCCEEDED 由 run_instance 自己负责增量重驱复位）。
        if inst["status"] == C.InstanceStatus.FAILED:
            reset = await asyncio.to_thread(
                self.store.update_instance, instance_id,
                owner_scope=owner_scope,
                expected_revision=inst["revision"],
                fields={"status": C.InstanceStatus.RUNNING,
                        "error_code": "", "error_detail": "",
                        "cancel_requested": False, "terminal_at": None})
            if reset is None:
                raise InstanceBusy(instance_id, "concurrent rerun")
        await asyncio.to_thread(
            self.store.clear_node_cancel, instance_id, node_id)
        r = await asyncio.to_thread(
            self.store.transition_node, instance_id, node_id,
            C.NodeState.READY, expected_from=state,
            reason="MANUAL_RETRY" if force else "NODE_RETRY",
            event="inspect", patch={"next_ready_at": None})
        if not r.ok:
            raise InstanceBusy(instance_id, r.code)
        await asyncio.to_thread(
            self.store.append_event, instance_id,
            kind=C.EventKind.NODES_REQUEUED, node_id=node_id,
            reason="MANUAL_RETRY" if force else "NODE_RETRY", actor="api",
            attempt=attempts)
        return {"node": node_id, "state": C.NodeState.READY,
                "attempts": attempts, "force": bool(force)}

    async def apply_changes(
        self, instance_id: str, changes: List[C.PendingChange], *,
        owner_scope: str, source: str = "api",
    ) -> ChangeResult:
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        dag = await self._instance_dag(inst)
        applier = ChangeApplier(self.store, owner_scope=owner_scope)
        seq = len(inst.get("decisions") or []) + 1
        result = await applier.apply(
            instance_id, dag, changes, seq=seq, source=source)
        # 重算调度显式分离：apply 只标 STALE；执行由调用方带**生效参数**
        # 调 run_instance（参数值是执行输入，门面不虚构默认语义）。
        return result

    async def recompute_plan(
        self, instance_id: str, changes: List[C.PendingChange], *,
        owner_scope: str,
    ) -> RecomputePreview:
        """dry-run：只算 RecomputePlan + 复用候选预览（不落任何状态）。"""
        inst = await asyncio.to_thread(
            self.store.get_instance, instance_id, owner_scope)
        if inst is None:
            raise WorkflowRuntimeError("INSTANCE_NOT_FOUND", instance_id)
        from app.services.workflow_runtime.recompute import (
            is_style_only,
            plan_for_changes,
        )

        plan = plan_for_changes(await self._instance_dag(inst), changes)
        states = await asyncio.to_thread(self.store.get_node_states,
                                         instance_id)
        succeeded = {n for n, s in states.items()
                     if s == C.NodeState.SUCCEEDED}
        return {
            "style_only": is_style_only(plan),
            "recompute": plan.recompute,
            "reuse": [n for n in plan.reuse if n in succeeded],
            "would_mark_stale": [
                n for n in plan.recompute
                if states.get(n) in (C.NodeState.SUCCEEDED,
                                     C.NodeState.READY,
                                     C.NodeState.STALE)],
            "explanations": plan.explanations[:6],
            "changed_dimensions": list(plan.changed_dimensions),
        }

    # ── chat / session 集成（fail-open；会话锁外）────────────────────

    async def attach_session_plan(
        self, session_id: str, *, owner_scope: str, query: str,
        recipe_id: str, profile: Optional[Dict[str, Any]] = None,
        org_id: Optional[str] = None,
    ) -> InstanceRecord | None:
        """计划合成时：注册包 + 实例化 + 预绑数据角色（fail-open）。"""
        try:
            reg = await asyncio.to_thread(
                self.compile_and_register, query, owner_scope=owner_scope,
                recipe_id=recipe_id, profile=profile, org_id=org_id)
            inst = await asyncio.to_thread(
                self.instantiate, reg["package"]["package_id"],
                owner_scope=owner_scope, session_id=session_id,
                org_id=org_id)
            await self._prefill_role_bindings(inst, owner_scope)
            return inst
        except Exception:  # noqa: BLE001 — 附加事实失败绝不阻断会话
            logger.info("[WorkflowRuntime] attach failed session=%s",
                        session_id, exc_info=True)
            return None

    async def record_tool_result(
        self, session_id: str, *, capability: str, bound_ref: str,
        owner_scope: str, status: str = "complete",
    ) -> Optional[Dict[str, Any]]:
        """工具结果 → 节点绑定/完成证据（chat 执行路径的事实回写）。

        - capability 行 → ``cap:<capability>`` 节点；
        - role 节点：recipe wf_profile 的 capability_hint→role 映射同规则
          补绑（``_derive_bound_refs`` 同源 [R1-M5]）；
        - 对 driver 认领中的节点（claimed_by 非空且非本通道）让位。
        """
        try:
            actives = await asyncio.to_thread(
                self.store.list_session_instances, session_id,
                owner_scope=owner_scope, active_only=True)
            if not actives:
                return None
            results = []
            for inst in actives:
                dag = await self._instance_dag(inst)
                targets = _capability_nodes(dag, capability)
                roles = await self._role_nodes_for_capability(
                    inst, capability)
                for nid in targets + roles:
                    if status != "complete" or not bound_ref:
                        continue
                    results.append(await self._chat_complete_node(
                        inst["instance_id"], nid, bound_ref, dag))
            return {"bound": results} if results else None
        except Exception:  # noqa: BLE001 — 证据回写绝不倒灌工具路径
            logger.info("[WorkflowRuntime] record_tool_result failed "
                        "session=%s", session_id, exc_info=True)
            return None

    async def record_role_result(
        self, session_id: str, *, role: str, bound_ref: str,
        owner_scope: str, status: str = "complete",
    ) -> Optional[Dict[str, Any]]:
        """Bind a completed data-role result through the existing node CAS path."""
        if status != "complete" or not bound_ref:
            return None
        try:
            actives = await asyncio.to_thread(
                self.store.list_session_instances, session_id,
                owner_scope=owner_scope, active_only=True)
            results = []
            for inst in actives:
                dag = await self._instance_dag(inst)
                targets = [
                    str(node.get("node_id", ""))
                    for node in dag.get("nodes") or []
                    if node.get("kind") == "data_input" and node.get("role") == role
                ]
                for node_id in targets:
                    results.append(await self._chat_complete_node(
                        inst["instance_id"], node_id, bound_ref, dag,
                    ))
            return {"bound": results} if results else None
        except Exception:  # noqa: BLE001 - evidence return must not break supply
            logger.info("[WorkflowRuntime] record_role_result failed session=%s",
                        session_id, exc_info=True)
            return None

    async def _chat_complete_node(
        self, instance_id: str, node_id: str, ref: str,
        dag: WorkflowDAG,
    ) -> Dict[str, Any]:
        """chat 通道完成：→READY→RUNNING(claim=chat)→SUCCEEDED。

        起点状态诚实分类（方向 5 扩展）：PENDING 绑定 / BLOCKED 解除 /
        STALE 重入队（与 driver 的 STALE_RECOMPUTE 同语义 —— chat 重执行
        是 Pi 驱动的等价重算，receipt = 工具 ref，at-least-once）/ READY
        直接推进（attach 预绑节点的完成路径）。上游未完成 → 不虚构完成。
        """
        store = self.store
        # 上游未完成 → 不虚构完成（诚实跳过，等 driver/后续工具结果）
        states = await asyncio.to_thread(store.get_node_states, instance_id)
        upstream = M.upstream_of(dag).get(node_id, ())
        if not all(states.get(u) in (C.NodeState.SUCCEEDED,
                                     C.NodeState.SKIPPED)
                   for u in upstream):
            return {"node": node_id, "ok": False, "code": "UPSTREAM_PENDING"}
        current = states.get(node_id)
        if current == C.NodeState.PENDING:
            r = await asyncio.to_thread(
                store.transition_node,
                instance_id, node_id, C.NodeState.READY,
                expected_from=C.NodeState.PENDING, reason="CHAT_BOUND",
                event="chat", patch={"bound_ref": ref[:96]})
        elif current == C.NodeState.BLOCKED:
            r = await asyncio.to_thread(
                store.transition_node,
                instance_id, node_id, C.NodeState.READY,
                expected_from=C.NodeState.BLOCKED, reason="CHAT_UNBLOCK",
                event="chat", patch={"bound_ref": ref[:96]})
        elif current == C.NodeState.STALE:
            r = await asyncio.to_thread(
                store.transition_node,
                instance_id, node_id, C.NodeState.READY,
                expected_from=C.NodeState.STALE, reason="CHAT_RECOMPUTE",
                event="chat", patch={"bound_ref": ref[:96]})
        elif current == C.NodeState.READY:
            r = None  # 预绑节点：绑定已就绪，直接进入认领执行
        else:
            return {"node": node_id, "ok": False,
                    "code": f"STATE:{str(current)[:24]}"}
        if r is not None and not r.ok and r.code not in ("OK_IDEMPOTENT",):
            return {"node": node_id, "ok": False, "code": r.code}
        claim = f"chat:{node_id[:48]}"
        r2 = await asyncio.to_thread(
            store.transition_node,
            instance_id, node_id, C.NodeState.RUNNING,
            expected_from=C.NodeState.READY, claim=True, claimed_by=claim,
            reason="CHAT_DISPATCH", event="chat",
            patch={"bound_ref": ref[:96]})
        if not r2.ok:
            return {"node": node_id, "ok": False, "code": r2.code}
        r3 = await asyncio.to_thread(
            store.transition_node,
            instance_id, node_id, C.NodeState.SUCCEEDED,
            require_claim=True, claimed_by=claim, complete=True,
            reason="CHAT_DONE", event="chat",
            patch={"output_ref": ref[:96], "bound_ref": ref[:96]})
        if r3.ok:
            # R2-M2：完成 CAS 后复查上游 —— 窗口内被并发 apply 标 STALE
            # 的上游意味着本节点产出基于旧输入 → 补标 STALE（不洗白）
            states2 = await asyncio.to_thread(store.get_node_states,
                                              instance_id)
            if any(states2.get(u) == C.NodeState.STALE for u in upstream):
                await asyncio.to_thread(
                    store.transition_node,
                    instance_id, node_id, C.NodeState.STALE,
                    reason="UPSTREAM_STALE_WINDOW", event="chat")
        return {"node": node_id, "ok": r3.ok, "code": r3.code}

    async def record_style_change(
        self, session_id: str, *, owner_scope: str, target: str = "",
    ) -> ChangeResult | None:
        """样式突变 → style 维变更（fail-open；科学零触碰）。

        目标实例 = 该会话最近的非终态实例；无则在**最近 succeeded** 实例
        上记录呈现态决策（完成后改样式是主场景；cancelled/superseded
        不记录 —— 已终止的执行序不再接受任何变更）。
        """
        try:
            rows = await asyncio.to_thread(
                self.store.list_session_instances, session_id,
                owner_scope=owner_scope, active_only=False)
            actives = [r for r in rows
                       if r["status"] == C.InstanceStatus.RUNNING] or [
                r for r in rows if r["status"] == C.InstanceStatus.SUCCEEDED]
            if not actives:
                return None
            change = C.PendingChange(
                dimension="style", target_kind="style", target=target[:64],
                source="style_hook")
            return await self.apply_changes(
                actives[0]["instance_id"], [change], owner_scope=owner_scope,
                source="style_hook")
        except Exception:  # noqa: BLE001
            logger.info("[WorkflowRuntime] record_style_change failed",
                        exc_info=True)
            return None

    async def apply_intent_facts(
        self, session_id: str, *, facts: Dict[str, Any],
        owner_scope: str,
    ) -> Optional[Dict[str, Any]]:
        """意图差异事实 → V5 执行侧同步（方向 5 / ADR-0184 E5-E6）。

        - ``lost``（[{capability, dimension, detail}]）→ 节点级
          PendingChange（analysis → ``cap:<cap>``；数据 capability → 其
          供给的 ``data:<role>`` 节点）→ ``apply_changes``（quiescence
          defer + STALE CAS，复用 V5 唯一受影响子图引擎，零新裁决）；
        - ``carried``（{capability: ref}）→ 节点 SUCCEEDED（chat claim
          路径，``_chat_complete_node`` 上游未结算诚实拒绝 —— 携带集按
          chapter depends_on 拓扑序排序）。

        维度词表 ⊆ RECOMPUTE_DIMENSIONS（intent_diff 产出即合法）；
        carried ∩ lost = ∅ 由 diff_chapters 构造保证；STALE 窗口复查由
        ``_chat_complete_node`` 自带（V5 闭包与 chapter 闭包的结构差
        被保守吸收）。
        """
        lost = [item for item in (facts.get("lost") or [])
                if isinstance(item, dict) and item.get("capability")]
        carried = {
            str(cap): str(ref) for cap, ref in (
                facts.get("carried") or {}).items() if ref}
        if not lost and not carried:
            return None
        actives = await asyncio.to_thread(
            self.store.list_session_instances, session_id,
            owner_scope=owner_scope, active_only=True)
        if not actives:
            return None
        summary: Dict[str, Any] = {"instances": [], "stale": [], "carried": []}
        for inst in actives[:2]:
            instance_id = str(inst["instance_id"])
            dag = await self._instance_dag(inst)
            inst_summary: Dict[str, Any] = {"instance_id": instance_id}
            if lost:
                changes: List[C.PendingChange] = []
                for item in lost[:C.MAX_APPLY_CHANGES]:
                    cap = str(item["capability"])
                    dim = str(item.get("dimension") or "data")
                    targets = _capability_nodes(dag, cap) or \
                        await self._role_nodes_for_capability(inst, cap)
                    for nid in targets:
                        # review P2-2：总量有界截断（确定性：拓扑无序时按
                        # lost 声明序优先）——绝不整批丢弃（too_many_changes
                        # 会把失效面静默降级为零）。
                        if len(changes) >= C.MAX_APPLY_CHANGES:
                            break
                        changes.append(C.PendingChange(
                            dimension=dim, target_kind="node", target=nid,
                            detail=str(item.get("detail") or "")[:200],
                            source="intent_diff"))
                if changes:
                    result = await self.apply_changes(
                        instance_id, changes, owner_scope=owner_scope,
                        source="intent_diff")
                    inst_summary["applied"] = bool(result.get("applied"))
                    inst_summary["deferred"] = bool(result.get("deferred"))
                    decision = result.get("decision")
                    inst_summary["marked_stale"] = list(
                        decision.get("marked_stale") or []) if decision else []
                    summary["stale"].extend(inst_summary["marked_stale"])
            if carried:
                ordered = await self._topo_order_carried(session_id, carried)
                done: List[str] = []
                skipped_stale: List[str] = []
                for cap in ordered:
                    ref = carried[cap]
                    targets = _capability_nodes(dag, cap) or \
                        await self._role_nodes_for_capability(inst, cap)
                    for nid in targets:
                        # review P2-3：V5 结构闭包可能把 chapter 级携带节点
                        # 标成 STALE（边集差异/跨调用交错）——旧 ref 直推
                        # SUCCEEDED 会把该 STALE 洗白。保持披露，重算交给
                        # driver / 带新 receipt 的工具结果通道。
                        states_now = await asyncio.to_thread(
                            self.store.get_node_states, instance_id)
                        if states_now.get(nid) == C.NodeState.STALE:
                            skipped_stale.append(nid)
                            continue
                        outcome = await self._chat_complete_node(
                            instance_id, nid, ref, dag)
                        if outcome.get("ok"):
                            done.append(nid)
                inst_summary["carried_nodes"] = done
                if skipped_stale:
                    inst_summary["carried_skipped_stale"] = skipped_stale
                summary["carried"].extend(done)
            summary["instances"].append(inst_summary)
        return summary

    async def _topo_order_carried(
        self, session_id: str, carried: Dict[str, str],
    ) -> List[str]:
        """携带集按 chapter depends_on 拓扑序（依赖先行；环按字典序断开）。"""
        try:
            from app.services.session_plan import load_session_plan

            plan = await load_session_plan(session_id)
        except Exception:  # noqa: BLE001 — 排序失败退声明序（诚实降级）
            plan = None
        deps: Dict[str, List[str]] = {}
        if plan is not None and isinstance(plan.gis_chapter, dict):
            for row in list(plan.gis_chapter.get("data_requirements") or []) + \
                    list(plan.gis_chapter.get("analysis_steps") or []):
                if isinstance(row, dict) and row.get("capability"):
                    raw = row.get("depends_on")
                    deps[str(row["capability"])] = [
                        str(d) for d in raw] if isinstance(raw, list) else []
        out: List[str] = []
        seen: Dict[str, bool] = {}

        def visit(cap: str) -> None:
            if seen.get(cap):
                return
            seen[cap] = True
            for dep in sorted(deps.get(cap, [])):
                if dep in carried:
                    visit(dep)
            out.append(cap)

        for cap in sorted(carried):
            visit(cap)
        return [cap for cap in out if cap in carried]

    # ── 内部 ─────────────────────────────────────────────────────────

    async def _instance_dag(self, inst: InstanceRecord) -> WorkflowDAG:
        from app.services.workflow_runtime.registry import is_validation_package

        row = await asyncio.to_thread(
            self.registry.resolve, inst["package_id"],
            owner_scope=inst["owner_scope"],
            version=inst["package_version"],
            allow_validation=is_validation_package(inst["package_id"]),
            project_id=inst.get("project_id") or "")
        if row is None:
            raise WorkflowRuntimeError(
                "PACKAGE_MISSING",
                f"{inst['package_id']}@{inst['package_version']}")
        return cast(WorkflowDAG, (row.get("compiled_form") or {}).get("typed_dag") or {})

    async def _prefill_role_bindings(
        self, inst: InstanceRecord, owner_scope: str,
    ) -> None:
        """实例化时从 SessionPlan 预绑数据角色（``_derive_bound_refs`` 同规则）。"""
        from app.services.gis_harness.workflow_instance import (
            _derive_bound_refs,
        )
        from app.services.gis_harness.recipes import get_recipe_registry
        from app.services.session_plan import load_session_plan

        if not inst.get("session_id"):
            return
        plan = await load_session_plan(inst["session_id"])
        if plan is None or not isinstance(plan.gis_chapter, dict):
            return
        recipe = get_recipe_registry().get(inst["package_id"])
        wf_profile = getattr(recipe, "workflow", None) if recipe else None
        if wf_profile is None:
            return
        bound = _derive_bound_refs(plan.gis_chapter, wf_profile)
        dag = await self._instance_dag(inst)
        for nid in dag.get("nodes") or []:
            if str(nid.get("kind", "")) != "data_input":
                continue
            role = str(nid.get("role", "") or "")
            ref = bound.get(role)
            if not ref:
                continue
            await asyncio.to_thread(
                self.store.transition_node,
                inst["instance_id"], str(nid["node_id"]),
                C.NodeState.READY, expected_from=C.NodeState.PENDING,
                reason="ROLE_BOUND", event="attach",
                patch={"bound_ref": ref[:96]})

    async def _role_nodes_for_capability(
        self, inst: InstanceRecord, capability: str,
    ) -> List[str]:
        """capability → 其供给的 data:role 节点（capability_hint 映射）。"""
        from app.services.gis_harness.recipes import get_recipe_registry

        recipe = get_recipe_registry().get(inst["package_id"])
        wf_profile = getattr(recipe, "workflow", None) if recipe else None
        if wf_profile is None:
            return []
        roles = [
            str(getattr(r, "role", ""))
            for r in (getattr(wf_profile, "data_roles", []) or [])
            if str(getattr(r, "capability_hint", "")) == capability
        ]
        dag = await self._instance_dag(inst)
        return [
            str(n["node_id"]) for n in dag.get("nodes") or []
            if n.get("kind") == "data_input" and n.get("role") in roles
        ]

    async def _node_params(
        self, inst: InstanceRecord, dag: WorkflowDAG,
    ) -> Dict[str, Dict[str, Any]]:
        """包解析参数 → 节点参数注入（analysis 节点执行输入）。"""
        params = (await self._package_compiled(inst)).get("parameters") or []
        analysis_nodes = [str(n.get("node_id", "")) for n in dag.get("nodes")
                          or [] if n.get("kind") == "analysis"]
        out: Dict[str, Dict[str, Any]] = {}
        for p in params[:16]:
            if isinstance(p, dict) and p.get("name"):
                for nid in analysis_nodes[:1]:
                    out.setdefault(nid, {})[str(p["name"])] = p.get("value")
        return out

    async def _package_compiled(self, inst: InstanceRecord) -> Dict[str, Any]:
        row = await asyncio.to_thread(
            self.registry.resolve, inst["package_id"],
            owner_scope=inst["owner_scope"],
            version=inst["package_version"],
            project_id=inst.get("project_id") or "")
        return dict(row.get("compiled_form") or {}) if row is not None else {}


def _dag_node(dag: WorkflowDAG, node_id: str) -> WorkflowNode | None:
    return next((n for n in dag.get("nodes") or []
                 if n.get("node_id") == node_id), None)


def _capability_nodes(dag: WorkflowDAG, capability: str) -> List[str]:
    return [str(n.get("node_id", "")) for n in dag.get("nodes") or []
            if n.get("kind") == "analysis"
            and n.get("capability") == capability]


def _safe_instance(inst: InstanceRecord | None) -> InstanceRecord:
    return inst or {}


def _plan_version() -> int:
    from app.services.geocompute.plan import EXECUTION_PLAN_VERSION

    return int(EXECUTION_PLAN_VERSION)


#: 进程级单例（测试 reset）。
_service: Optional[WorkflowRuntimeService] = None


def get_service() -> WorkflowRuntimeService:
    global _service
    if _service is None:
        _service = WorkflowRuntimeService()
    return _service


def reset_service() -> None:
    global _service
    _service = None
