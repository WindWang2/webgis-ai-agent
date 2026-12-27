"""

Project Workspace, Workflow & Spatial Quality Agent Tools

"""

import asyncio

import logging

from typing import Dict, Any, List, Optional



from app.tools.registry import ToolRegistry, tool

from app.tools._utils import trim_features

from app.core.database import SessionLocal

from app.services.project_service import ProjectService

from app.services.workflow_engine import WorkflowEngine

from app.services.spatial_quality_service import SpatialQualityEngine

from app.schemas.project_schema import WorkflowCreate, WorkflowGraphSpec, WorkflowStepSpec

from app.utils.best_effort import best_effort



logger = logging.getLogger(__name__)





def _caller_identity() -> tuple[Optional[str], Optional[int], Optional[str]]:

    """(user_id, org_id, session_id) from the tool execution context.



    The Pi bridge binds caller identity into a ContextVar before dispatch;

    engine calls made from tools must thread it through so run rows and the

    ToolExecutionContext the engine sets carry the real caller, not NULL.

    """

    # #1549：context unavailable → anonymous；经 best_effort 可见降级。

    with best_effort(

        "caller-identity-resolve",

        "tools-project-caller-identity-best-effort",

    ):

        from app.services.provenance.context import get_tool_execution_context



        ctx = get_tool_execution_context()

        if ctx is not None:

            return ctx.user_id, ctx.org_id, ctx.session_id

    return None, None, None





