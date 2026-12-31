# Domain Context

## Glossary

### Session / Conversation
A **Conversation** is the persistent DB record (`conversations` table). A **Session** is the
GIS world's identity: the `session_id` UUID that owns MapSpec, checkpoints, refs,
runtime caches, and the current **SessionPlan**. The two names are used interchangeably
in code; `session_id` is also a capability token. Pi's own session is a replaceable
agent runtime, not this identity.
_Avoid_: treating `pi_session_id` / Pi tree entry as the MapSpec or SessionPlan primary key;
inventing a separate `gis_session_id`.

### ref_id (Cursor)
An opaque 16-hex string (e.g., `ref:geojson-abc123...`) pointing to large data objects stored
in `SessionStore`, not in the DB. This is the core of the Fetch-on-Demand pattern: the
LLM never sees the full payload; the frontend fetches it separately via `get_ref_data`.

### SessionStore
The deep state storage module managing runtime session data across 16 core operations
(`get`, `store`, `overwrite`, `set_alias`, `resolve_alias`, `list_refs`, `get_map_state`,
`set_map_state`, `update_layer_in_state`, `remove_layer_from_state`, `get_event_log`, `append_event`,
`get_started_at`, `get_session_metadata`, `clear_session`, `cleanup_idle_sessions`).
Implemented by two adapters: `RedisSessionStore` (`app/services/session_data_redis.py`) and
`MemorySessionStore` (`app/services/session_data.py`), with `get_session_store()` as active provider.

### KnowledgeEngine
The deep RAG knowledge retrieval and vector indexing engine (`app/services/rag/engine.py`).
Encapsulates document chunking, embedding generation, multi-tenant security isolation (`TenantContext`),
and automatic FAISS vector index compaction (`compact_index`).

### Project Workspace
The root domain workspace (`Project`) managing datasets, persistent workflows, execution runs, spatial artifacts, map revisions, and reports for a given tenant/user. Decouples long-term GIS workspace management from transient `Session`/`Conversation` runtime states.

### ProjectDataset
Logical dataset attachment inside a `Project`, pointing to source layers or upload records without duplicating raw payloads. Tracks schema profile, CRS, quality status, and dataset version fingerprints.

