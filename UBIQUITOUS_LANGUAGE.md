# Ubiquitous Language

Domain terminology for the WebGIS AI agent's cartographic evaluation loop, extracted from the
#653–#657 fail-closed evaluation work (see ADR-0061~0064, `CONTEXT.md`). This file is the
opinionated glossary; where it disagrees with older docs, this file wins.

## MapSpec lifecycle

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **MapSpec** | The declarative, content-fingerprintable specification of the intended map (sources, layers, paint, intent). | spec JSON, style, map config |
| **MapSpec generation** | One revision lineage of a session's MapSpec; a verdict or observation belongs to exactly one generation. | revision (weaker: a generation may span several revisions), turn |
| **MapSpec fingerprint** | The content hash identifying a MapSpec generation; the join key between intent, observation, and verdict. | hash, style hash |
| **Superseded** | The state of a verdict/observation whose generation a newer intent has replaced; it must never be acted on. | stale, outdated |
| **RenderWork envelope** | The versioned execution envelope (`render_work.v1`) projected from a MapSpec generation + session facts; carries refs/IDs/revisions only — never payloads, never a second spec. | work order, render job spec |
| **Work fingerprint** | Deterministic sha256 of a RenderWork envelope's semantic fields; same inputs ⇒ same fingerprint, making idempotent replay detectable. | work hash |
| **Data dependency** | One source's data identity in the envelope: source_id + kind + content revision + descriptor/data fingerprint (+ ref carrier). The join key the apply ACK reconciles against. | source ref (weaker: no revision) |
| **Apply ACK (v1)** | Structured per-layer/component/source result of applying one desired generation, bound to a mapspec revision (and, when a same-generation envelope exists, to a work fingerprint + style epoch). Evidence of execution, never an oracle of visual quality. | render result (weaker: no per-layer attribution) |
| **MapSpec lifecycle review** | The desired-state review embedded in a mutation tool's `content` (`stage: desired_state`). | mutation review, compile review |

## Validity ladder

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Validity ladder** | The ordered rungs a MapSpec can prove: `NOT_EVALUATED` → `MUTATION_REJECTED` → `MUTATION_ACCEPTED` → `SEMANTIC_VALID` (ceiling). #694：对齐 `app/lib/runtime/evidence.py` 的实际枚举（旧 SYNTACTIC/SCHEMA/CARTO_SPEC 三级不存在于任何代码）。 | validation stages, levels |
| **L5** | The goal-satisfaction rung above the ladder: a revision-checked three-state projection of the persisted goal report when present, otherwise the bounded visual fallback; absent or stale evidence is `not_evaluated` and never inherits L4/cartographic pass. | visual validation, automatic L4 inheritance |

## Evaluation & evidence

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Observed Map** | The live frontend `_cartographic_observation` of what is actually rendered for a generation; the only production runtime oracle. | runtime state, live map, ACK |
| **Headless runtime** | The Playwright `webgis_runtime_validate` canvas check; record-only evidence, can never pass the map or override the Observed Map. | headless validation, runtime validator (as oracle) |
| **CartographicQuality** | The production fail-closed gate: the Observed Map for the current generation converged with intent. | the 5-float AND, overall score, eval score |
| **Cartography Verdict** | The bounded three-value projection of the current-generation review: `pass` \| `fail` \| `not_evaluated` (`passed_with_warnings` maps to `pass`). | verdict block, harness badge, gate flag |
| **not_evaluated** | The honest state when required evidence is missing, stale, or unverifiable; never counts as pass. | unknown, skipped, N/A |
| **Fail-closed** | The policy that missing evidence fails safe: `not_evaluated`, `overall_passed: False`, no exemption. | strict mode, deny-by-default |
| **overall_passed** | The gate flag on the stored review meaning CartographicQuality only; deliberately absent from the inject. | passed, success flag |
| **EvaluationEvidence** | The harness-collected record (checks, repair attempts, counters) a verdict is rendered from. Carried by the named `ToolCallEvidence` / `CartographicReviewEvidence` dataclasses and their `ToolCallEvidenceDict` / `CartographicCheck` / `CartographicResultEvidence` TypedDict projections (`app/lib/harness/evidence.py`) — #1550 removed the anonymous dict carrier this alias used to name. | evidence dict, harness dump |
| **Evaluation evidence projection（评估证据）** | The bounded read model of already persisted evaluation facts exposed by the eval-evidence API/board: ladder rows, missing reasons, product cap state, and per-check visual results. It recomputes nothing. | re-evaluation endpoint, raw evidence dump |
| **Evidence ladder（证据阶梯）** | The five-row L1–L5 view of execution validity, map-state validity, structural validity, cartographic quality, and goal satisfaction, each in `pass` / `fail` / `not_evaluated`. | score ladder, maturity model |
| **Rule-based visual review（规则型视觉评审）** | The deterministic five-check visual evidence slice sourced as `rule_visual_judge`; it can lift the eval-suite 80% cap only when every check is determinate. It is not a model review and not a pixel-aesthetic oracle. | visual judge, heuristic visual score |


## Data access pagination & source health (ADR-0352)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **截断披露（truncation disclosure）** | The cursor-endpoint-level honest disclosure when an adapter reports continuation but cannot produce a cursor: `has_more=False, truncated=True, truncation_reason` — the client learns data remains but this endpoint cannot page further. Distinct from the adapter-level `truncated == has_more` rule (ADR-0343). | silent truncation, has_more downgrade, cursor missing |
| **cursor_unavailable** | The first machine-readable `truncation_reason` code: the source cannot emit keyset/link cursors on a cursor-paged query; the endpoint downgrades instead of fabricating a cursor. | no cursor, keyset unsupported |
| **公开数据源健康（public source health）** | The read-only observation of map-API provider facts (consecutive failures, backoff/circuit state, last success/failure timestamps) projected by `GET /public-source-status`; observation only — never a probe, cache clear, or backoff reset. | provider status dashboard, health probe |
| **部分元数据（partial metadata）** | The honest PMTiles descriptor state when the metadata section is unreadable (`metadata_status="partial"` + `metadata_missing[]` + `metadata_note` reason code, e.g. zstd codec unavailable); missing fields are disclosed, never fabricated. | degraded metadata, metadata fallback |

## Cartographic standards layer (ADR-0200)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **CartographicRule** | A declarative cartographic obligation (bounded kind/severity vocabularies, `applies_when` on purpose x audience x medium x data-semantics); it measures nothing itself — its kind delegates to one engine. | hard-coded check, validator function |
| **RuleGraph** | The validated rule set: deterministic topological order, fail-closed on cycles/unknown references, RULE_CONFLICT dual disclosure. | priority list, pipeline |
| **StandardsPack** | A versioned, frozen, content-addressed set of rules registered in the fail-closed registry; new obligations ship as a new version. | ruleset (unversioned), config |
| **Standards profile** | The resolved purpose x audience x medium (plus strictness): explicit profiles are strict; inferred profiles cap errors to warning so legacy maps never gain blocking failures. | user settings |
| **StandardsQAReport** | The bounded projection listing obligations (`satisfied`/`violated`/`not_evaluated`/`not_applicable`) and violations with rule ids + evidence refs; consumed ALONGSIDE the CartographyReport, never instead of it. | second verdict, map score |
| **fix_hint route** | Where a violation's safe fix goes: `quality_loop` (AUTO_SAFE operations), `component_autofill`, or `advisory`; the QA layer itself never mutates. | auto-fix, direct patch |

## Delivery channels

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Inject** | The automatic next-turn user-message attachment of the Cartography Verdict; requires a fingerprint match with the current generation. | push, auto-inject, prompt injection |
| **Pull** | The agent explicitly querying `webgis_cartography_status`, which returns the full stored review (including pass details). | status query, fetch |
| **Same-turn content** | The mutation tool's `content`, which carries the MapSpec lifecycle review — never the harness Cartography Verdict. | tool result, payload |
| **No-activity** | A session with no cartographic work (`no_session_harness` / `no_mapspec_mutation`); injects nothing. | idle, quiet |

## Quality loop

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Quality loop** | The evaluate → AUTO_SAFE repair → re-evaluate cycle around the cartographic gate. | repair loop, self-heal |
| **AUTO_SAFE repair** | The bounded automatic repair class the loop may attempt without user confirmation. | auto-fix, remediation |

## Test lanes

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Self-skip** | A test's own guard that skips when its services/flags are absent; never masks "unreachable" as "passed". | conditional skip, auto-skip |
| **Real-services lane** | The CI smoke subset (PostGIS + Redis + real Celery worker) armed only by explicit `REAL_SERVICES=1`. | smoke tests, integration lane |
| **Perf lane** | The isolated `pytest -m perf` baseline run; unfiltered full-suite runs self-skip perf items. | benchmarks, perf harness |

## Multiscale scene (ADR-0199)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Scene mode** | The presentation-tier decision `2d` / `2.5d` / `3d` carried by MapSpec `scene.mode` (v1.4). `2.5d` = terrain/hillshade rendering with no feature extrusion; `3d` = feature extrusion (fill-extrusion height channel), terrain optional. | is3D (that is the transient interaction toggle, not desired state), dimension |
| **SceneIntent / SceneDecision** | The deterministic planner pair (`app/lib/cartography/scene_planning.py`): verified-evidence inputs → mode/extrusion/terrain/camera/exaggeration decision. Fail-closed: no height evidence → no extrusion; no elevation evidence → no terrain. | scene config (that is the projected MapSpec payload) |
| **Extrusion evidence** | The verified height provenance for an extruded layer: either the typed `layer.extrusion` contract (with optional `elevation_ref`) or a numeric feature `height` field. Auto-extrusion without evidence is forbidden; the renderer discloses `scene_extrusion_no_height_evidence` instead. | default height (the old fabricated `coalesce(height, 20)` path — deleted) |
| **Terrain tile** | A terrarium-encoded PNG (`elev = R*256 + G + B/256 − 32768`) served from a session DEM ref via `/layers/data/{ref}/terrain-tiles/…`. Fail-closed: multi-band or CRS-less refs are rejected (422), nodata is transparent — never 0-elevation. | DEM tile (loose), elevation image |
| **Scene degradation** | The deterministic downgrade chain `3d → 2.5d → 2d` (`scene_degradation.py`) with per-hop structured disclosure (`SCENE_*` codes + info-loss statement). 2d is terminal. | fallback (reserved for the renderer MapLibre fallback), silent downgrade |
| **Scene quality gate** | The deterministic, closed-vocabulary finding gate (`scene_quality.py`), blocking/warning/info; VLM's 5-axis contract (ADR-0185) is untouched — this gate judges only what is deterministically decidable. | visual check, VLM verdict |

