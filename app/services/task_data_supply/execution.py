"""WP4/R1 · 供给计划执行服务（生产数据面单管线桥接）。

R1 评审修复（B-P1-1/B-P1-2/B-P1-4、A-P1-2、C-P1-1/C-P3-1）：
- **投影不再丢弃**：``ads_request``（bbox/time_range/columns/sample_rate）
  投影为既有 ``QuerySpec`` 后传给 ``materialize_catalog_item``——
  绝不静默回退到下游默认 ``limit=500`` 全量采样；
- **fabric id 空间桥接**：联邦目录候选（``fabric:<dataset_id>``）按
  ``sync_catalog`` 的既有 id 约定解析回 ``CatalogItemModel``（只读查询，
  不复制第二套 id 体系；解析不到 → 类型化失败 + 诚实披露）；
- **租户授权**：物化前对 CatalogItemModel 的 DataSource 做
  ``_require_tenant_owned`` 同语义租户校验（REST ``_authorize_catalog_item``
  的工具侧等价物——404 语义不泄漏跨租户存在性）；
- **幂等**：已 completed/partial 的步骤跳过不重跑（重复请求不重复付费）；
  计划级 executing 状态做单进程并发抢占；
- 错误文本统一截断，不泄漏内部细节。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services.jobs.cancellation import OperationCancelled
from app.services.task_data_supply.supply_plan import (
    SupplyPlan,
    SupplyPlanner,
    SupplyStep,
)

logger = logging.getLogger(__name__)

#: 执行面获取行数上限（有界；超出部分在回执中如实披露截断）。
_EXECUTE_MAX_ROWS = 50_000


def _caller_identity() -> Tuple[Optional[str], Optional[str]]:
    """(user_id, org_id) from the tool execution context（data_discovery 同款）。"""
    from app.utils.best_effort import best_effort

    with best_effort(
        "task-supply-caller-identity",
        "tools-task-data-supply-caller-identity-best-effort",
    ):
        from app.services.provenance.context import get_tool_execution_context

        ctx = get_tool_execution_context()
        if ctx is not None:
            # 归一 str（DataSourceModel.owner_id 为 str；ctx 侧可能为 int）
            uid = ctx.user_id
            oid = ctx.org_id
            return (str(uid) if uid is not None else None,
                    str(oid) if oid is not None else None)
    return None, None


def _resolve_fabric_catalog_item(db, candidate_id: str, source_ref: str):
    """联邦目录候选 → CatalogItemModel（sync_catalog 既有 id 约定，只读）。

    sync 落库 id 形如 ``cat_{source_id}_{name}``（name 含 ``.``/``/`` 时
    追加 ``_<sha16>``）；联邦目录候选 id 是 ``fabric:<dataset_id>``，
    ``source_ref`` 携带 source_id。解析不到 → None（调用方类型化失败，
    不猜第四种 id 形态）。
    """
    from app.models.data_fabric import CatalogItemModel

    dataset_id = candidate_id[len("fabric:"):] if candidate_id.startswith(
        "fabric:") else candidate_id
    tried: List[str] = []
    if source_ref:
        base = f"cat_{source_ref}_{dataset_id}".replace(".", "_").replace(
            "/", "_")
        if "." in dataset_id or "/" in dataset_id:
            base += "_" + hashlib.sha256(
                dataset_id.encode("utf-8")).hexdigest()[:16]
        tried.append(base)
    tried.append(dataset_id)  # 退化：候选 id 本身已是 CatalogItemModel id
    for cid in tried:
        row = db.query(CatalogItemModel).filter(
            CatalogItemModel.id == cid).first()
        if row is not None:
            return row
    return None


def _tenant_owns_source(source, caller_user_id: Optional[str],
                        caller_org_id: Optional[str]) -> bool:
    """与 data_fabric._require_tenant_owned 同语义（布尔化）：

    匿名 → 只允许 org/owner 双空的全局源；有 org → 同 org / 本人 /
    全局源；无 org → 本人 / 全局源。不满足 → False（调用方 404 语义）。
    """
    if source is None:
        return False
    if caller_user_id is None:
        return source.org_id is None and source.owner_id is None
    if caller_org_id is not None:
        return (source.org_id == caller_org_id
                or source.owner_id == caller_user_id
                or (source.org_id is None and source.owner_id is None))
    return (source.owner_id == caller_user_id
            or (source.org_id is None and source.owner_id is None))


def _query_spec_from_ads(ads_request: Dict[str, Any]):
    """计划投影 → 既有 QuerySpec（bbox/time/columns 逐字段下推）。

    ``limit`` 取有界执行帽（不静默 500 采样）；跨线 bbox 不在此拆分——
    QuerySpec 校验拒绝时按类型化失败如实上报（计划层已披露）。
    """
    from app.schemas.data_fabric_schema import QuerySpec

    bbox = ads_request.get("bbox")
    if isinstance(bbox, list) and len(bbox) == 4 and bbox[0] > bbox[2]:
        bbox = None  # 跨线形状对单 bbox 下推不可解析——保持 None 并披露
    version = str(ads_request.get("version") or "").strip()[:128]
    extra = {"version": version} if version else {}
    return QuerySpec(
        bbox=bbox if isinstance(bbox, list) and len(bbox) == 4 else None,
        columns=[str(c) for c in (ads_request.get("columns") or [])][:16]
        or None,
        datetime_range=(
            [str(t) for t in tr] if (tr := ads_request.get("time_range"))
            else None),
        limit=10_000,
        max_rows=_EXECUTE_MAX_ROWS,
        max_pages=200,
        max_vertices=50_000_000,
        max_bytes=256 * 1024 * 1024,
        deadline_s=30.0,
        **extra,
    )


async def execute_plan_steps(
    session_id: str,
    plan: SupplyPlan,
    *,
    roles: Optional[set] = None,
    planner: Optional[SupplyPlanner] = None,
    caller_identity: Optional[Tuple[Optional[str], Optional[str]]] = None,
    store=None,
    checkpoint: Optional[Callable[[], None]] = None,
    progress: Optional[Callable[[int, str], None]] = None,
    fault_injector: Optional[Callable[[str, SupplyStep], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Cross-worker execution entry: claim the session, reload durable truth, run."""
    from app.services.distributed_lock import (
        LockContentionError,
        LockDegradedError,
        LockLostError,
        session_lock,
    )

    try:
        async with session_lock(
                f"task-supply:{session_id}",
                fail_on_degraded=True,
                fail_on_lost=True):
            if store is not None:
                latest = await store.get_async(session_id, plan.plan_id)
                if latest is None:
                    return [{"role": "*", "outcome": "failed",
                             "code": "TASK_SUPPLY_PLAN_NOT_FOUND",
                             "error": "计划不存在或已被清理"}], []
                plan = latest
            return await _execute_plan_steps_unlocked(
                session_id, plan, roles=roles, planner=planner,
                caller_identity=caller_identity, store=store,
                checkpoint=checkpoint, progress=progress,
                fault_injector=fault_injector)
    except LockContentionError:
        return [{"role": "*", "outcome": "failed",
                 "code": "TASK_SUPPLY_PLAN_BUSY",
                 "error": "计划正在其他 worker 执行中"}], []
    except (LockDegradedError, LockLostError) as exc:
        return [{"role": "*", "outcome": "failed",
                 "code": "TASK_SUPPLY_EXECUTION_LEASE_UNAVAILABLE",
                 "error": str(exc)[:200]}], []