### Workflow & WorkflowRun
A `Workflow` is a persistent, versioned DAG recipe composed of tool steps, parameter templates, input bindings, dependency edges, and execution policies. Can be created from a successful `Plan`, and can also be compiled from a session's successful tool-call trace (`workflow_compiler`, ADR-0317) as a user-confirmed draft, edited in the zero-dependency DAG editor, saved as a reusable template (sentinel row in the same table, zero migration), and instantiated from the template gallery back into a fresh version-1 draft with identical step fingerprints (ADR-0324). A `WorkflowRun` is an immutable execution record producing versioned output artifacts and metrics; any two runs of the same workflow can be compared step-by-step (`diff_runs`: added/removed/reordered steps, status/duration/artifact-fingerprint/params/bindings changes with honest `unavailable` disclosure) via the read-only compare route beside the run-inspector (ADR-0324). Editor saves publish revisions conditionally on `base_revision`; a stale base returns 409 and the UI prompts a newer-version warning. Scheduled execution (调度 / ADR-0331): a `WorkflowSchedule` row (cron expression or fixed interval + IANA timezone + misfire policy skip/run_once) is polled by a single tick pathway — SELECT … FOR UPDATE SKIP LOCKED claim, then runs are created through the same engine entry as POST run; pause/resume/run-now manage the beat without changing execution semantics. Webhook triggering (Webhook 钩子 / ADR-0331): `POST /api/v1/hooks/workflows/{token}` is unauthenticated by design (signature is the credential) — HMAC-SHA256 with the stored secret digest as key, ±300s timestamp window, and a unique delivery id ledger for replay defense; template rows are refused at every entry (POST run / schedule / webhook) with a typed 409 pointing at the instantiation endpoint. Run metrics (指标 / ADR-0331): the per-workflow metrics endpoint aggregates window run count, success rate, p50/p95 duration, reuse-hit rate (run-fingerprint repetition proxy) and failure-reason distribution with honest nulls when data is insufficient; the sidebar workflow view exposes 调度/指标 tabs (zero-dependency SVG bars). Runtime v3 (运行时 v3 / ADR-0334): schedule ticks dispatch durable jobs keyed by (schedule_id, slot) — a claimed due occurrence survives worker restarts through the analysis_tasks row and the workflow_schedule_runs execution history ledger (per-trigger row: slot, run_id, status, error_code) exposed as a 历史 tab in the schedule panel; webhook hook secrets rotate in place with a grace window (old signature accepted until grace_until, rotation recorded in the delivery ledger); a failed run can be resumed from a specific node (resume + from_node: that node and its descendants re-execute, upstream completed steps are reused under the engine's fingerprint gates) or rerun-diffed against a peer run (selected differing steps re-execute with the peer's parameters); resumed/rerun runs record parent_run_id/resume_from_node lineage; the metrics endpoint additionally returns a bucketed time series (hour/day) rendered as a zero-dependency SVG line; template instantiation validates param_values against the template's inputs_schema (required/type/enum, server-authoritative 422 + client-side field errors) before a draft is created.

Runtime v4 (运行时 v4 / ADR-0336): the resume endpoint's from_node gains a UI entry — the run inspector's recovery section offers 从此节点续跑 (failed-step candidates from the run manifest, two-step confirm, workspace navigates to the child run via the same action lock), beside the unchanged no-anchor 续跑 button; misfire-skip convergence now writes honest ledger rows (workflow_schedule_runs status=skipped, error_code=misfire_skipped, run_id NULL, slot = the claimed missed occurrence) visible in the 历史 tab; the schedule panel gains a 日历 tab backed by a read-only preview endpoint (GET …/schedules/{id}/preview?n=, clamped 1..20, timezone-aware, shares the tick pathway's compute_next_run — no second parser) plus structured humanize fields the frontend localizes; and the workflow face becomes portable via workflow_bundle.v1 (GET …/workflows/export, POST …/workflows/import with skip/rename/overwrite conflict policies keyed on same-name workflows, canonical graph fingerprints verified byte-identical on roundtrip, webhook token/secret digests never exported — import re-issues fresh credentials returned once). Atlas workbench v4 (图集 v4 / ADR-0336): atlas templates (atlas_templates table — reusable submission presets with {{param}} marker substitution validated against a workflow-templates-shaped param schema, apply = server-side dry-run plan draft, no job), plan version diff (two completed atlas jobs diffed on sheet set / label overrides / page numbers / QA with an honest single diff face), the QA report product (atlas_qa_report.v1 as JSON or WeasyPrint PDF with the eight gates plus re-run preflight, entering the ref:export lineage and the generated-files panel), and the interactive SVG index map (keyboard-navigable roving tabindex, disabled cells grayed and inert) fed by an additive index_map_source projection on the job detail response. Frontend guards go full-surface: the a11y lane derives its route set from the frontend/app route table (new routes without fixtures fail the derivation guard) with an explicit color-contrast=0 gate, and i18n dynamic-key concatenation in the atlas/workflow owned directories is pinned to zero. Atlas workbench v5 / Workflow runtime v5 (v5 / ADR-0338): atlas templates gain version lineages (lineage_id/version/is_latest — append-only versions, older versions read-only, apply may pin template_version), a cross-project template market (visibility private/project/org × status draft/published/deprecated; subscribe = copy into the subscriber project as a private new lineage with provenance; org scope needs the project's org domain), a publication approval state machine on atlas jobs (draft → review → approved → published with submit/approve/reject/publish, closed transition table typed-409, append-only audit events, publish gate = all eight QA gates applicable-and-true), and a QA report diff (pure-function three-dimension diff — gate results, preflight checks, sheet set — exposed side-by-side with JSON export). Workflow runtime v5 materializes per-run costs into cost_perf_summary["cost"] at first read of a terminal run (three-tier attribution run/session/none with ADR-0329 cost_source closure; the engine itself is untouched), adds cost columns to metrics and run-compare, introduces project/workflow budgets with typed budget_threshold_exceeded events ((budget, run) idempotent, project denormalized so the ledger survives budget deletion) and an opt-in scheduling pause (tick converges due schedules as skipped/budget_paused while active; disabling the budget releases in real time), makes overwrite re-import idempotent (schedules upserted by (workflow, kind, expr, timezone, misfire) and hooks by (workflow, algo) — runtime state and credential digests never rewritten; two consecutive imports leave identical rows), and gives workflow templates the same sharing vocabulary (template_visibility/template_status on the sentinel rows with publish/deprecate/market/subscribe endpoints). Workflow runtime v6 (v6 / ADR-0341): template subscriptions gain auto-tracking of upstream versions (template_subscriptions registry — tracking latest/pinned with pinned subscribers untouched by upstream releases, typed template_version_available notifications on upstream publish, opt-in auto-upgrade drafts, and typed template_upgrade_incompatible rejection with field-level reasons via parameter_schema_compatibility), budgets gain a unified usage_scope basis (workflow_runs = v5 run-cost base unchanged / chat_sessions = read-only consumption of the ADR-0329 merged chat ledger via the session_source_policies bridge, never touching chat services / all with a usage_breakdown split; chat-basis budgets are project-scoped only and evaluate on the costs read path with a daily synthetic trigger key), approvals gain fine-grained RBAC (approval_role_grants per project × user with submitter/reviewer/publisher multi-roles; owner/write-permission superset semantics unchanged, granted read-level members reach actions by role, wrong-role actions typed 403 approval_role_required), runs gain SLA monitoring (workflow_slas declaring max_duration_ms / min_success_rate / max_queue_minutes, evaluated on the terminal-run read path with a per-run idempotency bit, manual runs disclosing queue_evidence=none, typed sla_breached/sla_recovered events, and additive sla_compliance_rate on the metrics endpoint), and all four event kinds land in one project-level notification bus (workflow_notifications with a four-member CHECK vocabulary, denormalized project, read-marking, paginated typed list endpoint — every write through a savepoint side-path that never blocks the main path). Notification outbound (通知出站 / ADR-0356): the bus gains project-scoped subscription rules (workflow/event-type/severity matrix, per-project cap 20, secret stored as SHA-256 digest with plaintext returned once at creation or rotation) delivering signed webhooks — HMAC-SHA256 over timestamp.body mirroring the inbound recipe, X-WebGIS-Signature/Event-Id/Delivery-Id headers — gated by a challenge handshake (2xx plus echoed challenge required, otherwise the subscription stays disabled), with targets passing the existing egress/SSRF policy unchanged (private addresses rejected until the trusted-private configuration surface lands), a delivery ledger whose unique (subscription, notification) index is the idempotency anchor, exponential-backoff retries over the celery countdown chain (no new scheduler; 30s×4^(n-1), cap 5 attempts) plus ownership-guarded manual redelivery, and a subscriptions section in the notification panel (create/toggle/delete/rotate, delivery history, redeliver — keyboard reachable); the email_digest channel is registered but honestly unimplemented (no mail infrastructure in the repository). Delivery hardening (投递强化 / ADR-0359) closes ADR-0356's three disclosed residuals: stuck delivering rows carry an implicit lease (updated_at age vs the same 120s bound) swept into retrying with a lease_expired reason and re-queued under the SAME delivery id (receiver dedup intact, MAX_ATTEMPTS semantics preserved so a crash on the final attempt gets exactly one more send); all deliver_one writebacks are now conditional updates (a result lands only while the row is still delivering — sweeper takeover before a late writeback loses that writeback to the re-delivery chain, writeback before the sweep makes the sweep a no-op); workflow-scoped matching is repaired at the event source (budget threshold events gain workflow_id from the budget row, template version events gain workflow_id plus a typed workflow_id_reason — template_workflow_bound for workflow-domain publishes whose template row IS the workflow row, template_not_workflow_bound otherwise; SLA payloads unchanged — matching logic untouched, so workflow-scoped subscriptions now correctly match their workflow's budget events, an error-correction recorded here); enqueue-loss self-heal requeues pending rows with zero attempts older than 60s with a persisted per-row self_heal_count budget (migration 0128 — renumbered at integration after colliding with the claimed 0127 of ADR-0358, cap 3) so a lost fanout enqueue completes delivery with no human action; a read-only delivery health endpoint per subscription (success rate over the last-20 window — None when empty, never fabricated 100% — last failure reason code, stuck-delivering count sharing the sweeper's staleness test, earliest next retry) backs a delivery-health section in the notification panel with native SVG bars, stuck badges and keyboard-reachable controls; the receiver guide pins fixed signature vectors (secret, timestamp, body, expected v1) verified by a standalone stdlib snippet that the test suite extracts and executes against the repository implementation; both sweeps (lease + self-heal) run through one celery task and a lifespan periodic loop (GIS_WORKFLOW_NOTIFICATION_SWEEP_S, <=0 disables).

### Artifact & ArtifactLineage
`Artifact` is the unified logical representation for datasets, raster analysis, maps, and reports produced in a Project. `ArtifactLineage` tracks the DAG execution provenance graph (`parents -> artifact -> consumers`), recording producing tool, parameters, CRS, quality state, and execution run IDs.

### SpatialQualityEngine
The deep spatial data validation engine (`app/services/spatial_quality_service.py`) performing multi-dimensional quality auditing across Geometry, Topology, CRS, Attributes, and Spatial Sanity. Emits structured `SpatialQualityReport`s with explicit severity levels (`info`, `warning`, `error`, `blocking`).

### SpatialRepairPipeline
The safe spatial data remediation engine (`app/services/spatial_repair_pipeline.py`) providing non-destructive repairs (`make_valid`, `remove_empty`, `normalize_geometry_type`, `deduplicate`, `snap_within_tolerance`, `crs_transform`, `attribute_type_normalization`) to produce clean `Derived Artifacts` with explicit provenance.

### ChatContextAssembler
The deep prompt context composition engine (`app/services/chat/context_assembler.py`).
Encapsulates map state ambient summaries, history token budget truncation, XML security fencing,
and execution plan blocks behind a single `assemble(session_id, messages)` interface method.
Returns a structured `ContextAssemblyResult` value object.

### ChatExecutionEngine
The deep agent chat loop execution engine (`app/services/chat/execution_engine.py`).
Encapsulates streaming token emission, tool loop retries, session lock lifecycle management,
and SSE event payload formatting behind `chat()` and `chat_stream()` interfaces.

### AgentPlanOrchestrator
The deep plan state orchestration engine (`app/services/chat/plan_orchestrator.py`).
Encapsulates structured plan creation (`Plan`), heuristic gating, LRU plan memory caching,
and `ToolCatalog` domain decay synchronization behind a unified execution seam.
Plans additionally carry the deterministic GIS intent projection (`gis_intent` +
`recipe_id`, attached by the GIS Harness resolver) for audit and product assembly.

### GIS Harness
The GIS domain-intelligence layer (`app/services/gis_harness/`). Owns intent
resolution (`MapRequestIntent`), cartography-recipe selection and eligibility
re-checks (`CartographyRecipe` / `RecipeRegistry`), product planning
(`MapProductPlan` / `MapProductPlanner`), composable map components
(`CartographyComponent`), and map-product evidence feeding `PiAgentHarness`.
Never executes tools and never holds runtime state — execution stays with
`ToolDispatchService`, desired cartography stays with MapSpec. See
`docs/gis-harness.md` and `specs/gis-harness-cartography-recipes-spec.md`.

### CartographyRecipe
A deterministic "how to make this kind of map" contract (intent matching,
geometry requirements, eligibility rules such as `visual_heatmap: min_points=10`,
capability-based analysis requirements, primary/secondary cartography, declared
fallbacks, export profile). Stored in the indexed `RecipeRegistry`
(`app/services/gis_harness/recipes.py`). Templates describe desired products;
recipes describe cartographic method; neither hardcodes tool-call sequences
(capability→tool resolution happens at execution time).

### MapProductPlan
The typed, replayable GIS product plan produced by `MapProductPlanner`
(`app/services/gis_harness/planner.py`) in two phases: draft from intent, then
finalized against the real Spatial Profile (eligibility re-check, layer
adjudication with structured fallback evidence `{from, to, reason_code,
evidence}`, final component set, completeness assessment). `plan_id` is derived
deterministically from (query, recipe) — diffable and replayable. On the Pi
path it is the GIS chapter inside **SessionPlan**, not the name of the host-plan
truth.

### SessionPlan
The Session's current host-plan envelope: an embedded MapProductPlan as the GIS
chapter, plus capability-completion progress (not a tool-call sequence). Owned
by `session_id` in SessionStore under alias `session-plan`
(`app/services/session_plan.py`); a new user goal supersedes it. SSE names are
`session_plan_updated` / `session_plan_progress` / `session_plan_superseded`.
_Avoid_: PiPlan, HostPlan, treating CanonicalPlan or MapProductPlan as the
Pi-path plan truth, storing the envelope in a Pi session / `custom` entry,
reusing CanonicalPlan `plan_*` event names on the Pi path.

### CartographyComponent
A typed, individually-addressable map-decoration unit (title, north_arrow,
scale_bar, legend, continuous_colorbar, attribution, export_layout, …) with
`id/type/enabled/position/priority/style/options` (`app/services/gis_harness/
components.py`). Components land in `MapSpec.layout.components`; live rendering
(`frontend/components/map/map-spec-chrome.tsx`) and export read the same list.
A component mutation (「换一个指南针」) touches exactly one component and never
re-queries data. Legend (discrete/graduated) and colorbar (continuous) are
distinct component types chosen by the thematic representation.

### Heatmap Radius Contract
The separation of the historically conflated `radius` semantics
(`app/lib/cartography/heatmap_contract.py`, frontend mirror
`frontend/lib/map-kit/renderer.ts::resolveHeatmapRadiusPx`): visual heatmap
kernel radius is `radius_px` (screen pixels, default 30, clamp [4,80]);
analytical density bandwidth is `bandwidth_m` (meters, feeds raster/grid sigma).
Legacy `radius` (meters per the old schema) is normalized once, explicitly, at
this boundary with recorded migration warnings — meter values are never consumed
as pixels anywhere in the chain.

### SpectralRasterEngine
The deep remote sensing raster computation engine (`app/services/rs/spectral_engine.py`).
Encapsulates NumPy band math (NDVI, NDWI, EVI, NBR), Horn terrain derivatives (slope, aspect, hillshade),
and STAC cloud-optimized GeoTIFF reads behind a degraded `RasterAnalysisResult` value object.

### MapSpecLifecycleEngine
The deep cartographic lifecycle engine (`app/services/mapspec/lifecycle_engine.py`).
Encapsulates discriminated intent mutations (`InitProject`, `SetView`, `UpsertLayer`, `RemoveLayer`),
spatial auto-profiling, pre-compile validation, disk/Redis dual-write, and checkpoint snapshot storage.

### PdfRenderer
The deep PDF cartography rendering engine (`app/lib/cartography/pdf_renderer.py`).
Encapsulates A4 landscape figure geometry, thread-safe CJK font resolution (`FontProperties`),
title/subtitle/footer layout math, and metadata embedding into pure `bytes`.

### GeocodeProviderStrategy
The deep multi-provider geocoding failover engine (`app/services/geocode_strategy.py`).
Encapsulates provider rotation loops, failure rate threshold evaluation (>30%), and coordinate shape
normalization (`loc` array, `lat`/`lon`, `location` dict) behind `GeocodeAddressResult` value objects.

### LLMResultFormatter
The deep LLM payload trimming and result formatting engine (`app/services/llm_result_formatter.py`).
Encapsulates GeoJSON feature property sampling, error self-healing wrapping, and event log result slimming.

### SpatialOperator
The deep spatial operator runner decorator (`app/services/spatial_operator.py`).
Encapsulates single/multi-layer GeoJSON input feature normalization (`to_feature_collection`), progress callback firing,
and standardized exception safety wrapping behind `@spatial_operator(name, progress_pct, feature_keys)`.


### ExplorerPipeline
The 5-stage GIS exploration pipeline (`discover`, `fetch`, `parse`, `geocode`, `validate`).
Extracted into pure async stage modules (`discover_stage.py`, `fetch_stage.py`, `parse_stage.py`,
`geocode_stage.py`, `validate_stage.py`) behind an `ExplorerPipeline.run_in_process(...)` engine
(`app/services/explorer/pipeline.py`). Celery tasks in `task_chain.py` serve as thin adapters.


### Tool
A Python callable registered in `ToolRegistry` with an OpenAI-compatible JSON schema, tier
(1/2/3), and domain tags. Tools are the Agent's interface to GIS compute and to MapSpec
mutations. They are not the only writer of MapSpec: user map chrome mutates via Intent
without an LLM turn (ADR-0056).
_Avoid_: “tools are the only interface to spatial operations” as a blanket rule (ADR-0002
sole-interface clause, superseded for map chrome).

### Tool dispatch
The single act of executing one tool call end-to-end: validate → tier-authorize → run via the
registry → store large GeoJSON to a `ref_id` cursor (Fetch-on-Demand) → shape an LLM payload
and a slim frontend event (BBox, property truncation, sample feature generation) → intercept
repeated calls → wrap errors as self-healing hints.
"Dispatch" names this whole chain, not just the `registry.dispatch()` call inside it. Both the
legacy ChatEngine path and the Pi bridge path perform agent-loop tool dispatch via `ToolDispatchService`.
Non-agent tool execution (`plan_mode` batch runner, `/tools/execute` admin endpoint) executes directly
via `ToolRegistry.dispatch()`, as they do not require agent-loop cross-cutting concerns (ADR-0014).

### SpatialAnalyzer
The concrete Python class (`app/services/spatial_analyzer.py`) providing pure spatial calculations
(buffer, clip, overlay, statistics, cluster, aggregate, etc.). Dynamic string-based operator dispatch
(`execute`, `OPERATOR_MAP`) was a dead seam (ADR-0013) and was deleted; spatial tools call concrete
methods directly. The operator surface includes the 5 density/geometry algorithms extracted from the
tool adapter (ADR-0029: `kde_surface`, `kde_contours`, `voronoi_polygons`, `convex_hull`,
`multi_ring_buffer`) plus `hotspot` and `lisa` - all routed through SpatialAnalyzer so the invariant
"all geo math goes through SpatialAnalyzer" holds uniformly for the 7 stats tools. The orphaned
`path_analysis` operator was deleted (vaporware - `shortest_path` never existed, live `ImportError`).


### Tier
Tool priority classification. Tier 1 is always-on; Tier 2 activates on keyword/sticky match;
Tier 3 is only visible to explicit `list_available_tools` calls.

### Domain
A thematic category (e.g., `raster`, `network`, `osm`, `statistics`) used by `ToolCatalog` to
dynamically subset tools per LLM round.

### Plan
An optional structured plan (`intent`, `domains`, `steps`) generated by a planner LLM call.
Stored in-memory per session with sticky TTL decay. Drives `ToolCatalog` domain selection and
provides frontend progress UI.

### TaskInfo / TaskStep
In-memory agent execution chain tracking a single user message's tool calls and steps.
Contrast with `AnalysisTask` (DB-backed Celery task) and Celery `task_id`.

### AnalysisTask
DB-backed legacy spatial analysis task (buffer, overlay, etc.) dispatched to Celery. Largely
superseded by agent-driven tool calls, but still used for heavy CPU-bound operations.

### Explorer
A 5-stage Celery pipeline (`discover → fetch → parse → geocode → validate`) for autonomous
external data discovery.

### UploadRecord
Catch-all asset table storing both user uploads *and* analysis results (e.g., NDVI GeoTIFF
outputs). The `geometry_type` field carries implicit semantics like `"raster_analysis"`.

### Report & Report Generation Saga
A **Report** is a DB-backed artifact (`reports` table) generated from a session's conversation history into PDF, HTML, or Markdown format. The report creation lifecycle follows a 2-phase transactional **status-lifecycle saga** (`ReportService.create_and_generate`): initial `Report` creation in `"generating"` status with immediate detachment (`db.expunge`), async Jinja2/WeasyPrint rendering without holding the primary DB session, and a separate DB session update to terminal status (`"completed"` or `"failed"`).

### Tool Execution Pipeline
A dedicated deep module (`ToolExecutionPipeline` in `app/services/chat/tool_pipeline.py`) responsible for executing AI tool calls during chat loops. It encapsulates tool parameter JSON parsing, sentinel duplicate-loop detection, `TaskTracker` step lifecycle management (`start_step` / `complete_step` / `fail_step`), `ToolDispatchService` invocation, and payload slimming into a structured `ToolExecutionResult`.

### SpatialAnalyzer Domain Engine
A unified domain service (`SpatialAnalyzer` in `app/services/spatial_analyzer.py`) providing deep spatial and raster analysis operations (`buffer`, `clip`, `overlay`, `spatial_join`, `zonal_stats`, `raster_reclassify`, `raster_calculator`, `raster_resample`, `isochrone_network`, `statistics`, `cluster`, `central_feature`). Encapsulates `validate_data_path` security checks and returns standardized `GeoAnalysisResult` objects. The 4 raster methods share a single `rasterio_env()` GDAL context (in `geo_analysis/raster_math.py`, ADR-0037) rather than inlining `rasterio.Env` per method. This is the de-facto execution engine; the 32 tool facades in `tools/*.py` are intentionally shallow (one schema each) — ADR-0013 rejected a name-dispatch "engine" wrapper over them, and ADR-0037 reaffirmed that as cleanup-only.

### Tracked Provider HTTP Request
An automated HTTP execution seam (`tracked_provider_get` in `app/services/provider_health.py`) that binds `ProviderHealthTracker` directly to `get_shared_client()`. Automatically handles rate limiting (`record_attempt`), proxy/SSL context injection, HTTP/JSON decoding, provider-specific business status validation (`check_amap_status`, `check_baidu_status`, `check_tianditu_status`), and circuit breaker state tracking (`record_success` / `record_error`).

### Chinese Maps Provider (capability matrix)
The deep provider module (`app/tools/chinese_maps/`) for Amap / Baidu / Tianditu. A `ChineseMapsProvider`
Protocol defines the **9 shared capabilities** with identical signatures across providers
(`search_poi`, `search_poi_around`, `search_poi_polygon`, `geocode`, `reverse_geocode`, `route`,
`input_tips`, `district`, `distance_matrix`); `AmapProvider` / `BaiduProvider` / `TiandituProvider`
implement it. Each class encapsulates endpoint paths, request-param building, response-unwrap keys, and
**both sides of coordinate transformation** (input WGS84→provider CRS via a private `_to_src`, output
normalization via provider-private `_shape_*` helpers; POI outputs still route through `_shaping.py`).
The three Amap-only features (`isochrone_analysis`, `search_transit_route`, `get_traffic_status`) are
non-Protocol methods on `AmapProvider`. The capability matrix is the Protocol's membership plus three
singleton declarations — not scattered `exclude=` sets. A `get: Callable[[str, dict], Awaitable[dict]]`
injected into each provider's `__init__` (defaulting to the real `_amap_get` / `_baidu_get` /
`_tianditu_get`) is the seam between provider logic and the Tracked Provider HTTP Request; it doubles as
the fake-GET test seam. `@tool` wrappers in `__init__.py` retain per-capability LLM-facing input
validation (Chinese error strings, returns to the LLM) and delegate transport fallback to a shared
`with_fallback(provider, call, exclude)` helper.