## Lakehouse (V6)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **DataObject** | A durable, immutable lakehouse data object whose id is the sha256 of its canonical manifest (content-addressed, no opt-in). Kinds: `vector_parquet`, `cog_raster`, `zarr_cube`. | file, dataset (weaker), blob |
| **DataObject manifest** | The deterministic canonical JSON record (kind, owner_scope, content_blobs, payload, input_fingerprint, environment_fingerprint); no wall-clock — same inputs+params ⇒ same id. | metadata, descriptor |
| **Logical alias** | A readable pointer (session alias / Artifact name) to a DataObject revision; carries no content and never changes identity. | handle (vague) |
| **content root** | The sha256 over the sorted (path, digest, size) blob list of an object — the merkle identity of its bytes. | checksum (weaker) |
| **Owner scope** | Exactly one of `session_id`/`project_id` participating in identity and enforced on every use; byte blobs may dedupe across owners, judgments never do. | tenant (reserved for cross-tenant isolation) |
| **Row-group bbox map** | Per-row-group bboxes computed from real geometry at GeoParquet write time (`webgis:row_groups` schema metadata); the pruning evidence for window scans. | spatial index |
| **Cube revision** | An immutable cube state identified by a manifest; produced either by publication or a hardlink copy-on-write fork (the source store stays byte-identical). | version (weaker), snapshot (reserved) |
| **Lazy materialization** | ref-only until a bounded window/chunk read; proven structurally (row-group prune counts, chunk-touch counts), never by wall-clock alone. | streaming |

## Offline / Air-gapped Deployment (ADR-0202)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Deployment profile** | The single startup switch (`DEPLOYMENT_PROFILE=cloud\|air_gapped`) selecting the network posture; `air_gapped` forces egress allowlist and validates the LLM endpoint at startup. | offline mode (vague), sovereign mode |
| **Egress guard** | The runtime deny-by-default host allowlist (`app/core/egress.py`) wired at the aiohttp/httpx/requests seams; private/loopback targets allowed by default, cloud-metadata endpoints never. | firewall (wrong layer), network kill switch |
| **AirGappedEgressError** | The typed egress denial carrying host/reason/dependency_id; consumers must surface it as capability-unavailable, not as a connection accident. | connection error, timeout |
| **Network dependency** | One registered outbound-dependency class in the machine-readable catalog (endpoint, call sites, offline alternative, guard coverage). | integration (vague), external service |
| **Guard coverage** | Whether a dependency's connections actually pass the runtime guard; third-party/browser-side dials are `false` and must be stated, never implied covered. | protected, blocked |
| **Operator-supplied asset** | An offline deployment asset (model weights, fonts, tiles, geodata) the repo registers but never bundles; manifest status is honest presence or `operator_supplied`. | bundled asset |

## GIS Skill / Procedure Library (ADR-0182)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **GIS Skill** | A versioned, machine-validated contract for a reusable **domain procedure** (e.g. `point_distribution_analysis`) — ordered steps, decision points, statistical/geographic/temporal semantics, quality obligations, fallbacks, completion evidence. Lives in `app/services/gis_harness/skills/library/`. | prompt skill, agent skill, tool |
| **Chat prompt skill (legacy)** | The `.md`/`.py` assets under `app/skills/` injected into chat prompts or loaded as executable tools. NOT a GIS Skill; unstructured, unversioned. | skill (ambiguous), runtime skill |
| **Developer skill** | An agent-workflow SKILL.md (tdd, review, gstack) under `.agents/skills/`. Coding-process knowledge, never consumed by the product runtime. | skill |
| **SkillCard** | The bounded first-layer projection of a GIS Skill (id/description/when_to_use/requirements) shown before selection; the full procedure is read on demand. | full skill dump (forbidden) |
| **SkillResolver** | The deterministic-first selector over GIS Skills (ranked + confidence + reasons + rejected-with-fallback + clarification). Zero LLM. | recommender, LLM picker |
| **SkillComposition** | An explicit, acyclic, bounded-depth (≤4) ordering of GIS Skills across job phases (analysis → cartography → delivery). Distinct from **CompositeRecipe**, which composes cartographic layers within a plan. | recipe composite |
| **Procedure replay** | Deterministic verification that a selected skill's required steps and obligations are covered by plan/evidence projections (covered / missing / skipped_declared / unknown). | LLM "looks fine" check |

## Relationships

- A **GIS Skill** *references* capabilities (ids validated against `CapabilityRegistry`), recipes (`RecipeRegistry`), ontology tasks (`gis_ontology`), and data roles (`workflow_schema.DATA_ROLES`) — it never duplicates their vocabularies.
- A **GIS Skill** sits between the **user goal** and capability/execution planning: `Goal → Skill procedure → capability requirements → tools`; it is not a second planner and not an agent loop.
- **Recipe** owns cartographic method choice; **Template** owns visual composition; **MapSpec** owns the desired map state; the **GIS Skill** owns the whole-job procedure and its obligations.

## Relationships

- A **Cartography Verdict** belongs to exactly one **MapSpec generation**, joined by **MapSpec fingerprint**.
- A **generation** has at most one current **Cartography Verdict**; a newer intent **supersedes** it.
- **CartographicQuality** produces the stored review; the **Cartography Verdict** is its bounded projection; **overall_passed** stays on the review and never enters the **inject**.
- The **Observed Map** is the only runtime oracle for **CartographicQuality**; the **headless runtime** is record-only.
- **Inject** and **pull** read the same stored review; **same-turn content** never carries it.

## Example dialogue

> **Dev:** "The layer upsert compiled fine and the tool returned success — can I tell the user the map is correct?"
> **Domain expert:** "No. Tool success is not the **Cartography Verdict**. The mutation's **same-turn content** only carries the **MapSpec lifecycle review** — desired state. Wait for the next-turn **inject** or **pull** `webgis_cartography_status`."
> **Dev:** "The headless validator passed, though. Doesn't that prove the runtime?"
> **Domain expert:** "The **headless runtime** is record-only. Production pass requires the **Observed Map** for the current **generation** — same **fingerprint**. Without it the verdict is **not_evaluated**, which is **fail-closed**: `overall_passed` stays false."
> **Dev:** "And if the verdict block never shows up in the next turn?"
> **Domain expert:** "Then there was **no-activity**, the generation was **superseded**, or the fingerprint didn't match. Since #657, silence is never pass — a passing current generation injects a tiny `pass` token."

## Map Review (ADR-0203)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Map Review（空间审查/会签）** | The governance workflow over MapSpec changes: ReviewProposal → anchored comments → ReviewDecision → governed merge via the existing mutation transaction. A **governance** review — not the lifecycle review, not the harness review. | bare "review", code review |
| **ReviewProposal** | A bounded set of MapSpec mutation intents (the 14-body union) against a `base_revision`, authored by a user or an agent, moving through draft/submitted/changes_requested/approved/rejected/merged/superseded/withdrawn. | PR, change request |
| **AnchoredComment** | A review comment bound to a map structure (layer/component/feature) or evidence surface (claim/artifact); anchors evaluate to ok/stale/unverified — unresolvable is **unverified, never stale**. | inline comment |
| **ReviewDecision** | Append-only approve/request_changes/reject record with `base_revision_at_decision`; approvals expire when the proposal rebases. | vote |
| **Approval policy** | The fail-closed v1 policy: agent decisions never accepted; agent-authored proposals need a distinct human approval; high-risk needs a distinct editor+ reviewer; anonymous sessions cannot approve high-risk. | role-based access |
| **MergeEvidence** | Structured merge record (checkpoint id, applied steps with revisions, rollback/interleave flags, policy snapshot); has no chain-of-thought fields by contract. | merge log |

## Flagged ambiguities

- **"review"** was used for both the **MapSpec lifecycle review** (`stage: desired_state`, in mutation
  `content`) and the harness's stored `_cartographic_review` (`stage: actual_runtime`). These are
  distinct objects; say "lifecycle review" vs "harness review" when context doesn't disambiguate.
