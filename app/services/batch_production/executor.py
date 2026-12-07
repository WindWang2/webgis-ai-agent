"""批次执行器 —— durable job 进程内有界并发扇出（GOAL-20261130-05 WP2）。

权威边界（与 atlas_batch/series_production 同一门法）：
- 父 = ``analysis_tasks`` 行（kind=batch_production）；child = **既有**
  ``workflow_instances`` 行（``batch_job_id``/``batch_child_key`` 指针列，
  0111 迁移）。child 状态/产物/取消/重试的事实源是实例行与 driver ——
  父的 result_summary 只是 child receipts 的**有界派生投影**，绝不另写
  一份 child 状态机（不加新状态机/任务表）。
- 扇出：单事件循环 ``asyncio.Semaphore(max_concurrency)``（1..8，请求
  合同有界）—— 不开 n×workflow worker；heavy 节点仍走既有 dispatcher。
- child 隔离：每 (child_key, attempt) 独立合成 session（``bpx-…``），
  输入 ref 从 source session 诚实复制（≤16/child），映射入 receipt；
  天然规避同包 supersede（workflow_runtime/service.py supersede 不变式）
  与用户 live 会话零接触。
- 取消：handle 看门狗 → 停排新 child → 在跑 child 走既有
  ``cancel_instance``（CAS cancel_requested）→ 等真实终态收敛 → 已完成
  child receipt 保留（IMMUTABLE 终态不可伪造撤销）。
- 恢复/reconcile：job 重试（新 attempt）从 result_summary 的 receipts
  + 实例行**双源**对账：succeeded 实例存在且终态 → 跳过（零重复写）；
  其余开新 attempt（attempt = prior+1）。
- 失败策略：``continue_independent``（默认）/
  ``stop_on_fatal``（fatal 类：权限/未发布/参数不可解析/数据不可读）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.services.jobs.cancellation import OperationCancelled

logger = logging.getLogger(__name__)

#: child 合成 session 前缀（可读性 + 排查；唯一 per attempt）。
CHILD_SESSION_PREFIX = "bpx"

#: fatal 错误码集合（stop_on_fatal 政策下的阻断类；typed 拒绝同门）。
BATCH_FATAL_ERROR_CODES = frozenset({
    "REF_NOT_AVAILABLE", "MODEL_NOT_PUBLISHED", "PARAMS_UNRESOLVABLE",
    "AUTHORIZATION_DENIED", "INSTANCE_NOT_FOUND", "ORG_QUOTA_EXCEEDED",
    "MODEL_FORBIDDEN",
})

#: 单 child 输出 ref 投影上限（receipt 有界；>截断计数披露）。
_MAX_OUTPUT_REFS_IN_RECEIPT = 8

#: 取消观察轮询周期（秒）。
_WATCH_INTERVAL_S = 0.25


class BatchExecutionError(Exception):
    """批次级 typed 失败（job failed；逐 child 证据已先行直写）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ── manifest（提交时构建；执行时从 job 行读取）───────────────────────


def build_manifest(
    *, request_dict: dict[str, object], plan: dict[str, object],
) -> dict[str, object]:
    """计划 + 请求 → 执行 manifest（可 JSON 序列化；进 job 行 parameters）。

    child 清单经合同层 ``expand_children`` 物化（axes/cartesian/zip 与
    planner 校验/指纹用的**同一展开**——计划面与执行面零漂移）。不携带
    job_id：durable job 行 id 在提交时才产生；executor 以任务体收到的
    真实 job_id 为准（child session 命名/对账全部用真实 id）。
    """
    from app.schemas.batch_production_schema import (
        BatchRunRequest,
        expand_children,
    )

    req = BatchRunRequest(**request_dict)
    try:
        expanded = [c.model_dump(mode="json") for c in expand_children(req)]
    except Exception as exc:  # noqa: BLE001 — 与 planner 同 typed 映射
        from app.schemas.batch_production_schema import BatchExpansionError

        if isinstance(exc, BatchExpansionError):
            raise BatchExecutionError(exc.code, exc.detail) from exc
        raise BatchExecutionError(
            "EXPANSION_INVALID", str(exc)[:200]) from exc
    return {
        "manifest_version": 1,
        "plan_fingerprint": plan["fingerprint"],
        "package": dict(plan["package"]),
        "model_slug": str(request_dict.get("model_slug", "")),
        "project_id": str(request_dict.get("project_id", "")),
        "source_session_id": str(request_dict.get("source_session_id", "")),
        "failure_policy": str(request_dict.get("failure_policy",
                                               "continue_independent")),
        "max_concurrency": int(request_dict.get("max_concurrency", 2)),
        "deadline_per_child_s": int(request_dict.get("deadline_per_child_s",
                                                     300)),
        "summary_fields": list(request_dict.get("summary_fields") or []),
        "region_disjoint": bool(request_dict.get("region_disjoint", False)),
        "children": [
            {
                "key": str(c.get("key") or ""),
                "param_values": dict(c.get("param_values") or {}),
                "input_bindings": dict(c.get("input_bindings") or {}),
                "labels": dict(c.get("labels") or {}),
            }
            for c in expanded
        ],
    }