### Exception As Thought
Architectural philosophy where tool errors are returned as structured error dicts with
`correction_hint` rather than raised as HTTP 500s. The LLM sees these and decides whether to
retry, change parameters, or abort.

### Organization
Multi-tenant root entity. All users, layers, and documents belong to an organization via
`org_id`. The `slug` field is used for URL-level tenancy.

### HistoryStore & HistoryContext
Deepened conversation persistence seam. `HistoryContext` consolidates Conversation ORM metadata, owner token validation (SEC-08), and role-converted LLM messages (`llm_messages`). `HistoryStoreProtocol` defines 4 intent operations: `load_context`, `commit_interaction`, `delete_history`, and `summarize_session_title`.

### Thematic Style Contract (`legend_spec`)
`legend_spec` is the canonical thematic style — the single source of truth for thematic
classification + visual encoding. Both MapSpec `paint` (a `StyleMethod`, backend) and the live
map's MapLibre color expression (frontend) are deterministic **projections** of the same
`legend_spec`, as is the `<ThematicLegend>` overlay. The contract lives in
`app/lib/cartography/thematic_spec.py` (single classification via `CartographyService.classify`,
one palette-resolution path, finite/NaN filtering, `spec_to_paint` projection, `normalize_legend_spec`
for legacy payloads); its frontend mirror is `frontend/lib/mapspec-runtime/thematic-paint.ts`
(`legendSpecToColorExpression`, incl. a no-data guard). This replaces the aspirational
`CartographicStyle` service ADR-0007 deferred — see ADR-0078. `CartographyService` remains the
classification engine (ADR-0012) and the two converters stay separate renderers (ADR-0017).

### Inline Carrier (内联载体)
MapSpec source 里直接内嵌要素体的 GeoJSON 载荷（`inlineData`）。超过 5000 特征的 inline 载体被门拒绝——大数据集的唯一合法形态是 `ref:` 引用（ADR-0066）。无逃生舱。
_Avoid_: 内联大数据集、直接塞 geojson

### Auto-view (自动取景)
首次授权图层后自动飞行到数据 bbox 的行为。**仅适用于非 ref 的内联小图层**；ref 层永远不做 auto-view——取景是显式动作（zoom_to_bbox / fly_to / 用户手势），不是授权的副作用（ADR-0067）。
_Avoid_: 上传即飞行、自动 fitBounds

### Assembled vs Committed (组装 vs 提交)
Composite/组合预设的两阶段语义：**assembled** = 槽位已合成出 MapSpec 形状（未落库、未验证、前端不可见）；**committed** = 已过生命周期引擎校验并写入会话 store。工具返回必须带 `committed` 布尔或等价显式标志，两者不得混称。
_Avoid_: 把 assembled 说成"已应用"

### GIS harness (informal)
Speech for the Pi-hosted closed loop in this product: Agent tools mutate MapSpec, the live
map consumes MapSpec, and PiAgentHarness evaluates with evidence. Not a module, package,
or product name. The product remains **WebGIS AI Agent**.
_Avoid_: GISHarness as a type; renaming `PiAgentHarness`; extracting a standalone kernel.

### HUD
The frontend chrome cache: layer list, sliders, and other workbench widgets. It projects
MapSpec for display and *originates* user MapSpec Mutations; it is not the intent document.
A local change that has not ACKed is a **Pending Mutation**, not a second Desired map.
_Avoid_: “HUD is the source of truth” (ADR-0036 decision 2, superseded by ADR-0054);
keeping a private desired map in Zustand; leaving a rejected optimistic edit on screen.

### Observed Map
What MapLibre actually has right now, read back from the map instance (live workbench
or headless Playwright). Includes live camera, loaded sources/layers, and transient
indication (hover, highlight, popup). Observation never overwrites MapSpec; a user or
agent who wants intent changed issues a MapSpec Mutation. Production runtime pass is
the **live** instance: this generation loaded, no reconcile error, expected layer
identities present (hidden-by-intent still present). Headless is extra record, not
the oracle (ADR-0061).
_Avoid_: ObservedGISState as a stored document; treating HUD or Redis `map_state` as
observation; RUNTIME_VALID as a MapSpecValidity tier; ACK or gesture-camera match as
runtime pass; headless canvas as the production oracle.

### Selection
The Session's current picked features or refs. Observed-side working memory the Agent
can see; not a MapSpec field. Analysis tools take explicit `ref_id` / feature ids.
_Avoid_: writing click-selection into MapSpec; leaving selection only in the browser.

### MapSpec (Cartographic Intent)
The backend-authoritative desired map: sources, layers (including visibility and
opacity), style methods, layout, time, and **view as last explicit framing** (not the
live camera). Live MapSpecRuntime and the headless compiler both consume a projection
of this document.
_Avoid_: DesiredGISState; HUD-authored ephemeral MapSpec as authority (ADR-0036).

### MapSpec Mutation (Intent)
The only way MapSpec changes. Origins are `agent`, `user`, or `system`. Agent tools
and user chrome share `apply_mutation`; user chrome does not wait on an LLM turn.
Each mutation carries `expected_revision`; mismatch is `superseded`, never silent
last-write-wins (ADR-0058). `SetViewIntent` is explicit framing; pan/zoom/rotate
are not mutations (ADR-0057).
_Avoid_: GISCommand as a parallel vocabulary this round; routing layer sliders through
the Agent (ADR-0002 sole-interface, superseded for chrome); field-level merge of
concurrent map edits.

### MapSpec Source (geojson source entry)
A per-key entry under a MapSpec document's `sources` map. Carries `type` plus **exactly one** data
key. Two source types now exist:
- **`type:"geojson"`** — exactly one of `inlineData` (the dict payload, travelling inside the doc),
  `url` (a string: a real HTTP/local URL, or — as a known overload — an opaque `ref:xxx` cursor), or
  `dataPath` (a ref path; **read-only in Python today**, only written by the TS side or carried by
  existing checkpoints).
