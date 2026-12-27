"""批次生产 Agent 工具 —— 有界参数批次生产的 Pi 原生入口（GOAL-20261130-05）。

六工具族：plan（零写预览）→ submit（显式确认才花钱）→ status（有界摘要）
→ cancel（复用 durable 取消）→ retry_child（选择性重试）→ results（分页）。

与 REST ``/api/v1/batch-runs`` 同一服务面（BatchPlanner/submit/executor），
输入仅受控 ID/参数合同 —— 不给模型任意 eval/SQL/路径面；返回 bounded
digest（计数/指纹/前 20 child 摘要），详细载荷走 ref/分页，不进上下文。
"""
import json
from types import SimpleNamespace
import logging
from typing import Any, Optional

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

#: digest 内 child 明细上限（与 plan 预览界一致）。
_DIGEST_CHILDREN = 20


def _parse_json_arg(raw: str, *, field: str) -> list | dict:
    try:
        parsed = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        raise ValueError(f"{field} 不是合法 JSON: {exc}") from exc
    if not isinstance(parsed, (list, dict)):
        raise ValueError(f"{field} 必须是 JSON 数组或对象")
    return parsed


def _plan_request_kwargs(
    *, project_id: str, model_slug: str, source_session_id: str,
    children_json: str, axes_json: str, expand_mode: str,
    failure_policy: str, max_concurrency: int, deadline_per_child_s: int,
    version: str, summary_fields_json: str, region_disjoint: bool,
    input_bindings_json: str = "{}",
) -> dict:
    """工具平铺参数 → BatchRunRequest kwargs（JSON 串解析 + 形状校验）。"""
    children = _parse_json_arg(children_json, field="children")
    axes = _parse_json_arg(axes_json, field="axes")
    if isinstance(children, dict):
        children = [children]
    summary_fields = _parse_json_arg(summary_fields_json,
                                     field="summary_fields")
    input_bindings = _parse_json_arg(input_bindings_json,
                                     field="input_bindings")
    from app.schemas.batch_production_schema import BatchRunRequest

    req = BatchRunRequest(
        model_slug=model_slug, project_id=project_id,
        source_session_id=source_session_id, version=version or "",
        children=children or None, axes=axes or None,
        input_bindings=input_bindings or {},
        expand_mode=expand_mode, failure_policy=failure_policy,
        max_concurrency=max_concurrency,
        deadline_per_child_s=deadline_per_child_s,
        summary_fields=summary_fields, region_disjoint=region_disjoint)
    return req.model_dump()


def _owner_required() -> Optional[dict]:
    """提交/取消类工具需要已认证 owner（与 atlas 同门）。"""
    from app.services.jobs.context import current_origin

    origin = current_origin()
    if origin is None or not origin.owner_id:
        return None
    return {"owner_id": origin.owner_id, "owner_token": origin.owner_token}


def _verify_source_session_owner(source_session_id: str) -> bool:
    """F311：`source_session_id` 与 `session_id` 不同名、不会被 registry 覆盖。

    只允许：① 当前服务端绑定/可信 origin 会话本身；或 ② 经 `verify_session_owner`
    用当前 origin 的 owner_id/owner_token 在 DB 中证明归属。绝不凭 LLM 字符串直查 ref。
    """
    if not source_session_id:
        return False
    from app.services.jobs.context import current_origin

    origin = current_origin()
    bound = {s for s in (getattr(origin, "session_id", None),) if s}
    try:
        from app.lib.runtime.context import current_runtime_context

        ctx = current_runtime_context()
        cs = getattr(ctx, "session_id", None) if ctx else None
        if cs:
            bound.add(cs)
    except Exception:  # noqa: BLE001 — context 不可得时不阻塞后续 DB 归属证明
        pass
    if source_session_id in bound:
        return True

    owner_id = getattr(origin, "owner_id", None) if origin else None
    owner_token = getattr(origin, "owner_token", None) if origin else None
    if not owner_id and not owner_token:
        return False

    from app.core.database import AsyncSessionLocal
    if AsyncSessionLocal is None:
        return False

    async def _check() -> bool:
        from fastapi import HTTPException
        from app.services.auth_history_bridge import verify_session_owner

        try:
            async with AsyncSessionLocal() as adb:
                await verify_session_owner(
                    adb, source_session_id,
                    user_id=str(owner_id) if owner_id else None,
                    owner_token=owner_token,
                )
            return True
        except HTTPException:
            return False
        except Exception:  # noqa: BLE001 — DB 异常 fail-closed
            return False

    import asyncio
    try:
        return asyncio.run(_check())
    except Exception:  # noqa: BLE001
        return False