def manifest_fingerprint(manifest: dict[str, object]) -> str:
    """manifest 规范化 sha256（前 32 hex）—— ref 加载后的完整性校验。"""
    payload = json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                         default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _load_manifest_payload_sync(parameters: Any,
                                source_session_id: str) -> Any:
    """同步上下文取 manifest 载荷（inline 直读；ref 走 run_sync 桥）。"""
    if not isinstance(parameters, dict):
        return None
    manifest_ref = str(parameters.get("manifest_ref") or "")
    if not manifest_ref:
        return parameters.get("manifest")
    from app.services.session_data import session_data_manager

    try:
        from app.core.async_runner import run_sync

        return run_sync(session_data_manager.get(source_session_id,
                                                 manifest_ref))
    except Exception as exc:  # noqa: BLE001 — 读取失败证据化
        raise BatchExecutionError(
            "MANIFEST_UNAVAILABLE",
            f"manifest ref unreadable: {exc}") from exc


async def _load_manifest_payload_async(parameters: Any,
                                       source_session_id: str) -> Any:
    """事件循环内取 manifest 载荷（await session 读；run_sync 会炸 loop）。"""
    if not isinstance(parameters, dict):
        return None
    manifest_ref = str(parameters.get("manifest_ref") or "")
    if not manifest_ref:
        return parameters.get("manifest")
    from app.services.session_data import session_data_manager

    try:
        return await session_data_manager.get(source_session_id, manifest_ref)
    except Exception as exc:  # noqa: BLE001 — 读取失败证据化
        raise BatchExecutionError(
            "MANIFEST_UNAVAILABLE",
            f"manifest ref unreadable: {exc}") from exc


def _validate_manifest(parameters: Any, manifest: Any) -> dict[str, object]:
    if not isinstance(parameters, dict):
        raise BatchExecutionError(
            "MANIFEST_MISSING", "job row carries no batch parameters")
    if manifest is None:
        if "manifest" not in parameters and "manifest_ref" not in parameters:
            raise BatchExecutionError(
                "MANIFEST_MISSING", "job row carries no batch manifest")
        raise BatchExecutionError(
            "MANIFEST_UNAVAILABLE",
            "manifest ref not readable in source session")
    expected_fp = str(parameters.get("manifest_fp") or "")
    if expected_fp and manifest_fingerprint(manifest) != expected_fp:
        raise BatchExecutionError(
            "MANIFEST_FINGERPRINT",
            "manifest payload does not match submitted fingerprint")
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != 1:
        raise BatchExecutionError(
            "MANIFEST_VERSION", "unsupported manifest_version")
    if not manifest.get("children"):
        raise BatchExecutionError("MANIFEST_EMPTY", "no children in manifest")
    return manifest


def load_manifest(parameters: Any, *, source_session_id: str = "") -> dict[str, object]:
    """job 行 parameters → manifest（同步上下文；ref 优先，inline 兼容）。

    jobs redaction 对行内 JSON 有 20 项列表截断（MAX_SEQUENCE_ITEMS）——
    >20 child 的 manifest 走 **session ref** 承载（submit 时写入 source
    session），行内只留 ref + sha256 指纹；加载后校验指纹（不一致 =
    MANIFEST_FINGERPRINT typed 拒绝，绝不带伤执行）。事件循环内调用方
    用 ``load_manifest_async``（run_sync 不能嵌套 loop）。
    """
    manifest = _load_manifest_payload_sync(parameters, source_session_id)
    return _validate_manifest(parameters, manifest)


async def load_manifest_async(parameters: Any, *,
                              source_session_id: str = "") -> dict[str, object]:
    """load_manifest 的 async 变体（_drive 路径；await session 读）。"""
    manifest = await _load_manifest_payload_async(parameters,
                                                  source_session_id)
    return _validate_manifest(parameters, manifest)


# ── child runner（默认实现 + 测试注入面）────────────────────────────


