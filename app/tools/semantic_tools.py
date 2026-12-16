"""Semantic GIS Intelligence agent tools (ADR-0092 Phase C).



Two tier-2 tools:

- ``profile_dataset_semantics``: DatasetProfile + bounded value samples →

  field-level semantic roles with evidence-graded confidence.

- ``suggest_analysis_patterns``: query (+ optional dataset) → analysis

  pattern projection with honest capability-boundary disclosures.



These are advisory/metadata tools — they never execute analysis and never

replace the planner. Recommended capabilities still flow through

SessionPlan → CapabilityRegistry → AlgorithmResolver.

"""



import logging

from typing import Any, Dict, List, Optional



from pydantic import BaseModel, Field



from app.tools.registry import ToolRegistry, tool

from app.tools._utils import trim_features

from app.lib.gis.dataset_profile import DatasetProfile

from app.lib.gis.semantic_profile import (

    MAX_VALUE_SAMPLES,

    SemanticDatasetProfile,

    derive_semantic_profile,

)

from app.lib.gis.pattern_projection import project_patterns

from app.utils.best_effort import best_effort



logger = logging.getLogger(__name__)



#: bounded sample fetch from ref data (value evidence, never LLM payload)

_SAMPLE_FEATURES = 200





def _collect_value_samples(geojson: Dict[str, object]) -> Dict[str, List[Any]]:

    features = (geojson or {}).get("features") or []

    samples: Dict[str, List[Any]] = {}

    seen: Dict[str, int] = {}

    for f in features[:_SAMPLE_FEATURES]:

        if not isinstance(f, dict):

            continue

        props = f.get("properties") or {}

        if not isinstance(props, dict):

            continue

        for key, val in props.items():

            if val is None or isinstance(val, (dict, list)):

                continue

            n = seen.get(key, 0)

            if n >= MAX_VALUE_SAMPLES:

                continue

            samples.setdefault(key, []).append(val)

            seen[key] = n + 1

    return samples





class ProfileDatasetSemanticsArgs(BaseModel):

    """geojson_ref is a declared ref cursor: the registry's transparent alias

    resolution must NOT inline the dataset payload into the argument (the

    tool resolves the ref itself, fetch-on-demand)."""



    geojson_ref: Optional[str] = Field(None, json_schema_extra={"ref_cursor": True})

    geojson: Optional[Dict[str, Any]] = None

    user_roles: Optional[Dict[str, str]] = None

    # session_id is injected by the registry from the dispatch context AFTER

    # validation — never an LLM-facing field (cross-session read guard).





class SuggestAnalysisPatternsArgs(BaseModel):

    query: str

    geojson_ref: Optional[str] = Field(None, json_schema_extra={"ref_cursor": True})

    semantic_profile: Optional[Dict[str, Any]] = None





class CompileWorkflowSemanticsArgs(BaseModel):

    """compile_workflow_semantics 参数（query 必填；其余可选）。"""



    query: str = Field(..., min_length=1, max_length=400,

                       description="用户的 GIS 分析请求（zh/en）")

    recipe_id: Optional[str] = Field(

        None, max_length=96,

        description="显式 recipe 覆盖（缺省走语义路由）")

    profile: Optional[Dict[str, Any]] = Field(

        None, description="数据画像事实（featureCount/geometryTypes/fields/crs）")





class ResolveFieldSemanticsArgs(BaseModel):

    """resolve_field_semantics 参数（phrase 必填；geojson_ref 为 ref 游标）。"""



    phrase: str = Field(..., min_length=1, max_length=200,

                        description="用户的量词短语（zh/en）")

    geojson_ref: Optional[str] = Field(None, json_schema_extra={"ref_cursor": True})

    geojson: Optional[Dict[str, Any]] = None

    semantic_profile: Optional[Dict[str, Any]] = None

    aliases: Optional[Dict[str, str]] = None

    # session_id is injected by the registry from the dispatch context AFTER

    # validation — never an LLM-facing field (cross-session read guard).

    session_id: Optional[str] = None