def _verify_project_write_access(project_id: str) -> bool:
    """F311：已认证调用方的 `project_id` 必须经 `get_project_for_write` 鉴权。

    匿名 plan 预览没有 owner_id（submit 已由 `_owner_required` 强制登录）；
    有 owner_id 时必须对该 project 具写权限（防跨用户往他人项目模型提交批次）。
    """
    if not project_id:
        return False
    from app.services.jobs.context import current_origin

    origin = current_origin()
    owner_id = getattr(origin, "owner_id", None) if origin else None
    if not owner_id:
        return True  # 匿名预览（submit 路径已在 _owner_required 处拦截匿名）
    org_raw = getattr(origin, "org_id", None)
    try:
        org_id = int(org_raw) if org_raw is not None else None
    except (TypeError, ValueError):
        org_id = None

    from app.core.database import SessionLocal
    from app.services.project_service import ProjectService

    try:
        with SessionLocal() as db:
            return ProjectService.get_project_for_write(
                db, str(project_id), str(owner_id), org_id,
            ) is not None
    except Exception:  # noqa: BLE001 — DB 异常 fail-closed
        return False


def register_batch_production_tools(registry: ToolRegistry) -> None:
    """注册批次生产工具族。"""

    @tool(
        registry, name="webgis_batch_plan",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "有界参数批次生产计划（**零写预览**）：对已发布 GIS 模型提交多区域/"
            "多时段/多参数实例清单，返回展开实例数、逐 child 参数/数据需求态、"
            "预算与计划指纹。何时用：用户说『对多个区/多组参数分别跑同一分析并"
            "汇总』『按 500/1000/1500 米做三组可达性』这类一批同模型实例生产。"
            "\n何时不用：what-if 多方案对比采纳（scenario harness）、多页图册"
            "（export_atlas）、单实例运行（webgis_model_builder_instantiate_run）。"
            "\n纪律：本工具零写；提交用 webgis_batch_submit（需确认）。"
        ),
        param_descriptions={
            "project_id": "模型草稿所在项目 id",
            "model_slug": "已发布模型 slug",
            "source_session_id": "输入 ref 的来源会话（只读复制源）",
            "children_json": "显式 child 清单 JSON 数组：[{key,param_values,"
                             "input_bindings:{node:ref},labels}]（与 axes 互斥）",
            "axes_json": "参数轴 JSON 数组：[{name,values[]}]（与 children 互斥）",
            "expand_mode": "cartesian=维度笛卡尔积 | zip=按位配对",
            "failure_policy": "continue_independent（默认）| stop_on_fatal",
            "max_concurrency": "并发上限 1-8（默认 2）",
            "deadline_per_child_s": "单 child 运行期限（≤300s）",
            "version": "发布版本 pin（空=latest published）",
            "summary_fields_json": "汇总度量声明 JSON：[{node_id,field,unit}]，"
                                   "field 可用 row_count（输出要素数）",
            "region_disjoint": "声明 child 区域互斥（才允许跨 child 求和）",
        },
        side_effect="pure",
        deterministic=True,
        network=False,
        idempotent=True,
        latency_class="medium",
        memory_class="light",
        scale_class="medium",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=(),
        tags=("批次", "批量生产", "参数扫描", "多区域", "batch"),
        failure_modes=("invalid_args", "model_not_published", "ref_not_available",
                       "too_many_children"),
    )
    def webgis_batch_plan(
        project_id: str, model_slug: str, source_session_id: str,
        children_json: str = "[]", axes_json: str = "[]",
        input_bindings_json: str = "{}",
        expand_mode: str = "cartesian",
        failure_policy: str = "continue_independent",
        max_concurrency: int = 2, deadline_per_child_s: int = 300,
        version: str = "", summary_fields_json: str = "[]",
        region_disjoint: bool = False,
    ) -> dict:
        import asyncio

        from app.services.batch_production.planner import (
            BatchPlanError,
            BatchPlanner,
        )

        try:
            kwargs = _plan_request_kwargs(
                project_id=project_id, model_slug=model_slug,
                source_session_id=source_session_id,
                children_json=children_json, axes_json=axes_json,
                expand_mode=expand_mode, failure_policy=failure_policy,
                max_concurrency=max_concurrency,
                deadline_per_child_s=deadline_per_child_s,
                version=version, summary_fields_json=summary_fields_json,
                region_disjoint=region_disjoint,
                input_bindings_json=input_bindings_json)
        except ValueError as exc:
            return {"error": str(exc), "code": "invalid_args"}
        from app.schemas.batch_production_schema import BatchRunRequest

        # F311：source_session_id 与 project_id 先做归属/写权限守卫（在 build_plan
        # 读 ref 之前拦截跨会话探测/越权）。
        if not _verify_source_session_owner(source_session_id):
            return {
                "error": "来源会话不属于当前调用者或不可访问",
                "code": "session_forbidden",
            }
        if not _verify_project_write_access(project_id):
            return {
                "error": "项目不存在或无写权限",
                "code": "project_forbidden",
            }
        request = BatchRunRequest(**kwargs)
        planner = BatchPlanner(
            authoring=_authoring(), runtime=_runtime())
        try:
            plan = asyncio.run(planner.build_plan(
                request, owner_scope=_origin_owner_scope(),
                org_id=_origin_org()))
        except BatchPlanError as exc:
            return {"error": exc.detail or exc.code, "code": exc.code}
        return {
            "status": "planned",
            "plan_fingerprint": plan["fingerprint"],
            "package": plan["package"],
            "counts": plan["counts"],
            "budget": plan["budget"],
            "data_demand": plan["data_demand"],
            "children_preview": plan["children_preview"][:_DIGEST_CHILDREN],
            "warnings": plan["warnings"],
            "summary_plan": plan["summary_plan"],
            "zero_write": True,
            # F358：提交时带回本指纹 → 重算计划漂移（模型包发新版 / 输入被替换）
            # 即拒绝，保证「用户确认的计划」就是被执行的计划。
            "submit_hint": "webgis_batch_submit（同参数 + confirm=true + "
                           "plan_fingerprint=本返回值 —— 绑定预览，计划漂移即拒绝）",
        }

    @tool(
        registry, name="webgis_batch_submit",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "提交有界参数批次生产（durable job，异步、幂等）：**有副作用**"
            "（预算/算力/产物写入），在 plan 预览并向用户确认后调用。返回 "
            "job 句柄供 webgis_batch_status 轮询。重复提交同一计划回同一 job"
            "（幂等，不重复写）。"
        ),
        param_descriptions={
            "project_id": "模型草稿所在项目 id",
            "model_slug": "已发布模型 slug",
            "source_session_id": "输入 ref 的来源会话",
            "confirm": "必须显式 true（提交有副作用；防误触发）",
            "children_json": "同 webgis_batch_plan",
            "axes_json": "同 webgis_batch_plan",
            "expand_mode": "cartesian | zip",
            "failure_policy": "continue_independent | stop_on_fatal",
            "max_concurrency": "并发上限 1-8",
            "deadline_per_child_s": "单 child 期限（≤300s）",
            "version": "发布版本 pin（空=latest）",
            "summary_fields_json": "汇总度量声明 JSON",
            "region_disjoint": "区域互斥声明",
            "plan_fingerprint": "预览确认绑定：webgis_batch_plan 返回的 "
                                "plan_fingerprint（非空时与重算计划不一致即拒绝，"
                                "须重新 plan 并经用户确认）",
        },
        side_effect="external_side_effect",
        deterministic=False,
        network=False,
        idempotent=True,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=("artifact_write",),
        tags=("批次", "批量生产", "提交", "batch"),
        failure_modes=("invalid_args", "model_not_published", "busy",
                       "owner_required", "confirm_required",
                       "plan_fingerprint_mismatch"),
    )
    def webgis_batch_submit(
        project_id: str, model_slug: str, source_session_id: str,
        confirm: bool = False, children_json: str = "[]",
        axes_json: str = "[]", input_bindings_json: str = "{}",
        expand_mode: str = "cartesian",
        failure_policy: str = "continue_independent",
        max_concurrency: int = 2, deadline_per_child_s: int = 300,
        version: str = "", summary_fields_json: str = "[]",
        region_disjoint: bool = False, plan_fingerprint: str = "",
    ) -> dict:
        import asyncio

        from app.services.batch_production.planner import (
            BatchPlanError,
            BatchPlanner,
            verify_plan_binding,
        )

        owner = _owner_required()
        if owner is None:
            return {"error": "批次提交需要已认证用户", "code": "owner_required"}
        if not confirm:
            return {"error": "提交有副作用：先 webgis_batch_plan 预览并经"
                             "用户确认后以 confirm=true 调用",
                    "code": "confirm_required"}
        try:
            kwargs = _plan_request_kwargs(
                project_id=project_id, model_slug=model_slug,
                source_session_id=source_session_id,
                children_json=children_json, axes_json=axes_json,
                input_bindings_json=input_bindings_json,
                expand_mode=expand_mode, failure_policy=failure_policy,
                max_concurrency=max_concurrency,
                deadline_per_child_s=deadline_per_child_s,
                version=version, summary_fields_json=summary_fields_json,
                region_disjoint=region_disjoint)
        except ValueError as exc:
            return {"error": str(exc), "code": "invalid_args"}
        from app.schemas.batch_production_schema import BatchRunRequest

        if not _verify_source_session_owner(source_session_id):
            return {
                "error": "来源会话不属于当前调用者或不可访问",
                "code": "session_forbidden",
            }
        if not _verify_project_write_access(project_id):
            return {
                "error": "项目不存在或无写权限",
                "code": "project_forbidden",
            }
        request = BatchRunRequest(**kwargs)
        # F358：预览确认绑定 —— 用户确认的是 webgis_batch_plan 那一份计划；携带
        # 其指纹时与重算计划比对，漂移即拒绝（确认 A 执行 B 的工具面同款防线）。
        request.plan_fingerprint = str(plan_fingerprint or "").strip()
        planner = BatchPlanner(
            authoring=_authoring(), runtime=_runtime())
        try:
            plan = asyncio.run(planner.build_plan(
                request, owner_scope=_origin_owner_scope(),
                org_id=_origin_org()))
            verify_plan_binding(request, plan)
        except BatchPlanError as exc:
            return {"error": exc.detail or exc.code, "code": exc.code}

        from app.services.batch_production.submit import submit_batch_run
        from app.services.jobs.context import current_origin, use_origin

        origin = current_origin()
        with use_origin(origin):
            from app.core.async_runner import run_sync

            result = run_sync(submit_batch_run(
                request_dict=kwargs, plan=plan,
                owner_id=owner["owner_id"], owner_token=owner["owner_token"],
                session_id=source_session_id, org_id=_origin_org(),
                project_id=project_id,
                owner_scope=_origin_owner_scope()))
        return {
            "status": result.get("status", "submitted"),
            "job_id": result.get("job_id"),
            "idempotent_reuse": result.get("idempotent_reuse", False),
            "plan_fingerprint": plan["fingerprint"],
            "children_total": plan["counts"]["children"],
            "message": result.get("message", ""),
            "poll_hint": f"webgis_batch_status(job_id={result.get('job_id')})",
        }

    @tool(
        registry, name="webgis_batch_status",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "批次生产状态（有界摘要）：父 job 状态 + 成功/失败/取消/跳过计数"
            " + 前 20 child 状态 + 汇总 totals（可比性如实披露）。详细逐 child"
            " 载荷走 webgis_batch_results 分页。"
        ),
        param_descriptions={
            "job_id": "批次 durable job id",
        },
        side_effect="cacheable_read",
        deterministic=False,
        network=False,
        idempotent=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=(),
        tags=("批次", "状态", "batch"),
        failure_modes=("not_found", "forbidden"),
    )
    def webgis_batch_status(job_id: str) -> dict:
        row = _owned_job_or_none(job_id)
        if row is None:
            return {"error": f"job {job_id} not found", "code": "not_found"}
        status = str(getattr(row, "status", ""))
        result_summary = getattr(row, "result_summary", None)
        summary = result_summary if isinstance(result_summary, dict) else {}
        children = summary.get("children") \
            if isinstance(summary.get("children"), list) else []
        batch_meta = summary.get("batch") \
            if isinstance(summary.get("batch"), dict) else {}
        return {
            "job_id": str(job_id),
            "job_status": status,
            "counts": summary.get("counts") or {},
            "denominator_note": summary.get("denominator_note") or "",
            "totals": summary.get("totals") or {},
            "totals_reason": summary.get("totals_reason") or "",
            "summary_ref": batch_meta.get("summary_ref") or "",
            "children_preview": [
                {"child_key": str(c.get("child_key") or "")[:96],
                 "attempt": int(c.get("attempt") or 0),
                 "status": str(c.get("status") or ""),
                 "error_code": str(c.get("error_code") or "")[:64] or None,
                 "labels": dict(c.get("labels") or {})}
                for c in children[:_DIGEST_CHILDREN]
            ],
            "children_total": len(children),
            "hint": "webgis_batch_results 分页看全量；webgis_batch_retry_child "
                    "选择性重试失败 child",
        }

    @tool(
        registry, name="webgis_batch_cancel",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "取消批次生产（两阶段持久取消）：停止未启动 child、传播取消到"
            "在跑 child（等真实终态），已完成 child 产物保留真实 receipt。"
            "复用 /tasks/jobs 取消语义。"
        ),
        param_descriptions={"job_id": "批次 durable job id"},
        side_effect="state_mutation",
        deterministic=False,
        network=False,
        idempotent=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=(),
        tags=("批次", "取消", "batch"),
        failure_modes=("not_found", "already_terminal"),
    )
    def webgis_batch_cancel(job_id: str) -> dict:
        if _owned_job_or_none(job_id) is None:
            return {"error": f"job {job_id} not found", "code": "not_found"}
        from app.services.jobs.store import DurableJobStore
        from app.tools._utils import db_session

        with db_session() as db:
            _changed, status = DurableJobStore.request_cancel_sync(
                db, int(job_id))
            db.commit()
        return {"status": str(getattr(status, "value", status)),
                "job_id": str(job_id),
                "message": "取消已请求；未启动 child 停排、在跑 child 经既有"
                           " cancel_instance 收敛（已完成 child receipt 保留）"}

    @tool(
        registry, name="webgis_batch_retry_child",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "选择性重试批次内单个失败/取消 child（父批次终态才可用）：开新 "
            "attempt（新 child session），既有 receipt/实例不覆写，成功 child"
            " 不重跑。"
        ),
        param_descriptions={
            "job_id": "批次 durable job id",
            "child_key": "要重试的 child 标识（见 webgis_batch_status）",
        },
        side_effect="external_side_effect",
        deterministic=False,
        network=False,
        idempotent=True,
        latency_class="slow",
        memory_class="heavy",
        scale_class="medium",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=("artifact_write",),
        tags=("批次", "重试", "batch"),
        failure_modes=("not_found", "child_not_found", "batch_still_active"),
    )
    def webgis_batch_retry_child(job_id: str, child_key: str) -> dict:
        if _owned_job_or_none(job_id) is None:
            return {"error": f"job {job_id} not found", "code": "not_found"}
        from app.services.batch_production.child_retry import retry_single_child

        result = retry_single_child(int(job_id), child_key)
        if not result.get("ok"):
            return {"error": str(result.get("detail") or ""),
                    "code": str(result.get("code") or "child_retry_failed")}
        return {"status": result.get("status", ""),
                "job_id": str(job_id), "child_key": child_key,
                "attempt": result.get("attempt"),
                "retry_job_id": result.get("job_id"),
                "poll_hint": f"webgis_batch_status(job_id={job_id})"}

    @tool(
        registry, name="webgis_batch_results",
        capabilities=["plan_workflow_orchestration"],
        tier=2, domains=["workflow"],
        description=(
            "批次 child 实例分页（权威 = workflow_instances 批次指针列）："
            "每行 instance_id/child_key/attempt/状态/产物 refs（有界）。"
            "不回传大载荷 —— 产物走 ref 按需读取。"
        ),
        param_descriptions={
            "job_id": "批次 durable job id",
            "page": "页码（1 起）",
            "limit": "每页行数（1-50）",
            "child_key": "可选：收敛到单 child 的 attempt 链",
        },
        side_effect="cacheable_read",
        deterministic=False,
        network=False,
        idempotent=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        output_semantic_type="text",
        result_size_policy="inline_small",
        data_mutations=(),
        tags=("批次", "结果", "分页", "batch"),
        failure_modes=("not_found", "forbidden"),
    )
    def webgis_batch_results(job_id: str, page: int = 1, limit: int = 20,
                             child_key: str = "") -> dict:
        row = _owned_job_or_none(job_id)
        if row is None:
            return {"error": f"job {job_id} not found", "code": "not_found"}
        limit_bounded = max(1, min(int(limit), 50))
        store = _results_store()
        rows = store.list_batch_instances(
            str(job_id), owner_scope=_origin_owner_scope(),
            child_key=child_key, limit=512)
        start = (max(1, int(page)) - 1) * limit_bounded
        page_rows = rows[start:start + limit_bounded]
        return {
            "job_id": str(job_id),
            "total_instances": len(rows),
            "page": int(page),
            "returned": len(page_rows),
            "children": [
                {"instance_id": r["instance_id"],
                 "child_key": r.get("batch_child_key") or "",
                 "status": r["status"],
                 "error_code": r.get("error_code") or "",
                 "child_session": (r.get("session_id") or "")[:96],
                 "created_at": r.get("created_at") or "",
                 "terminal_at": r.get("terminal_at") or ""}
                for r in page_rows
            ],
            "hint": "产物 payload 经 session ref 读取（child_session + "
                    "output ref；见 webgis_batch_status.summary_ref 汇总表）",
        }