async def default_child_runner(
    ctx: dict[str, object],
    *, authoring: Any, runtime: Any,
) -> dict[str, object]:
    """单 child 执行：复制输入 ref → 实例化 → 绑定 → 运行 → receipt。

    全部走既有权威面（ModelAuthoringService / ModelInstanceBinder /
    WorkflowRuntimeService）—— 本函数不触碰实例行状态机。
    ``ctx["instance_slot"]``：调用方持有的可变槽，实例 id 一经创建即写入
    （父层取消观察据此对在跑 child 调既有 cancel_instance）。
    """
    from app.services.model_authoring.bindings import ModelInstanceBinder
    from app.services.session_data import session_data_manager

    started = time.time()
    spec = ctx["spec"]
    child_session = f"{CHILD_SESSION_PREFIX}-{ctx['job_id']}-" \
                    f"{ctx['child_index']:03d}-{ctx['attempt']}"
    receipt: dict[str, object] = {
        "child_key": ctx["child_key"],
        "attempt": ctx["attempt"],
        "child_session": child_session,
        "status": "pending",
        "error_code": "",
        "error_detail": "",
        "param_values": dict(spec.get("param_values") or {}),
        "labels": dict(spec.get("labels") or {}),
        "input_map": {},
        "output_refs": {},
        "output_refs_truncated": 0,
        "reuse_nodes": 0,
        "instance_id": "",
        "started_at": started,
        "duration_ms": 0,
    }
    slot = ctx.get("instance_slot")
    try:
        # 0) 批次已取消 → 该 child 不再启动（停排语义）
        if ctx.get("cancel_event") is not None and ctx["cancel_event"].is_set():
            receipt["status"] = "skipped"
            receipt["skip_reason"] = "batch_cancelled"
            return receipt
        # 1) 输入 ref 复制（source session 权威；miss 不泄露存在性）
        input_map: Dict[str, str] = {}
        for node_id, src_ref in (spec.get("input_bindings") or {}).items():
            payload = await session_data_manager.get(
                ctx["source_session_id"], src_ref)
            if payload is None:
                raise ChildFailure(
                    "REF_NOT_AVAILABLE",
                    f"input ref for node {node_id!r} not readable in "
                    "source session")
            child_ref = await session_data_manager.store(
                child_session, payload)
            input_map[node_id] = child_ref
        receipt["input_map"] = input_map

        # 2) 实例化（独立合成 session → supersede 不变式不触发）
        inst = await authoring.instantiate_model(
            project_id=ctx["project_id"], model_slug=ctx["model_slug"],
            owner_scope=ctx["owner_scope"], session_id=child_session,
            org_id=ctx.get("org_id"), version=ctx["package"]["version"],
            param_values=dict(spec.get("param_values") or {}),
            batch_job_id=str(ctx["job_id"]),
            batch_child_key=str(ctx["child_key"])[:96])
        instance_id = str((inst.get("instance") or {}).get("instance_id")
                          or inst.get("instance_id") or "")
        if not instance_id:
            raise ChildFailure("INSTANCE_NOT_FOUND", "instantiate returned no id")
        receipt["instance_id"] = instance_id
        if isinstance(slot, dict):
            slot["instance_id"] = instance_id
        # 实例化后取消复查（copy/instantiate 期间取消到达的窗口收口）
        if ctx.get("cancel_event") is not None and ctx["cancel_event"].is_set():
            try:
                await runtime.cancel_instance(
                    instance_id, owner_scope=ctx["owner_scope"])
            except Exception:  # noqa: BLE001 — 收敛走 driver 波次边界
                pass

        # 3) 输入绑定（ref 已复制进 child session）
        if input_map:
            binder = ModelInstanceBinder(runtime)
            bind_results = await binder.bind_inputs(
                instance_id, owner_scope=ctx["owner_scope"],
                session_id=child_session, bindings=dict(input_map))
            bad = {k: v for k, v in bind_results.items() if not v.get("ok")}
            if bad:
                first = next(iter(bad.items()))
                raise ChildFailure(
                    f"BIND_{first[1].get('code', 'FAILED')}",
                    f"node {first[0]!r}: {first[1].get('code', '')}")

        # 4) 运行（既有 runtime；取消经 cancel_requested 收敛）。
        # param_values 必须显式传递 —— run_model_instance 缺省 {} 会按包
        # 默认执行（sweep 子实例会全部按默认参数算，指纹相同 → 假复用）。
        result = await authoring.run_model_instance(
            instance_id=instance_id, owner_scope=ctx["owner_scope"],
            param_values=dict(spec.get("param_values") or {}),
            deadline_s=ctx["deadline_per_child_s"])
        run_summary = result.get("run") or {}
        status = str(run_summary.get("status") or "")
        final_inst = result.get("instance") or {}
        receipt["status"] = status or "unknown"
        receipt["error_code"] = str(run_summary.get("error_code")
                                    or final_inst.get("error_code") or "")
        receipt["error_detail"] = str(run_summary.get("error_detail")
                                      or final_inst.get("error_detail")
                                      or "")[:200]
        # 5) 产物 refs + 复用计数（有界投影；instance record 不含 nodes，
        #    直接读 store —— receipt 的 output_refs 是汇总/审计的事实源）
        try:
            nodes = await asyncio.to_thread(
                runtime.store.get_nodes, instance_id)
        except Exception:  # noqa: BLE001 — 投影失败保留其余 receipt 字段
            nodes = []
        out_refs: Dict[str, str] = {}
        reuse_count = 0
        for n in nodes:
            if not isinstance(n, dict):
                continue
            if n.get("reuse", {}).get("reused") if isinstance(
                    n.get("reuse"), dict) else False:
                reuse_count += 1
            ref = str(n.get("output_ref") or "")
            if ref:
                if len(out_refs) < _MAX_OUTPUT_REFS_IN_RECEIPT:
                    out_refs[str(n.get("node_id"))] = ref[:96]
                else:
                    receipt["output_refs_truncated"] += 1
        receipt["output_refs"] = out_refs
        receipt["reuse_nodes"] = reuse_count
    except ChildFailure as exc:
        receipt["status"] = "failed"
        receipt["error_code"] = exc.code
        receipt["error_detail"] = exc.detail[:200]
    except OperationCancelled:
        receipt["status"] = "cancelled"
        receipt["error_code"] = "BATCH_CANCELLED"
    except Exception as exc:  # noqa: BLE001 — child 失败证据化，不中断批次
        receipt["status"] = "failed"
        receipt["error_code"] = (getattr(exc, "code", "") or "CHILD_ERROR")
        receipt["error_detail"] = str(exc)[:200]
    receipt["duration_ms"] = int((time.time() - started) * 1000)
    return receipt