- **`type:"raster"`** — a single-resolution georeferenced PNG (ADR-0011). Carries `imageRef` (an
  opaque `ref:`-style cursor into the session raster store), `bounds` ([w,s,e,n] WGS84), and
  `imageSize` ([w,h] px). Compiled to a MapLibre `image` source; colormap is baked into the PNG at
  render time, not data-driven.

This shape knowledge is owned by the `app/services/mapspec_source.py` pure-function module
(ADR-0008); producers call it rather than re-deriving "which key holds the data" inline.

The style-method discriminant field is **`method`** (e.g. `{"method": "interpolate", "field":
"mag", "stops": [...]}`), per the originating spec doc. This is distinct from a layer's
MapLibre `type` (`circle`/`line`/`fill`); a style-method object carries `method` to avoid the
two-`type` collision. The TS compiler (`frontend/lib/mapspec-compiler/`) is the sole authority
for compiling MapSpec → MapLibre style.

### Cartographic Intent vs. Observed Map
Three planes, one authority (ADR-0054):
- **MapSpec** = desired cartographic intent. Backend-authoritative. Both the live map and
  headless compiler consume a projection of this document.
- **Render projection** = the ephemeral driver input derived from MapSpec (live runtime or
  headless `style.json`). Not a stored document.
- **Observed Map** = MapLibre readout. Never written back onto MapSpec except by becoming a
  mutation.
HUD is a UI cache of MapSpec, not a plane of authority. Redis **`map_state`** is a
session transport cache (refs, SSE restore, observation envelopes, viewport *hint*).
It is not Observed Map and not MapSpec. Layers in MapSpec reference data by `ref_id`
at runtime; a **Checkpoint** materializes those payloads so rollback does not need
live Redis.
_Avoid_: DesiredGISState / RuntimeRenderSpec / ObservedGISState as parallel document
types; dual-write where HUD drives pixels and MapSpec is a sidecar; calling
`map_state` “what the map actually renders.”

### MapSpecLifecycleEngine
The deep cartographic intent engine (`app/services/mapspec/lifecycle_engine.py`).
Consolidates MapSpec document mutations (`InitProjectIntent`, `SetViewIntent`, `UpsertLayerIntent`, `RemoveLayerIntent`, `SetLayoutIntent`, `SetTimeIntent`, `CheckpointIntent`, `RollbackIntent`) behind an atomic `apply_mutation(session_id, intent)` seam. Transaction semantics (ADR-0051): build candidate in memory → semantic-validate → reject mutations that introduce NEW blocking errors (`INVALID_SOURCE_REF`, `INVALID_STOPS_COUNT`, `NON_INCREASING_STOPS`) → checkpoint → save (atomic temp+replace, disk-before-Redis) → sync Redis layers, with rollback-to-snapshot on any failure. Per-session mutual exclusion via `SessionLockRegistry` (Redis cross-pod; in-process fallback). Heavy work (`process_layer_ingestion`, deepcopy, content-hash, file IO) offloaded via `asyncio.to_thread`.

### SessionLockRegistry
The distributed per-session lock registry (`app/services/distributed_lock.py`, ADR-0051). Provides `session_lock_registry.lock(session_id)` — a Redis-backed lock (`SET NX` + TTL + token-checked Lua release + best-effort renewal) for cross-pod mutual exclusion, with a resilient fallback to an in-process `asyncio.Lock` when Redis is unavailable or errors at acquire time (never blocks the request). Bounded fallback table with waiter-aware eviction.

### PiAgentHarness (V2)
The evidence-driven **evaluation** harness for the cartographic closed loop. It is
not Pi's agent host and not the GIS Harness. Name stays this round. MapSpecValidity stops
at SEMANTIC_VALID (ADR-0060). The production gate is CartographicQuality on the live
Observed Map (ADR-0063), not the 5-float AND. L5 `goal_satisfaction` is a fail-closed
three-state projection of the persisted ADR-0183 goal report when that report belongs to
the current generation; absent, stale, or insufficient evidence stays `not_evaluated`.
When no goal report exists, the ADR-0158 visual fallback may still adjudicate only through
its own evidence. L5 never inherits L4, and `success_levels` are not persisted on the
production review (ADR-0064/0350).
_Avoid_: GISHarness as a rename of this module; treating “didn't error” as runtime success;
COMPILE_VALID / RUNTIME_VALID as MapSpecValidity tiers; headless canvas as the runtime oracle;
ToolChoice / ErrorRecovery / StepEfficiency 100 as a production pass; L5 inheriting L4 pass.

### MapSpecValidity
The mutation evidence ladder: `NOT_EVALUATED → MUTATION_REJECTED → MUTATION_ACCEPTED →
SEMANTIC_VALID`. `is_valid` is `tier >= SEMANTIC_VALID`; “didn’t error” is only
MUTATION_ACCEPTED. Compile-report stays a tool artifact — not a rung, and not auto-run
on evaluate (ADR-0060).
_Avoid_: COMPILE_VALID; RUNTIME_VALID; lifting validity from `webgis_compile_maplibre` or
Playwright.

### EvaluationEvidence
Proof that a GIS/map change actually happened: ref resolution, MapSpecValidity,
tool-call correlation, and actual-runtime review of the Observed Map. Missing evidence is
`not_evaluated` / 0.0 — never pass, never 100. Fail-closed applies to CartographicQuality
(ADR-0063), not to telemetry or benchmark float oracles. L1 “tool did not error” is not
“the map is correct.” L5 consumes the persisted goal-satisfaction report through a
revision-checked projection; absent or stale evidence remains `not_evaluated` and never
inherits L4.
_Avoid_: GISEvidence; collapsing this into Decision Intelligence **Evidence**; treating
`MUTATION_ACCEPTED` as runtime success; COMPILE_VALID / RUNTIME_VALID as validity tiers;
map-action ACK or `InteractionStateConvergenceRate=100` as Observed Map proof;
`overall_passed` as the cartographic signal the Agent should see; persisting L1–L5
`success_levels` as the production review.

### CartographicQuality
The production fail-closed gate: live Observed Map for this MapSpec generation (style
loaded, no reconcile error, expected layer identities present; hidden-by-intent still
counts). Missing required runtime evidence is `not_evaluated` and cannot pass.
`overall_passed` means this check only (ADR-0063).
_Avoid_: the 5-float AND as the production gate; headless Playwright, map-action ACK, or
gesture camera as this gate; Eval Evidence’s deferred visual-judge score as this gate.

### Cartography Verdict
The bounded next-turn projection of the current-generation review: `pass`, `fail`, or
`not_evaluated`. `passed_with_warnings` is `pass`. Silence means no cartographic activity
(or superseded), never pass. The full review is pull-only (`webgis_cartography_status`).
Same-turn mutation `content` is not this verdict (ADR-0062).
_Avoid_: treating quiet as pass; stuffing MapSpec, Observed Map, camera, or chrome into
the inject; projecting `overall_passed` to the Agent.

### CartographySemanticChecks
Deterministic cartographic semantic checks (`app/lib/cartography/semantic_checks.py`, ADR-0051) connecting the GIS data profile ↔ MapSpec: `SOURCE_LAYER_REF`/`EMPTY_DATA` (errors), `GEOMETRY_LAYER_TYPE`/`STOPS_DATA_RANGE`/`INTERPOLATE_NUMERIC_FIELD`/`LEGEND_FIELD_CONSISTENCY` (warnings). Missing profile → `not_evaluated`, never a fake pass. Empty-data (zero features) is an error, not a silent map success.

### MapSpec Checkpoint Store
The content-addressed checkpoint store (`app/services/mapspec/checkpoint.py`, ADR-0051). Each ref payload is stored once as a content-addressed blob (`blobs/<sha>.json`); a checkpoint descriptor maps `ref_id → blob_hash`. Auto checkpoints (no explicit id) dedup on whole-checkpoint content hash (a repeated identical checkpoint writes 0 new bytes). Explicit checkpoint ids always materialize (rollback-by-name contract). Backward-compatible rollback handles both the new descriptor+blob layout and the legacy `materialized_refs.json` layout.

### MapSpec Compiler
Turns MapSpec into MapLibre `style.json` + `index.html` for **headless** consumers
(Playwright validator, eval capture, static export). Authority for “what this MapSpec
renders to headlessly,” not for live pixels.

### MapSpecRuntime
The live map driver: reconciles a projection of backend **MapSpec** onto MapLibre
(sources/layers/paint). Imperative verbs (`flyTo`, export) stay outside reconcile.
HUD may cache the same projection; it does not author it (ADR-0054).
_Avoid_: MapLibreDriver as a rename this round; treating `hudStateToMapSpec` as the
intent author.

### Tool Catalog (webgis_*)
The 27 `webgis_*` registry tools (`webgis_project_init`, `webgis_state_get`,
`webgis_source_profile`, `webgis_view_set`, `webgis_layer_upsert`,
`webgis_layer_remove`, `webgis_layout_set`, `webgis_map_combine`,
`webgis_validate`, `webgis_compile_maplibre`, `webgis_compile_map_plan`,
`webgis_runtime_validate`, `webgis_checkpoint`, `webgis_rollback`,
`webgis_map_intent`, `webgis_map_product`, `webgis_component_update`,
`webgis_component_catalog`, `webgis_cartography_status`, `webgis_action_plan`,
`webgis_apply_composition`, `webgis_context_bind_mission`,
`webgis_context_revalidate`, `webgis_discover_components`,
`webgis_plan_component_replace`, `webgis_product_edit`,
`webgis_world_state`) are the canonical tool names, **hard-migrated**
from the legacy `add_layer` / `set_view` / etc. via a central `old→new` alias
table at the `ToolRegistry.dispatch()` entry, so Pi bridge, history replay, and
tests all cross one normalization boundary. Legacy names carry no alias; stored
history is translated through the table on replay.

### Pi Native Surface
The fixed set of tool names the Pi extension registers at process start
(`app/services/chat/pi_native_surface.py`): the 7 registry-backed natives
(`webgis_map_intent`, `webgis_map_product`, `webgis_component_update`,
`webgis_cartography_status`, `query_local_poi`, `get_local_admin_boundary`,
`list_available_tools`) whose schemas are generated from the live
`ToolRegistry`, plus the Pi-only proxy `webgis_execute` for the long tail.
`webgis_execute` is **not a Tool** — it exists only in the extension, is
unwrapped host-side before dispatch, and must never be registered in the
registry. Natives are never wrapped inside `webgis_execute`; the
native-tools dump is spawn-mandatory (a failed dump aborts the spawn and the
API falls back to ChatEngine). Unknown bare names reject with
discover-via-`list_available_tools` guidance on both the model surface and the
HTTP dispatch boundary.
_Avoid_: registering `webgis_execute` as a registry tool; a handwritten second
native catalog; treating the native set as mutable after spawn.