async def _profile_for_payload(

    geojson: Optional[Dict[str, Any]],

    geojson_ref: Optional[str],

    session_id: Optional[str],

) -> tuple:

    """内联/引用二选一取载荷 → (payload, DatasetProfile)（有界采样推导）。"""

    payload: Optional[Dict[str, Any]] = geojson

    # 内联没有要素而给了引用 → 按引用取。模型会给每个参数都填值，内联常常只是
    # 占位的空集合；按「有没有传」判断会把它当成已选内联，随后报「没有提供
    # 数据」（视觉闭环 QA r22 Case 4）。内联有要素时仍以内联为准。
    inline_has_features = isinstance(payload, dict) and bool(payload.get("features"))

    if not inline_has_features and geojson_ref and session_id:

        from app.tools._utils import resolve_ref_payload



        payload = await resolve_ref_payload(session_id, geojson_ref)

    if not isinstance(payload, dict) or not (

        (payload.get("features") or [])

        and payload.get("type") == "FeatureCollection"

    ):

        return payload or {}, None

    bounded = trim_features(payload, max_features=_SAMPLE_FEATURES)

    features = bounded.get("features") or []

    dtypes: Dict[str, str] = {}

    for f in features:

        for k, v in (f.get("properties") or {}).items():

            if k in dtypes:

                continue

            if isinstance(v, bool):

                dtypes[k] = "boolean"

            elif isinstance(v, int):

                dtypes[k] = "integer"

            elif isinstance(v, float):

                dtypes[k] = "number"

            elif isinstance(v, str):

                dtypes[k] = "string"

    profile = DatasetProfile(

        source="synthetic",

        feature_count=len(payload.get("features") or []),

        fields=dtypes,

    )

    profile.fields_status = "explicit" if dtypes else "unknown"

    return payload, profile