def register_project_tools(registry: ToolRegistry) -> None:



    @tool(registry,

        capabilities=['plan_workflow_orchestration'],

        name="save_plan_as_workflow",

        description=(

            "Save the current successful GIS SessionPlan as a persistent, reusable "

            "Project Workflow. Prefers automatic promotion from the session plan "

            "(capability/algorithm/parameter semantics preserved, re-resolvable on "

            "rerun); a manual steps list is accepted only as a legacy fallback."

        ),

        parameters={

            "type": "object",

            "properties": {

                "project_id": {"type": "string", "description": "Target Project ID"},

                "workflow_name": {"type": "string", "description": "Workflow name"},

                "session_id": {

                    "type": "string",

                    "description": (

                        "Session whose SessionPlan should be promoted. "

                        "Dispatch binds this to the caller's own session "

                        "(the registry overrides an LLM-supplied value), so "

                        "only the current session's plan is readable."

                    ),

                },

                "steps": {

                    "type": "array",

                    "items": {

                        "type": "object",

                        "properties": {

                            "step_id": {"type": "string"},

                            "tool_name": {"type": "string"},

                            "args_template": {"type": ["object"]},

                            "dependencies": {"type": "array", "items": {"type": "string"}},

                        },

                        "required": ["step_id", "tool_name"],

                    },

                    "description": "Legacy manual step list (only when no session plan exists)",

                },

                "description": {"type": "string", "description": "Workflow description"},

            },

            "required": ["project_id", "workflow_name"],

        },

        tier=2, domains=["report"],

        tags=["project", "workflow", "工作流", "保存", "计划固化", "workflow save"],

        side_effect="state_mutation",

        data_mutations=["project_memory_write"],

        required_context=["project_memory"],

        network=False,

        deterministic=False,

        latency_class="fast",

        memory_class="light",

        scale_class="small",

        output_semantic_type="text",

        result_size_policy="inline_small",

        failure_modes=["missing_data", "invalid_args"],

    )

    async def save_plan_as_workflow(

        project_id: str,

        workflow_name: str,

        session_id: Optional[str] = None,

        steps: Optional[List[Dict[str, Any]]] = None,

        description: Optional[str] = None,

    ) -> Dict[str, Any]:

        # Preferred path: deterministic promotion of the session's own plan.

        # The plan is the execution truth (ADR-0076); hand-copied step lists

        # lose capability/algorithm semantics and drift from what actually ran.

        if steps is None:

            if not session_id:

                return {

                    "success": False,

                    "error": (

                        "session_id is required to promote the current session plan "

                        "(or pass an explicit legacy steps list)"

                    ),

                    "correction_hint": "retry without overriding session_id",

                }

            from app.services.session_plan import load_session_plan

            from app.services.gis_harness.workflow_promotion import build_workflow_recipe



            plan = await load_session_plan(session_id)

            if plan is None or not plan.gis_chapter:

                return {

                    "success": False,

                    "error": "No GIS SessionPlan found for this session; run webgis_map_intent first",

                    "correction_hint": "call webgis_map_intent with the user's goal, then retry",

                }

            recipe, blockers = build_workflow_recipe(

                plan.gis_chapter,

                name=workflow_name,

                description=description,

                session_id=session_id,

            )

            if recipe is None:

                return {

                    "success": False,

                    "error": (

                        "SessionPlan is not promotable — plan must be fully executed "

                        "before saving as a workflow. Blockers: " + ", ".join(blockers)

                    ),

                    "correction_hint": "finish the open capabilities first, then retry",

                    "blockers": blockers,

                }

        else:

            # Legacy manual steps: disclose unknown tool ids at SAVE time — a

            # hallucinated tool name would otherwise only fail at run time.

            # #1549：registry 列举失败按空集（保存期披露降级）；经

            # best_effort 可见降级。

            known_tools = set()

            with best_effort(

                "known-tools-list",

                "tools-project-known-tools-best-effort",

            ):

                known_tools = set(registry.list_tools())

            unknown = sorted({

                str(s.get("tool_name") or "")

                for s in steps

                if str(s.get("tool_name") or "") not in known_tools

            })

            # Missing/empty tool_name would KeyError at s["tool_name"] below (or

            # surface as an empty "" entry in the unknown list) — disclose it as

            # a structured error instead, naming the offending step.

            missing_tool_name = [

                str(s.get("step_id") or "?")

                for s in steps

                if not str(s.get("tool_name") or "")

            ]

            if missing_tool_name:

                return {

                    "success": False,

                    "error": (

                        "steps are missing tool_name: " + ", ".join(missing_tool_name)

                    ),

                    "correction_hint": (

                        "every step needs a registered tool id as tool_name; "

                        "nothing was saved"

                    ),

                }

            recipe = WorkflowCreate(

                name=workflow_name,

                description=description,

                graph_spec=WorkflowGraphSpec(

                    steps=[

                        WorkflowStepSpec(

                            step_id=s["step_id"],

                            tool_name=s["tool_name"],

                            args_template=s.get("args_template", {}),

                            dependencies=s.get("dependencies", []),

                        )

                        for s in steps

                    ]

                ),

                created_from_session=session_id,

            )

            if unknown:

                return {

                    "success": False,

                    "error": (

                        "steps reference tools that are not registered: "

                        + ", ".join(unknown)

                    ),

                    "correction_hint": (

                        "use tool ids from the registry (webgis_map_intent's resolved "

                        "tools or list_available_tools); nothing was saved"

                    ),

                    "unknown_tools": unknown,

                }

        user_id, _org, _sess = _caller_identity()



        # async def 工具体内禁止直接跑同步 SessionLocal（阻塞事件循环，

        # 卡住所有并发 SSE 流）——整体 offload 到 worker 线程（#386 纪律）。

        def _save_in_worker() -> Dict[str, object]:

            with SessionLocal() as db:

                wf = ProjectService.save_workflow(db, project_id, recipe, user_id=user_id)

                if not wf:

                    return {

                        "success": False,

                        "error": f"Project {project_id} not found",

                        "correction_hint": "verify the project_id before saving",

                    }

                return {

                    "status": "success",

                    "workflow_id": wf.id,

                    "version": wf.version,

                    "step_count": len(recipe.graph_spec.steps),

                    "promoted_from_session": recipe.created_from_session or "",

                    "message": f"Saved workflow '{workflow_name}' to project {project_id}",

                }



        return await asyncio.to_thread(_save_in_worker)



    @tool(registry,

        capabilities=['plan_workflow_orchestration'],

        name="rerun_workflow",

        description=(

            "Re-run a persistent workflow with updated inputs, AOI, or parameters. "

            "With from_run_id + from_step, only that step and its descendants "

            "re-execute (upstream results are reused); re-executed steps "

            "re-resolve capability → algorithm → tool."

        ),

        parameters={

            "type": "object",

            "properties": {

                "project_id": {"type": "string", "description": "Target Project ID"},

                "workflow_id": {"type": "string", "description": "Target Workflow ID"},

                "input_bindings": {"type": ["object"], "description": "Overridden inputs or parameters"},

                "start_from_step": {"type": "string", "description": "Optional root step to run from"},

                "from_run_id": {

                    "type": "string",

                    "description": "Prior run to incrementally re-run from (with from_step)",

                },

                "from_step": {

                    "type": "string",

                    "description": "Step whose subtree is invalidated and re-executed",

                },

            },

            "required": ["project_id", "workflow_id"],

        },

        tier=2, domains=["report"],

        tags=["project", "workflow", "工作流", "重跑", "rerun", "增量执行"],

        side_effect="state_mutation",

        data_mutations=["project_memory_write"],

        required_context=["project_memory"],

        deterministic=False,

        latency_class="slow",

        memory_class="medium",

        scale_class="large",

        output_semantic_type="text",

        result_size_policy="bounded",

        failure_modes=["timeout", "missing_data", "invalid_args"],

    )

    async def rerun_workflow(

        project_id: str,

        workflow_id: str,

        input_bindings: Optional[Dict[str, Any]] = None,

        start_from_step: Optional[str] = None,

        from_run_id: Optional[str] = None,

        from_step: Optional[str] = None,

    ) -> Dict[str, Any]:

        # Project authz: refuse to run a workflow that isn't owned by this project,

        # and re-authorize each step via Tool Execution Policy inside dispatch.

        if bool(from_run_id) != bool(from_step):

            return {

                "success": False,

                "error": (

                    "incremental rerun requires BOTH from_run_id and from_step "

                    f"(got from_run_id={bool(from_run_id)}, from_step={bool(from_step)})"

                ),

                "correction_hint": (

                    "pass from_run_id + from_step together for a subtree rerun, "

                    "or neither for a full run"

                ),

            }

        user_id, org_id, ctx_session = _caller_identity()



        # WorkflowEngine 每步都做同步 SQLAlchemy I/O（execute/flush/commit），

        # 直接 await 会把同步 DB 调用留在事件循环线程上、Session 跨整条

        # 工作流（分钟级）持有 —— 复用路由层 #386 模式：worker 线程内新建

        # Session（sync Session 非线程安全，绝不跨线程共享），引擎协程经

        # run_sync 在该线程持久 loop 上执行。

        def _rerun_in_worker() -> Dict[str, object]:

            from app.core.async_runner import run_sync



            with SessionLocal() as db:

                project = ProjectService.get_project_with_auth(

                    db=db, project_id=project_id, user_id=user_id, org_id=org_id

                )

                if not project:

                    return {

                        "success": False,

                        "status": "error",

                        "message": f"Project {project_id} not found or permission denied",

                    }

                if from_run_id and from_step:

                    run = run_sync(WorkflowEngine.rerun_from_step(

                        db=db,

                        prior_run_id=from_run_id,

                        tool_registry=registry,

                        from_step=from_step,

                        input_bindings=input_bindings,

                        user_id=user_id,

                        org_id=org_id,

                        expected_project_id=project_id,

                    ))

                else:

                    run = run_sync(WorkflowEngine.execute_workflow_run(

                        db=db,

                        workflow_id=workflow_id,

                        tool_registry=registry,

                        input_bindings=input_bindings or {},

                        start_from_step=start_from_step,

                        user_id=user_id,

                        org_id=org_id,

                        expected_project_id=project_id,

                        session_id=ctx_session,

                    ))

                return {

                    "status": run.status,

                    "run_id": run.id,

                    "outputs": run.outputs,

                    "error_message": run.error_message,

                }



        return await asyncio.to_thread(_rerun_in_worker)



    @tool(registry, 

        capabilities=['dataset_profiling_quality'],

        name="audit_spatial_quality",

        description="Audit spatial dataset quality across Geometry, Topology, CRS, Attributes, and Sanity dimensions.",

        parameters={

            "type": "object",

            "properties": {

                "geojson": {"type": ["object"], "description": "GeoJSON FeatureCollection data"},

                "dataset_id": {"type": "string", "description": "Dataset identifier"},

                "crs": {"type": "string", "description": "Coordinate reference system"},

            },

            "required": ["geojson"],

        },

        tier=2, domains=["report"],

        tags=["spatial", "quality", "数据质量", "质检", "拓扑", "geometry audit"],

        side_effect="deterministic_compute",

        network=False,

        deterministic=True,

        latency_class="medium",

        memory_class="heavy",

        scale_class="medium",

        output_semantic_type="report",

        result_size_policy="bounded",

        failure_modes=["invalid_args", "memory"],

    )

    def audit_spatial_quality(

        geojson: Dict[str, object],

        dataset_id: str = "ds_agent",

        crs: str | None = None,

    ) -> Dict[str, object]:

        # audit_dataset handles crs=None by falling back to GeoJSON crs member

        # or EPSG:4326 (GIS-15); a hard default here would shadow that fallback.

        # Keep behaviour: no crs supplied -> let service decide.

        report = SpatialQualityEngine.audit_dataset(

            geojson_data=geojson, crs=crs, dataset_id=dataset_id

        )

        return report.to_dict()



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="repair_spatial_dataset",

        description=(

            "Perform non-destructive safe remediation on a spatial dataset. The "

            "repaired FeatureCollection is registered as a NEW session ref (the "

            "source is never overwritten) and bounded repair evidence (ops, "

            "affected-feature counts, content digests) is recorded; pass "

            "project_id (+ optional dataset_id/source_ref/issue_codes) to also "

            "persist the evidence onto the project lineage edge. A bounded "

            "readiness_recheck receipt (before/after quality gate, residual "

            "issues, resolved/unresolved codes) is always returned — a repair "

            "is only reported resolved when the re-verification passes."

        ),

        parameters={

            "type": "object",

            "properties": {

                "geojson": {"type": ["object"], "description": "GeoJSON FeatureCollection data"},

                "operations": {

                    "type": "array",

                    "items": {"type": "string"},

                    "description": "List of repair operations: make_valid, remove_empty, normalize_geometry_type, deduplicate, snap_within_tolerance",

                },

                "source_ref": {

                    "type": "string",

                    "description": "Optional source dataset ref (ref:...) the input came from; recorded as the repair lineage input",

                },

                "issue_codes": {

                    "type": "array",

                    "items": {"type": "string"},

                    "description": "Optional quality issue codes this repair addresses (recorded in repair evidence)",

                },

                "project_id": {

                    "type": "string",

                    "description": "Optional Project ID: when given, the repaired output is also registered as a project artifact with a repair_evidence lineage edge",

                },

                "dataset_id": {

                    "type": "string",

                    "description": "Optional ProjectDataset ID (requires project_id) attributed as the source dataset",

                },

                "expected_content_digest": {

                    "type": "string",

                    "description": "Optional preview-time content digest anchor; if the input changed since preview the recheck returns status=conflict instead of resolved",

                },

            },

            "required": ["geojson"],

        },

        tier=2, domains=["report"],

        tags=["spatial", "quality", "修复", "几何修复", "make_valid", "去重", "repair"],

        side_effect="artifact_creation",

        data_mutations=["artifact_write"],

        network=False,

        deterministic=True,

        latency_class="medium",

        memory_class="heavy",

        scale_class="medium",

        output_semantic_type="geojson_fc",

        result_size_policy="bounded",

        failure_modes=["invalid_args", "memory"],

    )

    async def repair_spatial_dataset(

        geojson: Dict[str, Any],

        operations: Optional[List[str]] = None,

        source_ref: Optional[str] = None,

        issue_codes: Optional[List[str]] = None,

        project_id: Optional[str] = None,

        dataset_id: Optional[str] = None,

        expected_content_digest: Optional[str] = None,

    ) -> Dict[str, Any]:

        # repair_dataset is a synchronous, non-destructive CPU op; run it off the

        # event loop. Earlier this awaited a sync function, which raised TypeError.

        ops = operations or ["make_valid", "remove_empty", "deduplicate"]

        user_id, org_id, ctx_session = _caller_identity()

        from app.services.data_quality.repair_execution import (

            execute_repair,

            persist_repair_lineage,

        )



        execution = await execute_repair(

            geojson=geojson,

            operations=ops,

            session_id=ctx_session,

            source_ref=source_ref,

            issue_codes=issue_codes,

        )



        # WP06 闭环：同一 readiness 再验证（bounded before/after 画像 +

        # preview 锚冲突检测 + 修复产物语义身份证）。失败如实披露，绝不

        # 否定已成功的修复产物。

        readiness_recheck: Dict[str, object]

        try:

            from app.services.dataset_semantics.remediation_receipt import (

                build_remediation_receipt,

            )



            receipt = await build_remediation_receipt(

                original_payload=geojson,

                repaired_payload=execution["repaired_geojson"],

                source_ref=source_ref or "",

                repaired_ref=execution["repaired_ref"] or "",

                operations=ops,

                issue_codes=issue_codes or [],

                plan_id=execution["repair_evidence"].get("plan_id", ""),

                content_digest_before=execution["content_digest_before"],

                content_digest_after=execution["content_digest_after"],

                expected_content_digest=expected_content_digest or "",

                session_id=ctx_session or "",

                crs=execution["output_crs"] or "",

            )

            readiness_recheck = receipt.to_bounded_dict()

        except Exception as exc:  # noqa: BLE001 — 复评失败不否定修复

            logger.warning(

                "[repair_spatial_dataset] readiness recheck failed: %s", exc)

            readiness_recheck = {

                "version": "remediation-receipt.v1",

                "status": "failed",

                "recheck_error": str(exc)[:200],

            }

        # Fetch-on-Demand: never inline a full repaired FeatureCollection into the

        # tool_result (persisted to DB + fed to the LLM). Trim heavy geometry.

        response: Dict[str, object] = {

            "status": "success",

            "operations_applied": execution["operations_applied"],

            "ops_evidence": execution["ops_evidence"],

            "logs_count": execution["logs_count"],

            "feature_count": execution["feature_count"],

            "feature_count_before": execution["feature_count_before"],

            # Wave-4: new ref registration (source payload never overwritten) +

            # bounded digest-only evidence — disclosure, not silent success.

            "repaired_ref": execution["repaired_ref"],

            "ref_registration_error": execution["ref_registration_error"],

            "repair_evidence": execution["repair_evidence"],

            # WP06：修复后再验证回执（resolved 仅在复评通过时成立）。

            "readiness_recheck": readiness_recheck,

            "repaired_geojson_preview": trim_features(

                execution["repaired_geojson"], max_features=50

            ),

        }

        # Project-side evidence: repaired output becomes a project artifact whose

        # root lineage edge carries repair_evidence (record_lineage). Tenant

        # checked; failures disclosed honestly and never fail the repair itself.

        if project_id:

            # 血缘回写是同步 DB I/O —— offload 到 worker 线程（#386 纪律），

            # 不在事件循环上阻塞并发 SSE 流。

            def _lineage_in_worker() -> Dict[str, object]:

                with SessionLocal() as db:

                    # F294：写入修复产物与血缘必须要求项目写权限（拒绝 viewer 读权限写），
                    # 与 project_service.get_project_for_write 谓词一致。
                    project = ProjectService.get_project_for_write(

                        db=db, project_id=project_id, user_id=user_id, org_id=org_id

                    )

                    if not project:

                        return {"lineage_status": "unauthorized"}

                    out: Dict[str, object] = {}

                    src_ds_id = src_ds_fp = None

                    if dataset_id:

                        from app.models.project import ProjectDataset

                        from sqlalchemy import select as _select



                        row = db.execute(

                            _select(ProjectDataset).where(

                                ProjectDataset.id == dataset_id,

                                ProjectDataset.project_id == project.id,

                            )

                        ).scalar_one_or_none()

                        if row is not None:

                            src_ds_id = row.id

                            src_ds_fp = row.version_fingerprint

                        else:

                            out["dataset_attribution"] = "dataset_not_found"

                    artifact_id = persist_repair_lineage(

                        db,

                        project.id,

                        repair_evidence=execution["repair_evidence"],

                        content_fingerprint=execution["content_digest_after"],

                        crs=execution["output_crs"],

                        storage_ref=execution["repaired_ref"]

                        or execution["content_digest_after"],

                        source_dataset_id=src_ds_id,

                        source_dataset_fingerprint=src_ds_fp,

                        readiness_recheck=readiness_recheck,

                    )

                    out["lineage_status"] = "recorded"

                    out["lineage_artifact_id"] = artifact_id

                    return out



            try:

                response.update(await asyncio.to_thread(_lineage_in_worker))

            except Exception as exc:  # noqa: BLE001 — 证据落地失败如实披露

                logger.warning(

                    "[repair_spatial_dataset] lineage persistence failed: %s", exc

                )

                response["lineage_status"] = "error"

                response["lineage_error"] = str(exc)[:200]

        return response