### Runtime Validator
Headless Playwright over a **static** `index.html`+`style.json` produced by the MapSpec Compiler
(not the live Next.js app). Self-contained and replayable: serves its own read-only static
server, drives Chromium, emits PNG/trace/`report.json`. Verifies `mapLoaded`, `mapIdle`,
console/page/network errors, canvas-blank rate, and control overflow/collision. Record-only
extra: it cannot pass the map alone and cannot change a live Cartography Verdict (ADR-0061).
Live-Next.js regression testing is out of scope.
_Avoid_: `mapLoaded` / non-blank canvas as the production runtime oracle.

### Runtime Scenario
A declarative fixture pair (`mapspec.json` + `probes.json`) under `tests/fixtures/runtime/<name>/`,
executed by the Runtime Validator and collected by directory scan. Scenarios run nightly-only
by default; a scenario earns the `runtime_pr` mark (PR-blocking lane) only after 10 consecutive
green nightlies and <30s per run.
A scenario may carry **fixture assets**: readable source data (GeoJSON, or an array+palette
declaration) that the test setup turns into static binary assets (MVT tiles via the repo's own
MVT encoder, raster PNGs via `render_array_to_png`) inside the compiled dist. Fixture URLs use
the **`__ORIGIN__`** placeholder (e.g. `__ORIGIN__/tiles/{z}/{x}/{y}.mvt`), replaced with the
page's `location.origin` before map construction — fixtures never hardcode ports or hosts.
_Avoid_: checked-in binary fixtures when a readable source exists; `ref:raster/<id>` cursors in
fixtures (ref resolution is the backend's job — the static gate asserts the render chain).

### Runtime Probe
A declarative render-semantic assertion declared in a Runtime Scenario's `probes.json` and
executed by the Runtime Validator inside the headless page. Three kinds: `layer-exists`
(layer is in the render tree), `feature-count` (`queryRenderedFeatures` cardinality),
`pixel-color` (feature projected to screen pixel, 5×5 dominant color, ±16 per channel —
asserts the paint actually rendered, not just the style). A failed probe **hard-fails** the
gate (exit 1); probes are gate assertions, not an eval-score dimension.
_Avoid_: `paint-property` style-side assertions (compile-time concern owned by the
deterministic cartography gate); screenshot diffing (visual ACK stays separate, ADR-0061);
pixel-color probes on near-identical colors (scenarios must use semantically distant colors).

### Eval Evidence
Per-run artifacts auto-captured: MapSpec revisions, Spatial Meta Profiles, `style.json`,
`index.html`, PNG, Playwright trace, `report.json`, cost stats. Scored on 5 computable
dimensions (spatial/data correctness 25%, task completion 20%, browser runtime 15%,
traceability/safety/reproducibility 10%, tool-call efficiency/cost 10%). The eval-suite
visual slice (20%) is occupied by the deterministic **rule-based visual review**: the 80%
normalization cap lifts only after all five rule checks are determinate for the current
generation. Heuristic canvas/layout proxies remain diagnostics and cannot lift the cap.
That eval-suite score is not CartographicQuality.
_Avoid_: treating this eval-suite score as the production CartographicQuality gate.

### Spatial Meta Profile
The statistical/metadata summary of a source (GeoJSON only in this refactor): BBOX, suggested
view, CRS, feature count, geometry types, field names/types/sample-values, numeric field
min/max/mean/histogram. Calculated via the canonical `geojson_bbox` walker (`app/utils/geojson.py`),
which structurally traverses Feature / Geometry / Collection elements. Empty sources return `None`
for BBOX (rather than `[0,0,0,0]`), suppressing `suggestedView` to prevent Null Island (`[0,0]`) view
injection. **Auto-injected**: the *first* dissectable layer auto-writes `view.center`/`view.zoom` on
its first upsert (only when the view has not been explicitly set); the Agent can override via
`webgis_view_set`. Prevents blind-guessing viewport and breaks. PMTiles metadata is no longer
deferred: the adapter reads the v3 metadata section (spec §5 JSON, internal-compression aware)
into the dataset descriptor — extent/zooms/vector layers + fields/attribution, with honest
partial-metadata disclosure when the codec or payload is unreadable (ADR-0352).

### Checkpoint
A self-contained snapshot of a MapSpec plus the materialized payload of every `ref_id` it
references. Owned by `session_id`. A future Pi fork/tree restore loads a Checkpoint; it
does not make Pi the GIS identity (ADR-0055).
_Avoid_: GISCheckpoint as a second type.

### Analysis Result
The canonical shape returned by a spatial-analysis algorithm (`GeoAnalysisResult.to_llm_response()`):
a `{success, summary, data, error_type?, correction_hint?}` dict where `data` is a GeoJSON
FeatureCollection (for geometry-emitting algorithms) or a `{stats, ...}` dict (for pure-statistic
algorithms). The dataclass **never carries `legend_spec`** — `to_llm_response()` emits only the
fields above. Thematic markers (`legend_spec`, `algorithm`, `source_ref`) are attached **after**
flattening, by inline emitters at the tool layer (`h3_binning`, `heatmap_data`, `kde_contours`,
`create_thematic_map`, `apply_template`), and **only one** of those (`h3_binning`) routes through
the dataclass — the rest attach `legend_spec` to a raw dict that bypasses `GeoAnalysisResult`
entirely. See ADR-0009: analysis-result identity is *not* the divergent concern; the `legend_spec`
attachment location is.

### legend_spec
The classification contract an analysis algorithm emits to describe how its output *should be
colored*. A discriminated object with a `type` of `graduated` (class breaks + a palette of hex
colors, one per class), `continuous` (a min/max range + palette ramp), or `categorical` (a list of
`{key, color, label}` entries). Produced by `CartographyService.build_legend_spec` and five inline
emitters (`h3_binning`, `kde_contours`, `heatmap_data`, `create_thematic_map`, `apply_template`).
This is a **distinct, parallel contract**
from a MapSpec `StyleMethod`: `legend_spec` feeds the live-map `<ThematicLegend>` overlay path,
whereas a MapSpec layer's `paint.color` (a `step`/`interpolate`/`match` `StyleMethod`) is what the
MapSpec Compiler auto-derives its own legend from. The two legend pipelines do not share a type.

### Thematic vs. Geometry-only Analysis
Two classes of spatial-analysis output, distinguished by whether a `legend_spec` is attached.
**Thematic** algorithms (hotspot, h3-binning, kde-contours, heatmap, choropleth/thematic-map) carry
data-driven classification → they style a MapSpec layer with a `step`/`interpolate`/`match`
`StyleMethod` derived from their `legend_spec`. **Geometry-only** algorithms (buffer, clip, dissolve,
overlay, voronoi, isochrone, fishnet, nearest-neighbor) emit pure geometry with no classification →
they style a MapSpec layer with a `constant` paint and sensible per-type defaults. Both flow through
the same ingestion path; the difference is only how rich the resulting paint is.

### Derived Layer (Analysis-backed)
A MapSpec layer whose source data is the output of a spatial-analysis algorithm, rather than a
user-provided or fetched dataset. Persisted like any other layer — its GeoJSON travels inline
(checkpoint-replayable) — but additionally carries **provenance** metadata recording which algorithm
produced it, from which source, with which parameters, and at what time. Provenance is audit
lineage; it is opaque to the MapSpec Compiler (which renders from the materialized GeoJSON + paint)
and surfaces best-effort `warnings` (e.g. `mixed_geometries`) rather than blocking the layer.

### Raster Layer (Analysis-backed, single-resolution)
A MapSpec layer backed by a computed raster array (NDVI, slope, etc.), distinct from the
geometry-only vector Derived Layer. The `rs_service`-computed array (previously discarded — see
ADR-0011) is now rendered to a single-resolution georeferenced PNG by
`raster_cartography_converter.py`, stored under `.webgis-agent/<sid>/raster/`, and referenced by a
`type:"raster"` MapSpec source (image source + bounds). The colormap is baked into the PNG at render
time (not data-driven); a parallel `legend_spec` (continuous: min/max + palette) carries the
"what these colors mean" for the live-map overlay path — the same two-pipeline split as vector
(ADR-0007). Multi-resolution zoom (XYZ/COG) and the upload-raster `UploadRecord` path remain out of
scope.

### NetworkGraphEngine
The deep topological graph construction, caching, snapping, and network routing engine (`app/services/network/engine.py`).
Encapsulates NetworkDataset parsing (LineString/MultiLineString topology, intersection splitting, endpoint snapping, one-way direction, cost attributes), TravelProfile impedances (walking, driving, cycling, custom), point snapping with tolerance confidence, shortest path routing, OD cost matrix, closest facility V2, service area / isochrone polygons, network accessibility, location-allocation optimization, and route optimization (VRP).

### TravelProfile
A structured value object (`app/services/network/models.py`) defining network traversal rules including mode (`walking`, `driving`, `cycling`, `custom`), default speed ($km/h$), impedance field name (`length_m`, `travel_time_s`, `cost`), allowed edge types, direction constraints (`one_way`), and turn/intersection penalties.

### NetworkDataset
A topological network data structure containing Nodes, Edges, Junctions, CRS metadata, spatial index, and TravelProfile graph caches built from vector road networks or OSM fetches. Encapsulates fingerprint-based LRU graph caching (`network_fingerprint + profile_hash + params_hash`).

### PointSnappingResult
The result of snapping a point feature (facility or demand) onto the nearest valid network edge/node, returning the snapped WGS84 coordinate, edge ID, fractional position Along-Edge ($[0.0, 1.0]$), perpendicular distance ($meters$), and snapping confidence score ($[0.0, 1.0]$) with structured correction hints on tolerance breach.

### AccessibilityResult
A data-grounded accessibility evaluation result (`app/services/network/models.py`) calculating 15-minute or target-break coverage of demand/population layers over facilities via network distance. Contains served population, unserved population, coverage percentage, average network travel cost, zone metrics, and derived MapSpec spatial layer.

### TemporalDatasetProfile
An automated temporal profiling value object (`app/services/temporal/models.py`) analyzing vector/raster datasets to identify temporal timestamp/datetime fields, time types (`instant`, `interval`), temporal extents ($[T_{\text{min}}, T_{\text{max}}]$), resolution (`hour`, `day`, `month`, `year`), record counts, timezone metadata, temporal gaps, and profiling confidence score ($[0.0, 1.0]$).

### TemporalEngine
The deep temporal GIS computation runtime (`app/services/temporal/engine.py`).
Encapsulates `temporal_filter` (instant, range, relative window), `temporal_aggregate` (hourly, daily, monthly, yearly stats), `temporal_change` ($T_1$ vs $T_2$ count/attribute/geometry deltas), `temporal_trend` (Sen's slope, moving averages, anomalies), `spatiotemporal_hotspot` (space-time window clustering), and windowed `temporal_raster` time series analysis without reading entire rasters into memory.

### MapSpec Time Dimension
The declarative time extension section in MapSpec schema (contract declared by `SetTimeBody` in `app/schemas/mapspec_mutation_schema.py`, applied by the `set_time` intent in `app/services/mapspec/mutation_handlers.py` onto the `time` section of `MapSpecDocument` in `app/lib/cartography/mapspec_schema.py`), adding optional `time` parameters (`enabled`, `field`, `type`, `extent`, `current`, `window`, `playback`, `step`, `speed`). Preserves 100% backward compatibility for non-temporal MapSpec documents while powering interactive timeline UI sliders and zero-reconstruct feature/raster filtering in the map runtime.

### Spatial Decision Intelligence V2 (Glossary)

#### Scenario
A proposed or simulated spatial situation (e.g., adding a subway station, building a hospital, applying traffic restrictions) defined by a target area geometry, intervention specifications, and configurable parameters.

#### Baseline
The pre-intervention state of spatial features, demographic metrics, and physical layers within a target area. Derived from real GeoJSON datasets, POI layers, raster surfaces, network accessibility outputs, or session assets (`baseline_data_ref`). Never defaults to arbitrary dummy values.

#### Intervention
The specific physical, spatial, or policy modification introduced in a scenario (e.g., placing a new transit node with buffer radii, modifying road capacity, adding green space).

#### Evidence
Verifiable empirical facts or retrieved domain knowledge backing spatial reasoning
conclusions and simulation deltas. Distinguishes observed facts, computed GIS facts,
retrieved rules, assumptions, and inferences. This word belongs to Decision Intelligence.
_Avoid_: GISEvidence; using this for the L1–L5 cartographic closed loop (that is
**EvaluationEvidence**).

#### Rule / Constraint
A structured domain specification (urban planning, transport, environment, site selection, real estate) containing applicability conditions, parameter ranges, confidence/reliability scores, evidence sources, and versioning.

#### Metric
A quantitative indicator evaluated across baseline and simulated states (e.g., `housing_price`, `commute_time`, `medical_access`, `air_quality`) containing baseline value, simulated value, absolute delta, percentage delta, and missing-evidence flags.

#### Spatial Impact
The geographic transformation and geometry of affected zones (direct zone, indirect zone, distance-decay surface) with computed area ($km^2$) and spatial property deltas.

#### Assumption
Explicitly recorded conditions or parameter sampling choices adopted during spatial reasoning or scenario simulation when empirical evidence has gaps.

#### Uncertainty
The quantitative confidence score (0.0–1.0), interval bounds (min / expected / max), or variance description attached to metrics and spatial impacts.

#### Decision Result (`SpatialDecisionResult`)
The unified structured domain payload generated by `DecisionEngine`. Contains target geometry/ref, scenario details, baseline evidence refs, assumptions, applied rules/evidence, baseline metrics, simulated metrics, deltas, uncertainty bounds, affected geometry/layers, recommendations, and provenance lineage.

#### Scenario Comparison
The deterministic multi-scenario comparison seam evaluating Baseline vs Scenario A vs Scenario B vs Scenario C. Outputs a metric matrix, affected area comparison, trade-off analysis, Pareto/non-dominated observations, uncertainty bounds, and recommended scenario choices backed by evidence explanations.

### Enterprise Geospatial Data Fabric V1
The unified enterprise spatial data access architecture (`app/services/data_fabric/`). Connects remote and local enterprise spatial data sources (PostGIS, OGC API Features, WFS, WMS/WMTS, ArcGIS REST, STAC, GeoParquet, FlatGeobuf, PMTiles, S3) behind a standard contract pipeline (`DataSource → Capability Discovery → Spatial Catalog → DatasetDescriptor → Lazy Pushdown Query → ref_id Materialization → MapSpec`).

- **DataSource**: Represents an enterprise spatial data provider instance (`data_sources` table).
- **ConnectionProfile**: Configuration holding endpoint URLs, option flags, and secret references (zero plain password logging).
- **DataSourceCapability**: Standard capability flags (`pushdown_bbox`, `pushdown_filter`, `raster_tile`, `vector_features`).
- **CatalogItem**: Lightweight index entry in `SpatialCatalog` (`spatial_catalog_items` table) for fast searching without feature payload bloat.
- **DatasetDescriptor**: The standardized metadata contract (fields, geometry, CRS, bbox, temporal extent, freshness, query capabilities) across all sources.
- **SpatialMetaProfile**: Bridge between Agent planning and MapSpec source profiling.
- **QuerySpec**: Pushdown query specification (bbox, field projection, structured filter, limit, offset).
- **QueryResult**: Uniform query execution response holding GeoJSON features or opaque `ref_id` cursors.
- **DatasetFingerprint**: Low-overhead change detection hash (ETag, modified time, version).
- **Materialization**: Explicit local snapshot provenance recording parent source, query, fingerprint, timestamp, and `ref_id` in `materializations` table.
- **SyncState**: Source reachability and diagnostic health status (`DataFabricHealth`).

### Map Review（空间审查/会签，ADR-0203）

- **ReviewProposal**: governance proposal of MapSpec mutation intents (the
  14-body union) against a `base_revision`; state machine
  draft→submitted→changes_requested/approved/rejected→merged/superseded/withdrawn.
- **ReviewService / ReviewStore**: `app/services/review/*`; per-session atomic
  JSON store beside the mapspec (same lifetime class), fail-closed on corrupt.
- **Governed merge**: checkpoint → chained-CAS replay through
  `apply_gis_mutation` (origin="system", actor=`review_merge:<pid>`) →
  rollback on intent failure / interleave protection; base drift = conflict,
  never silent overwrite.
- **AnchoredComment / anchor states**: ok/stale/unverified — unresolvable is
  never stale; claim anchors resolve via the evidence ClaimStore seam.
- **Review bus events**: additive collab kind `review` (≤2KB; receiver refetches
  the projection). Feature flag: `REVIEW_WORKFLOW_ENABLED` (0 → routes 404).

## Key Relationships

```
Organization 1 ── * User
Organization 1 ── * Layer
User 0..1 ── * Conversation   (nullable: anonymous sessions)
User 1 ── * LayerPermission
Layer 1 ── * LayerPermission
Conversation 1 ── * Message
Conversation 1 ── * Report
Conversation 1 ── 1 SessionData (in-memory/Redis)
Session 1 ── 0..1 SessionPlan (current host-plan envelope)
SessionPlan 1 ── 1 MapProductPlan (GIS chapter)
Conversation 1 ── * TaskInfo
Layer (result_layer_id) ◄── AnalysisTask
UploadRecord (session_id) ──── Conversation
Document 1 ── * Chunk
NetworkDataset 1 ── * Node / Edge (Spatial & Graph Topology)
NetworkGraphEngine ── 1 LRU GraphCache (Fingerprint + Profile)
TemporalDatasetProfile ◄── TemporalEngine (Time Analysis & Raster Sequences)
MapSpec 1 ── 0..1 MapSpec Time Dimension (Timeline UI & Temporal Rendering)
YearbookPublication * ── 1 product_id (yb-{batch_job_id} 版本族; is_current 单列指针)
YearbookPublicationEvent (append-only) ── * YearbookPublication.product_id
AnalysisTask (job_kind=yearbook_batch) 1 ── * YearbookPublication.batch_job_id
```

## Request Correlation (#691)

`RuntimeContext`（`app/core/runtime_context.py` 的 ContextVar；`app/lib/runtime/context.py` 为兼容 shim）是全链关联的唯一载体，四键：`request_id` / `session_id` / `turn_id` / `run_id`。消费面：`RequestCorrelationMiddleware`（`app/main.py`）读入/生成 `X-Request-ID` 并 `bind_runtime_context` 合并、响应头回显；`RuntimeCorrelationFilter`（`app/core/logging_config.py`）把四键注入每条 LogRecord（formatter 输出 `[req=… sess=… turn=… run=…]`，未绑定为 `-`）；`tool_metrics` JSONL 行携带同四键 + `mapspec_revision`/`mapspec_fingerprint`（仅 MapSpec 突变工具有值，其余 null）。`bind_runtime_context` 为合并语义（嵌套绑定继承上游键），`asyncio.to_thread` 靠 `copy_context` 透传——THREAD 策略工具日志与 metrics 同 Task 同键。已知延期：Celery 跨进程不透传 ContextVar（当前 CELERY 策略回落线程内执行故已覆盖，真跨进程留待作业元数据传递）。

## Extension directory ruling (ADR-0216)

三个历史同名树已裁决（issue #1546）：`app/extensions_platform/` 是唯一权威
Python 扩展平台（discover→compatible→active/degraded/quarantined 生命周期 +
marketplace/sdk/worker）；`app/extensions/webgis-tools/index.mjs` 是部署面
的 Pi 桥 Node 扩展（main.py 以 extension_paths 装载，属 deployed extension
而非平台代码）；仓库根 `extensions/`（4 个 extdemo-* 示例 pack）已迁移至
`examples/extensions/`，经 `EXTENSIONS_DIRS` 显式选择加载。新示例一律放
`examples/extensions/`，不要在仓库根新建 `extensions/`。

## Yearbook & local cartography workbench (ADR-0340)

年鉴能力的产品面（REST + 前端 + 发布语义），服务层三件套在
`app/services/local_cartography/`：`templates.py`（三模板构造器：
choropleth/share/ranked → MapSpec 草稿，**确定性红线** = 同输入两次输出
逐字节相同；零方差/空值/极值以披露码返回而非假分级）、`qa.py`
（`yearbook_qa_report.v1`，原因码闭词表 `DISCLOSURE_CODES`，failure 阻断
发布 / warning 披露不阻断）、`batch.py` + `tasks.py`（durable job
`JobKind.yearbook_batch`，逐图产物 + `.owner` 侧车 + 批次索引清单）。
REST = `app/api/routes/local_yearbook.py`（8 端点，全部
`Depends(get_current_user)`；`app/main.py` 仅 +1 行挂载；scope 域规则
`"yearbook": ("gis:read","gis:write")`）。发布 = `YearbookPublication`
（迁移 `0119`，`(product_id, version)` 唯一 + `is_current` 指针 + snapshot
冻结；product = `yb-{job_id}`），审批复用 ADR-0338 的
`/atlas/jobs/{id}/approvals/*` 与 `qa_gates_ok`（8 门字段单一事实源直
import），发布端点**双门禁**（审批 published + 年鉴 QA 同源复核）；
回滚 = revert 新版本行（`rollback_of` 血缘，历史只增不减）。审批/事件
服务函数只读复用，`atlas_batch/**` 与 `atlas_approval` 模型零接触。
前端 `frontend/components/yearbook/**`（零新依赖，挂载于 map-studio-tab
一处 StudioSection；i18n ns=yearbook zh/en 同键集）；旅程 j73/j74。
边界：不做自定义色带编辑器 / 服务端 headless MapLibre / 跨组织共享。

## Python execution workbench v2 (ADR-0345 / ADR-0348)

Python 执行能力的产品面：把只有 Agent 工具形态的执行能力做成可视化工作
台，执行本体**只**转发 `app/services/python_exec/runner.py::
run_python_in_session`（沙箱/资源上限/路径围栏/产物登记全部既有实现，
`_sandbox_entry.py` 的隔离语义与 `python_tools.py` 工具契约零改动、不另建
第二沙箱）。REST = `app/api/routes/python_exec.py`（**10 端点**，全部
`require_owned_session`；scope 走既有 `sessions` 域规则 GET=session:read /
POST=session:write）。v2（ADR-0348）：同步模式保留且默认（POST 等终态
≤120s）；`?mode=async` 立即返回 run_id，进程内执行器
（`app/services/python_exec/executor.py`）按会话 FIFO 串行执行（排队帽 8；
不接 Celery——无 Redis eager 退化与会话锁 per-loop 语义不匹配）。取消
（cancel_event → 杀沙箱子进程树 → 回收 → 部分输出摘要入库）为真中断；
不可回收 typed `PYTHON_RUN_CANCEL_UNREAPED`，跨进程尽力而为 typed 披露。
运行事实 = `PythonExecRun`（迁移 **0121** 建表 + **0123** 加 `mode`/`state`/`result_data`/`result_images`/`lease_until`
与 `queued` 词表；代码只存 sha256 指纹不落原文；公开错误 runner 同源脱敏）。
`GET …/runs/{run_id}/state` 返回变量/第三方包摘要（**无对象本体**；
`collect_state` opt-in 沙箱内省，缺失包只以运行期 ModuleNotFoundError 为准）。
Notebook 导入导出（2 MiB / 200 单元帽；code→单元格、markdown/raw→说明块、
outputs 忽略提示）与整条流另存为工作流（AST 变量引用 → 依赖边；每步独立子进程不传递内存变量——含跨格变量引用时 preview 给 blocking 告警、save typed 422 `WORKFLOW_CROSS_CELL_VARIABLES` 拒绝（R4 F162）；会话属主 org 与目标项目 org 不同 → 409 `FLOW_TENANT_MISMATCH`（F196）；无跨格引用者经 DAG 校验 + save_workflow 落库后由 store 桥打开编辑器）均已落地。
产物经 `collect_and_register_outputs` 既有链登记（`ref:export/*` 短时下载 +
`producer_tool="execute_python"` 血缘 + FeatureCollection 会话 ref）。
前端 `frontend/components/python-workbench/**`（零新依赖：textarea +
既有 code-highlight CodeBlock 预览；挂载 context-panel 的 `python` rail
tab，全模式可见 append-only；i18n ns=pythonWorkbench zh/en 同键集）；
GeoJSON 产物「加入图层」复用 `useHudStore.addLayer`（引用式 FC source
`metadata.ref_id`），「用于制图」= 挂图层 + 打开 export_layout 制图面板，
表格产物诚实禁用；历史支持状态/时间过滤与只读重开；「另存为工作流步骤」
保留 v1 草稿。旅程 j78/j79（v1）+ j82/j83（v2）。
边界：不做协作编辑 / 交互式内核常驻 / 包安装接口；新端点零进入
PUBLIC_MUTATING_ALLOWLIST。
v3（ADR-0354，迁移 **0124**：staged_inputs / created_files /
modified_files 三投影列 + `python_exec_session_locks` 锁表）：
（1）输入与文件投影落库，异步 detail/outputs/历史与同步响应同一口径；
（2）异步 script_path 执行前指纹复核，不一致 typed
`PYTHON_RUN_FINGERPRINT_MISMATCH` 拒绝执行（inline 不漂移、指纹缺席
诚实放行）；（3）跨实例会话运行锁 = DB 租约行
（`app/services/python_exec/run_lock.py`；acquire 过期接管 / renew 条件
续约 / release 幂等；另一实例持锁 → 同步 409 `PYTHON_RUN_LOCK_BUSY` /
异步排队等待；看门狗续约失败 → 取消本进程任务 typed
`PYTHON_RUN_LOCK_LOST`（用户主动取消优先于该披露）；清理路径不得以异常取代
取消——dispatcher 挂起根因，且释放前先 rollback；排队等待期给 queued 行续
租约（防被持锁实例的清扫器误扫）；锁存储失联 → 同步 503 / 异步 typed 失败
`PYTHON_RUN_LOCK_UNAVAILABLE`）；单实例行为不变；（4）环境声明单元格（kind='env'）：只检查不
安装（importlib.metadata + packaging，服务进程检查 ≈ 沙箱可用性），缺失
/ 版本不符 → `PYTHON_ENV_UNSATISFIED` + 结构化清单并拒绝后续代码单元格，
声明不进沙箱、导出 .ipynb 与工作流排除 env 单元格（解析从严：超长行 /
URL 直链 / 超 16 行 typed 400 拒绝，不截断；marker 按当前解释器求值）；
（5）产物直接出版：
`POST /python/runs/{run_id}/publish` 转发既有出版链（fresh 会话先离线预演再
落最小 spec；已有 spec 不原地写——typed 422 引导制图面板；**出版范围恰为
所选产物**——spec 还有其他可投影层 → 422 `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`；
所选层源失效 → 422 不建任务；表格/图表诚实 422；license 由
作者经确认表单显式声明——与地图出版同一道门；会话内互斥防跨 ref 并发
错配；
血缘补边 `publication:{id}` inputs=导出 ref+geojson ref）；（6）同步取消
= 前端经 `GET /runs?status=running` 发现 run_id（响应头方案会破坏并发
409 契约，弃用；发现窗口内按钮禁用）；轮询恢复 = 在途清单 sessionStorage
双写，挂载合并恢复（记录自带 sessionId 兜底；只轮询不重提交；两条恢复
路径同一数据面；完成结果直接落会话缓存）。旅程 j91。新端点零进入
PUBLIC_MUTATING_ALLOWLIST。
v4（ADR-0358，迁移 **0127**：`env_lock` / `env_requirements` /
`replay_of_run_id` 三 nullable 列）：（1）**排队行续租（R3-2 修复）**：
每会话续租 task（宽限期 1/3 周期，`executor._ensure_lease_renewer` +
`runs.renew_queued_rows_lease_loop`），给仍在进程内 FIFO 队列未出队的行
条件续租——多实例下他实例清扫器不再误扫（两进程 spawn + 共享 SQLite 用例
钉住：存活 0 误扫、SIGKILL 后宽限期收敛 typed EXECUTOR_LOST）；队列空即
退出、enqueue 再启、取消不吞、进程退出即停；（2）**环境锁**：
`env_lock.py` 从运行行 `state.packages`（sys.modules 差集 + 版本）固化
`{generated_at, packages}`（`POST /runs/{run_id}/env-lock` 生成落库，detail
可查看/复制；内省缺席 typed 422 不伪造锁）；`POST /runs` 加
`verify_env_lock_run_id` 引用同会话持锁运行做只读校验（importlib.metadata
对照，缺失/版本不符逐项列出 → failed 行 `PYTHON_ENV_LOCK_MISMATCH`），
**不安装任何包**；（3）**运行对比**：`GET /runs/{a}/compare/{b}`（脚本
指纹相等且非空才 same、输入/产物增删、变量名/类型、包名/版本、耗时
delta；双会话域守卫）+ 前端并排视图（历史面板两次点选）；（4）**回放**：
`POST /runs/{run_id}/replay` 只读草稿（不建行不执行；script_path 读工作区
全文，inline 诚实缺席 → 前端本机草稿记忆带回并披露「取自本机」）；
`POST /runs` 加 `replay_of`（同会话校验，落 `replay_of_run_id`）——回放
横幅激活期间提交的运行回指来源；（5）**依赖图预览**：
`POST /python/workflow/preview`（`to_workflow.preview_flow_graph` 与另存
工作流同一 AST 推导，只读不落库）+ 原生 SVG 组件（键盘可达）；（6）**整页
刷新恢复**：`draft-store.ts` 未保存单元格草稿入 localStorage（按会话键控，
帽 30 格/256KB，可清除；会话未选中时恰一个会话有草稿才恢复并披露来源；
恢复横幅注明服务器历史仍是权威视图）；运行代码本机记忆（帽 50 FIFO）服务
回放。旅程 j95（对比→回放→刷新恢复）。v4 新端点零进入
PUBLIC_MUTATING_ALLOWLIST。
## Workflow notification channels (ADR-0361)

通知出站的渠道扩展（ADR-0361，基线 `5b4e8b45b`，迁移 **0129**）。适配层在
`app/services/workflow_runtime/notification_channels/`：每渠道两动作
（构造请求/判定响应）+ 注册表，零网络 IO——出站统一走既有
`http_post_signed`（`make_safe_session(allow_private=False)`，SSRF/egress
只消费不修改）。五渠道：webhook（ADR-0356 语义零变化——t=,v1= 签名头与
2xx 判定原样）、钉钉（`oapi.dingtalk.com` 白名单 + HMAC(key=secret,
msg=毫秒ts+\n+secret) urlencode 拼 query + markdown）、飞书
（`open.feishu.cn` 白名单 + HMAC(key=秒ts+\n+secret, msg=空串) 进 body +
text）、企业微信（`qyapi.weixin.qq.com` 白名单 + 无加签 + markdown）、
邮件摘要（标准库 smtplib + EmailMessage multipart/alternative，daily/weekly
正文窗口，SMTP env `GIS_SMTP_*` 未配置 typed CHANNEL_NOT_CONFIGURED；测试
进程内 SMTP 桩收信）。平台返回码判定成功/可重试/永久失败（permanent 集：
钉钉 310000/400xxx/430xxx、飞书 19022/19024/9499、企业微信 93000/93001/
45002；原因 `channel_permanent` + 平台原始码落 last_error）。IM 加签密钥
存 `channel_config.sign_key`（数据库明文——HMAC 不可逆推；视图一律掩码
`SEC****abcd`）。重试链行自愈 `requeue_expired_retry_deliveries`（retrying
∧ next_attempt_at 过期 ∧ 预算未耗尽 → 扣 self_heal_count 重入队；清扫任务
返回 dict 增 `healed_retry`）。订阅表 additive JSON 列 `channel_config` +
渠道词表 CheckConstraint 扩五渠道（SQLite batch_alter_table / PG ALTER）。
前端渠道选择器按渠道渲染字段 + 掩码配置回显；健康视图渠道徽标；零新增
端点（PUBLIC_MUTATING_ALLOWLIST 零新增）。
## Ramp editor & approval countersign (ADR-0346)

色带与分级编辑器 + 审批会签/委派的产品面（ADR-0346，基线 `314a441fa`，
迁移 **0122**）。分级/色带服务层两件套在 `app/services/cartography_ramp_editor/`：
`classify.py`（五法闭词表 quantiles/equal_interval/natural_breaks/std_dev/manual
——自动四法直接复用 `app/lib/cartography/classify.py::classify_values` 权威
实现零重写，manual = 服务端校验断点后采纳；k∈[2,16]，breaks=k+1≤17；空级/
越界/去重披露；确定性红线 = 同输入两次输出逐项相等）、`ramps.py`（目录 =
`COLOR_PALETTES`+`PALETTE_KINDS` 只读投影；自定义 `#rrggbb` 校验；可辨性
ΔE00 告警**不阻断**）。REST = `app/api/routes/ramp_editor.py`
（classify/validate/catalog/preview/templates 六端点，全部
`Depends(get_current_user)`，PUBLIC_MUTATING_ALLOWLIST 零新增；preview
**零突变** = 候选 MapSpec 只进既有 `compile_mapspec_to_svg_detailed` 编译链、
产物写 exports、不触会话存储；`app/main.py` 仅 +1 行挂载）。前端
`frontend/components/cartography/ramp-editor/**`（原生 SVG 色带条零新依赖；
断点 ↑↓ 键盘步进；i18n ns=rampEditor zh/en 同键集）——「应用写回」只写回
thematic-authoring-panel **草稿态**，MapSpec 落库仍走面板既有单笔提交链
（preview→commit CAS+undo），编辑器自身零直接提交；写回前经 WP2 校验。

审批会签/委派引擎 `app/services/workflow_runtime/approvals_countersign.py`
（跨域共享：domain ∈ atlas/workflow）：会签 = active 配置
（`approval_countersign_configs`，`(domain,target_id)` **部分唯一索引
WHERE status='active'**——cancelled 行留账不占位）是唯一事实源；approve =
记账式（每评审者一行 `(config_id,reviewer)` 唯一，重复 typed 409），达
`required_approvals` 才翻转 approved；publish 前置门禁 typed 409
（`atlas_approval_countersign_insufficient` / `workflow_template_countersign_insufficient`，
进度 n/N 披露）；单审批语义零变化（无 active 配置 = ADR-0338 原行为）。
委派 = 批准权**转移**（`approval_delegations`：理由必填 ≤2000、活跃唯一、
原评审者自批 409、被委派者批准计入会签 delegated_by 入账、撤回 =
active→withdrawn 行态翻转**行不删**——不扩 atlas_approval_events 闭词表
CHECK）。图集接线 = `approvals.py`（submit 加 `countersign_required`、
approve/publish/reject 会签分支）+ `atlas_jobs_v5.py` 3 端点（countersign
进度/委派/撤回）；工作流域 = `workflow_templates.py` 5 端点 + publish 门禁
钩子（≤5 行）。RBAC 零变化（复用 `approval_rbac.ensure_approval_role`）。
迁移 0122 = 4 新表 + atlas_approvals 加列（可空 = 存量不变），
`_MANAGED_WATERMARK` 0119→0122。旅程 j80/j81。
边界：不做协作实时编辑 / 服务端 headless MapLibre 预览 / 跨组织评审。

## StoryMap tour editor (ADR-0360)

导览创作闭环补全：`/story` 页新增**属主专用**的可视化导览编辑抽屉
（`frontend/components/story/tour-editor.tsx` + 纯函数草稿模型
`frontend/app/story/tour-draft.ts`，ADR-0357 遗留的「交互式编辑器留作
后续」在本波兑现）。可编辑：章节顺序/增删（按钮 + `Alt+↑/↓`，至少保留
一章）、标题/正文/时长提示、配图（http(s) ≤2048 + 预览）与替代文本
（≤512）、可见图层（`map.getStyle().layers` 多选 ≤32）、相机关键帧
（t 0–1 / zoom 0–18 / pitch 0–60 / bearing ±180 / 缓动；「当前视角设为
关键帧」读真实地图实例写入选中帧，无帧新建 t=0 落点帧；「跳到这一帧」
经既有 `fly_to` 命令通道预览）。只读：linked_widgets 数据（删章级联只
摘除失效 chapter_id 引用，数据保留）、audio_narrative（删章时该章解说词条
随章同删——章节是解说唯一锚点）、metadata、arc_role、keyframe.scene；全量 JSON 草稿使未知键（extra=allow）无损 round-trip。
保存走**既有** POST /storymap/sessions/{id}/spec（覆盖式、revision 单调
+1，零新增 mutating 端点）：前端先行校验（后端同上下限）→ POST → GET
回读**逐字段比对**（规范化剥 asset_revision/null、两侧同补契约默认），
不一致按保存失败处理；422 解析 pydantic 错误文本逐字段回显（兼容 legacy
detail 与统一信封 message），草稿保留可重试。撤销/重做为有界快照栈
（帽 50 ≥ 20 步）+ 脏标记 + beforeunload + 关抽屉丢弃确认；换章前未提交
文本折叠落栈；撤销跨结构操作的幽灵选中回退第一章。入口仅属主可见
（owner 令牌，或登录态且当前凭证成功读取到已保存资产——GET 与 POST 同挂
归属守卫，读取成功即属主实证，compile 兜底不产生证据）；匿名回放只读、
播放器行为零变化。后端唯一改动 = 收紧：`StoryChapter.image` 补 http(s)
model_validator（与作者面 `tour_spec._norm_image_url` 同门）；GET 面对存量
非法载荷（旧保存口落库的非 http(s) 配图）显式降级 typed 422
`story_asset_corrupt`（否则 response_model 重校验 500），不放宽、重新保存
即覆盖恢复；说明放注释防 OpenAPI description 契约面字节漂移。测试：后端 25 例
（回读一致/revision 单调/删章级联/越界 422 族/跨用户 404 族/深度与字节
预算/损坏恢复/未知键保真）+ 前端 vitest 69 例（草稿模型 41 + 编辑器
交互 24 + 入口门卫 4；含 review 清偿回归：换章折叠/关闭确认/幽灵选中/
compile 无实证无入口/audio 级联/码点估算）。旅程 j96（mock @smoke）：开编辑器 → 新增一站 →
当前视角设为关键帧 → 上移一章 → 保存 → 刷新回读一致；registry 恰 +1 行；
j4/j94 原样通过。

## Public API batch-2 closeout (ADR-0357)

#2478 第二批公开 API 能力的契约与护栏收口。工具面：`geodesy_overlay`
（测地/晨昏纯几何覆加，categories=analysis）与 `storymap_author`
（StoryMap 受控导览编制，categories=export）补登记；strict-tool-manifest
重生成 683→686（`fetch_external_json`/`storymap_author` strict-clean、
`geodesy_overlay` 如实 bare 桶）；三工具说明预算与注册契约由
`test_tool_description_guardrail` 钉住（tier-2 ≤640 等，canonical 三查询
tier-2 占用与 #2478 合并前逐位一致）。取数边界（ADR-0357 WP2）：
`fetch_external_json` 收敛为「https + 取数白名单门 + SSRF 全门」——
白名单唯一事实源 = kernel `public_data_hosts()`（`app/core/ssrf_http.py`
内置 23 主机 ∪ `DATA_FABRIC_PUBLIC_HOSTS` env 扩展）；重定向不再无条件
跟随（`tracked_provider_get` opt-in `redirect_gate`：逐跳过同一道门、
跳数帽 5、typed `RedirectBlocked`/`RedirectLoop`）；传输层 `max_bytes`
字节帽（Content-Length 预检 + 有界读，typed `PayloadTooLarge`）——
既有消费方缺省参数零变化。StoryMap 受控导览读取接口
（`GET /storymap/sessions/{id}/spec`）补 `session:read` scope 标注
（`allow_anonymous_owner` 保留匿名回放）+ 14 例 API 级测试（归属 404
统一面 / corrupt 422 / 站点夹取）。注入文本空格根因 = weasyprint SVG
文本逐字符成框 + `draw_first_line` 跳过纯空白框（空格字形从不进 PDF，
pypdf 只能按字体面相关的宽度表推断间隙）——图集注入文本统一
JP/KR-first 字体族常量（`page_compiler._HEADER_TEXT_FONT_FAMILY`），
双 fontconfig 环境提取保真（页号既有 SC-first 路径不动）。另修复
#2478 存量缺陷：recharts v3 的 `activeTooltipIndex` 是字符串
（`TooltipIndex = string | null`），`chart-core.extractHoveredPoint`
只认 number → 剖面 hover↔地图光标联动在真实 v3 下静默失效——接受
number/数字字符串后恢复（j94 真浏览器实证）。工具面跨用户隔离矩阵
（`tests/security/test_tool_session_isolation_matrix.py`）钉住 dispatch
可信 session_id 覆盖语义 + fetch 工作区收容。测试增量：后端 58
（取数边界 27 / 导览 14 / 护栏 7 / 隔离矩阵 5 / 页题 5）、前端 vitest
17（剖面链 7 / 图例 4 / 导览读取 5 / v3 索引回归 1）；旅程 j94 三段
冒烟（导览逐站+配图+规格可读回 / 剖面悬停联动 / 图例点击过滤），
registry 追加 1 行。边界：默认取数白名单不扩大（扩面=运维配置）、
不做交互式导览编辑器、不改 index.mjs 注册逻辑、无新前端依赖、
PUBLIC_MUTATING_ALLOWLIST 零新增。

## QA25 product channel user-wins & generated files delivery closure (ADR-0364 / ADR-0365)

本波（2026-12-30 A 线）两组六项平台闭合。**组 A/B/C（ADR-0364）**：
#2570 产品通道 user-wins 四条产品决策落地——数据语义 × 主表达兼容矩阵
（categorical 禁密度主表达，模板选择 typed 硬排除）、recipe 密度能力
opt-in（`kde_density`/`hotspot` 须 query 显式密度语义，跳过落
`plan.skipped_capabilities` + 迁移 0133 持久审计）、平台构图热图不再固化
visual_heatmap user pin、设计方案候选浮层 finalize 自闭合 +
`webgis_map_design_select action="dismiss"` 关闭通路、param_slider 进
E-7 保留白名单（case12 components=0 缺口修复）；#2569 帧渲染闭环——
`hudOwnedRefs` 可用性过滤（活帧零数据根因）、resolved 事实实测化
（物化差集 typed `materialization_incomplete`，r27/r4 漂移根因）、
settledClean 数据代际比较、已活帧激活 `requestReconcile` 收敛、快照
捕获失败 typed 记账；横断 spec→style——runtime 逐层失败账本 +
observation `materialization` 对账块（typed 缺层原因）、rerun 参数名
× 工具 schema 交叉校验（typed 422 + 有效参数名清单；实测纠正：真实
契约名是 `eps`/`min_samples`，QA 文档「eps_m/min_pts 铁律」与代码相反）。
**组 D/E/F（ADR-0365）**：9 权威覆盖矩阵落 ops 文档；atlas manifest
（点号 stem）成员行投影全链契约测试；temporal 截断显式探针
（精确计数 > 50，撤 `len>=50` 假阳性）；超 64MiB 证据 None 不升格；
票据 409 typed + 面板一键重铸（过期保持 404 fail-closed——#2311/J3
安全姿态）；uvicorn access log sig 脱敏契约测试；svg/html 恒 attachment
+ 兑换头三件套；损坏字节 parse=failed typed；二进制地理格式 typed 仅
下载；Agent `check_download_eligibility`（refs-only，保留语义披露）。
迁移 0133（append-only 审计表，SQLite 水位上抬）；旅程 j97–j99 /
j103–j105（registry 锚点行插入）。测试增量：后端定向 60+（语义矩阵/
集群抑制 e2e/pin 守卫/密度 opt-in/浮层闭合/组件存活/plan_graph/物化
对账/票据重铸/sig 脱敏/工具资格/闭包 14 例）+ 前端 30+（帧链/证据对账/
runtime 账本/popup 交互/面板重铸/滑块 422）；generated-files 全量
73 passed 零回归；ADR 编号 12 passed。边界：语义信号只认显式措辞与
typed 块；store.py（temporal）不改；零新 HTTP 端点；零新依赖；过期票
不引入 410（安全姿态不变）。