class ChildFailure(Exception):
    """child 内 typed 失败（映射 receipt.error_code；批次不中断）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ── 结果摘要（result_summary 投影；JobView 再二次有界）──────────────


def summarize_receipts(receipts: List[dict[str, object]]) -> dict[str, object]:
    """计数按**每 child 最新 attempt**（重试历史如实保留、不污染分母）。

    - ``children_total`` = 逻辑 child 数（去重 child_key）；
    - receipts 数组可含历史 attempt 行（审计链），计数千籍取各 child
      attempt 最大行的状态；
    - 成功分母只计真实 succeeded；失败/取消/跳过不折算、不填 0。
    """
    latest: Dict[str, dict[str, object]] = {}
    for r in receipts:
        key = str(r.get("child_key") or "")
        if not key:
            continue
        prev = latest.get(key)
        if prev is None or int(r.get("attempt") or 0) >= int(
                prev.get("attempt") or 0):
            latest[key] = r
    counts: Dict[str, int] = {
        "succeeded": 0, "failed": 0, "cancelled": 0, "skipped": 0,
        "unknown": 0}
    for r in latest.values():
        status = str(r.get("status") or "unknown")
        counts[status if status in counts else "unknown"] += 1
    return {
        "children_total": len(latest),
        "counts": counts,
        "denominator_note": "成功分母只计真实 succeeded（每 child 取最新 "
                            "attempt）；失败/取消/跳过不折算、不填 0。",
    }


# ── 主执行入口 ──────────────────────────────────────────────────────


def execute_batch_production(
    job_id: int, *, job: Any = None,
    authoring: Any = None, runtime: Any = None,
    runner: Optional[Callable[[dict[str, object]], Awaitable[dict[str, object]]]] = None,
    store: Any = None,
) -> dict[str, object]:
    """Celery 任务体入口（durable_job 语义；同 atlas executor 门法）。

    ``store``：InstanceStore 注入面（生产默认进程单例工厂；测试注入
    同库工厂以便 reconcile 验证真实实例终态）。
    """
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session as _db_session_scope

    with _db_session_scope() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        parameters = getattr(row, "parameters", None) \
            if row is not None else None
        source_session_id = str(getattr(row, "session_id", "") or "") \
            if row is not None else ""
        # manifest ref/fp 在 task_kwargs（幂等参数只含稳定字段）——
        # retry 重发经 dispatch_spec 落行可见。
        ds = getattr(row, "dispatch_spec", None) if row is not None else None
        kw = ds.get("kwargs") if isinstance(ds, dict) else None
        if isinstance(parameters, dict) and isinstance(kw, dict):
            for k in ("manifest_ref", "manifest_fp"):
                if kw.get(k) and not parameters.get(k):
                    parameters[k] = kw[k]
    if row is None:
        raise BatchExecutionError("JOB_NOT_FOUND", str(job_id))
    if runner is None:
        if authoring is None or runtime is None:
            from app.services.model_authoring.service import get_service \
                as _get_authoring
            from app.services.workflow_runtime.service import get_service \
                as _get_runtime

            authoring = authoring or _get_authoring()
            runtime = runtime or _get_runtime()
        runner = _make_default_runner(authoring, runtime)
    result = _run_async_blocking(
        _drive(job_id, parameters, job, runner, runtime=runtime,
               store=store, source_session_id=source_session_id))
    return result


def _make_default_runner(authoring: Any, runtime: Any):
    async def _run(ctx: dict[str, object]) -> dict[str, object]:
        return await default_child_runner(
            ctx, authoring=authoring, runtime=runtime)
    return _run


def _load_manifest_for_job(job_id: int) -> dict[str, object]:
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session

    with db_session() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        # 属性在 session 存活期内读取（commit 后过期 → 关闭后读会 detach 报错）
        parameters = getattr(row, "parameters", None) if row is not None else None
        source_session_id = str(getattr(row, "session_id", "") or "") \
            if row is not None else ""
    if row is None:
        raise BatchExecutionError("JOB_NOT_FOUND", str(job_id))
    return load_manifest(parameters, source_session_id=source_session_id)


async def _drive(
    job_id: int, parameters: dict[str, object], job: Any,
    runner: Callable[[dict[str, object]], Awaitable[dict[str, object]]],
    *, runtime: Any = None, store: Any = None,
    source_session_id: str = "",
) -> dict[str, object]:
    from app.services.workflow_runtime.store import InstanceStore

    manifest = await load_manifest_async(parameters,
                                         source_session_id=source_session_id)
    if store is None:
        store = InstanceStore()
    owner_scope = manifest.get("owner_scope") or ""
    if not owner_scope:
        from app.services.jobs.store import DurableJobStore
        from app.tools._utils import db_session

        with db_session() as db:
            row = DurableJobStore.get_sync(db, int(job_id))
            owner_scope = str(getattr(row, "owner_scope", "") or "") \
                if row is not None else ""

    # reconcile：succeeded-verified 的 prior receipt 跳过；全部 prior
    # （含 failed/cancelled）保留作 attempt 序号种子。
    prior = await _load_prior_receipts(
        job_id, source_session_id=source_session_id)
    prior_by_key: Dict[str, dict[str, object]] = {}
    verified_succeeded: Dict[str, dict[str, object]] = {}
    for r in prior:
        key = str(r.get("child_key") or "")
        if not key:
            continue
        prior_by_key[key] = r
        if str(r.get("status")) == "succeeded":
            inst_id = str(r.get("instance_id") or "")
            inst = store.get_instance(inst_id) if inst_id else None
            if inst is not None and inst.get("status") == "succeeded":
                verified_succeeded[key] = r  # 真实终态 succeeded → 零重复写
    if job is not None:
        proj = _projection(list(verified_succeeded.values()),
                           manifest, phase="reconciled")
        # reconcile 写不丢既有指针：summary_ref 指针 + 未验证 receipts
        # （failed/cancelled 历史）原样带过，crash 序列不丢证据。
        prev = _load_row_summary(job_id)
        prev_batch = prev.get("batch") if isinstance(prev, dict) else None
        if isinstance(prev_batch, dict) and prev_batch.get("summary_ref"):
            proj["batch"]["summary_ref"] = prev_batch["summary_ref"]
            proj["batch"]["summary"] = prev_batch.get("summary")
        for r in prior_by_key.values():
            if str(r.get("status")) != "succeeded" and \
                    r.get("child_key") not in verified_succeeded:
                proj["children"].append(r)
        proj["children"].sort(key=lambda r: str(r.get("child_key") or ""))
        _persist(job_id, proj)

    sem = asyncio.Semaphore(
        max(1, min(int(manifest.get("max_concurrency", 2)), 8)))
    state = {"cancelled": False, "stop": False}
    cancel_event = asyncio.Event()
    inflight: Dict[str, Dict[str, str]] = {}  # child_key -> instance slot
    receipts: Dict[str, dict[str, object]] = dict(verified_succeeded)
    order = [c["key"] for c in manifest["children"]
             if c["key"] not in verified_succeeded]
    specs = {c["key"]: c for c in manifest["children"]}

    async def _one(child_key: str) -> None:
        async with sem:
            if state["cancelled"]:
                receipts[child_key] = _skipped(child_key, "batch_cancelled")
                return
            if state["stop"]:
                receipts[child_key] = _skipped(child_key, "stop_on_fatal")
                return
            attempt = _next_attempt(prior_by_key.get(child_key), 1)
            slot: Dict[str, str] = {"instance_id": ""}
            inflight[child_key] = slot
            ctx = {
                "job_id": job_id,
                "child_index": list(specs).index(child_key),
                "child_key": child_key,
                "attempt": attempt,
                "spec": specs[child_key],
                "source_session_id": manifest["source_session_id"],
                "owner_scope": owner_scope,
                "org_id": manifest.get("org_id") or None,
                "project_id": manifest["project_id"],
                "model_slug": manifest["model_slug"],
                "package": manifest["package"],
                "deadline_per_child_s": manifest["deadline_per_child_s"],
                "cancel_event": cancel_event,
                "instance_slot": slot,
            }
            started = time.time()
            receipt = await runner(ctx)
            receipt.setdefault("child_key", child_key)
            receipt.setdefault("attempt", attempt)
            receipt.setdefault("duration_ms",
                               int((time.time() - started) * 1000))
            receipts[child_key] = receipt
            inflight.pop(child_key, None)
            if job is not None:
                job.progress(
                    min(99, int(90 * len(receipts)
                                / max(1, len(manifest["children"])))),
                    f"child {child_key} {receipt.get('status', '?')}"
                    [:200])
                _persist(job_id, _projection(list(receipts.values()),
                                             manifest, phase="running"))
            if (manifest.get("failure_policy") == "stop_on_fatal"
                    and receipt.get("status") == "failed"
                    and receipt.get("error_code") in BATCH_FATAL_ERROR_CODES):
                state["stop"] = True

    async def _watch() -> None:
        while not all(t.done() for t in tasks.values()):
            # 读内存 token（看门狗线程按 2.5s 周期推 DB 取消事实）——
            # 不在 0.25s 循环里直打 DB（每批次 4 读/秒 × 全程不可接受）
            if job is not None and (job.cancelled or job.poll_cancel()):
                if not state["cancelled"]:
                    state["cancelled"] = True
                    cancel_event.set()
                    # 在跑 child 走既有取消面（CAS cancel_requested →
                    # driver 波次边界收敛 CANCELLED；未启动的 child 由
                    # cancel_event/state 在信号量边界跳过）
                    for key, slot in list(inflight.items()):
                        inst_id = slot.get("instance_id") or ""
                        if not inst_id:
                            continue
                        try:
                            await _cancel_instance(runtime, inst_id,
                                                   owner_scope)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning(
                                "[batch] cancel child %s failed: %s",
                                key, exc)
                return
            await asyncio.sleep(_WATCH_INTERVAL_S)

    tasks = {k: asyncio.ensure_future(_one(k)) for k in order}
    watcher = asyncio.ensure_future(_watch())
    try:
        if tasks:
            results = await asyncio.gather(*tasks.values(),
                                           return_exceptions=True)
            # 单 child 协程异常（progress/persist 等 runner 外路径）→
            # 证据化 receipt，绝不孤儿化兄弟任务或在跑实例。
            for key, res in zip(tasks.keys(), results):
                if isinstance(res, BaseException) and key not in receipts:
                    receipts[key] = {
                        "child_key": key, "attempt": 1,
                        "status": "failed",
                        "error_code": "CHILD_DRIVER_ERROR",
                        "error_detail": str(res)[:200],
                        "instance_id": (inflight.get(key) or {}).get(
                            "instance_id", ""),
                        "child_session": "", "param_values": {},
                        "labels": specs.get(key, {}).get("labels", {}),
                        "input_map": {}, "output_refs": {},
                        "output_refs_truncated": 0, "reuse_nodes": 0,
                        "duration_ms": 0}
    finally:
        watcher.cancel()
        try:
            await watcher
        except BaseException:  # noqa: BLE001 — 观察协程收尾，不遮蔽主异常
            pass

    final = _projection(list(receipts.values()), manifest, phase="final",
                        child_cap=100, slim=True)
    # 汇总投影（WP3）：真实 receipts 聚合 + 诚实可比性；summary ref 落
    # source session（有界表）。失败证据化，绝不阻断批次终态。
    try:
        from app.services.batch_production.summary import build_summary

        summary = await build_summary(manifest, list(receipts.values()))
        summary["receipts"] = list(receipts.values())
        summary_ref = await _store_summary_ref(manifest, summary)
        final["batch"]["summary"] = {
            "rows": summary["rows"][:50],
            "counts": summary["counts"],
            "totals": summary["totals"],
            "totals_reason": summary["totals_reason"],
            "denominator_note": summary["denominator_note"],
        }
        final["batch"]["summary_ref"] = summary_ref
    except Exception as exc:  # noqa: BLE001 — 汇总失败不吞批次成功
        logger.warning("[batch] summary build failed job=%s: %s", job_id, exc)
        final["batch"]["summary_error"] = str(exc)[:160]
    _persist(job_id, final)
    if state["cancelled"]:
        raise OperationCancelled("batch cancelled by owner")
    summary = final["counts"]
    # 全军覆没（无政策停排介入）→ 批次 typed 失败；stop_on_fatal 政策
    # 停排 = 批次如实完成（skipped 证据在 result_summary）。
    policy_stopped = bool(state["stop"]) and summary["skipped"] > 0
    if (summary["succeeded"] == 0 and summary["failed"] > 0
            and not policy_stopped):
        raise BatchExecutionError(
            "ALL_CHILDREN_FAILED",
            f"0/{final['children_total']} children succeeded; "
            "per-child evidence in result_summary")
    return final


def _load_row_summary(job_id: int) -> dict[str, object]:
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session

    with db_session() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        rs = getattr(row, "result_summary", None) if row is not None else None
    return rs if isinstance(rs, dict) else {}


async def _cancel_instance(runtime: Any, instance_id: str,
                           owner_scope: str) -> None:
    if not instance_id or runtime is None:
        return
    try:
        await runtime.cancel_instance(instance_id, owner_scope=owner_scope)
    except Exception as exc:  # noqa: BLE001 — 取消失败保留原收敛路径
        logger.warning("[batch] cancel_instance %s: %s", instance_id, exc)


def _skipped(child_key: str, reason: str) -> dict[str, object]:
    return {"child_key": child_key, "attempt": 0, "status": "skipped",
            "skip_reason": reason, "error_code": "", "error_detail": "",
            "instance_id": "", "child_session": "", "param_values": {},
            "labels": {}, "input_map": {}, "output_refs": {},
            "output_refs_truncated": 0, "reuse_nodes": 0, "duration_ms": 0}


def _next_attempt(prior: Optional[dict[str, object]], default: int) -> int:
    """attempt 序号：prior receipt（任意终态）+1；首轮 = default(1)。"""
    if not prior:
        return max(1, default)
    return int(prior.get("attempt") or 0) + 1


async def _load_prior_receipts(job_id: int, *,
                               source_session_id: str = ""
                               ) -> List[dict[str, object]]:
    """prior receipts 三源合并：result_summary（可能被字节闸截断）∪
    result_ref/summary_ref 载荷（全量）—— 每 child 取最新 attempt。"""
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session

    rows: List[dict[str, object]] = []
    with db_session() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        rs = getattr(row, "result_summary", None) if row is not None \
            else None
        result_ref = str(getattr(row, "result_ref", "") or "") \
            if row is not None else ""
        batch_ref = ""
        if isinstance(rs, dict):
            b = rs.get("batch")
            batch_ref = str((b or {}).get("summary_ref") or "") \
                if isinstance(b, dict) else ""
    if row is None:
        return []
    if isinstance(rs, dict) and isinstance(rs.get("children"), list):
        rows.extend(c for c in rs["children"] if isinstance(c, dict))
    for ref in (result_ref, batch_ref):
        if not ref:
            continue
        try:
            from app.services.session_data import session_data_manager

            payload = await session_data_manager.get(source_session_id, ref)
        except Exception:  # noqa: BLE001 — 证据源读取失败不炸对账
            payload = None
        if isinstance(payload, dict):
            extra = payload.get("receipts")
            if isinstance(extra, list):
                rows.extend(c for c in extra if isinstance(c, dict))
    # 按 (child_key, attempt) 去重，保留最新 attempt
    latest: Dict[str, dict[str, object]] = {}
    for r in rows:
        key = str(r.get("child_key") or "")
        if not key:
            continue
        prev = latest.get(key)
        if prev is None or int(r.get("attempt") or 0) >= int(
                prev.get("attempt") or 0):
            latest[key] = r
    return list(latest.values())





def _slim_receipt(r: dict[str, object]) -> dict[str, object]:
    """终态投影行的最小形态（result_summary 16KB 预算内可预测）。"""
    return {
        "child_key": str(r.get("child_key") or "")[:96],
        "attempt": int(r.get("attempt") or 0),
        "status": str(r.get("status") or "unknown"),
        "error_code": str(r.get("error_code") or "")[:64],
        "instance_id": str(r.get("instance_id") or "")[:64],
        "child_session": str(r.get("child_session") or "")[:96],
        "reuse_nodes": int(r.get("reuse_nodes") or 0),
        "duration_ms": int(r.get("duration_ms") or 0),
    }


def _projection(receipts: Any, manifest: dict[str, object],
                *, phase: str, child_cap: int = 100,
                slim: bool = False) -> dict[str, object]:
    if isinstance(receipts, dict):
        items = list(receipts.values())
    else:
        items = list(receipts)
    items = sorted(items, key=lambda r: str(r.get("child_key") or ""))
    # 终态 result 经 jobs redaction 字节闸（MAX_RESULT_BYTES 16KB）——
    # children 有界截断，全量证据在 summary ref（result_ref 列不受限）。
    omitted = max(0, len(items) - int(child_cap))
    if omitted:
        items = items[:child_cap]
    if slim:
        items = [_slim_receipt(c) if isinstance(c, dict) else c
                 for c in items]
    return {
        "batch": {
            "plan_fingerprint": manifest.get("plan_fingerprint", ""),
            "model_slug": manifest.get("model_slug", ""),
            "package": manifest.get("package", {}),
            "failure_policy": manifest.get("failure_policy", ""),
            "region_disjoint": bool(manifest.get("region_disjoint", False)),
            "summary_fields": list(manifest.get("summary_fields") or []),
            "phase": phase,
        },
        "children": items,
        "children_omitted": omitted,
        # 计数来自全量 receipts（截断只影响展示数组，不污染分母）
        **summarize_receipts(receipts if not isinstance(receipts, dict)
                             else list(receipts.values())),
    }


async def _store_summary_ref(manifest: dict[str, object],
                             summary: dict[str, object]) -> str:
    """有界汇总表 → source session ref（用户可从批次详情 drill 到原始 ref）。"""
    from app.services.session_data import session_data_manager

    payload = {
        "kind": "batch_production_summary_v1",
        "plan_fingerprint": manifest.get("plan_fingerprint", ""),
        "model_slug": manifest.get("model_slug", ""),
        # 全量 receipts（对账事实源之一；result_summary 有字节闸）
        "receipts": list(summary.get("receipts") or []),
        "rows": summary["rows"],
        "counts": summary["counts"],
        "totals": summary["totals"],
        "totals_reason": summary["totals_reason"],
        "denominator_note": summary["denominator_note"],
    }
    return await session_data_manager.store(
        manifest.get("source_session_id") or "", payload,
        prefix="batch_summary")


def _persist(job_id: int, payload: dict[str, object]) -> None:
    """receipts 直写 result_summary（普通列更新，不触碰状态机；同 atlas）。"""
    try:
        from sqlalchemy import update

        from app.models.db_model import AnalysisTask
        from app.tools._utils import db_session

        with db_session() as db:
            db.execute(
                update(AnalysisTask)
                .where(AnalysisTask.id == int(job_id))
                .values(result_summary=payload))
            db.commit()
    except Exception as ex:  # noqa: BLE001 — 证据直写失败不吞原始错误
        logger.warning("[batch] result_summary persist failed job=%s: %s",
                       job_id, ex)


def _run_async_blocking(coro: Awaitable[Any]) -> Any:
    """loop 无关的阻塞执行（同 atlas_batch._run_async_blocking 门法）。"""
    import threading

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        from app.core.async_runner import run_sync

        return run_sync(coro)

    out: dict[str, object] = {}

    def _runner() -> None:
        try:
            out["value"] = asyncio.run(coro)
        except BaseException as ex:  # noqa: BLE001 — 线程异常面回抛
            out["error"] = ex

    t = threading.Thread(target=_runner, name="batch-async-bridge",
                         daemon=True)
    t.start()
    t.join()
    if "error" in out:
        raise out["error"]
    return out.get("value")


__all__ = [
    "execute_batch_production", "build_manifest", "load_manifest",
    "manifest_fingerprint", "load_manifest_async",
    "default_child_runner", "BatchExecutionError", "ChildFailure",
    "BATCH_FATAL_ERROR_CODES", "CHILD_SESSION_PREFIX",
]