async def _execute_plan_steps_unlocked(
    session_id: str,
    plan: SupplyPlan,
    *,
    roles: Optional[set] = None,
    planner: Optional[SupplyPlanner] = None,
    caller_identity: Optional[Tuple[Optional[str], Optional[str]]] = None,
    store=None,
    checkpoint: Optional[Callable[[], None]] = None,
    progress: Optional[Callable[[int, str], None]] = None,
    fault_injector: Optional[Callable[[str, SupplyStep], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """执行计划步骤（幂等）：返回 (results, skipped)。

    幂等语义（R1 评审 B P1-4 + R2 评审 B 修正）：已 completed/partial
    的步骤跳过不重跑（回执 skipped 可见）；并发互斥用 ``plan.in_flight``
    旗标（不再复用 state 字段——roles 过滤执行曾把计划楔死在 executing，
    R2-B 运行时复现）。``caller_identity``（R2 评审 C P1）：REST 入口
    显式传入 ``(user_id, org_id)``——工具执行上下文只在 agent 链路绑定，
    REST 不传会对非全局 fabric 源 fail-closed。
    """
    planner = planner or SupplyPlanner()
    if plan.in_flight:
        return [{"role": "*", "outcome": "failed",
                 "code": "TASK_SUPPLY_PLAN_BUSY",
                 "error": "计划正在执行中（并发抢占）"}], []
    if plan.state == "requires_confirmation":
        return [{"role": "*", "outcome": "failed",
                 "code": "TASK_SUPPLY_PLAN_NEEDS_CONFIRMATION",
                 "error": "存在未决策事项"}], []
    if plan.state == "cancelled":
        return [{"role": "*", "outcome": "failed",
                 "code": "TASK_SUPPLY_PLAN_CANCELLED",
                 "error": "计划已取消"}], []

    async def _durably_cancelled() -> bool:
        if store is None:
            return False
        latest = await store.get_async(session_id, plan.plan_id)
        return latest is not None and latest.state == "cancelled"

    async def _persist() -> Optional[str]:
        if store is None:
            return None
        try:
            await store.save_async(session_id, plan)
            return None
        except Exception as exc:  # noqa: BLE001
            return str(exc)[:200]

    plan.in_flight = True
    results: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    try:
        selected = [step for step in plan.steps if not roles or step.role in roles]
        total = max(1, len(selected))
        for index, step in enumerate(selected, 1):
            if checkpoint is not None:
                checkpoint()
            if progress is not None:
                progress(5 + (90 * index // total), f"执行供给步骤 {step.role}")
            if await _durably_cancelled():
                planner.record_cancel(plan, reason="执行期间用户取消")
                results.append({"role": step.role, "outcome": "cancelled",
                                "code": "TASK_SUPPLY_PLAN_CANCELLED"})
                break
            if step.outcome in ("completed", "partial"):
                skipped.append({"role": step.role, "outcome": step.outcome,
                                "receipt_ref": step.receipt_ref[:96],
                                "fetch_evidence": step.to_bounded_dict()[
                                    "fetch_evidence"]})
                continue
            if step.action == "keep_gap":
                planner.record_outcome(
                    plan, step.role, outcome="partial",
                    disclosure="用户明确保留缺口；未获取、未填充、未伪装满足")
                persist_error = await _persist()
                row = {"role": step.role, "outcome": "partial",
                       "receipt_ref": "", "rows": None}
                if persist_error:
                    row["code"] = "TASK_SUPPLY_RECEIPT_PERSIST_FAILED"
                    row["persistence_error"] = persist_error
                results.append(row)
                continue
            if step.action not in ("acquire", "use_bound"):
                planner.record_outcome(
                    plan, step.role, outcome="failed",
                    disclosure=(f"步骤动作 {step.action} 不可自动执行"
                                "（需用户上传/澄清/继续搜索）"))
                persist_error = await _persist()
                row = {"role": step.role, "outcome": "failed",
                       "code": "TASK_SUPPLY_STEP_NOT_EXECUTABLE"}
                if persist_error:
                    row["code"] = "TASK_SUPPLY_RECEIPT_PERSIST_FAILED"
                    row["persistence_error"] = persist_error
                results.append(row)
                continue
            try:
                recovered = await _recover_materialized_step(session_id, step)
                if recovered is not None:
                    outcome, receipt, rows, disc = recovered
                else:
                    if fault_injector is not None:
                        fault_injector("before_request", step)
                    outcome, receipt, rows, disc = await _execute_step(
                        session_id, step, caller_identity=caller_identity)
                    if fault_injector is not None:
                        fault_injector("after_response_before_commit", step)
                if checkpoint is not None:
                    checkpoint()
                if await _durably_cancelled():
                    planner.record_cancel(plan, reason="物化完成前用户取消")
                    results.append({"role": step.role, "outcome": "cancelled",
                                    "code": "TASK_SUPPLY_CANCELLED_DURING_STEP",
                                    "late_receipt_ref": receipt[:96]})
                    break
                if outcome == "completed" and (
                        step.accepted_gap
                        or step.coverage_verdict == "partial"):
                    outcome = "partial"
                    disc = "；".join(filter(None, [
                        str(disc or ""),
                        "已知覆盖缺口/用户确认的实质缺口保留为 partial",
                    ]))
                if fault_injector is not None:
                    fault_injector("after_materialization_before_receipt", step)
                planner.record_outcome(
                    plan, step.role, outcome=outcome, receipt_ref=receipt,
                    rows_written=rows, disclosure=disc)
                persist_error = await _persist()
                row = {"role": step.role, "outcome": outcome,
                       "receipt_ref": receipt[:96], "rows": rows,
                       "fetch_evidence": step.to_bounded_dict()[
                           "fetch_evidence"]}
                if persist_error:
                    row["code"] = "TASK_SUPPLY_RECEIPT_PERSIST_FAILED"
                    row["persistence_error"] = persist_error
                results.append(row)
            except OperationCancelled:
                raise
            except Exception as e:  # noqa: BLE001
                if await _durably_cancelled():
                    planner.record_cancel(plan, reason="物化失败期间用户取消")
                    results.append({"role": step.role, "outcome": "cancelled",
                                    "code": "TASK_SUPPLY_PLAN_CANCELLED"})
                    break
                planner.record_outcome(
                    plan, step.role, outcome="failed",
                    disclosure=f"物化失败（如实披露）: {str(e)[:200]}")
                persist_error = await _persist()
                row = {"role": step.role, "outcome": "failed",
                       "code": "TASK_SUPPLY_MATERIALIZATION_FAILED",
                       "error": str(e)[:200]}
                if persist_error:
                    row["code"] = "TASK_SUPPLY_RECEIPT_PERSIST_FAILED"
                    row["persistence_error"] = persist_error
                results.append(row)
    finally:
        plan.in_flight = False
        if plan.state != "cancelled":
            planner._refresh_state(plan)
        if store is not None and plan.state != "cancelled":
            await _persist()
    return results, skipped


async def _recover_materialized_step(session_id: str, step: SupplyStep):
    """Adopt a verified prior materialization after a crash before receipt commit."""
    if step.action != "acquire" or not step.dedup_key:
        return None
    from app.services.data_fabric.fingerprint import dataset_fingerprint_service
    from app.services.session_data_protocol import get_session_store

    backend = get_session_store()
    alias = f"task-supply:{step.dedup_key}"
    ref = await backend.resolve_alias(session_id, alias)
    candidates = [] if ref == alias else [ref]
    if candidates:
        payload = await backend.get(session_id, candidates[0])
        props = payload.get("properties") if isinstance(payload, dict) else None
        if not isinstance(props, dict) or props.get("task_supply_dedup_key") != step.dedup_key:
            candidates = []
    if not candidates:
        refs = await backend.list_refs(session_id)
        candidates = [candidate for candidate in refs if candidate.startswith("ref:data-fabric-")]
    for candidate in candidates:
        payload = await backend.get(session_id, candidate)
        if not isinstance(payload, dict):
            continue
        props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
        if props.get("task_supply_dedup_key") != step.dedup_key:
            continue
        features = payload.get("features")
        if not isinstance(features, list):
            continue
        evidence = props.get("query_evidence") if isinstance(props.get("query_evidence"), dict) else {}
        expected_sha = evidence.get("content_sha256")
        expected_count = evidence.get("rows_returned")
        if not isinstance(expected_sha, str) or not expected_sha:
            continue
        actual_sha = await asyncio.to_thread(
            dataset_fingerprint_service.calculate_data_fingerprint, features
        )
        if actual_sha != expected_sha:
            continue
        if (isinstance(expected_count, int) and not isinstance(expected_count, bool)
                and len(features) != expected_count):
            continue
        step.fetch_evidence = _fetch_evidence_from_result({
            "query_evidence": evidence,
            "content_sha256": actual_sha,
            "verification": {
                "ok": True,
                "method": "session_ref_readback_recovery",
                "feature_count": len(features),
                "content_sha256": actual_sha,
            },
        })
        truncated = bool(props.get("truncated"))
        return (
            "partial" if truncated else "completed",
            candidate,
            len(features),
            "崩溃恢复：采用同 dedup_key 的既有 SessionStore ref，并重新核验计数/校验和",
        )
    return None


async def _execute_step(session_id: str, step: SupplyStep,
                        *, caller_identity=None):
    """单步骤真实执行：走既有 MaterializationService 生产数据面。

    - acquire + fabric 通道 → id 解析 + 租户校验 + QuerySpec 投影后
      ``materialize_catalog_item``（REST 与 agent 共用的单管线）；
    - use_bound / local 通道 → 数据已在会话内，确认绑定零获取。
    返回 (outcome, receipt_ref, rows, disclosure)。
    """
    if step.action == "use_bound":
        from app.services.artifact_registry import probe_ref

        descriptor = await probe_ref(session_id, step.candidate_id)
        if descriptor is None:
            return ("failed", "", None,
                    "已绑定 ref 当前不可用（不存在/已过期/不可判定）")
        return ("completed", step.candidate_id, None,
                "已绑定数据直接使用（零获取，ref 活性已核验）")
    cand_channel = (step.channel or "").lower()
    if cand_channel in ("local", ""):
        from app.services.artifact_registry import probe_ref

        descriptor = await probe_ref(session_id, step.candidate_id)
        if descriptor is None:
            return ("failed", "", None,
                    "会话内候选 ref 当前不可用（不存在/已过期/不可判定）")
        return ("completed", step.candidate_id, None,
                "会话内已有资产直接使用（零获取，ref 活性已核验）")
    if cand_channel not in ("data_fabric_catalog", "data_fabric_stac"):
        return ("failed", "", None,
                f"通道 {step.channel} 暂无生产物化路径（如实拒绝，"
                "不静默绕道）")

    bbox = step.ads_request.get("bbox")
    if (isinstance(bbox, list) and len(bbox) == 4 and bbox[0] > bbox[2]):
        return ("failed", "", None,
                "任务范围跨日期线：当前单 bbox 物化通道不支持，拒绝无范围"
                "扩取（需显式拆分或更换支持跨线的来源）")

    from app.core.database import SessionLocal
    from app.services.data_fabric.manager import DataFabricManager

    if caller_identity is not None:
        caller_user_id, caller_org_id = caller_identity
    else:
        caller_user_id, caller_org_id = _caller_identity()
    spec = _query_spec_from_ads(step.ads_request)
    disclosure_parts: List[str] = []

    with SessionLocal() as db:
        item = _resolve_fabric_catalog_item(
            db, step.candidate_id,
            getattr(step, "source_ref", "") or "")
        if item is None:
            return ("failed", "", None,
                    f"候选 {step.candidate_id} 无法解析到目录条目"
                    "（目录未同步或 id 形态不识别——如实失败）")
        from app.models.data_fabric import DataSourceModel

        src = db.query(DataSourceModel).filter(
            DataSourceModel.id == item.source_id).first()
        if not _tenant_owns_source(src, caller_user_id, caller_org_id):
            # 404 语义：不泄漏跨租户条目存在性（R1 评审 B P1-2）
            return ("failed", "", None,
                    "候选目录条目不可见（无租户权限——如实拒绝）")
        expected_version = str(
            step.ads_request.get("version") or "").strip()[:128]
        if expected_version:
            actual_fp = str(getattr(item, "fingerprint", "") or "").strip()
            if actual_fp != expected_version:
                # 计划钉版必须与目录当前内容指纹一致：绝不在版本漂移后
                # 静默取最新 revision（F239）。
                return ("failed", "", None,
                        f"候选版本已漂移（计划钉版 {expected_version[:24]}，"
                        f"目录当前 {actual_fp[:24] or '<missing>'}）——"
                        "拒绝静默取最新版本")
        result = await DataFabricManager.materialize_catalog_item(
            db, session_id, item_id=item.id, query_spec=spec,
            task_supply_dedup_key=step.dedup_key or None)
    if result.get("success") is False:
        return ("failed", "", None,
                f"物化失败（{result.get('error_type') or 'MATERIALIZATION_FAILED'}）: "
                f"{str(result.get('error') or 'unknown error')[:160]}")
    verification = result.get("verification")
    if isinstance(verification, dict) and verification.get("ok") is False:
        return ("failed", "", None,
                "物化 ref 未通过独立计数/校验和核验（如实失败）")
    ref = str(result.get("ref_id") or result.get("ref") or "")
    rows = None
    for k in ("feature_count", "rows"):
        v = result.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            rows = v
            break
    if not ref:
        return ("failed", "", None,
                f"物化未返回产物 ref（如实失败）: {str(result)[:160]}")
    truncated = bool(result.get("truncated") or result.get("has_more"))
    if rows is not None and rows >= _EXECUTE_MAX_ROWS:
        truncated = True
        disclosure_parts.append(
            f"结果达到执行行数上限 {_EXECUTE_MAX_ROWS}——实际为有界截断"
            "（不冒充全量）")
    if truncated:
        disclosure_parts.append("来源仍有更多数据或命中执行上限——本次为 partial")
    step.fetch_evidence = _fetch_evidence_from_result(result)
    evidence = step.fetch_evidence
    for key in (
        "pages_read", "bytes_read", "query_fingerprint", "response_bytes",
        "fetched_bbox", "content_sha256",
    ):
        value = evidence.get(key)
        if isinstance(value, (int, float, str, list, tuple)) and len(str(value)) <= 160:
            disclosure_parts.append(f"{key}={value}")
    verification = evidence.get("verification")
    if isinstance(verification, dict) and verification.get("ok") is True:
        disclosure_parts.append("ref_readback_verified=true")
    disclosure = "；".join(disclosure_parts)
    return ("partial" if truncated else "completed", ref, rows, disclosure)


def _fetch_evidence_from_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Project existing query evidence and materialization verification."""
    evidence = result.get("query_evidence")
    source = evidence if isinstance(evidence, dict) else {}
    out: Dict[str, Any] = {}
    for key in (
        "query_fingerprint", "response_bytes", "fetched_bbox",
        "content_sha256", "rows_fetched", "rows_returned",
        "capability_snapshot", "pages_read", "bytes_read",
        "pagination_strategy", "pagination_complete",
        "pagination_stop_reason", "version_drift_detected", "version_note",
    ):
        value = source.get(key)
        if value is not None:
            out[key] = value
    content_sha = result.get("content_sha256")
    if isinstance(content_sha, str) and content_sha:
        out["content_sha256"] = content_sha
    verification = result.get("verification")
    if isinstance(verification, dict):
        out["verification"] = dict(verification)
    return out


__all__ = ["execute_plan_steps", "_execute_step", "_planner_service"]


def _planner_service() -> SupplyPlanner:
    return SupplyPlanner()