def register_semantic_tools(registry: ToolRegistry) -> None:



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="profile_dataset_semantics",

        description=(

            "Derive field-level semantic roles for a dataset (admin dimension, "

            "population/area/count measures, temporal field, normalization "

            "denominator...) with evidence-graded confidence. Use BEFORE "

            "comparative/equity analysis to know what conclusions the data "

            "can and cannot support."

        ),

        parameters={

            "type": "object",

            "properties": {

                "geojson_ref": {

                    "type": "string",

                    "description": "Session ref/alias of the dataset to profile",

                },

                "geojson": {"type": ["object"], "description": "Inline GeoJSON (fallback when no ref)"},

                "user_roles": {

                    "type": ["object"],

                    "description": "field → role overrides declared by the user (highest confidence)",

                },

            },

        },

        args_model=ProfileDatasetSemanticsArgs,

        tier=2, domains=["statistics"],

        tags=["semantic", "profile", "metadata", "语义", "字段角色", "数据画像"],

        side_effect="pure",

        network=False,

        deterministic=True,

        latency_class="fast",

        memory_class="medium",

        scale_class="medium",

        output_semantic_type="text",

        result_size_policy="inline_small",

        required_context=["ref_cursor"],

        failure_modes=["missing_data", "invalid_args"],

    )

    async def profile_dataset_semantics(

        geojson_ref: Optional[str] = None,

        geojson: Optional[Dict[str, Any]] = None,

        user_roles: Optional[Dict[str, str]] = None,

        session_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        try:

            payload, profile = await _profile_for_payload(

                geojson, geojson_ref, session_id)

            if profile is None:

                return {

                    "success": False,

                    "error": "需要 GeoJSON FeatureCollection（经 geojson_ref 或 geojson 内联提供）",

                }

            samples = _collect_value_samples(payload)

            sem = derive_semantic_profile(

                profile, value_samples=samples, user_roles=user_roles

            )

            return {

                "success": True,

                "semantic_profile": sem.to_dict(),

                "sample_size": min(len(payload.get("features") or []), _SAMPLE_FEATURES),

                "note": "unknown = 证据不足，不代表字段无意义；user_roles 可提升置信",

            }

        except Exception as e:  # noqa: BLE001 — metadata tool must not crash turns

            logger.warning("[semantic_tools] profile_dataset_semantics failed: %s", e)

            return {"success": False, "error": str(e)[:300]}



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="suggest_analysis_patterns",

        description=(

            "Match the query against the GIS analysis pattern library and "

            "report: recommended capabilities, required output facets, "

            "normalization guidance, classic pitfalls, and — critically — "

            "which methodological preconditions the current data CANNOT "

            "support (e.g. equity claims need a population denominator). "

            "Advisory only; execution still goes through the planner."

        ),

        parameters={

            "type": "object",

            "properties": {

                "query": {"type": "string", "description": "The user's analysis question"},

                "geojson_ref": {

                    "type": "string",

                    "description": "Optional dataset ref to ground the pattern check in real fields",

                },

                "semantic_profile": {

                    "type": ["object"],

                    "description": "Precomputed semantic profile (from profile_dataset_semantics)",

                },

            },

            "required": ["query"],

        },

        args_model=SuggestAnalysisPatternsArgs,

        tier=2, domains=["statistics"],

        tags=["semantic", "pattern", "methodology", "分析方法", "模式推荐", "归一化"],

        side_effect="pure",

        network=False,

        deterministic=True,

        latency_class="fast",

        memory_class="light",

        scale_class="small",

        output_semantic_type="list",

        result_size_policy="bounded",

        failure_modes=["ambiguous_intent", "missing_data"],

    )

    async def suggest_analysis_patterns(

        query: str,

        geojson_ref: Optional[str] = None,

        semantic_profile: Optional[Dict[str, Any]] = None,

        session_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        try:

            sem: Optional[SemanticDatasetProfile] = None

            if semantic_profile is None and geojson_ref:

                # Reuse the semantic tool's derivation for the same ref.

                built = await profile_dataset_semantics(geojson_ref=geojson_ref, session_id=session_id)

                if built.get("success"):

                    sem = SemanticDatasetProfile.model_validate(built["semantic_profile"])

            elif semantic_profile is not None:

                sem = SemanticDatasetProfile.model_validate(semantic_profile)

            from app.services.gis_harness.intent import resolve_map_request_intent



            intent = resolve_map_request_intent(query)

            projection = project_patterns(

                query, intent_task=intent.task, semantic_profile=sem

            )

            return {

                "success": True,

                "task": intent.task,

                "patterns": projection.to_bounded_list(),

                "data_disclosures": projection.data_disclosures,

                "note": (

                    "advisory only — 能力执行仍经 webgis_map_intent / planner 路径；"

                    "disclosures 是数据能力边界，必须如实转达给用户"

                ),

            }

        except Exception as e:  # noqa: BLE001

            logger.warning("[semantic_tools] suggest_analysis_patterns failed: %s", e)

            return {"success": False, "error": str(e)[:300]}



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="compile_workflow_semantics",

        description=(

            "Deterministically compile a GIS request into a professional "

            "methodology plan: methodology family, qualification-ranked "

            "candidate methods (invalid methods REJECTED with reason codes), "

            "scientific obligation chain, cartographic expression "

            "obligations, data acquisition alternatives, and an immutable "

            "workflow package fingerprint. Advisory/audit only — this tool "

            "NEVER executes analysis; it explains WHAT should be done, WHY, "

            "and WHICH obligations the runtime must satisfy."

        ),

        parameters={

            "type": "object",

            "properties": {

                "query": {"type": "string", "description": "The user's GIS analysis request (zh/en)"},

                "recipe_id": {

                    "type": "string",

                    "description": "Optional explicit recipe override (default: semantic routing)",

                },

                "profile": {

                    "type": ["object"],

                    "description": "Optional dataset profile facts (featureCount/geometryTypes/fields/crs) to ground qualification",

                },

            },

            "required": ["query"],

        },

        args_model=CompileWorkflowSemanticsArgs,

        tier=2, domains=["statistics"],

        tags=["semantic", "workflow", "compiler", "方法论", "工作流编译", "义务"],

        side_effect="pure",

        network=False,

        deterministic=True,

        latency_class="fast",

        memory_class="light",

        scale_class="small",

        output_semantic_type="text",

        result_size_policy="bounded",

        failure_modes=["ambiguous_intent"],

    )

    def compile_workflow_semantics(

        query: str,

        recipe_id: Optional[str] = None,

        profile: Optional[Dict[str, object]] = None,

        session_id: Optional[str] = None,

    ) -> Dict[str, object]:

        # sync def：registry 自动路由 THREAD 策略（CPU-bound 全链编译

        # 不上事件循环 —— review R2 MAJOR-1）。

        try:

            from app.services.gis_harness.workflow_v4.compiler_v4 import (

                compile_workflow_v4,

            )



            # H08：session 在场 → 语义 store 解析主 descriptor 注入资格

            # （决策面消费 descriptor 投影事实，不为资格扫描数据）。

            # 经 geocompute 既有 _async_bridge（sync 工具在 THREAD 策略

            # 执行；review R1 P2：不用裸 asyncio.run，避免逐调用重建

            # loop/连接池与将来注册策略变化的静默降级面）。

            session_descriptor = None

            role_bindings_summary: List[Dict[str, object]] = []

            role_evidence: Optional[Dict[str, Dict[str, object]]] = None

            data_preflight: Dict[str, object] = {}

            if session_id:

                # #1549：供给缺席 = 原行为；经 best_effort 可见降级（第二数据

                # 集语义面缺席不再无痕）。

                with best_effort(

                    "session-semantic-descriptor-fetch",

                    "tools-semantic-session-descriptor-best-effort",

                    ctx={"session": session_id},

                ):

                    from app.services.dataset_semantics import (

                        primary_session_descriptor,

                    )

                    from app.services.geocompute._async_bridge import (

                        run_coro_sync,

                    )



                    session_descriptor = run_coro_sync(

                        primary_session_descriptor(session_id))



            c = compile_workflow_v4(

                query, recipe_id=recipe_id or "", profile=profile,

                descriptor=session_descriptor)



            # G01/WP-B：多数据 session 的角色级接线 —— 首编确定 recipe 后，

            # 用 recipe 的 data_roles 需求对会话语义证据做确定性绑定

            # （bound/ambiguous/stale/not_found/not_authorized/partial），

            # 命中角色以**各自**数据集事实重编译资格（第二数据集事实不再

            # 被单 profile 假设吞掉）。绑定是纯读零扫描；失败 = 原行为。

            if session_id:

                try:

                    from app.services.dataset_semantics import (

                        collect_session_evidence,

                        preflight_multi_dataset,

                        role_qualification_evidence,

                    )

                    from app.services.dataset_semantics.qualification_bridge import (

                        recorded_fingerprints,

                    )

                    from app.services.dataset_semantics.role_binding import (

                        bind_session_roles,

                    )

                    from app.services.geocompute._async_bridge import (

                        run_coro_sync,

                    )

                    from app.services.gis_harness.recipes import (

                        get_recipe_registry,

                    )



                    wf_profile = getattr(

                        get_recipe_registry().get(c.base.recipe_id),

                        "workflow", None)

                    if wf_profile is not None and wf_profile.data_roles:

                        records = run_coro_sync(

                            collect_session_evidence(session_id))

                        if records:

                            expected = run_coro_sync(

                                recorded_fingerprints(session_id))

                            report = bind_session_roles(

                                wf_profile.data_roles, records,

                                session_id=session_id,

                                expected_fingerprints=expected,

                                truncated_refs=int(getattr(records, "truncated_refs", 0) or 0))

                            evidence_map = role_qualification_evidence(report)

                            if evidence_map:

                                role_evidence = evidence_map

                                # 重编译：角色绑定证据为权威（review P2：

                                # 不再同时传 primary descriptor —— 否则

                                # ambiguous/缺席角色会被 primary 数据集

                                # 事实裁决，「不拿别的数据集顶替」被中和）。

                                c = compile_workflow_v4(

                                    query, recipe_id=recipe_id or "",

                                    profile=profile,

                                    descriptor=None,

                                    role_evidence=role_evidence)

                            role_bindings_summary = [

                                b.to_bounded_dict()

                                for b in report.bindings[:16]

                            ]

                            # WP-C：绑定证据面的 metadata-only 兼容预检

                            # （typed gaps 供澄清回路；零数据扫描）。

                            # expected_roles 只取 required 角色（review N3：

                            # 可选角色缺席不构成任务缺口）。

                            data_preflight = preflight_multi_dataset(

                                evidence_map,

                                expected_roles=tuple(

                                    r.role for r in wf_profile.data_roles

                                    if getattr(r, "required", True)

                                )).to_bounded_dict()

                except Exception:  # noqa: BLE001 — 角色接线失败 = 原行为

                    logger.warning(

                        "[semantic_tools] role binding skipped sid=%s",

                        session_id, exc_info=True)



            mq = c.method_qualification or {}

            rejected = [

                {"method": q.get("method_id"),

                 "reasons": q.get("reason_codes", [])}

                for q in mq.get("qualifications", [])

                if q.get("status") == "rejected"

            ]

            return {

                "success": True,

                "compiler_version": c.compiler_version,

                "recipe_id": c.base.recipe_id,

                "methodology_family": c.methodology_family,

                "methodology_family_zh": c.methodology_family_zh,

                "selected_method": mq.get("selected_id", ""),

                "rejected_methods": rejected[:8],

                "obligations": c.obligation_chain.get("obligations", [])[:8],

                "cartographic_obligations": c.cartographic_obligations[:6],

                "acquisition_plan": {

                    "roles": [

                        {"role": r.get("role"),

                         "feasible_channels": r.get("feasible_channels")}

                        for r in (c.acquisition_plan.get("roles") or [])[:8]

                    ],

                    "synthetic_demo_allowed": c.acquisition_plan.get(

                        "synthetic_demo_allowed", False),

                },

                "typed_dag_summary": {

                    "nodes": len((c.typed_dag or {}).get("nodes") or []),

                    "edges": len((c.typed_dag or {}).get("edges") or []),

                    "primary_output": (c.typed_dag or {}).get(

                        "primary_output", ""),

                    "violations": (c.typed_dag or {}).get(

                        "validation_violations", []),

                },

                "package_fingerprint": c.package_fingerprint,

                "reason_codes": c.reason_codes[:10],

                # G01/WP-B：角色绑定审计面（Agent 可消费的澄清输入）——

                # ambiguous 带候选清单（两个同名数据集 → 问用户，不猜）；

                # stale 带期望指纹（记录面 vs 当前语义）；not_authorized

                # 拒绝跨作用域解析。

                "data_role_bindings": role_bindings_summary,

                # G01/WP-C：多数据兼容预检（metadata-only；typed gaps）。

                "data_preflight": data_preflight,

                # 与 orchestrator 证据同源披露（review R2 MINOR-1）

                "qualification_basis": (

                    "role_grounded" if role_evidence

                    else "profile_grounded" if profile

                    else "profile_absent_neutral"),

                "note": (

                    "确定性编译产物（advisory/audit）：rejected 方法不得绕过；"

                    + (

                        "方法选择由数据画像事实驱动。"

                        if (profile or role_evidence)

                        else "未提供数据画像：资格裁决为 unknown 中性态，"

                             "选择由方法质量与专业优先序决定，数据到位后重评。"

                    )

                    + "执行仍经 planner/runtime。"

                ),

            }

        except Exception as e:  # noqa: BLE001

            logger.warning("[semantic_tools] compile_workflow_semantics failed: %s", e)

            return {"success": False, "error": str(e)[:300]}



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="resolve_field_semantics",

        description=(

            "Resolve a user's measurement phrase (e.g. 人口 / 人口增长率 / "

            "学校数量 / 每平方公里学校数 / 土地利用类型 / 变化率) to concrete "

            "dataset field(s) using the semantic profile: measurement kind, "

            "unit, confidence, evidence. Ambiguous ties or insufficient "

            "evidence set needs_clarification=true — ask the user instead of "

            "guessing. Advisory only."

        ),

        parameters={

            "type": "object",

            "properties": {

                "phrase": {

                    "type": "string",

                    "description": "The user's measurement phrase (zh/en)",

                },

                "geojson_ref": {

                    "type": "string",

                    "description": "Session ref/alias of the dataset",

                },

                "geojson": {"type": ["object"], "description": "Inline GeoJSON (fallback when no ref)"},

                "semantic_profile": {

                    "type": ["object"],

                    "description": "Precomputed semantic profile (from profile_dataset_semantics)",

                },

                "aliases": {

                    "type": ["object"],

                    "description": "Optional bounded alias→field map from project knowledge",

                },

            },

            "required": ["phrase"],

        },

        args_model=ResolveFieldSemanticsArgs,

        tier=2, domains=["statistics"],

        tags=["semantic", "field", "resolver", "字段解析", "量纲", "消歧"],

        side_effect="pure",

        network=False,

        deterministic=True,

        latency_class="fast",

        memory_class="light",

        scale_class="small",

        output_semantic_type="text",

        result_size_policy="inline_small",

        failure_modes=["ambiguous_intent", "missing_data"],

    )

    async def resolve_field_semantics(

        phrase: str,

        geojson_ref: Optional[str] = None,

        geojson: Optional[Dict[str, Any]] = None,

        semantic_profile: Optional[Dict[str, Any]] = None,

        aliases: Optional[Dict[str, str]] = None,

        session_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        try:

            from app.lib.gis.field_resolver import resolve_measure_field



            sem: Optional[SemanticDatasetProfile] = None

            if semantic_profile is not None:

                sem = SemanticDatasetProfile.model_validate(semantic_profile)

            payload, profile = await _profile_for_payload(

                geojson, geojson_ref, session_id)

            if profile is None:

                return {

                    "success": False,

                    "error": "需要 GeoJSON FeatureCollection（经 geojson_ref 或 geojson 内联提供）",

                }

            samples = _collect_value_samples(payload)

            if sem is None:

                sem = derive_semantic_profile(profile, value_samples=samples)

            from app.lib.gis.measurement import derive_measurement_profile



            mp = derive_measurement_profile(profile, sem, value_samples=samples)

            resolution = resolve_measure_field(

                phrase, profile, sem,

                measurement_profile=mp,

                project_aliases=aliases,

            )

            out = resolution.to_bounded_dict()

            out["success"] = True

            out["note"] = (

                "advisory only — needs_clarification=true 时必须向用户澄清，"

                "不得替用户猜测字段。"

            )

            return out

        except Exception as e:  # noqa: BLE001 — metadata tool must not crash turns

            logger.warning("[semantic_tools] resolve_field_semantics failed: %s", e)

            return {"success": False, "error": str(e)[:300]}



    @tool(registry,

        capabilities=['dataset_profiling_quality'],

        name="inspect_dataset_readiness",

        description=(

            "Inspect the SAME readiness verdict the user's data-readiness panel "

            "sees (one projection, one vocabulary): per-ref descriptor facts "

            "(CRS/geometry/bbox/time/fields), role bindings when roles are "

            "requested, multi-dataset preflight gaps (CRS/spatial/temporal/unit/"

            "density-denominator/task-scope) with typed alternatives, and "

            "optional bounded-sample quality gates. Use BEFORE measurement / "

            "aggregation / temporal-comparison tasks and when the user asks "

            "'why is this data unusable / incomparable'. unknown means evidence "

            "is insufficient — NEVER treat unknown as pass."

        ),

        parameters={

            "type": "object",

            "properties": {

                "refs": {

                    "type": "array", "items": {"type": "string"},

                    "maxItems": 16,

                    "description": "Optional session refs to inspect (default: all, bounded 16)",

                },

                "expected_roles": {

                    "type": "array", "items": {"type": "string"},

                    "maxItems": 8,

                    "description": "Required data roles (subject/boundary/denominator/baseline/comparison_time/...)",

                },

                "analysis_kind": {

                    "type": "string",

                    "description": "Analysis kind for semantic preflight (e.g. 'density')",

                },

                "task_scope": {

                    "type": ["object"],

                    "description": "Task scope {place?, bbox?} — enables scope-mismatch checks",

                },

                "include_sampling": {

                    "type": "boolean",

                    "description": "Run bounded-sample quality profiling (≤4 refs; single-pass ≤50k rows each)",

                },

            },

        },

        # refs 是会话 ref 游标：registry 跳过透明解引用，由投影函数自行

        # 读语义 store（跨会话 ref 由投影诚实标 not_in_session）。

        field_extras={"refs": {"ref_cursor": True}},
        # #678 棘轮（40 上限只减不增）：数据域巡检投影降 tier-2 —— readiness
        # 结论仍由数据就绪面板直出（本工具只是 agent 侧按需复核面）；
        # dataset/report/statistics 关键词 + list_available_tools 自救可达。
        tier=2, domains=["dataset", "report", "statistics"],
        tags=["readiness", "preflight", "就绪", "预检", "诊断", "数据质量"],

        side_effect="pure",

        network=False,

        deterministic=True,

        latency_class="fast",

        memory_class="medium",

        scale_class="medium",

        output_semantic_type="text",

        result_size_policy="inline_small",

        required_context=["ref_cursor"],

        failure_modes=["missing_data", "invalid_args"],

    )

    async def inspect_dataset_readiness(

        refs: Optional[List[str]] = None,

        expected_roles: Optional[List[str]] = None,

        analysis_kind: str = "",

        task_scope: Optional[Dict[str, Any]] = None,

        include_sampling: bool = False,

        session_id: Optional[str] = None,

    ) -> Dict[str, Any]:

        """会话级统一就绪投影（UI 同源；unknown ≠ pass）。"""

        if not session_id:

            return {

                "success": False,

                "error": "readiness is session-scoped: no session context available",

            }

        try:

            from app.services.dataset_semantics.readiness_projection import (

                project_dataset_readiness,

            )



            projection = await project_dataset_readiness(

                session_id,

                refs=tuple([str(r)[:80] for r in (refs or [])][:16]),

                expected_roles=tuple(

                    [str(r)[:32] for r in (expected_roles or [])][:8]),

                analysis_kind=str(analysis_kind or ""),

                task_scope=task_scope,

                include_sampling=bool(include_sampling),

            )

            out = projection.to_bounded_dict()

            out["success"] = True

            out["note"] = (

                "unknown = evidence insufficient (NOT pass); gaps carry typed "

                "alternatives; verdict is a convenience projection of the "

                "authoritative preflight/roles/quality fields."

            )

            return out

        except Exception as e:  # noqa: BLE001 — metadata tool must not crash turns

            logger.warning(

                "[semantic_tools] inspect_dataset_readiness failed: %s", e)

            return {"success": False, "error": str(e)[:300]}