def _owned_job_or_none(job_id: str) -> Any:
    """同步面属主校验（与 jobs._ownership_predicate 同谓词）：
    creator_id == origin.owner_id 或 owner_token == origin.owner_token；
    不匹配 → None（与 REST 非 owner 404 同语义：不泄露存在性）。"""
    from app.services.jobs.context import current_origin
    from app.services.jobs.store import DurableJobStore
    from app.tools._utils import db_session

    origin = current_origin()
    if origin is None:
        return None
    with db_session() as db:
        row = DurableJobStore.get_sync(db, int(job_id))
        if row is None:
            return None
        # 属性在 session 存活期内读取（防 commit 过期 → detach 报错）
        snap = SimpleNamespace(
            status=str(getattr(row, "status", "") or ""),
            result_summary=getattr(row, "result_summary", None),
            creator_id=str(getattr(row, "creator_id", "") or ""),
            owner_token=str(getattr(row, "owner_token", "") or ""))
    owner_id = getattr(origin, "owner_id", None)
    owner_token = getattr(origin, "owner_token", None)
    if owner_id and snap.creator_id == str(owner_id):
        return snap
    if owner_token and snap.owner_token == str(owner_token):
        return snap
    return None


def _results_store():
    """child 实例查询面（生产 = 进程默认工厂；测试可注入同库工厂）。"""
    from app.services.workflow_runtime.store import InstanceStore

    return InstanceStore()


def _authoring():
    from app.services.model_authoring.service import get_service

    return get_service()


def _runtime():
    from app.services.workflow_runtime.service import get_service

    return get_service()


def _origin_owner_scope() -> str:
    from app.services.geocompute.executor import owner_scope_for
    from app.services.jobs.context import current_origin

    origin = current_origin()
    if origin is None:
        return ""
    return owner_scope_for(
        {"user_id": origin.owner_id} if origin.owner_id else {},
        origin.session_id or "")


def _origin_org() -> Optional[str]:
    from app.services.jobs.context import current_origin

    origin = current_origin()
    org = getattr(origin, "org_id", None) if origin else None
    return str(org) if org else None