- **"pass"** was used for the verdict token, raw status `passed`/`passed_with_warnings`, and the
  `overall_passed` gate flag. Canonical: the **Cartography Verdict** token is `pass`;
  `overall_passed` is the gate flag and never enters the inject (#657).
- **"skill"** meant three different things: chat prompt skills (`app/skills/`), executable skill
  scripts (`app/skills/*.py`), and developer skills (`.agents/skills/`). Canonical (ADR-0182): the
  structured domain procedure is the **GIS Skill**; say "prompt skill" or "developer skill" for the
  other two; never use bare "skill" when context could span them.
- **"runtime"** was used for both the **headless runtime** (Playwright, record-only) and the live
  **Observed Map** runtime. Only the latter is the production oracle (ADR-0061).
- **"silence"** (no inject) used to be ambiguous between pass / no-activity / superseded; after
  #657 it means only **no-activity** or **superseded** — never pass.
- **"skip"** is overloaded between injection policy (verdict skipped) and pytest **self-skip**;
  both are deliberate non-events, but one is a delivery decision and the other a test-lane guard.
- **Map Review vs lifecycle review vs harness review**: three different "review"s. Say **Map Review**（审查/会签）for the governance workflow (ADR-0203), **lifecycle review** for the desired-state stage, **harness review** for the stored evaluation.

## Extension trees (ADR-0216)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Extension Platform** | The Python extension runtime at `app/extensions_platform/` (discover → compatible → active/degraded/quarantined lifecycle; marketplace, sdk, worker). The single authoritative platform directory. | extension system (vague), app/extensions (that is deployed packs) |
| **Pi Bridge Extension** | The Node ESM entry `app/extensions/webgis-tools/index.mjs` handed to the Pi spawn (`extension_paths=[...]`); registers the Pi Native Surface. Lives under `app/extensions/` because it is a *deployed* extension, not platform code. | webgis-tools (the pack dir name only) |
| **Example Pack** | Sample extension packs at `examples/extensions/extdemo-*` (living docs; certification/model-provider fixtures). Loaded opt-in via `EXTENSIONS_DIRS`. | root `extensions/` (removed 2026-09), demo pack |
| **Extension Pack** | A user-authored pack directory (`manifest.json` + entry module) installable through the platform; see Extension pack certification below. | plugin (uncontrolled word) |

## Extension pack certification (ADR-0201)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Pack Capability Certification** | The six-stage per-capability pipeline (supply_chain → schema → implementation → tests → runtime_probe → lifecycle) that decides whether an extension pack's tools/algorithms/skills are certifiable. | certify (the CLI verb), extension certification (the older pack-level suite) |
| **Certification Report** | The deterministic, fingerprint-bound `.certification.json` inside a pack; byte-identical across re-runs on unchanged content. | cert log, scan output |
| **Certification Gate** | The opt-in activation precheck (`HostPolicy.require_certified`): a pack may not LOAD without a valid report for its current fingerprint; builtin packs are exempt. | signature check (that is `signature.json`'s job) |
| **Runtime Probe** | A manifest-declared invocation executed through the real registered (permission-wrapped) callable during certification: result assertion + deterministic replay + latency/result-size verdicts. | smoke test (reserved for `smoke_cases`), unit test |
| **Certification Stale** | The state of a report whose bound fingerprint no longer matches the pack contents; the gate refuses activation and re-certification is required. | outdated report, expired |
| **Orphan Projection** | A namespaced registry entry of a pack that survives its own deactivation; certification fails on it (upgrade/uninstall oracle). | leaked tool, zombie entry |
| **Evidence Mode / Strict Mode** | The gate's two trust postures: evidence accepts unsigned reports loudly (dev); strict requires an HMAC from the operator certification key (production, fail closed). | signed mode |

## Durable Project Runtime (ADR-0226)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Project Runtime Snapshot** | The project-scoped, explicitly-frozen manifest (ids/fingerprints/durable pointers + one bounded spec doc) from which a verified new session runtime can be constructed. Not a session dump. | project export, session backup |
| **Freeze** | The explicit act of creating a runtime snapshot (explicit_save / named_checkpoint / publish); never automatic per-turn. | autosave, checkpoint (ambiguous with MapSpec checkpoint) |
| **Durable promotion** | Materializing a live session ref into the content-addressed BlobStore under quota/budget gates, recorded as a pointer in the manifest. | persistence (vague), upload |
| **Source rebind** | The guarded transaction rewriting frozen MapSpec source refs to new-session ref ids; only ref values may change, everything else is a drift that aborts. | ref migration, silent swap |
| **Verify-first resume** | The protocol ResumeRequest → ValidationReport → RecoveryPlan → NewSessionBinding → ResumeReceipt; nothing is written before validation, stale never silently becomes current. | session restore, rehydrate (ambiguous with SSE resume) |
| **Resume finding states** | ready / ready_with_stale_inputs / requires_recompute / missing_artifact / capability_unavailable / permission_changed / dataset_version_changed / unsupported_schema / blocked. | degraded (too vague), partial success |
| **Invalidated on resume** | Render observations, visual evidence, working-context caches, in-flight jobs — old-generation evidence is never restored as current. | carried over, kept |

## Workflow Orchestration (ADR-0317)

> Later increments: ADR-0324 (run compare, workflow templates, conditional revision save) and ADR-0331 (workflow schedules, webhook triggers).

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Session compilation (会话编译)** | Deterministic projection of a session's *successful* tool-call trace (turn journal `tool_succeeded` facts; args paired from assistant `tool_calls` by `causal_id`) into a persisted `Workflow` draft (version 1) with workflow_runtime estimate/validation attached. Compilation is planning, never execution. | trace replay, recording (implures execution), auto-save |
| **Workflow editor (工作流编辑器)** | The zero-dependency DAG canvas (`WorkflowEditorPanel`) over a persisted recipe: edit parameters, remove steps (edges cascade), wire ref-flow edges port-to-port, save (publishes a new immutable revision via the existing update path), run (existing WorkflowRun route, run-inspector embedded). Not a second scheduler. | pipeline builder, flow designer |
| **Workflow draft** | A compiled workflow marked `metadata.compilation.draft=true`; it becomes executable only after the user saves/runs it through the normal confirmed paths. Repeated compilation of the same session yields the same step fingerprint (idempotent, timestamp-free). | auto workflow, unpublished version (vague) |
| **Run compare (运行对比)** | The step-level diff between two `WorkflowRun`s of the same workflow (`diff_runs` in `workflow_runtime/compare.py`; `GET /projects/{pid}/workflows/{wid}/runs/compare`): added/removed/reordered steps, per-step status/duration (integer ms)/artifact-fingerprint/params/bindings changes, honest `unavailable` disclosure, deterministic summary. Distinct from the legacy provenance-surface `POST /runs/compare`. | run diff (vague), A/B test |
| **Workflow template (工作流模板)** | A sentinel row in the existing `workflows` table (`created_from_session="workflow-template"`, zero migration) capturing a named-parameter recipe; `ref:` cursors preserved verbatim and recorded as `ref_bindings`. Instantiation copies the graph byte-for-byte into a fresh version-1 draft, so the graph fingerprint — and every step fingerprint — matches the template. | template asset, blueprint table |

| **Schedule slot (调度槽位)** | The claimed due occurrence of a `WorkflowSchedule` (naive-UTC ISO instant captured at tick claim time). `(schedule_id, slot)` is unique in `workflow_schedule_runs` and doubles as the durable-dispatch idempotency key (`wf-schedule:{schedule_id}:{slot}`) — a duplicate delivery can never create a second run (ADR-0334). | trigger time, occurrence |
| **Execution history (执行历史)** | The per-trigger ledger row in `workflow_schedule_runs` (slot, run_id, status pending/triggered/failed, error_code), written at claim and finalized after the run is created; exposed as the 历史 tab in the schedule panel. `skipped` is reserved vocabulary for misfire-skip disclosure. | schedule log, run history |
| **Key rotation (密钥轮换)** | In-place webhook hook secret rotation: a new plaintext secret is returned once, the previous digest moves to a grace field accepted until `grace_until` (default 10 min), and the rotation is recorded as a `rotated` delivery row. Distinct from the pre-ADR-0334 delete-and-recreate path. | secret rollover, credential rotation |
| **Resume (续跑)** | Re-executing a failed `WorkflowRun` from a specific node (`POST /runs/{id}/resume` with `from_node`): that node and its descendants invalidate and re-execute; upstream completed steps are reused under the engine's fingerprint gates (input-drift refusal, capability re-resolution invalidation, artifact reconstruction). Produces a new run recording `parent_run_id`/`resume_from_node`; a second resume of the same (parent, from_node) returns the existing non-failed child (idempotent). Distinct from replay (full re-execution). | failure recovery, continue-from-node |
| **Diff rerun (差异重跑)** | Generating a rerun plan from RunCompare: selected `step_changes` re-execute with the peer run's manifest parameters (`arg_overrides`), affected set = selected steps ∪ descendants, upstream reused by fingerprint. Requires both runs of the same workflow and selected steps actually present in the diff; peer params must exist (honest 422 otherwise). | parameterized rerun, compare-driven rerun || **Workflow schedule (工作流调度)** | A `workflow_schedules` row declaring *when* a workflow runs: cron expression or fixed interval + IANA timezone + misfire policy (`skip` discards missed occurrences, `run_once` catches up exactly once). Claimed by one tick pathway (`SELECT … FOR UPDATE SKIP LOCKED`), which creates the run through the same engine entry as POST run — not a second scheduler. | cron job, timer (vague) |
| **Webhook hook (Webhook 钩子)** | The programmatic trigger for a workflow: token+secret stored as SHA-256 digests only (plaintext shown once at creation); `POST /api/v1/hooks/workflows/{token}` is unauthenticated — the signature IS the credential (HMAC-SHA256 keyed by the secret digest, ±300s window); the unique delivery-id ledger is the replay defense (duplicate id → 409). | callback URL (vague), API key |
| **Conditional revision save (条件修订保存)** | The editor save path `POST /projects/{pid}/workflows/{wid}/revisions` carrying `base_revision`; a stale base returns `409 WORKFLOW_REVISION_CONFLICT` and the UI prompts「有更新版本」. The legacy unconditional PUT remains for compatibility; immutable revisions stay the hard guarantee. | optimistic lock (backend is check-then-publish), force overwrite |

## Representation Binding (ADR-0219)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Representation Binding** | The one-way semantic bridge between the RequirementDocument representation faces and MapSpec mutations: a *verb* (proposal → existing mutation transaction → receipt), never a mirrored state table. | requirement sync, dual-write, map-preference mirror |
| **Semantic Projection (C4)** | Projecting a *server-committed* user MapSpec mutation receipt (origin=user, taxonomy requirement-significant) into RequirementDocument patches (actor=user, absolute sets). Frontend optimistic state never projects. | UI state sync, reverse write-back |
| **Mutation Taxonomy** | The deterministic classification of every registered intent kind × origin/actor into requirement_significant / presentation_ephemeral / system_repair / data_science / unbound. New intents must register an entry (gate fails closed). | mutation categorization (ad hoc), intent tags |
| **Binding Fingerprint** | sha256-16 of the canonicalized binding semantics; the engine dedup key `rb:<fingerprint>` makes re-application idempotent without a persistent ledger. | binding id hash (the id is `rb-<fingerprint>`) |
| **Grammar Face** | The existing authority path for palette/representation pins: `grammar_request_face` → `GrammarRequest.pinned_*` → resolve_symbology. Palette bindings target this face, never a forced paint write. | palette mutation, style override |
| **Pin Snapshot** | The bounded (≤64) in-process cache of user grammar pins published at turn start for *sync* tools (worker threads without an event loop). A derived best-effort cache, not a second source of truth. | pin store, requirement cache (persistent-sounding) |
| **Undo Rebaseline** | Recomputing the requirement's hidden/locked sets from the post-commit authoritative spec after a user rollback/restore, so undo leaves no ghost locks. | rollback copy, snapshot restore of requirement |
| **Reason-Code Matrix** | The closed conflict table (`resolve_conflict`): each code → winner/action/disclosure. No silent last-write-wins; unknown codes fail closed to refuse. | conflict resolution heuristics |

## Pi Native Tool ABI (ADR-0224)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **PiToolSpec** | The versioned, fingerprinted read-only projection of a registry tool for the Pi native surface (`pi_tool_spec.v1`): fail-honest schema projection (non-whitelisted decoration keys dropped with closed finding codes; `description` is the only allowed truncation) + canonical-JSON fingerprint. Execution authority never moves — native calls still go 100% through ToolDispatchService. | tool schema dump (the ad-hoc untyped dict), tool descriptor |
| **Tool fingerprint** | The sha256 short digest of a PiToolSpec's contract fields + findings; the extension's echo and `SurfaceReceipt.tool_fingerprints` are same-source by construction (a mismatch is a permanent false positive otherwise). | tool hash, schema hash |
| **Registry generation** | The runtime manifest fingerprint acting as the source anchor: deliberately excluded from the spec fingerprint (unrelated tool add/remove must not churn it) but included in the surface fingerprint (order-sensitive). | registry version |
| **Surface qualification** | The turn-side projection of tool-surface eligibility: `compute_turn_active_tools ⊕ RuntimeSituation` whitelist → closed drop codes. Dispatch-time capability bind remains the only execution authority — this layer is the gate's prior disclosure. | tool filtering, availability precheck |
| **Surface drop codes** | The closed exclusion vocabulary: `side_effect_destructive` / `credential_absent` / `offline_network_tool` / `durable_worker_unavailable` / `spec_over_budget` / `byte_budget`. Only positive-absence facts exclude; unknown assertions never do. | exclusion reasons, skip reasons |
| **SurfaceReceipt** | The bounded (≤128) per-`(session_id, turn_id)` record of the activated surface (candidates / selected / dropped / tool_fingerprints); immutable within a turn, evicted on turn cleanup, never inside the turn token. | surface cache, activation list |
| **surface_stale** | The typed 200 isError rejection when `/pi-tools/execute`'s per-tool fingerprint echo mismatches the receipt — stale detection, not authorization; the model gets readable guidance (re-discover → webgis_execute). Missing echo = master-compatible passthrough. | 403 stale, permission denied |
| **Result ABI envelope** | The additive `details["resultAbi"]` disclosure (`pi_result.v1`): status / summary / refs (geojson, result, image — large objects are ref-first, never inlined) / map_action_ids / background_job_ids / evidence / error class; ≤4KB with shrink order warnings → evidence → summary (status/refs/error always survive). | tool result payload, slim result |
| **Kill-switch family (Pi ABI)** | `PI_TOOL_ABI` / `PI_RESULT_ABI` / `PI_SPEC_MAX_SCHEMA_BYTES` / `PI_SURFACE_SCOPE_ENFORCE` (opt-in, default OFF) / `PI_DYNAMIC_TOOL_SURFACE` — each OFF bit-identically restores master behavior. | feature flags (vague) |

## Interaction IR (ADR-0227)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **Interaction IR** | The observation/event layer for user↔map interaction (`interaction_ir.v1`): records *what happened* + *which authority revision it relates to*. MapSpec / GISWorldState / Requirement IR remain each domain's single truth; the IR is never a second source. | interaction log, event bus (vague) |
| **InteractionEvent** | One fact inside the closed vocabulary: kind + actor + client_instance_id + client_seq + whitelisted bounded payload (+ optional client_mutation_id). The content fingerprint excludes wall-clock fields — replay and clock noise must not break it. | UI event, telemetry event |
| **Interaction kind vocabulary (13 kinds)** | `viewport_settled` / `feature_selected` / `feature_deselected` / `aoi_drawn` / `aoi_edited` / `aoi_deleted` / `measurement_created` / `layer_visibility_changed` / `layer_opacity_changed` / `layer_style_changed` / `layer_order_changed` / `layer_removed` / `comparison_mode_changed`. Only interactions with a real frontend hook enter the vocabulary — never padded for completeness. | event types, action names |
| **Coalesce (`replace_pending`)** | The in-queue merge policy for high-frequency kinds: same kind keeps only the newest unsent entry (viewport settle semantics) — only the settled terminal state is reported, never per-frame. | debounce, throttle (client-side only) |
| **Authority attribution** | Each kind registers where the truth lives: `mapspec` (mutation-linked kinds — truth in the MapSpec lifecycle, the event only records user intent + outcome) vs `observation` (pure observation facts; geometry bodies stay in the client canvas layer). | event category, event source |
| **Ingest verdict vocabulary** | `accepted` / `accepted_with_gap` (discloses gap_from) / `duplicate` (in-ring event_id backstop) / `stale_seq` (per-instance watermark idempotence) / `rejected` (actor forgery, off-vocabulary kind, payload outside whitelist). | validation result, ingest status |
| **Interaction ledger** | The bounded `map_state` key set: ring of 128 events / 96KB byte budget with evictions counted in `dropped` (never pretends to keep full history); no new table — session_data lifecycle (clear/delete/TTL/Redis degradation) is reused. | event store, interaction history |
| **client_seq / server_seq** | The client monotonic sequence (per-tab, one persisted number in sessionStorage) and the server global sequence: within a tab client_seq monotonicity holds; across tabs last-settled-by-server-seq wins. | message id, version |
| **Watermark** | The per-instance accounting watermark (≤8 instances, FIFO): ack envelopes carry `watermarks` that trim already-accounted events, so retries after a lost ack converge instead of resending forever. | offset, cursor |
| **Outbox** | The bounded frontend send queue (debounce 500ms / batch ≤50 / retries ≤3 / queue 256 overflowing drops oldest); pagehide best-effort via `fetch keepalive`. | retry queue, send buffer |
| **Interaction projection** | The read-only bounded agent-context projection (`project_interaction_snapshot`): viewport / selection / active_aoi / user_overrides (≤16) / attempted_not_applied (≤8) / recent_interactions (≤12) / dropped disclosure / reason-coded `omitted` / token_estimate. Sequence-driven, clock-free, a pure function of the ledger. | interaction summary, context block |
| **mutation_verified** | The read-only cross-check of a mutation-linked event against `map_state["_mutation_dedup"]` (the engine's `c:<id>` idempotence index): hit → true + authoritative `verified_revision`; miss (64-entry index eviction / superseded not indexed) → false, presented as claimed. | verified flag, receipt check |
| **attempted_not_applied** | The set of attempts whose `mutation_outcome ∈ {superseded, failed}`: honest disclosure that a user intent did not land — never projected as a successful override. | failed actions, rejected intents |

## Situated Interaction Closure (ADR-0285)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **ClaimedScope** | The pure, IO-free derivation of what the user currently selected (IR ledger projection + pre-turn snapshot + canvas affordance ring). A claim, never a fact — carries no validation verdict. | selection truth, context snapshot (loose) |
| **ValidatedScope** | The server-side verification of a ClaimedScope: ref ownership → host layer in spec → content_revision consistency → feature liveness (≤20k), each step a closed-vocabulary reason; `usable` / `stale` / `unusable` never guess defaults. | trusted selection (vague) |
| **Selection epoch** | One generation of the user's selection in the ledger-derived selection history (opened by a selection event, superseded by the next, cleared by deselect). Addressable as `current` / `previous` / `<epoch_seq>` — 「刚才那组学校」has a handle; unresolvable returns None, never a random pick. | selection history entry (weaker) |
| **TurnChain** | The read-only per-turn join of turn journal × map_operation receipts × IR mutation-linked events × provenance × observation revision. Never written, never a scheduler. | turn log, conversation state |
| **Change classes** | The closed three-way diff vocabulary on TurnChain: `user_explicit` (user-committed map params, user-wins), `agent_proposed_pending` (receipt preview/confirmation_required/clarification_needed), `executed_observed` (committed AND covered by a strictly-not-older trusted observation — a late old observation stays `pending_execution`). | diff types, change kinds (vague) |
| **IR kinds (ADR-0285 additions)** | `chart_selection_changed` / `table_selection_changed` (observation; category predicate & row locate keep their source identity) / `temporal_window_settled` (mutation-linked, replace_pending, carries `pinned` user-lock). Admitted only because real frontend hooks exist (ADR-0227 discipline). | UI events, telemetry (vague) |
| **Situation view** | The read-only JSON face (`GET /chat/sessions/{sid}/situation`, `.../turn-chain`): situation + inconsistencies + selection history + claimed scope. The refresh/reconnect recovery source for the status bar — server truth, localStorage is never authoritative. | context API (loose) |
| **invertible receipt** | The additive map_operation receipt flag: true only when every applied effect is presentation-family (visibility/opacity). Drives frontend undo recording (reverse-replay through the same CAS channel per ADR-0278); never a new undo primitive. | undoable (overpromising) |

## Atlas Publication Workbench (ADR-0330)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **走廊分幅 (Corridor sheeting / strip map)** | 沿折线中心线按 WGS84 测地里程等距切分带状图幅的计划（`atlas_batch.corridor_sheeting.plan_corridor_sheets`）：rows=1、图幅 id 按里程序号 `S-001…`、前后幅互为邻接、每幅携带段轴线方位角（`bearing_deg`，Geod AZ12 北顺时针）。与网格分幅互斥（`atlas_sheeting_conflict`）；横向幅面须 ≥ 走廊宽。 | strip 分幅（中英混拼）、线分幅 |
| **图幅编辑 (Sheet plan edit)** | 对分幅计划的服务端重放式操作序列（`grid_edits` ops → `edit_grid_plan` 纯函数）：合并（共享完整边且并集为矩形铺贴）/ 拆分（中心二分）/ 重命名 / 禁用。提交载荷是 **ops 序列而非编辑后计划 JSON**——服务端是唯一权威，前端镜像只服务即时反馈。 | 拖拽绘制（明确不在域内）、计划覆写 |
| **禁用格 (Disabled sheet)** | `GridSheet.disabled=true` 的图幅：**不出成员页**但几何保留在计划内（索引页灰显示意、manifest 披露 `disabled_sheet_count`）；不参与覆盖包络——内部单格禁用如实通过，整条边行/列禁用让 QA 第 6 门覆盖判据 fail-closed。 | 删除格（几何并未消失）、隐藏页 |
| **编辑后计划 (Edited plan)** | 经 ops 重放后的 `GridSheetingPlan`：几何邻接重算（共享边/重叠带检测，非行列推导）、行列「北→南带、带内西→东」确定性重排、披露 `grid_plan_edited`；QA 第 6 门按**启用格数**断言（未编辑计划与 rows×cols 等值）。 | 手工计划、自由格网 |
| **索引图 (Index map)** | 图册索引页升格的**独立单页产品**（PNG/SVG/PDF，`POST /atlas/jobs/{id}/index-map`）：网格/走廊示意 + 图幅 id + 页码 + 范围框 + 标题，与册内索引页同一渲染器；渲染自 job 完成时的**计划快照**（`result_summary.index_map_source`）——会话后续变更不使已交付图册的索引图漂移；血缘进 generated_files atlas 适配器成员行。 | 缩略图、locator（那是区位插图） |
| **中心线里程 (Centerline mileage)** | 走廊图幅的沿线坐标系统：`pyproj.Geod(ellps="WGS84")` 测地长度（米），起点锚定里程 0；里程桩惯例决定了切分与编号，投影（UTM）只用于矩形构造与覆盖判据。 | 沿线长度（欠测地语义）、弧长参数化 |

## Atlas Workbench v3 (ADR-0333)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **分幅范围 (Sheeting polygon)** | 网格分幅的可选裁剪多边形（`GridSheetingRequest.polygon_wgs84`，≤200 顶点）：凸包络必须等于请求 bbox（1e-9° 容差），格心在内保留、跨界格裁后面积 ≥0.3 保留，界外格剔除并按保留格诚实重算邻接；披露 `grid_cells_clipped`，拒绝 `grid_polygon_invalid` / `grid_polygon_too_small`。判定在投影平面（shapely/GEOS），序列化不携带 GEOS 派生浮点（确定性红线）。 | 裁剪框（不是框，是不规则多边形）、AOI（那是分析范围） |
| **排带 (Multi-row band)** | 走廊宽于单幅横向幅面时的自动多排布局：各排共享同一套里程锚、横向偏移 `((n_rows+1)/2 - row_1b) × across_m`（第 1 排在 +v 侧），id 为 `S-<排>-<序>`（单排保持 `S-001` 逐字节不变），排间同里程邻接、页脚附 `排 r/n`；取代 `corridor_width_exceeds_page` 拒绝。排间邻接在 (u,v) 里程系断言（投影收敛使 bbox y 向天然重叠，不作判据）。 | 分组（欠里程锚语义）、双车道 |
| **标注覆写 (Label override)** | frame 级标注改写（`AtlasPolicy.label_overrides = {sheet_id: {title?, subtitle?, note?}}`，≤20 条）：计划级参数，**不参与 binding_digest**（digest 只绑几何与页序——改标注不换幂等键）；QA 第 7 门 `label_overrides_consistent`（sheet 存在 / title 非空 / 禁用格不可覆写）；执行期 compile 注入。 | 富文本编辑（只有纯文本三字段）、页面模板 |
| **出版预检 (Publication preflight)** | 提交时点体检（`atlas_batch.preflight.run_preflight`，REST `POST /atlas/jobs/preflight` 恒 200）：六项三态 check（字体 / 页数预算 / DEM / 索引请求 / 分幅互斥 / 图幅上限）；QA 第 8 门 `preflight_passed` 在执行期复跑，阻断 → `atlas_preflight_failed`。前端 **fail-open**：显式按钮不自动跑，只有显式运行的阻断才禁提交。 | 提交校验（不是提交前置条件）、CI 门 |

## Atlas Workbench v4 / Workflow Runtime v4 (ADR-0336)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **图集模板 (Atlas template)** | 可复用的图集提交预设（`atlas_templates` 表，ADR-0336 WP1）：`policy` 投影（词表与 REST 提交请求块一致 + 分类范围/dpi/标题三个提交级键）+ 可选参数 schema（workflow templates 的 `inputs_schema` 同形状）；policy 字符串值内 `{{param}}` 标记在 apply 时按 schema 类型替换（`default` 兜底、残余标记 typed 拒绝）。归属创建者（created_by/owner_token OR 证明链），无跨项目市场。 | 提交快照（是预设不是历史）、页面模板（那是出版排版） |
| **计划对比 (Plan diff)** | 两版图册计划（= 两个 atlas job）的四维差异（`atlas_batch.plan_diff.diff_atlas_plans`，compare.diff_runs 同风格纯函数）：图幅集合增删与禁用态、标注覆写字段级旧→新、页码、QA（8 门观测面 + violations 增删）。取数面双侧一致（`sheet_set_source`：index_map_source 计划快照面 / pages 渲染面），绝不混比计划 id 与渲染 id；同输入 `model_dump()` 逐字节相等。 | 版本号对比（图集无版本表）、任务状态 diff |
| **图集 QA 报告 (Atlas QA report)** | `atlas_qa_report.v1` 产品（JSON/PDF，`POST /atlas/jobs/{id}/qa-report`）：执行期落账的 8 门 QA + 现场重跑出版预检的逐项 checks（committed spec 不在 → `unavailable` 诚实降级）+ 规格投影 + 页清单；PDF 页数按真实计数进 `ref:export` 血缘，产物经 `result_summary.artifacts["qa_report"]` 进生成文件面板。 | 质检报告（泛称）、manifest（那是图册 provenance） |
| **交互式索引图 (Interactive index map)** | 计划快照的 SVG 可达渲染（WP4）：row×col 格位、图幅 id + 页码、禁用格灰显；roving tabindex（方向键格网空间移动、跳过禁用格）+ Enter 打开成员页产物（跳转语义由宿主持有）。与册内索引页同一空间口径（行列即计划结构，不重投影 bounds）。 | 可点击缩略图（强调键盘可达语义）、地图（无投影） |
| **从此节点续跑 (Resume from node)** | 失败运行的锚点续跑 UI 入口（WP5）：`failedStepsOf(run)` 从 run_manifest 落账面取失败步骤候选 → 选择 + 两段确认 → `POST …/resume {from_node}` → withActionLock 跳转子运行（血缘 parent_run_id/resume_from_node）。既有无锚点「续跑」按钮并存、语义逐位不变；复用走引擎既有指纹门（无第二复用路径）。 | 重放（那是整跑重跑）、断点（非断点续传语义） |
| **misfire 台账行 (Misfire skip ledger row)** | tick 的 skip 收敛落账（WP6）：`workflow_schedule_runs` 行 `status=skipped` + `error_code=misfire_skipped` + 无 run_id，slot=被认领（丢失）的到期时刻；`(schedule_id, slot)` 唯一约束兜底幂等。「停摆期间丢掉的到期时刻」在执行历史里诚实可见。 | 错过即忽略（旧语义——12-07 v3 词表预留，本波实装） |
| **调度日历 (Schedule calendar)** | 下次 N 次运行预览（WP7）：`preview_next(row, n≤20)` 逐点 `compute_next_run` 推进（与 tick 同一计算面，无第二解析器）——纯读面不推进 `next_run_at`；返回 UTC slot + 调度时区本地时刻 + 结构化人话字段（cron 五字段集合 + `*_all` 全域布尔 / interval 秒数）；句子组装属前端 i18n（后端不出文案）。 | 排程器（不触发任何运行）、月历视图（是时间线列表） |
| **工作流包 (Workflow bundle)** | `workflow_bundle.v1` 可迁移 JSON（WP8 `portable.py`）：workflows（含模板哨兵行与 canonical 图指纹）+ schedules（策略面，运行时状态不导出）+ webhooks（**仅 algo/enabled 元数据——token/secret 摘要即凭证，永不出包**）。导入三冲突策略（skip/rename/overwrite，冲突键=目标项目同名工作流；overwrite 原位改写保留 id 与既有调度/钩子）；调度导入按导入时刻重算首到期、非法表达式逐条披露；钩子导入重建全新凭证（明文一次性随响应）。 | 项目 ZIP 包（那是 project_exchange 体系）、备份（无运行历史/产物） |

## Atlas Workbench v5 / Workflow Runtime v5 (ADR-0338)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **模板市场 (Template market)** | 图集 / 工作流模板的跨项目共享面（ADR-0338 WP2/WP8）：模板行带 `visibility ∈ (private, project, org)` × `status ∈ (draft, published, deprecated)`；市场列表 = 订阅方项目视角的 published 并集（project 域 = 同项目；org 域 = 同组织）；**订阅 = 复制为私有新行**（图集：新版本族 v1；工作流：新哨兵行，`template_source_id` 溯源），发布方后续版本不自动传播。 | 应用商店（无评分/分发）、公开目录（不是全库可见，域严格受限） |
| **模板版本族 (Template version lineage)** | 图集模板的版本化（WP1）：同 `lineage_id` 行集合，`(lineage_id, version)` 唯一，族内恰好一行 `is_latest`；新版本 = 追加行（旧版**只读保留**，改删 typed 409）；实例化可指定 `template_version`（缺省最新）。旧行回填 `lineage_id=id, version=1`——单版语义无损升级。 | 分支（无分支语义）、草稿箱（旧版是历史证据不是草稿） |
| **审批流 (Approval workflow)** | 图集 job 的发布状态机（WP3）：`draft → review → approved → published`，四动作 submit/approve/reject/publish；**闭集合转移表**（非法转移 typed 409）；每步入 `atlas_approval_events` 审计账（actor/from/to 同事务落库）；**发布门禁 = QA 第 1–8 门全 applicable 且 True**（证据不全 422，不是转移非法的 409——语义分离）。 | 工作流引擎（那是 WorkflowRuntime）、无会签单审批（会签/委派见「审批会签/评审委派」条目） |
| **QA 报告对比 (QA report diff)** | 两份 `atlas_qa_report.v1` 的三维结构化 diff（WP4 纯函数）：门结果（field 配对）、预检（check id 配对）、图幅集合（page_id 配对 added/removed/页码变化）+ passed/violations 总览；同输入逐字节相等；前端并排表格 + JSON 导出。 | 计划对比（plan_diff 是参数/计划面）、回归报告（非测试语义） |
| **运行成本 (Run cost)** | WorkflowRun 的用量归集投影（WP5）：三级归因 `cost_scope ∈ (run, session, none)`（run_id 精确切片 → 会话摊派 → 无记录不造数），金额 micro-USD、`cost_source` 四态闭合（ADR-0329 口径）；物化点 = 终态 run 的第一次读路径（幂等写 `cost_perf_summary["cost"]`，不改执行引擎）。 | 计费账单（无支付语义）、引擎耗时（cost_perf_summary 的 duration 是另一维） |
| **预算阈值 (Budget threshold)** | project/workflow 作用域的成本预算（WP6）：`threshold_micro_usd>0` + opt-in `pause_scheduling`；超阈产生 typed 事件 `budget_threshold_exceeded`（`(budget_id, run_id)` 唯一 = 每 run 至多一次；`project_id` 反规范化——预算删除事件仍在账）。基数 = **已物化运行成本合计**（不含未物化 run 与非 run 消耗）。 | 配额（quota admission 是会话 token 面 g37）、硬限流（超阈不拒绝运行，只事件+可选暂停调度） |
| **预算暂停 (Budget scheduling pause)** | tick 认领阶段的实时判定（WP6）：启用 + opt-in + 事件在账的作用域，到期调度落账 `status=skipped, error_code=budget_paused` 不触发；禁用/删除/调高阈值即实时解除（事件是历史证据，暂停是实时判定）。 | 暂停调度（pause_schedule 是手动单行操作）、misfire（那是丢失到期时刻的收敛披露） |
| **重导入幂等 (Idempotent re-import)** | portable overwrite 策略的 upsert 语义（WP7，ADR-0336 P2-1 后续项实装）：调度身份 = `(workflow, kind, expr, timezone, misfire)`、钩子身份 = `(workflow, algo)`；命中原位更新（运行时状态与**凭证摘要**不动——secret 不迁移红线），未命中新建；同一 bundle 连续两次导入结果一致（行身份/定义/运行时状态逐字节稳定）。定义变化（如 expr 改）= 新行。 | 覆盖导入（v4 旧语义：无条件复制调度/钩子）、同步（无双向语义） |

## Yearbook & Local Cartography Workbench (ADR-0340)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **年鉴指标 (Yearbook indicator)** | 年鉴库的查询 key（ADR-0340 WP1）：乡镇卷 15 个内置指标（`INDICATOR_UNITS`，带单位）+ 县域面板动态词表（入库时从 xlsx 列名生成，`meta.panel_indicators`）。指标名即查询 key，REST 目录 / LLM 工具 / 工作台三面同源；匹配 = 精确 key 优先 + 大小写不敏感子串回退。 | 字段名（那是数据集 schema 层）、统计项（无口径元数据） |
| **专题制图模板 (Thematic map template)** | 查询结果 + 制图规范 → MapSpec 草稿的三构造器（`local_cartography/templates.py`，闭词表 `choropleth / share / ranked`）：分级图复用既有 quantile class breaks 与 join；占比图 = 区域占总量的 donut；排名图 = 值降序有界 12 类 bar。**确定性红线**：同输入两次输出逐字节相同；**编译复用既有 mapspec_to_svg 链，零新渲染器**。 | 图表类型（chart kind 是 chart_panel 词表）、配色方案（palette 是规范入参非模板） |
| **年鉴质量门 (Yearbook QA gate)** | 批量出图的结构化 QA（`yearbook_qa_report.v1`）：分级有效性（零方差 / 空值主导 / 极值主导）、标注遮挡、色带可辨性（WCAG 相对亮度）；原因码闭词表（`DISCLOSURE_CODES`），severity ∈ (failure, warning)——**failure 阻断发布，warning 披露不阻断**；失败项逐条披露原因码，不假成功。 | 图集 QA 8 门（那是 atlas_batch 的出版预检面，本波复用不改）、数据校验（那是入库面） |
| **发布回滚 (Publication rollback)** | 年鉴发布版本的 **revert 语义**（WP6，照 lakehouse rollback_branch 先例）：回滚 = 以上一发布版本的快照内容建**新版本行**（append-only，历史不删），`rollback_of` 血缘留痕，`is_current` 单列指针翻转；无上一发布版本 typed 409（首版不可回滚）。每步入 `yearbook_publication_events` 审计账（publish/rollback 闭词表，actor/from/to 入账）。 | 撤销发布（历史版本不被显式撤销）、版本降级（是新建行不是指针回拨） |
## Workflow Runtime v6 (ADR-0341)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **订阅跟踪 (Subscription tracking)** | 跨项目模板订阅的自动跟踪上游版本面（WP1）：`template_subscriptions` 登记行（`(domain, subscriber_template_id)` 唯一）× `tracking ∈ (latest, pinned)`（默认 pinned = 手动固定版本，上游发布零影响）× `auto_upgrade`（opt-in 自动升级草稿）× `last_seen_version` 事件基线。上游发布新版本 → tracking=latest 订阅方收到 typed `template_version_available` 通知（`last_seen_version >= new_version` 幂等跳过）。存量订阅无登记行 = 不跟踪（诚实降级，不回填假订阅）。 | 自动同步（升级是显式/授权动作，不是静默覆盖）、全量跟随（pinned 行零影响） |
| **升级草稿 (Upgrade draft)** | 订阅副本向上游新版本内容的升级产物（WP1）：工作流 = 哨兵行原位更新 + revision 发布（param_values metadata 保留）；图集 = 订阅副本族追加新版本行（is_latest 同事务翻转）。升级前兼容性判定 `parameter_schema_compatibility`（breaking 四词表：field_removed / type_changed / enum_narrowed / required_added + 工作流旧 param_values 对新 schema 复验）——不兼容 typed 422 `template_upgrade_incompatible`（字段级原因）；自动升级不兼容 = 拒绝升级但事件仍发出（payload 披露 reasons）。 | 覆盖更新（兼容性门在前）、强制升级（pinned 行永不自动升级） |
| **统一预算口径 (Unified budget usage scope)** | 预算的成本基数维度（WP2）：`usage_scope ∈ (workflow_runs, chat_sessions, all)`——workflow_runs = v5 已物化运行成本基数（默认，语义零漂移）；chat_sessions = 会话聊天合流口径（session_source_policies 项目桥 → chat 台账只读聚合，不改 chat 实现）；all = 合计 + `usage_breakdown_json` 来源拆分。chat_sessions/all 仅项目级预算承载（聊天用量无 workflow 归属面）；chat 口径评估走读路径（合成触发键 `chat:YYYY-MM-DD` = 每预算每日至多一次）。 | scope（那是预算目标维度 project/workflow——两维正交）、配额（quota admission 是会话 token 面） |
| **审批角色 (Approval roles)** | 项目审批动作的细粒度授权（WP3）：`approval_role_grants`（`(project_id, user_id)` 唯一 × roles 逗号多值 ⊆ {submitter, reviewer, publisher}）；动作映射 submit→submitter、approve/reject→reviewer、publish/deprecate→publisher；**owner/项目写权限恒超集**（v5 零回归）；有授权行的只读成员按角色判定，缺角色 typed 403 `approval_role_required`；无授权行 404 不泄露存在性。 | project_members（无成员体系——授权表是新增面）、全局角色（User.role 是平台面） |
| **运行 SLA (Run SLA)** | 运行服务等级声明与监控（WP4）：`workflow_slas`（project/workflow 目标维度 × 三项判据 max_duration_ms / min_success_rate / max_queue_minutes，可空 = 不判）；评估 = **终态 run 读路径物化**（不改执行引擎；`last_evaluated_run_id` 每 run 幂等位）；排队判据仅调度 run 有证据面（手工 run `queue_evidence=none` 跳过不造数）；违约/恢复状态机发 typed `sla_breached`/`sla_recovered`；达成率 = 窗口终态 run 判据重放（不消费状态机位；无样本 rate=None）。 | 告警（无外部渠道）、监控大盘（达成率是指标端点字段） |
| **工作流通知 (Workflow notification)** | 项目级 typed 通知总线（WP5）：`workflow_notifications`（`type` CHECK 四态 budget_threshold_exceeded / sla_breached / sla_recovered / template_version_available；`project_id` 反规范化——来源删除通知仍在账；`payload_json` 引用式证据指针；`read_at` 已读幂等位）。写入面三个（预算/SLA/上游发布），全走 SAVEPOINT 旁路面（失败只回滚通知行，绝不阻断主路径）；读取 = 分页 + 类型过滤 + 已读标记。 | 站内信（无 IM/邮件通道——本波边界）、推送（轮询读面，无 WebSocket） |
| **订阅规则 (Notification subscription)** | 项目级通知出站订阅（ADR-0356）：`workflow_notification_subscriptions`——可选 workflow 过滤 × 事件类型/严重程度词表过滤（空集=全部）× channel 词表（webhook 唯一可投递；email_digest 登记未实现 typed 拒收）× 每项目上限 20 条 × 密钥 SHA-256 digest 落库（明文仅创建/轮换回吐一次）。匹配矩阵 = enabled ∧ handshake=verified ∧ webhook，再过滤三维；非归属访问一律 404。 | 入站 webhook（那是 0115 触发钩——方向相反）、推送订阅（无 WebSocket 面） |
| **投递记录 (Notification delivery)** | 出站投递账本行（ADR-0356）：`workflow_notification_deliveries`——`(subscription_id, notification_id, chain_seq)` 唯一索引即幂等锚（fanout 恒 chain 0=同一事件对同一订阅自动至多一次）× **append-only 账本**（手动重投追加 chain_seq+1 新行，前行审计绝不改写；被取代行转 superseded 终态）× 状态机 pending→delivering→success/retrying/failed/superseded × `attempt_count` 上限 5 × 指数退避 30s×4^(n-1)（celery countdown 链式自我重投——仓内无 beat）× 原因码词表（ok/http_error/timeout/connection_error/disabled/row_missing/url_rejected/superseded）× 新鲜在途拒投（DELIVERY_IN_FLIGHT）+ 超龄卡死（120s）重投即恢复路径。 | 入站 deliveries（0115 触发钩账本——重放防御语义不同）、消息队列（行是账不是 broker） |
| **握手验证 (Webhook handshake)** | 订阅启用门控（ADR-0356）：创建或 url/密钥变更（或从未 verified 的启用请求）时向目标 POST 挑战 `{"type":"workflow_notification_handshake","challenge":"<hex>"}`——**2xx 且回显 challenge** 才置 verified；未过即 failed 且强制禁用（spec 硬约束：握手未通过不启用）。防误投（地址写错/非接收端不至于静默吞事件）与防滥用（不向不声明接收的端点发事件流）双目的。 | 健康检查（一次性语义不同——握手是启用的前置门）、CAPTCHA（无人机校验语义） |
| **在途租约 (Delivery lease)** | `delivering` 行的在途占用凭证（ADR-0359 WP1）：认领即提交（`deliver_one` 认领 UPDATE 后立即 commit——租约可持久，崩溃不回滚成幻影）；租约时长 = `updated_at` 龄 vs `STUCK_DELIVERING_S=120s`（与手动重投超龄判定同源，无独立列）。 | 心跳（无周期续租——发送是连接 5s + 读取 10s 的有界动作）、attempt_count（那是重试次数凭证，不是时间窗） |
| **租约清扫 (Lease sweep)** | worker 崩溃断链的自动恢复面（ADR-0359 WP1）：`sweep_stuck_deliveries` 把 `delivering ∧ updated_at < now−120s` 的行判「结果未知」→ 条件转移 retrying（原因码 `lease_expired`，既有结果字段不改写）→ 以**同一投递标识**（`X-WebGIS-Delivery-Id` 不变）交既有重试链再投——接收方按标识去重即安全。结果回写是条件 UPDATE（仅行仍在途时落账）：清扫与回写双向交错零覆盖。 | 手动重投（那是换 id 开新链的人为动作）、失败（lease_expired 是「结果未知」，不是已观测到的失败） |
| **入队失败自愈 (Enqueue-loss self-heal)** | 已入账但首发任务丢失的行的自动补队（ADR-0359 WP3）：`pending ∧ attempt_count=0 ∧ created_at < now−60s ∧ self_heal_count < 3`（迁移 0128 列）→ 先扣预算再入队（入队再失败也计入）；预算耗尽转手动重投。 | 重试链入队失败（retrying 行有 next_attempt_at 账面——不在自愈面）、无限重投（每行上限 3 次） |
| **投递健康 (Delivery health)** | 每订阅只读体检投影（ADR-0359 WP4）：最近窗口成功率（窗口内无投递 = None，不虚构 100%）× 最近失败原因码 × 滞留投递中行数（与租约清扫同源判定）× 下次重试时间；`GET …/notification-deliveries/health`（项目归属守卫，不含密钥材料）。 | 监控大盘（无时序聚合——窗口是最近 N 条投递）、握手状态（那是订阅启停门，不是投递结果） |
| **签名固定向量 (Signature test vectors)** | 接收方自测用的固定输入与期望签名（ADR-0359 WP5）：明文密钥 / 时间戳 / 请求体 / 期望 `v1`——仓库参考实现与用户指南的独立 stdlib 示例对同一向量都必须通过（测试提取指南代码块 exec 验证）。 | 示例密钥（向量是测试数据，不得用于真实订阅）、真实凭据 |

## Python Execution Workbench (ADR-0345 / ADR-0348)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **执行单元 (Cell)** | 工作台的一次代码编辑与运行单位（ADR-0345 WP4）：受控 textarea + 零依赖高亮预览（不引入编辑器依赖）；运行 = `Ctrl+Enter` 或按钮 → `POST /python/runs`。单元格流操作（新增/上移/下移/删除/运行单个/全部运行）只重排 UI 顺序，沙箱执行按会话锁串行。v2 增加 `kind ∈ (code, note)`：note 为说明块，随流排序/导出但不执行。 | 笔记本（无内核常驻/富文本）、脚本文件（save_as 才落工作区） |
| **运行记录 (Run record)** | 一次工作台 Python 运行的持久事实（ADR-0345 WP1 + ADR-0348 WP1，`python_exec_runs` 表）：状态闭词表 CHECK（queued/running/succeeded/failed/cancelled/timeout）、`mode ∈ (sync, async)`（默认 sync）、代码只存 sha256 指纹 + 字节数（**原文不落库**）、stdout/stderr 有界摘要、脱敏公开错误、产物投影冻结快照、运行后变量/依赖内省投影（无对象本体）。runner 意外崩溃也收口为 `PYTHON_RUN_INTERNAL`，不留 running 尸体。 | 执行日志（journal 是 turn 面）、Celery 任务（本波不用 Celery——eager 退化与会话锁语义不匹配） |
| **异步运行 (Async run)** | `POST /python/runs?mode=async` 的受理模式（ADR-0348 WP1）：运行行落 `queued` 后立即返回 `run_id`，执行交给进程内会话 FIFO 执行器（同会话按提交序串行，排队帽 8）；前端口径 = 轮询既有 `GET /python/runs/{run_id}` 到终态。同步模式保留且为默认。 | 后台线程（不是 fire-and-forget——行是 durable 事实源）、Celery 作业（无 Redis eager 模式会退化为同步） |
| **说明块 (Note block)** | Notebook 导入时由 markdown/raw 单元映射而来的工作台单元格（ADR-0348 WP3，`kind='note'`）：用于记录思路，随单元格流排序与导出（映射回 markdown 单元），但不参与执行（无运行按钮，全部运行跳过）。 | 注释（代码注释不占单元格）、输出单元（历史 outputs 被忽略并计数提示） |
| **输入引用 (Input refs)** | 把会话数据资产带进沙箱的唯一通道（WP3）：`ref:*` / `upload:N` 经 `stage_inputs` 服务端解析入 `_inputs/`；**前端永远不传路径**——越界路径（`..`/绝对路径/symlink）由 workspace fail-closed 拒绝；未知/失效/非本人会话的引用 typed 拒绝（INPUT_REF_NOT_FOUND / UPLOAD_NOT_FOUND）。 | 文件上传（upload 是其中一档）、数据绑定（那是 workflow input_bindings） |
| **产物上图 (Artifact to map)** | GeoJSON 产物的两条挂载链（WP2/WP5）：**加入图层** = 既有 `useHudStore.addLayer`（引用式 FC source，`metadata.ref_id` 由地图运行时按会话 ref 取数，不复制字节）；**用于制图** = 挂图层草稿 + `setActiveLeftTab('export_layout')` 打开既有制图面板。表格产物诚实降级为禁用态（无空间锚不给假入口）。 | 数据源绑定（MapSpec source_ref 是另一机制）、导出（export 是渲染产物面） |
| **中断取消 (Interruptible cancel)** | 取消请求向沙箱子进程树投递终止信号并等待回收（ADR-0348 WP2）：queued 行直接收口；running 行经执行器注册表 `cancel_event` → runner 杀进程树 → 部分 stdout/stderr 摘要入库 → 行落 `cancelled`。不可回收边界 typed `PYTHON_RUN_CANCEL_UNREAPED`；跨进程只能尽力而为标记并披露（执行进程可能继续到自然结束）。 | 尽力而为取消（v1 旧语义，不冒充中断）、终止内核（无内核可中断）、撤销 Celery 任务（本波不用 Celery） |
| **运行状态面板 (Run state panel)** | 运行结束后变量与依赖的只读检查面（ADR-0348 WP4）：`GET /python/runs/{run_id}/state` 返回名称/类型/大小摘要与第三方包清单（**不返回对象本体**）；缺失包只以运行期 `ModuleNotFoundError` 为准并标「运行环境不支持」。cancelled/timeout/未收集时 `available=False` 诚实缺席。 | 变量查看器（不返回对象本体）、包管理器（本波无安装接口）、内核状态（无常驻内核） |
| **工作流步骤草稿 (Workflow step draft)** | 「另存为工作流步骤」的产物（ADR-0345 WP6）：**WorkflowStepSpec 形状**（复用 workflow_compiler from_session 参数模板化口径——字面默认进 `args_template`、能力语义进 `capability`），前端生成展示 + 复制，不发明第二格式、不新增后端端点。 | 工作流保存（无持久化——草稿是 JSON 面）、配方编译（from_session 是会话轨迹面） |
| **整条流另存 (Whole-flow workflow promotion)** | 把工作台单元格流提升为工作流（ADR-0348 WP5）：按顺序生成 `execute_python` 步骤；后格引用最近上游格的赋值 → 依赖边；变量绑定语义记录在 `input_roles[var]="step_i.output"` 元数据（运行期不展开为未知工具参数；note 不生成步骤）；DAG 校验 + `save_workflow` 落库后经 store 桥打开编辑器。 | 单步草稿（v1 的「另存为工作流步骤」仅生成可复制 JSON，无持久化）、会话轨迹编译（from_session 的数据源是 journal） |
## Ramp Editor & Approval Countersign (ADR-0346)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **分级方法 (Classification method)** | 编辑器五法闭词表（ADR-0346 WP1）：`quantiles / equal_interval / natural_breaks / std_dev / manual`；自动四法直接复用 `classify_values` 权威实现（零算法重写），`manual` = 服务层校验调用方断点（有限值 / 严格递增 / 恰 k+1 条）后原样采纳。k 域 [2,16]（breaks ≤ 17 = MapSpec 容器上限）；确定性红线：同输入两次输出逐项相等。 | head_tail（在 classify 库内但不进编辑器词表）、聚类（无聚类语义） |
| **色带模板 (Ramp template)** | 「色带 + 分级方法 + 断点」一组一模板（`cartography_ramp_templates`，ADR-0346 WP3）：palette 是目录名字引用或自定义 `#rrggbb` 列表（互斥）；保存前经同源校验 + 图例可构建性裁决（不存半非法模板）；归属 = 本人创建 / 同 owner_token。 | 配色方案（palette 是模板的一个字段非同义词）、符号资产（那是 G40 点符号面） |
| **审批会签 (Approval countersign)** | N 个不同评审者批准才可进入 approved / 允许发布（ADR-0346 WP6）：active 会签配置（`(domain, target_id)` 部分唯一索引——cancelled 行留账不占位）是唯一事实源；approve = 记账式（每评审者一行，重复批准 typed 409），达阈值才翻转状态；人数不足发布 typed 409（进度 n/N 披露）；单审批语义零变化（无配置 = 既有四动作）。 | 联合签发（无文档签名语义）、多数投票（是「恰 N 个」不是过半） |
| **评审委派 (Review delegation)** | reviewer 把本评审周期的批准权**转移**给同项目另一 reviewer 授权成员（或 owner）（ADR-0346 WP7）：理由必填、活跃委派唯一、原评审者自批 409（批准权已转移）；被委派者批准计入会签（delegated_by 委派链入账）；撤回 = active→withdrawn 行态翻转（行不删，审计只增不减）。 | 代理投票（无权重语义）、转发（非通知语义）、跨组织评审（边界外——资格锚定同 project） |

## Workflow notification channels (ADR-0361)

| Term | Definition | Aliases to avoid |
| ---- | ---------- | ---------------- |
| **渠道适配器 (Channel adapter)** | 每渠道只实现「构造请求」（build_request/probe_request）与「判定响应」（classify）两个动作的对象（`notification_channels/`，ADR-0361 WP3）：零网络 IO——出站统一经既有 `http_post_signed`（make_safe_session 会话）；`CHANNEL_ADAPTERS` 注册表按渠道词表索引，词表与注册表失同步即测试红。 | 渠道客户端（适配器不做连接管理）、webhook 处理器（那是入站面） |
| **平台加签密钥 (Platform sign key)** | 钉钉/飞书机器人「加签」安全设置的密钥（ADR-0361 WP2）：发送侧必须持明文（HMAC 算法要求），存 `channel_config.sign_key`；视图一律掩码（`SEC****abcd`），任何接口不回显明文。与 webhook 的「摘要即密钥」（digest-as-key）模型并存——自签对称可验、平台加签非对称。 | 加密密钥（无加密语义）、webhook secret（那是自签密钥） |
| **主机白名单 (Host allowlist)** | IM 渠道目标地址限定各平台官方主机（钉钉 oapi.dingtalk.com / 飞书 open.feishu.cn / 企业微信 qyapi.weixin.qq.com，ADR-0361 WP4）：精确 host 匹配，与既有 SSRF/egress 校验双门串联；白名单外 typed TARGET_URL_REJECTED。 | 域名后缀匹配（是精确 host 不是 suffix）、出站策略（那是 ADR-0202 的另一道门） |
| **摘要节奏 (Digest cadence)** | 邮件摘要的**正文窗口**定义（ADR-0361 WP5）：daily=UTC 当日零点起、weekly=近 7×24h——不是定时任务（仓内无 beat），每条命中投递行照常走既有 attempt 链，正文为窗口内命中事件的汇总。 | 定时发送（无调度语义）、批量重试（attempt 链语义不变） |
| **重试链行自愈 (Retry-chain self-heal)** | 「retrying ∧ next_attempt_at 已过期（+60s 余量窗）∧ self_heal 预算未耗尽」行的自动重入队（ADR-0361 WP6，ADR-0359 首发自愈的续篇）：先扣预算再入队、入队再失败也计入、next_attempt_at 同步推进防重复烧预算、失败证据字段不改写。 | 租约清扫（那是 delivering 行的面）、手动重投（预算耗尽后的兜底） |

## Visual loop closing（ADR-0349）

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **自动取景（auto framing）** | 宿主随产品结果下发 `zoom_to_bbox`，由前端地图命令桥执行并回报 ACK；只移动相机，不改 desired view。 | 模型取景建议 `viewport_hint`；用户手动取景 |
| **收尾豁免（closing exemption）** | 收尾窗口打开后，对产品已组装后的最后一次 `webgis_map_product` 落层调用放行，每回合至多一次（可配）。 | 不是关闭收尾窗口；不覆盖落层以外调用 |
| **表达修复（expression repair）** | 声明比例圆却落成 fill 时，宿主在有界终验中执行一次 fill→circle 与数值半径修复。 | 不改写用户明确指定的填色/热力表达 |

## StoryMap Tour Editor (ADR-0360)

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **导览编辑器 (Tour editor)** | 会话属主在 `/story` 页的可视化导览编辑抽屉（ADR-0360）：章节顺序/增删（按钮 + `Alt+↑/↓` 键盘）、标题/正文/时长、配图（http(s) ≤2048 + 预览）与替代文本（≤512）、可见图层（当前地图图层列表多选 ≤32）、相机关键帧（t 0–1、zoom 0–18、pitch 0–60、bearing ±180、缓动）。保存走**既有**覆盖式规格接口（revision 单调 +1），成功后 GET 回读逐字段比对一致才算保存；422 逐字段回显、草稿保留可重试。入口仅属主可见（owner 令牌，或登录态且当前凭证**成功读取到已保存资产**——GET 与 POST 同挂归属守卫，读取成功即属主实证；compile 兜底不产生证据）；匿名回放只读、播放器行为零变化。 | storymap_author（对话式一次落成的工具面，不冲突）、故事简报面板（ADR-0298 证据化简报，另一数据面）、本地章节编排面板（非编排模式的 localStorage 覆盖面） |
| **当前视角设为关键帧 (Capture current view)** | 从真实内嵌地图实例读取 center/zoom/pitch/bearing 写入**选中的**相机关键帧（该章无关键帧时新建一枚 t=0 落点帧）；数值范围按后端规格在前端先行校验回显。 | 「跳到这一帧」（反向：关键帧 → 地图 fly_to 预览）、地图接管暂停（播放中手势语义） |
| **删章级联 (Chapter delete cascade)** | 删除章节时同步清理：该章全部相机关键帧删除；`linked_widgets[].chapter_id` 指向它的摘回默认空串（widget 本体与数据**保留**——widget 数据是只读面）；该章解说词条（audio_narrative）随章同删（章节是解说唯一锚点，无锚即悬空脏数据）。保存前规格自身自洽（关键帧必须引用真实章节）。 | 删除 widget（不做——会毁只读数据）、图层隐藏（visible_layer_ids 是另一机制） |
| **回读比对 (Read-back verification)** | 保存成功后 GET 规格与发送草稿**逐字段**比对（规范化剥 `asset_revision`/null/缺省差异、两侧同补契约默认），不一致按保存失败处理（草稿保留、错误披露、可重试）；一致才把回读规格写回播放视图。 | 「保存成功即完成」（旧语义的覆盖盲区）、乐观更新（无本地先行落库） |

## Python 执行工作台 v3（ADR-0354）

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **环境声明单元格 (Environment declaration cell)** | `kind='env'` 的工作簿单元格（ADR-0354 WP4）：声明本工作簿需要的第三方包与版本范围（pip 风格行）。运行代码单元格时服务端做**只读**可用性检查（`importlib.metadata` + packaging SpecifierSet，检查在服务进程 —— 沙箱同解释器前缀）；缺失或版本不符 → typed `PYTHON_ENV_UNSATISFIED` + 结构化缺失清单（missing / version_mismatch）并拒绝运行后续代码单元格。声明文本永不作为代码执行、不进沙箱、绝不安装。 | 包管理器（无安装接口）、依赖面板（那是运行后内省投影）、requirements.txt（不落盘为文件） |
| **运行锁 (Session run lock)** | 跨实例会话级运行互斥（ADR-0354 WP3）：DB 租约行 `python_exec_session_locks`（session_id PK / owner / run_id / lease_until）；acquire=INSERT（占用时按租约过期接管）、renew=持有者条件续约、release=幂等删除（先 rollback 再释放）。另一实例持锁 → 同步 409 `PYTHON_RUN_LOCK_BUSY` / 异步排队等待（等待期给 queued 行续租约，防被持锁实例的清扫器误扫）；锁存储失联 → 同步 503 / 异步 typed 失败 `PYTHON_RUN_LOCK_UNAVAILABLE`（≠ 锁被占用）；持有者丢失（进程退出 / 租约过期）→ 锁被接管 + 看门狗取消本进程任务并以 `PYTHON_RUN_LOCK_LOST` 披露（用户主动取消优先于该披露）。 | submission_lock（进程内 asyncio 锁，仍保留做单进程 FIFO）、distributed_lock 的 sessionlock（key 空间不同，勿混用）、workspace lock（沙箱执行体锁） |
| **执行时指纹复核 (Execution-time fingerprint recheck)** | 异步 script_path 运行在认领后、执行前重算工作区脚本指纹与行上 `code_sha256` 比对（ADR-0354 WP2）：不一致 → typed `PYTHON_RUN_FINGERPRINT_MISMATCH` 拒绝执行（不运行被改过的脚本）。inline 代码随内存 payload 不漂移（重算必然一致）；指纹缺席的行诚实放行。 | 代码签名（无身份语义）、审计指纹（同源但复核有拒绝语义） |
| **产物直接出版 (Direct artifact publish)** | 工作台 GeoJSON 产物经既有出版链出版（ADR-0354 WP5）：`POST /python/runs/{run_id}/publish` 转发 `create_draft` + durable publish job + 血缘补边（`publication:{id}`，inputs=导出 ref + geojson ref）。fresh 会话先离线预演（不落盘）再落最小 spec；已有 spec 不含图层 → typed 422 引导先走制图面板。**出版范围恰为所选产物**：spec 还有其他可投影层 → 422 `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`（引导地图出版面板选范围）；所选层源失效 → 422 不建任务。表格 / 图表产物 typed 422（无出版按钮）。license 必须由作者显式声明（前端确认表单；后端 `license_unknown` 门与地图出版同一道）。 | 第二套出版流程（不存在——全转发既有链）、导出（download 短时引用 ≠ 对外出版物）、用于制图（生成制图草稿而非出版物）、地图出版面板（多图层范围选择的权威面——工作台入口只出版单个产物） |
| **轮询恢复 (Polling restore)** | 切 tab / 整页刷新后对在途异步运行的轮询接续（ADR-0354 WP6）：在途清单 `{runId, cellId, sessionId}` 进程内 ref + sessionStorage 双写；挂载时合并恢复——仍 queued/running 以记录自带会话 id 恢复轮询、已终态直接合成结果，两条路径同一数据面（产物经 outputs 端点补齐）；只轮询、不重复提交；完成结果直接落会话缓存（卸载期间完成也不丢）。 | 重新提交（明确禁止）、会话恢复（单元格流跨整页刷新不恢复——模块缓存只覆盖 tab 切换） |
| **导览站点 (Tour station)** | 受控导览的最小单元（ADR-0357 WP5）：必填 `title` / `narrative` / `center`，可选配图（仅 http(s) 公开图源）与机位（center/zoom/pitch/bearing——越界夹取 zoom [0,18]、pitch [0,60]、bearing [-180,180]，缺省自动补 15/45/0）；1~32 站一次落成会话 StoryMap 资产（`build_tour_spec`），每站一章 + 一枚 t=0 落点关键帧；读取走 `GET /storymap/sessions/{id}/spec`（归属守卫 + `session:read` scope + StoryMapSpec 响应模型）。 | 图层（站点不是地图图层）、章节（chapter 是站点在 spec 中的投影）、POI（无叙事/机位语义） |
| **取数白名单 (Public fetch allowlist)** | `fetch_external_json` 的主机白名单门（ADR-0357 WP2）：唯一事实源 = kernel `public_data_hosts()`（内置免 Key 公开数据源清单 ∪ `DATA_FABRIC_PUBLIC_HOSTS` 环境扩展，`*.suffix` 通配）；仅 https 且主机在名单内才放行，重定向逐跳过同一道门（白名单外不跟随，跳数帽 5）。默认清单**不扩大**（扩面属运维配置），清单内容被测试逐项钉住——扩大多数必须同时改测试。 | SSRF 私网拒绝（正交且更前置：白名单放行也过不了私网/元数据门）、fake-ip 豁免清单（同一数据源、只服务代理保留段豁免谓词）、egress 策略 allowlist（URL/host 级策略闸，另一层） |

## Python 执行工作台 v4（ADR-0358）

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **排队行续租 (Queued-row lease renewal)** | 仍在进程内 FIFO 队列里未出队的运行行的租约保活（ADR-0358 WP1；R3-2 修复）：每会话一个续租 task（宽限期 1/3 周期），条件 UPDATE（仅 `status='queued'`）把 `lease_until` 推到 now+宽限期。队列空即退出、enqueue 再启；task 取消直接上抛（不吞取消）；进程退出即停 → 行按既有宽限期被他实例收敛。修复「多实例下他实例清扫器把排队行扫成 EXECUTOR_LOST」。 | 等待环心跳（只覆盖已出队、等跨实例锁的行——两段接力口径）、孤儿清扫（宽限期本身不变长）、看门狗续锁（那是 python_exec_session_locks 的续约） |
| **环境锁 (Environment lock)** | 一次运行**实际 import** 的第三方包与版本的固化（ADR-0358 WP2）：数据源 = 沙箱内省的 sys.modules 差集 + importlib.metadata 版本（帽 100），落 `python_exec_runs.env_lock`；可查看 / 复制；再次运行可 `verify_env_lock_run_id` 引用持锁运行做只读校验（缺失 / 版本不符逐项列出，`PYTHON_ENV_LOCK_MISMATCH` 拒绝）。内省缺席 typed 422 不伪造锁。**只读，绝不安装。** | 环境声明（那是提交前的声明检查）、锁文件格式（不导出 pip格式文件——只在界面查看/复制）、包管理器（无安装接口） |
| **运行对比 (Run comparison)** | 两次运行的结构化差异只读投影（ADR-0358 WP3）：脚本指纹（相等且非空才 same）、输入引用、产物清单、变量摘要（名/类型层面）、导入包（名/版本层面）、耗时 delta。`GET /runs/{a}/compare/{b}` 双 get_run_row 会话域守卫。 | 审计日志比对（不比较输出文本）、diff 工具（无代码文本可比——原文不落库）、state 面板（那是单运行投影） |
| **回放草稿 (Replay draft)** | 历史运行 → 只读运行草稿（ADR-0358 WP4）：带入原脚本 / 输入引用 / 环境声明，**不建行、不自动执行**；用户确认后提交并携带 `replay_of` → 新运行记录落 `replay_of_run_id` 标注来源。代码来源三级如实披露：工作区脚本（服务端读文件）→ 本机草稿记忆（工作台 inline 运行提交时本机记住 run_id→代码；横幅注明「取自本机」）→ 诚实空码格（inline 原文未落库且本机无记忆）。 | 重新运行（回放零副作用）、代码落库（隐私口径不变）、模板 / 参数化（草稿是普通单元格） |
| **依赖图预览 (Dependency graph preview)** | 单元格流 → 另存工作流将生成的步骤与依赖边的只读投影（ADR-0358 WP5）：与 `save_flow_as_workflow` 共用同一 AST 推导（`preview_flow_graph`）；前端原生 SVG 呈现，节点键盘可达（↑↓/Home/End + aria）。动态 globals / eval 无法静态捕获的口径不变。 | 工作流保存（preview 不落库不校验 DAG）、运行记录血缘（那是 publication 链）、变量查看器（那是 state 面板） |
| **本地草稿 (Local draft)** | 未保存单元格草稿的浏览器本地存储（ADR-0358 WP6）：按会话键控（`geoagent-python-workbench-drafts:{sid}`）、帽 30 格 / 256KB（超帽丢最旧）、可清除；整页刷新后恢复并横幅披露（服务器历史仍是权威视图）。会话未选中时仅当**恰一个**会话有草稿才恢复（横幅注明来源会话；多会话不猜）。恢复守卫不覆盖用户已输入内容。 | 模块缓存（tab 切换面）、sessionStorage 在途清单（轮询恢复面）、运行历史（服务器权威视图） |

## QA25 product channel user-wins (ADR-0364)

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **数据语义兼容矩阵 (Data semantics compatibility matrix)** | categorical（簇 id/分类属性）× 主表达模型的硬裁决面（ADR-0364）：categorical × 密度族表达（visual_heatmap/hotspot/kde）→ 冲突并排除出模板选择（typed `excluded_data_semantics` 证据）；语义信号只认 query 显式措辞（`data_semantics_from_query`）与 typed 聚类块（`style.cluster`/`metadata.cluster`/`producer_tool=spatial_cluster`），未知语义不裁决（存量零变化）。 | 表达钉选（user pin 是另一层——平台构图热图不 pin）、heatmap_guard（点数/几何守卫，正交）、产品通道封禁（战役处方绕过，已被本矩阵取代） |
| **密度能力 opt-in (Density analysis opt-in)** | `optional_analysis` 中的 `kde_density`/`hotspot` 仅当 query 显式点名密度语义才注入计划（ADR-0364）；被跳过能力显式落 `plan.skipped_capabilities` 审计面（迁移 0133 持久化）。密度身份配方（point_density，能力在 preferred_analysis）不受门约束。 | 计划抗命授权（agent 执行纪律，正交）、年历类裁剪（既有 drop 先例，同缝）、参数名交叉校验（rerun 通道的另一道门） |
| **实测物化事实 (Measured materialization fact)** | 帧视窗 resolved 事实由三道实测门派生（ADR-0364）：runtime lastError / patch 在途 / 期望层 vs `getAppliedSpec` 物化差集——不再回填 desired（r27/r4 徽标漂移根因）；缺层帧 typed `materialization_incomplete`。 | desiredSpecRevision（期望对照目标，非事实）、快照 revision（捕获时版本，合法不同步）、stale 态（事实落后 desired 的正常态） |

## Generated files delivery closure (ADR-0365)

| 术语 | 定义 | 不混淆 |
|---|---|---|
| **显式截断探针 (Explicit truncation probe)** | temporal 目录截断判定（ADR-0365）：producer 以 store 公开导出面精确计数全部可读 job 状态，`总数 > 50` 才 truncated（恰好 50 不再假阳性）；`meta.truncated_sources` 披露不变。 | store 内部帽（list_jobs 切尾——语义不变）、atlas/batch 单源行帽（各自独立）、探针失败退窗口长度（诚实保守） |
| **一键重铸 (One-click re-mint)** | 票据 typed 409（字节身份变化）/410 → 面板 typed 通知 + 重铸按钮（ADR-0365）：重新铸票取当前版锚，TTL/签名域不变。过期票保持 404 fail-closed（#2311/J3 安全姿态，不泄漏票据状态）。 | 断点续传重放（TTL 内合法）、签名域放宽（明确不做）、owner rotate 404（安全失效，非过期） |
| **逐权威保留语义 (Per-authority retention note)** | Agent `check_download_eligibility` 工具的 refs-only 披露（ADR-0365）：batch staging 30min/帽 8、exports 目录策略、delivery receipt 生命周期、其余 authority_managed——不返回任何凭据/路径。 | GC 通道（本线零新增）、目录投影状态（工具面是资格查询非投影）、下载动作（用户面完成） |
