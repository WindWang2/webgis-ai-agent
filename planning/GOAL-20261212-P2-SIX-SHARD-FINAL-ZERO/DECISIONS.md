# DECISIONS — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

逐例分诊记录。分类 ∈ {测试过期, 产品回归, 环境假设, 基线需重钉, 派生物 staleness,
harness 顺序泄漏, 跨波同步请求}。每例先分诊后动手；证据附实测输出。

## D1. `tests/test_import_boundaries.py::test_real_tree_has_no_boundary_violations`
（分片 4 稳定核成员 import_boundaries×1；12-12 红灯清单 §二 在册；本机 `55aff956c`
单跑实测红）

- **分类**：跨波同步请求（P5 域文件的一处惰性 import 触发 ADR-0216 h01 零容忍门）。
- **证据**：`pytest tests/test_import_boundaries.py -q` 实测
  `test_real_tree_has_no_boundary_violations` FAILED，stderr 两条违规全部指向
  `app/services/chat/portable_session.py`（`import app.api.routes` +
  `import app.api.routes.session_model_views`，同一 import 站点 ：417 计两条）。
- **机制**：`export_import_probe()`（pi_doctor continuation 域健康探针）函数级惰性
  `from app.api.routes import session_model_views as _smv`，try/except 包裹，仅
  introspect `router.routes` 的 path 列表（`/export`、`/sessions/import` 在场性）。
  P5 commit `9488259cd`（12-10）整文件引入。h01 门契约明文「零容忍，含函数级懒导入
  —— #1541/#1542 的真实形态就是函数体内 import」，与 P3 D3 处理过的
  data_plane_boundaries 扫描器（只钉 import-time 层）**口径不同**，不可复用其精度
  收窄论证；负向 fixture #2 明确要求函数级懒导入违规必须 FAIL——检测语义零弱化。
- **候选处置对比**：
  a. 产品修复（下沉 app/contracts 或注入路由表）→ 需改 P5 新功能文件行为面 +
     `app/api/routes/session_model_views.py`（P1 #2411 已改过鉴权守卫），越权面更大。
  b. **门自带逃生口（采纳）**：import 行内 `# h01:allow <理由>`（门错误信息明文
     「确属遗留无法即刻修复的，行内 h01:allow 并在 PR 说明」）+ 同步
     `test_allow_escape_hatch_unused_in_repo`（其 docstring 明文「用了必须在 PR
     说明并同步此处」——把「全仓 0 处」收紧为「恰好登记过的 1 处 + 计数钉死」）。
  - 处置 b 为单行注释、零行为变化、可 revert 单 hunk；PR body 顶部单列跨波同步
    请求（P2-F2 / P3 P1-1 先例），请 P5 owner 知悉；若反对可 revert 该注释 hunk +
    测试同步 hunk（回滚后该例回红，性质=基线红）。
- **行为面**：零产品改动；边界检测语义不变（负向 fixture 与 real-tree 扫描全部
  保持）；逃生口从「未登记」变「1 处已登记且计数钉死」。

## D2. `tests/unit/gis_context/test_revalidation_scenarios.py` ×4
（分片 4 稳定核 gis_context/revalidation×4；本机 `55aff956c` 单跑 4 failed 实测）

- **分类**：测试过期（产品契约升级未随动）。
- **证据**：单跑 `-q -rfE`：`test_closed_loop_through_hotpath` /
  `test_revalidation_flag_off_restores_prior_behavior` / `test_cross_session_continuation` /
  `test_tool_shaped_entries_resolve_scope_server_side` 4 例全红，失败签名一致：
  AOI 漂移（`_mapspec(aoi_shift=0.35)`）后 `rc.stale_fields == 0` /
  `stale_reason_kinds == []`。
- **机制**：`git log -L` 铁证 `24655bf3a`（11-13，fix(agent): stop viewport
  pans, prompt sums, and assumed CRS from lying）把 `observe_session` 的 AOI
  漂移检测守卫从 `obs.aoi_bbox is not None` 收窄为
  `… and not obs.aoi_is_viewport`（commit message 明文「Viewport pans do not
  invalidate an analysis extent」）——视口平移（pan）不再触发 AOI 失效，显式
  `analysis_aoi`（`_bounds_of` 的 `{"bounds": [w,s,e,n]}` 形状）是唯一漂移信号
  通道。4 例测试全部经 mapspec `view.center` 平移（= 视口 pan）驱动漂移，仍钉
  11-13 前旧语义。
- **处置**（只改测试）：新增 `_aoi(aoi_shift)` 助手返回显式
  `{"bounds": [104+shift, 30.4, 104.5+shift, 30.8]}`，4 例的 `state` 注入
  `analysis_aoi`（turn 1 用 shift=0 建 basis，turn 2 用 shift=0.35 漂移）——
  漂移信号走契约保留的显式分析范围通道；**全部断言原样**（stale 检测、
  `basis.aoi` 归因、restore 路径、flag-off 行为、跨会话共享）。mapspec pan
  保持不变（它按新契约应不再产生漂移——若误判为漂移会被 turn-1 相同世界断言
  `rc1.stale_fields == 0` 抓住，测试反而更强）。
- **行为面**：零产品改动。

### D2 附录：`test_tool_shaped_entries_resolve_scope_server_side` 背后的产品回归（已修）

AOI 通道修正后该例仍红，继续取证发现两层叠加：

- **契约加固（保留）**：`0122fd956`（#2062）起 scope 门不再用 mission 自身记录
  代填 project —— 省略 project 对 project 域 mission 恒 `scope_mismatch`
  （"Missing owner ids fail closed"）。测试改钉加固后的契约：省略 →
  `(False, "scope_mismatch")`，外来 project → `scope_mismatch`，显式
  `project_id="prj-1"` → `(True, "")`。
- **产品回归（修复）**：`app/tools/context_revalidation_tools.py` 的
  `webgis_context_bind_mission` / `webgis_context_revalidate` 自加固后**从未把
  服务端绑定的调用方 project 传给服务**（两个服务调用都没有 `project_id=`）
  —— 对所有 project 域 mission，两个工具自 0122fd956 起永久返回
  `scope_mismatch`。修复：新增 `_caller_project_id()`（`best_effort` 包裹，
  优先级 `ToolExecutionContext.project_id` → `RuntimeContext.project_id` → `""`），
  两处服务调用透传 `project_id=_caller_project_id()`。模型传入值永不参与。
- **回归守卫**：`tests/test_context_revalidation_tools.py::
  test_context_tools_thread_server_bound_project`（无上下文 → `""`；
  `ToolExecutionContext` → `"prj-ctx"`；`RuntimeContext` 回退 → `"prj-rt"`；
  scope 退出后无残留）。16 passed（两遍）。

## D3. `tests/unit/gis_harness/representation_binding/test_binding_taxonomy.py` ×2
（分片 4 稳定核 binding_taxonomy×2；本机单跑 2 failed 实测）

- **分类**：测试过期（taxonomy 表缺新 intent 条目；fail-closed 闸按设计红）。
- **证据**：`assert_taxonomy_covers_registry()` raise：
  `['ApplyFlowProductIntent', 'ApplyTrajectoryProductIntent',
  'PatchLayerLabelAuthoringIntent']` 三个 registry intent 无显式分类条目。
- **机制**：三 intent 系近期功能线（G16 要素级标注 v2.1、OD flow / trajectory
  产品 apply）注册进 `mapspec/mutation_registry`，taxonomy 表未随动；闸设计即
  「新增 intent 未登记 → raise，绝不静默漏分」。
- **处置**（只改产品域词表文件 taxonomy.py 的表，行为面=补登记）：
  - `PatchLayerLabelAuthoringIntent` → `("requirement_significant", "layer_style")`：
    要素级标注属 docstring 类 1 明文的「标注策略」面，与 `PatchLayerStyleIntent`
    的 paint 补丁同层（MapSpec 权威、requirement 不镜像）；
  - `ApplyFlowProductIntent` / `ApplyTrajectoryProductIntent` →
    `("data_science", "none")`：session-owned 分析产品上图的取数/产品面，与
    `SetFrameProductIntent`（G15）+ `UpsertLayerIntent` 先例同判（产品语义契约
    与 representation binding 正交，不进 C4 投影）。
- **行为面**：新 intent 从「未知 kind→unbound 兜底」变显式登记；已有 intent
  分类零变化。

## D4. `tests/test_model_metadata_registration.py::test_alembic_env_imports_every_table_module`
（分片 4 稳定核 model_metadata×1；本机单跑 1 failed 实测）

- **分类**：产品回归（他波合并缺陷：P4 #2413 新模型模块漏接 migrations/env.py）。
- **证据**：`migrations/env.py 缺少模型模块 import: ['atlas_approval',
  'workflow_budget']`——测试断言「autogenerate 会把这些表当作 metadata 不存在
  并生成 drop_table（数据丢失）」。两模块 = P4 #2413（atlas v5 approval +
  workflow v5 budget）带入。
- **处置**（产品接线修复）：`migrations/env.py` 补 `atlas_approval`、
  `workflow_budget` 两行 import（与既有表模块 import 同款）。migrations/env.py
  非任何波所有权文件（迁移基础设施，P1 占的 0118_* 迁移文件不涉及）。
- **行为面**：env.py metadata import 面补齐，零迁移文件改动、零行为变化；
  防真实数据丢失（autogenerate drop_table）。

### D4 补注（风险口径更正）

初稿把风险写成「autogenerate 会 drop_table」。复核实现：`migrations/env.py` 另有
F-09 兜底遍历（对未被显式 import 的表模块做发现），**真实丢表风险低于初稿**；
显式清单是该守卫测试钉住的契约（"every table module is imported explicitly"），
本例性质为「P4 #2413 新模型模块漏接显式清单」的接线缺口。处置不变（补两行 import）。

## D5. `tests/unit/gis_harness/test_workflow_guards.py::test_catalog_matches_registry`
（分片 4 稳定核 workflow_guards×1；本机单跑 1 failed 实测）

- **分类**：派生物 staleness（WP6 面）。
- **证据**：`docs/workflows/workflow-catalog.md` 的「try 内容指纹」
  `55218fdbd910fb5b…` ≠ `render_catalog()` 实产 `f7ba9ec0e68def97…`（余文一致）。
- **机制**：工作流内容变化（#2413 P4 workflow v5 面）后派生 catalog 未随提交
  再生成。
- **处置**：按测试头注命令 `python scripts/gen_workflow_catalog.py` 再生成；
  diff 预期仅指纹行（加性/一致性变化），归 WP6 统一执行与复核。
- **行为面**：零产品改动。

## D6. `tests/unit/test_pi_abi_adversarial.py::test_kill_switch_dump_and_surface_match_master`
（分片 4 稳定核 pi_abi_adversarial×1；本机单跑 1 failed 实测）

- **分类**：测试过期（等式断言钉在「registry 无破坏性工具」的旧世界）。
- **证据**：v2（kill-switch ABI off 旧面）与 v4（ABI on spawn 面）工具名集合差 =
  `{'webgis_query_view_delete'}`（v2 多出）。断言本体注释自述前提：
  「the destructive/over-budget exclusions only bite when such tools exist」。
- **机制**：`webgis_query_view_delete` 系 spatial-query 线（`7f768aa99` WP4a）
  新增的 `side_effect == "destructive"` 工具；`pi_surface_receipt.py` 的
  `DROP_DESTRUCTIVE`（「tier-3/destructive 的前门本就不存在——逐出」）在 ABI on
  面合法逐出它，而 ABI off 的 v2 dump 全量列出。方向性排除（v2 ⊇ v4）是契约；
  等式断言随破坏性工具的存在而失效。
- **处置**（只改测试）：`==` 改 `⊆`（v3/v4 工具名集合 ⊆ v2 集合），注释钉
  DROP_DESTRUCTIVE/DROP_SPEC_OVER_BUDGET 的单向逐出语义；v2 侧的超集性质保留
  全部原有断言（version 键集、default_active、spec 有无、receipt 不铸币、
  qualification 缺席）。
- **行为面**：零产品改动；断言从「恰好相等」改为「子集 + 排除方向钉死」，
  检测强度等价（超集回潮仍会红）。

## D7. `tests/test_generated_files_journeys.py::test_j2_cancelled_delivery_never_mints_url`
（#2414 D17 移交的「产品契约缺口」；本机单跑 52s 1 failed 实测复现）

- **分类**：测试过期（**#2414 的分诊修正**：非产品契约缺口，而是测试自身取消
  轮询缺 commit——「产品缺陷」假象由此而来）。
- **证据**：单跑失败残留 URL `/api/v1/data-delivery/jobs/1/download`。
  - `DurableJobStore.request_cancel_sync(db, job_id)` **不内部 commit**
    （`app/services/jobs/store.py:735` 只做 caller 事务内的 UPDATE）；
  - j2 测试 ：273-274 的轮询 `with SessionLocal() as db: request_cancel_sync(…)`
    **无 `db.commit()`** → 上下文退出回滚 → 取消从未落库 → 作业合法跑完
    completed → 目录铸币（下载路由对 completed 行 200，广告与终态完全一致）；
  - 仓内既有纪律对照：`tests/integration/test_georeferencing_jobs.py:216-217`
    与 `tests/coordinate_operations/test_execute_flow.py:424-425` 均为
    `request_cancel_sync(db, …); db.commit()`；
  - 产品侧合同自证：`lifecycle.ALLOWED_TRANSITIONS` 的 cancelling 仅可达
    {cancelled, failed}（:137-138「cancelling 绝不走向 completed」）；
    `mark_succeeded_sync` 对 cancelling 回落 confirm_cancelled 并返回
    cancelled → worker 侧 `discard_final`（service.py:707-711）。「晚到
    success 不复活」契约在产品侧完备。
- **处置**（只改测试）：取消轮询补 `db.commit()`（对齐仓内同款调用点纪律）。
  此后取消真正落库：worker mark_succeeded 收敛 cancelled → discard_final →
  目录 pending 组项 `download_url=None`，全部既有断言原样成立。
- **行为面**：零产品改动；#2414 披露的「交付面专项缺口」在修正分诊后撤销
  （PR body 单列向 P2/P5 所有者披露本修正）。

## D8. 派生物 staleness 族（WP6；55aff956c preflight 实测全证据）

- **分类**：派生物 staleness（四路证据，2026-12-12 本机 `check_integration_preflight`
  实测）。
- **证据**（preflight report 逐项）：
  1. `adr_watermark`：`docs/adr/0339-…: 引用不存在 scripts/model_catalog_drift_check.py`
     —— P5 #2412 ADR-0339 WP6 声明的脚本未落库（#2414 跨波披露在案）；
     波及 `tests/integration/test_quality_v3_coordination.py::test_referenced_files_ratchet_no_new_dangling_on_master`
     与 `test_preflight_full_pass_on_master`；
  2. `generated_staleness`：`QUALITY_MANIFEST.md` + `quality-manifest.json` 输入
     指纹已变（#2412–#2415 改动 app/tests 面后账本最后一次 --update 停在 P1 #2411）
     —— 波及 test_quality_v3_release 的「现场闸全绿」前提；
  3. `generated_hand_edits`：`app/extensions/webgis-tools/strict-tool-manifest.json`
     输入未变但内容被改（#2412 工具描述瘦身的落盘形态与生成器产物不一致）；
  4. `tests/unit/gis_harness/test_workflow_guards.py::test_catalog_matches_registry`：
     `docs/workflows/workflow-catalog.md` try 指纹漂移（见 D5）。
- **处置**（全部按各产物生成器再生成，拒绝手改）：
  - 新增 `scripts/model_catalog_drift_check.py`：按契约文档实现（PI_RUNTIME_CONTRACT
    §20.4 / PI_UPSTREAM_COMPAT_MATRIX H20 / workflow 调用签名 `--manifest
    --baseline-key --github-output --body-file`；exit 0 无漂移 / 2 漂移 / 3 无法判定；
    只报告不升 pin）。**分类注**：这是 P5 #2412 的合并缺陷（声明未落库）补交付，
    新文件不属 P5 禁改面（该文件本就不存在）；PR body 单列披露。
  - `python scripts/gen_quality_manifest.py`（QUALITY_MANIFEST 双件）；
  - `python -m app.services.chat.pi_strict_hygiene --dump-manifest …`（strict-tool-manifest
    回到生成器权威——手改内容如与代码事实一致则字节不变，不一致则以生成器为准）；
  - `python scripts/gen_workflow_catalog.py`（workflow-catalog.md，D5）；
  - `python scripts/check_generated_staleness.py --update`（账本记账）+
    复核；`gen_release_readiness.py --check` 过闸。
- **行为面**：零产品代码改动；派生文件 diff 预期加性/一致性（指纹与账本字段）。
- **lockfile 步骤豁免注**：`requirements.lock` 属 P1 所有权（本波 diff 禁含），
  refresh_derived_artifacts.py 的 lockfile 步骤不执行；若上游 PyPI 在基线后漂移
  导致 lockfile-freshness 闸红，属 P1 时间耦合闸（#2414 D17 同披露），本波如实
  记录不代修。

## D9. `tests/unit/test_debt_ratchet.py::TestCheckGate::test_checked_in_baseline_passes`
（分片 6 面；本机单跑 1 failed 实测：`dict_str_any: 9530 > baseline 9484 (+46)`）

- **分类**：跨波所有权依赖（P1 棘轮面；本波禁改 P1 棘轮基线 + 禁改 P4/P5 新功能
  文件 → 双边界下不可修，如实披露 + 依赖 P1 并行波）。
- **证据**（本机逐文件 diff，基线 commit `8f60eeeae` 的 scratch 树逐文件对账，
  sum=+46 精确闭合）：P4 #2413 面 +29（workflow_runtime/run_costs +7、
  workflow_runtime/portable +6、atlas_jobs +5、workflow_templates +4、
  atlas_batch/qa_report_diff +3、template_market +2、approvals +1、budgets +1）；
  P5 #2412 面 +12（session_context_views_schema +6、chat/portable_session +3、
  chat/model_runtime/routing +3）；#2410 年鉴补图面 +5（local_yearbook.py 经
  3fc7a342b 于 P1 基线之后进入 master——见「NOT ancestor」实测）。
- **机制**：#2414 只补了 14 个 def 注解（压降未注解 def 面），对 dict_str_any
  注解计数面无效（该计数按显式 `dict[str, Any]` 注解出现计）；消除 +46 需把
  P4/P5 新代码的 dict 注解改为 TypedDict/model —— 属 P4/P5 新功能文件行为级
  重构，越本波边界；抬基线属 P1 棘轮所有权（任务书明令禁改）。
- **处置**：本波零触碰 `scripts/debt_ratchet_baseline.json` 与 P4/P5 文件；
  DEDUP_MATRIX 单列「P1 并行波补账项」；rebase 时复核 origin/master 是否已含
  P1 清偿（含则分片 6 复跑该文件自绿；未含则红灯清单如实登记该格为
  「P1 并行波所有权面，本波实测 +46 在案」——不以任何形式伪装归零）。
- **行为面**：零改动。

### D9 终态（12-13 复核）

- 工作树实测 `debt_ratchet.py check`：`dict_str_any: 9530 > baseline 9484 (+46)`，
  本波改动**零新增** `dict[str, Any]`（新增测试与产品改动均用具体类型）。
- origin/master 截至 12-13 12:10 仍为 `55aff956c`；P1 并行 PR #2416 仍 OPEN 且其
  改动面含 `scripts/debt_ratchet_baseline.json`（即 P1 正在重钉该基线）。
- 结论：本波边界内不可清偿（基线文件归 P1、+46 所在文件归 P4/P5/#2410），
  分片 6 终验如实保留该格为 **1 例 P1 所有权残余**，不以任何形式伪装归零；
  #2416 合入后 rebase 即自绿。

## D10. `tests/unit/test_multi_pod_turn_ownership.py::test_multi_pod_active_turn_redis_coordination`
（分片 1 基线 pass1 实测；本机单跑同红 = 确定性）

- **分类**：测试过期（产品 multi-pod owner-check 升级后值格式未随动）。
- **证据**：`assert 'cachyos-3080:turn-pod-a' == 'turn-pod-a'` —— 产品
  `register_turn`（`app/services/chat/pi_turn_context.py:678`）自 `6777ad508`
  起存 `{instance_id}:{turn_id}`（Redis 登记值带实例前缀；`unregister` 的 Lua
  同时接受新旧双格式，owner-checked 不误删；`is_active` 经
  `_parse_stored_turn` 解析前后缀）。测试 ：51 仍断言裸 turn_id。
- **处置**（只改测试，:51 一处断言）：改钉新契约格式
  `stored == f"{pi_turn_registry._instance_id()}:{tid}"`（实例前缀非空 +
  turn 段精确相等），注释记录 6777ad508 值格式升级与双格式兼容面。
- **行为面**：零产品改动。

## D11. `tests/unit/gis_tool_conformance/test_live_registry_audit.py::test_live_registry_completeness_ratchet`
（分片 1 基线两遍同红；本机单跑同红 = 确定性；`binding_unbacked` 255 > ceiling 254）

> **本节结论已被实测推翻并更正**：初稿判定为「基线需重钉 254→255」并落过该改动，
> 后续取证证明是误诊，改动已撤回（文件恢复为 origin/master 原文）。以下为终稿。

- **分类**：产品回归（#2410 合并带入的注册缺陷，见 D21）—— **不是**基线账差。
- **证据**：对 255 个 binding_unbacked 逐名对账，与 P1 合并点相比只多出一个名字：
  `map_local_yearbook_choropleth`（#2410 `3fc7a342b` 新注册的工具），其算法
  `local_data_query` 的 `_platform_binding` 候选表未登记该工具 → 计数 +1。
  初稿的「P1 WP8 +143 算术差 1」推断不成立。
- **处置**：修产品（`platform.py` 候选表补登记 + 孪生测试表同步，见 D21），
  `binding_unbacked` 回到 **254**；`_CEILINGS` 上限 **保持 254 不动**。
- **撤回说明**：254→255 的重钉是「棘轮上限只增不减」的违例，且建立在错误诊断上；
  已 `git restore` 回 origin/master 内容。实测前后值：修前 255 > 254（红）→
  修后 254 ≤ 254（绿），上限零变化。
- **行为面**：上限未放宽；多登记一条真实存在的平台绑定。

## D12. `tests/quality/test_generated_artifact_graph.py::test_ledger_is_current`
（分片 1 基线 pass1 实测；本机单跑同红 = 确定性）

- **分类**：派生物 staleness —— 归 D8/WP6 统一再生成（QUALITY_MANIFEST 双件
  stale → 账本 --update）。
- **证据**：`check_generated_staleness.py` 输出两条 stale（见 D8）。
- **行为面**：零产品改动。

## D13. `tests/unit/test_geocompute_v7_cluster.py::TestSchedulerGating::test_gpu_run_holds_without_gpu_worker`
（分片 1 基线 pass1 实测红；本机单跑 1 passed = 负载/顺序面）

- **分类**：harness 顺序面（单跑绿、分片负载红；#2414 D17「gpu_worker_holds
  单跑绿，顺序面」同项）—— 归 WP7 深挖（同 pass2 + 逆序证据定位毒源）。
- **证据**：分片 traceback `assert 'failed' in ('leased', 'running')`；pass2
  同集不重现（pass1 4F / pass2 3F，gpu 例缺席）= 两遍翻转；单跑 4/4 全绿。
  机理：`stats["dispatched"] == 1` 后紧跟的状态读取与 coordinator 池线程的
  `_execute_run`（`_pool.submit` → fenced 终态落库）合法竞态 —— 分片负载的
  线程调度差使读取落在终态落库之后（旧断言意外钉了执行体相位）。
- **处置**（终稿，只改测试）：原断言 `status in ("leased", "running")` 把执行体
  相位（coordinator 池线程尚未落终态）当成了契约。改为两条与相位无关的断言：
  ① `run_started` 事件已在 `RunEventStore().window(rid)` 中（派发确实发生）；
  ② `store.get_run(rid)["status"] != "queued"`（claim 已落地；queued 只在 5s
  lease 过期 reclaim 后重现，读取窗口内不可能）。`stats["dispatched"] == 1`
  与 `waiting_resource == 1` 保留原强度。该例在确定性执行体下恒为
  `NODE_FAILED`（`_plan()` 的 FILTER 节点缺谓词），旧断言只在「终态尚未落库」
  的调度窗口内才碰巧成立。
- **复验**：v7 cluster 全文件 + simulation + v6_routes 81 passed / 1 skipped（两遍）。
- **行为面**：零产品改动。

## D14. `tests/unit/test_gc_process_recovery_review.py` ×3
（分片 6 面，#2414 D17「spawn-under-pytest 环境面」移交项；本机单跑 3 failed 实测）

- **分类**：测试过期（**#2414 的分诊修正**：非 spawn-under-pytest 环境面，而是
  stub lambda 签名过期——本机 standalone spawn + app import 实测 exit 0 正常，
  spawn 机制本身在本机可用）。
- **证据**：`test_process_death_after_move_can_resume_and_restore_same_plan`
  单跑失败 `assert process.exitcode == 71 → assert 0 == 71`（子进程跑完全程
  正常退出）。进程内探针（同 setup、patch 换 `lambda *args, **kw`）实测
  `_stage_file` 分支命中、plan 落 executing。根因：产品
  `gc_plan.py:315` 自 d3695d42a/45393a075 起调
  `candidate_still_cold(db, entry, path, org_id=plan.org_id)`（租户授权收口），
  测试 stub `lambda *args: (True, 'cold')`（:31 与 :51 两处）不收 kwargs →
  TypeError → 被 `_execute_plan_locked` 的逐对象 `except Exception` 吞成
  errors.append → 计划「正常」跑完 → 子进程 exit 0 ≠ 71。
- **处置**（只改测试）：两处 stub 改 `lambda *args, **kwargs: (True, 'cold')`；
  另两例（live_executor_excludes_retry_rollback_and_purge /
  recovery_never_overwrites_new_bytes_at_original_path）修复后复跑核对是否
  同根因。
- **行为面**：零产品改动。

## D15. `tests/integration/test_skill_api.py::TestSkillListAPI` ×2
（分片 2 基线 pass2 实测（该分片首次覆盖）；本机单跑 2 failed / 1 passed 复现）

- **分类**：测试过期（#2388 M3 optional-auth 严格化 + security F-07 实时身份
  复核后的夹具缺口）。
- **证据**：`test_list_skills_empty` / `test_list_skills_returns_loaded_skills`
  对 `/api/v1/chat/skills` 带 Bearer 请求得 401（匿名同路由 200 正常）。夹具
  `auth_headers` 给 **不存在的 DB 用户** `skill-user` 直接铸 token —— 旧软降级
  （失败 Bearer → 匿名 → 200）掩盖了这一点；`OPTIONAL_AUTH_REJECT_INVALID_BEARER=true`
  （.env.example 默认 + conftest 钉扎）+ `_live_identity` 复核 DB
  token_version/is_active 后，未知用户 → 401（get_current_user_optional
  fail-closed 契约，`app/core/auth.py:566-…`）。路由本身
  （`app/api/routes/chat.py:2545`，`get_current_user_optional` + metadata-only）
  无任何问题。
- **处置**（只改测试夹具）：`auth_headers` 先在全局库 seed 真实 User 行再铸
  token（与 `tests/unit/test_geocompute_v6_routes.py` 的全局库
  `create_all + Organization(1) + User` 惯例同款）；正/负断言零变化
  （metadata-only、SECRET BODY 不泄漏、匿名 200 全保留）。
- **行为面**：零产品改动。

## D16. 分片 3 基线 pass1 12 例分诊（本机单跑逐案取证）

1. **`tests/test_docs_no_absolute_file_links.py::test_planning_markdown_has_no_absolute_file_links`**
   —— 测试过期（旧波 planning 文档债）：offender =
   `planning/GOAL-20261205-P2-FRONTEND-CARTOGRAPHY-CI-ENV-GATES/PR_BODY.md:69`
   的 file 三斜杠绝对链接字面（12-05 波遗留，非本波文件；该字面不在本文档
   复写，以免自触同一门禁）。处置：该行改仓库相对路径表述。
2. **`tests/test_ci_workflow_governance_contract.py` ×2** —— 产品回归（他波
   合并缺陷）：P5 #2412 的 `model-catalog-refresh.yml` concurrency 块缺
   PR_CANCEL_MARK 区分（governance 契约明文）。处置：concurrency 块改为
   production.yml 同款契约形式（group 带 event_name + cancel-in-progress
   按 pull_request 判）；YAML 解析复验。
3. **`tests/test_pdf_export_auth.py::test_pdf_export_auth_before_rendering` ×2**
   —— 测试过期：vector mock 的 SimpleNamespace 缺 `constraint_layout` 字段
   （G34 出版面新增；`app/api/routes/map.py:738` 消费）→ AttributeError。
   处置：mock 补 `constraint_layout={"constraint_layout": "not_evaluated"}`
   （与 publication_export 的 default_factory 同形状）。
4. **`tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event`**
   —— 产品回归（他波合并缺陷）：3 个真实在 wire 上的事件
   （`attachment_receipt`（agent_pi_bridge.py:4294）、`model_status`
   （agent_pi_bridge.py:4256/4398）、`turn_context_receipt`
   （turn_receipt_lifecycle.py:154））未登记 `CHAT_EVENT_TYPES`；前端
   （chat.ts / useModelRuntimeStore / turnContext.ts / message-reducer.ts）
   已先行处理。处置：按 #1684 补登记先例在词表加 3 名 + 出处注释
   （sse_contracts.py 为单一事实源，行为面=契约登记加性）。
5. **`tests/unit/test_review_export_harness_5f.py::test_pdf_legend_and_scale_text_receive_cjk_font`**
   —— 测试过期：F2（#2128）给 `_draw_scale_bar` 加 `metersPerPixel>0` 门，
   测试的 scale_bar fixture 缺该键 → 早退 → 只有 legend 1 个 text 调用。
   处置：fixture 补 `"metersPerPixel": 1.0`（bar 100/1000 不触发截断改写，
   标签断言保持）。
6. **`tests/quality/test_findings_ratchet_gate.py::test_ratchet_passes_against_committed_baseline`**
   —— 跨波所有权依赖（P1 findings 棘轮面）：ALGO_HEAVY_NO_VARIANTS 1→4、
   ARTIFACT_TYPE_UNTESTED 0→1、TOOL_DESCRIPTOR_INCOMPLETE 0→11、
   TOOL_UNTESTED 8→27 —— P4/P5 新工具缺测试/descriptor/capability，
   修面在 P4/P5 新功能文件（本波禁改）+ 棘轮基线属 P1（禁改）。处置：
   同 D9 —— 在案披露、依赖 P1 并行波；rebase 复核；不伪装归零。
7. **`tests/test_critical_auth_hardening.py::test_s30_tier3_tool_requires_confirm`**
   —— 测试过期：ARCH-16 后 `get_registry()` 优先读 services 层 holder
   （engine_instance），模块全局 `chat_mod.registry` 只是 fallback；测试注入
   的 tier-3 registry 进了 fallback → 路由读到全局 registry →
   dangerous_op 未知 → authorize 400 ≠ 403。处置：测试改经
   `engine_instance.set_app_registry(registry)` 注入并在 finally 恢复原值。
8. **`tests/unit/data_fusion_authoring/test_security.py::test_malicious_names_stored_raw_and_bounded_in_preview`**
   —— 顺序面（单跑 1 passed；分片 pass1 红）：待 pass2 对证毒源后按 WP7
   机制处理（harness 泄漏或同 worker 会话态碰撞）。

---

# 终验前增补（12-13）

## D17. `tests/data_operations/test_scale.py::test_scale_300k_csv_bounded_memory_honest_counts`
（分片 6 稳定核；纯净两遍同红；功能断言全过，仅 RSS 断言红：`RSS delta 2679.8MB 超档`）

- **分类**：harness 量具缺陷（顺序面：单跑绿、长驻 worker 必红）。
- **证据**：`_RSS.__enter__` 里 `_start_kb = self.peak_kb`，而 `peak_kb` 初值 0、
  采样线程此时尚未启动 —— 所谓「增量」实为 worker 的**进程绝对 RSS 峰值**。
  xdist worker 是长驻进程，同 worker 先序测试常驻的堆全被记到本测试头上
  （分片实测 2679.8MB = 进入前约 2.4GB 常驻 + 本次导入）。该量具自 e4bcb4dbb
  诞生即如此。受控复现（纯净树，同进程先占 1.5GB 再跑本测试）：**2/2 失败**
  （2149.6 / 2149.7MB）；单跑则把约 416MB 解释器基线也算进「增量」报 632.5MB。
- **处置**（只改量具，阈值不动）：`__enter__` 同步读一次 `VmRSS` 作基线并
  以其为峰值起点；`__exit__` 末次补采样。`assert rss.delta_mb < 1200` 原样保留。
- **复验**：修后单跑真实增量 216.8 / 215.3MB；同进程先占 1.5GB 时 220.9 /
  215.4MB —— 4 次全过（两遍×两种进程状态）。增量与进程常驻堆无关，
  与阈值语义（「峰值增量 < 1.2GB」）一致。

## D18. 顺序型 2 例：`test_runner_loop::test_delivery_loop_real_services`（分片 2 pass1）、`data_fusion_authoring/test_security::test_malicious_names…`（分片 3 pass1）
（各只在其中一遍红；单跑绿）

- **分类**：harness 顺序泄漏（进程全局状态 + 每测试全新库的 id 撞号）。
- **证据**：两例失败签名一致 —— 期望 `completed`/阻断，实得 `cancelled` /
  `skipped_cancelled`。`CancellationRegistry` 是进程内 `job_id → token` 长驻表，
  `register(key)` 对已有 key **复用原令牌**；多数测试各用全新 sqlite 库，自增
  `AnalysisTask.id` 从 1 重来。先序测试取消过 job 1 且令牌未丢弃（「启动前取消」
  路径只 cancel 不 discard）时，后序测试在全新库里拿到同一个 job 1，runner 在
  派发前的 `handle.checkpoint()` 即抛 `OperationCancelled`。
  探针（48 个涉取消文件串行，每个测试结束后读全局表）：**修前 544 条残留、
  386 条含已取消令牌**，键 `'1'` 一路跨越数百个测试。
  确定性复现（纯净树）：
  `test_prediction_jobs.py::test_cancel_before_start_leaves_no_ready_product` +
  `test_runner_loop.py::test_delivery_loop_real_services` 同进程串行 → **2/2 失败**，
  断言与分片基线逐字相同。
- **处置**（只改 harness）：`tests/conftest.py` 新增 autouse
  `_reset_process_global_cancellation_registry`（每个测试前后 `clear()`），与既有
  `_reset_chat_engine_singletons` / `_reset_celery_join_will_block` 同族同风格。
  全仓无跨测试共享令牌的用法（仅 `tests/delivery/test_recovery_faults.py` 在
  单个测试内读写并自行 clear）。产品面不动：生产 job id 库内唯一不复用，残留
  令牌只占 LRU 有界条目。
- **复验**：复现对修后 2/2 通过；探针复跑 **689 passed / 0 failed**（修前
  688/1），残留 25 条且全部是测试自身的在飞令牌，无一跨测试存活。

## D19. findings 棘轮（分片 3 `test_findings_ratchet_gate`）：43 条清账
（纯净实测 TOOL_UNTESTED 27 / TOOL_DESCRIPTOR_INCOMPLETE 11 / ALGO_HEAVY_NO_VARIANTS 4 /
ARTIFACT_TYPE_UNTESTED 1，均超基线上限；自 11-18 起即红）

- **分类**：存量债清偿（上限只许降 → 唯一正路是真补）。
- **补测（27 个零测试引用的工具）**：4 个新测试文件、101 例真实
  `registry.dispatch` 测试 —— 纯计算类走真实算法（抽样 ×3、HSI、时序、支撑变换、
  字段语义、模型目录），依赖会话/DB 的在服务接缝打桩、断言工具层契约（参数
  透传、回执投影/截断、typed 错误映射、缺会话拒绝）。行为化 dispatch 覆盖
  320 → **347**，`none` 27 → **0**。
- **补测暴露并修复的 5 处产品缺陷**（均无 dispatch 测试盖住）：
  1. `ts_smooth_gapfill`：参数描述写明「NaN/null 视为缺口」，但 ADR-0325 严格
     注解（`9518b0fbe`）把 `values: Any` 收成 `List[float]`，JSON 又表达不了
     NaN → **缺口填补在 dispatch 面不可达**。新增 `NullableNumListArg`
     （元素 `type: ["number","null"]`，数组单节点、不经 anyOf，strict 谓词仍 clean）。
  2. `webgis_diagram_symbol_{inspect,plan,apply}`：函数签名是单个 `args: XxxArgs`
     形参，而 registry 是「参数模型校验后把字段展开成关键字调用」→ 自
     `2d51d663d`（11-27）起**三件在 dispatch 面全死**。签名逐字对齐参数模型字段。
  3. `DiagramSymbolApplyArgs.expected_revision: int = Field(None)`：可省略参数
     省略即校验失败 → `Optional[int]`。
  4. `webgis_symbol_layer_{preview,apply,unbind}`：`_guard_binding` 已把
     `SymbolBindingError` 收敛成 typed 回执，却被 `_bound_receipt` 投影掉
     `code/message/correction_hint`，调用方只拿到裸 `success=False` → 失败路径
     透传这三个键。
  5. `webgis_print_layout_preview`：`PreviewArgs.plan`（WP3 只读草稿预览）进了
     参数模型，函数从未收这个字段 → 每次调用 `unexpected keyword argument
     'plan'`，**工具面不可达**。补 `plan` 形参并经 `plan_override` 透传
     （与 REST /print-layout/preview 同一契约）。
- **描述符 11 条**：补 `tags`；另 `webgis_map_acceptance_inspect`（三模式零写
  路径）→ `pure`，`webgis_map_remediation_plan`（plan 模式把提案持久化进会话
  数据，≤4 FIFO）→ `state_mutation`。tier 不变；后者对只读子代理面仍是不可见。
- **重算法变体 4 条**：按实现里的**活守卫**如实声明规模窗口（非为过门而编）：
  `data.linked_exploration.preview` ≤250k（冻结硬帽 + 统计/指标扫描帽）、
  `network.temporal_route` 步行图 ≤400 节点、`network.temporal_accessibility`
  需求点 ≤200（另设施 ≤100、窗口 ≤6）、`terrain.cost_distance` 像元 ≤50M
  （`_MAX_CELLS`）。`backend_variants` 在运行时只是诊断/披露面
  （`select_backend` 纯函数，越窗只降级披露不拒绝），不改变工具行为；
  `registry.validate()` 零 issue。
- **`event_table`**：`tests/unit/gis/test_event_table_artifact_contract.py` 钉整条
  声明链（词表 ← capability ← 算法 ← 工具）+ 方法学图
  `region_events --produces_artifact--> event_table` 边（登记缺席时建图即抛）。
- **基线收紧**：`findings-baseline.json` TOOL_UNTESTED 8→**0**、
  ALGO_HEAVY_NO_VARIANTS 1→**0**、min_behavioral_dispatch 163→**347**；
  `compile_quality_manifest().findings == []`，棘轮通过。

## D20. `scripts/model_catalog_drift_check.py` 悬空（preflight adr_watermark）
- **分类**：他波合并缺陷（P5 #2412 的 ADR-0339 与工作流 `model-catalog-refresh.yml`
  都引用它，文件在任何提交里都不存在）。
- **根因**：`.gitignore` 的 `/scripts/*` 整目录忽略、逐个白名单放行 —— 该脚本没加
  白名单，写出来也被忽略规则吞掉未入提交面。本地磁盘有文件时 preflight 照样绿，
  只有干净检出才暴露。
- **处置**：按 ADR-0339 WP6 / 工作流调用面落的脚本入库（退出码 0 无漂移 / 2 漂移
  只报告 / 3 无法判定；只报告绝不升 pin）+ `.gitignore` 白名单一行 +
  `tests/unit/test_model_catalog_drift_check.py`（退出码契约 9 例 + 「必须被 git
  跟踪」守卫 1 例，10 passed 两遍）。

## D21. `tests/unit/test_local_stats_data.py::test_local_stats_tools_registered`（分片 5）
（纯净两遍同红：`get_township_center` 按文档传参即 `VALIDATION_ERROR`）

- **分类**：产品回归（#2410 `3fc7a342b` 插入位置错误）。
- **证据**：新工具 `map_local_yearbook_choropleth` 的「decorator + def」整段被插进
  `get_township_center` 的 `@tool(...)` 与其 `def` 之间。`@tool` 原样返回函数、
  装饰器自下而上套用 → `get_township_center` 名字注册到分级图函数上（参数模型随
  函数走），真函数成未注册死代码；同时该新工具未进 `local_data_query` 的
  `_platform_binding` 候选表 → `binding_unbacked` 255（即 D11）。
- **处置**（产品）：把错位的装饰器块移回 `def get_township_center` 正上方
  （`app/tools/local_stats.py`，年鉴/本地制图域的最小修复）；`platform.py`
  候选表补登记该工具（孪生测试表同步）。
- **回归守卫**：`tests/test_tool_registry.py` 两例 ——
  `test_stacked_tool_decorators_bind_outer_metadata_to_wrong_callable`（可执行
  前提）+ `test_no_function_carries_stacked_tool_decorators`（`app/` 全量 AST：
  任一 def 至多一个 `@tool` 装饰器）。

## D22. 分片 5 其余 2 例
- `test_planning_v3_scenarios::test_p1a_real_registry_metadata_check`：测试过期
  （P5 #2412 `8a0f492d1` 给 `buffer_analysis` 加了 domains 标注）→ 断言改钉
  `["spatial_ops"]`。
- `quality_v3_coordination` ×2：派生物 staleness → D8/WP6 再生成后自绿。

## D23. 既有披露项的复核结论（不改）
- `pi_surface_metrics::test_golden_surface_quality_gate`：本基线两遍 + 多组配对
  均不复现（见 BASELINE §三）。
- 诊断性串行跑里出现过 1 次的
  `test_geocompute_v6_review_fixes.py::…test_env_started_coordinator_executes_submitted_run`
  （当时后台并行跑着再生成与多路测试）：单跑 2/2 通过；加 conftest 复位后的
  探针复跑亦通过；不在任何基线失败集中。归负载型，交终验三遍裁定。

## D24. 范围内顺带修正（不改行为）
- `app/lib/gis/algorithms/platform.py`：见 D21。
- `.github/workflows/model-catalog-refresh.yml`：`concurrency` 缺 `group`，违反
  governance 契约（分片 3 `ci_workflow_governance_contract` ×2）→ 按 P5 #2412 的
  事件驱动本意补 `group: model-catalog-refresh-${{ github.event_name }}` 与
  `cancel-in-progress`（仅 PR 事件取消在飞）。
- `app/services/chat/sse_contracts.py`：`CHAT_EVENT_TYPES` 缺 `attachment_receipt` /
  `model_status` / `turn_context_receipt`（P5 两个功能的发射面已存在、词表未随动）
  → 词表登记 3 项（`test_sse_contracts` 词表门自绿）。
- `tests/test_ci_workflow_governance_contract.py` 之外的 12-06 波 PR_BODY 里一处三斜杠
  file-URL 字面量：触发 `test_docs_no_absolute_file_links` → 改为非字面量描述。

## D25. 终验新增 2 例：`test_partition_entries::TestJ9PiToolJourney` ×2（分片 1 pass1）
（基线无此失败；终验树 `96e2b4aba` 干净检出第一遍才显形，第二遍不复现）

- **分类**：harness 顺序泄漏（与 D18 同族：进程/线程级状态 + 测试间不复位）。
- **现象**：`AuthorizationError: session_id does not match the caller's execution context`
  （`app/tools/geocompute_tools.py` 的 #1708 会话隔离门：上下文里已有别的 session
  即 fail-closed 拒绝）。
- **根因**：`tests/topology_workbench/test_api_g31.py::test_review2_session_only_tool_journey`
  是**同步测试**，在测试体里 `set_tool_execution_context(ToolExecutionContext(session_id=
  "twb-sess"))` 后从不复位。contextvar 的写入落在 pytest 主线程的活动上下文上，
  测试结束后仍在；后续每个测试任务都从这份上下文拷贝起步。
  **为何基线不见**：基线清单下受害者 `test_partition_entries` 在分片 5、泄漏源在
  别的分片；本波新增 6 个测试模块使轮转清单位移，两者同落分片 1，`--dist loadfile`
  的动态分派让它们进了同一 worker。（`test_pi_g31_topology_journey` 里的同类绑定
  在子进程驱动脚本中执行并 `os._exit`，不构成进程内泄漏。）
- **证据**：纯净树（55aff956c）确定性复现 —— 泄漏测试 + 受害测试同进程串行
  → **2/2 失败**，断言与终验逐字相同。
- **处置**（只改 harness）：① 泄漏源本尊改为 `request.addfinalizer(reset…)`；
  ② `tests/conftest.py` 新增 autouse `_reset_tool_execution_context`（每个测试前后
  把主线程上下文复位为未绑定）。全仓无「跨测试共享执行上下文」的夹具用法
  （绑定位均在测试体内并各自 try/finally 复位）。
- **复验**：复现对修后 2/2 通过；连同 skill_api / 图符 dispatch / cost_distance /
  findings 闸 / 文档门共 58 passed（两遍）。
- **教训**：轮转清单随新增测试模块整体位移，「某两例是否同 worker 相邻」在基线
  与终验之间并不保持 —— 任何进程级/线程级不复位的状态都要在 harness 层兜底，
  不能依赖清单巧合。

## D26. 独立 review 清偿（12-13；结论 ACCEPT-AFTER-FIXES，P0 0 / P1 0 / P2 1 / P3 6）

| 条目 | 意见 | 处置 |
|---|---|---|
| P2-1 | 「42 例全部修复」言过其实：debt_ratchet 1 例留红，合并顺序依赖须进 PR 正文 | 采纳：PR 正文/提交说明改为「41/42 修复，1 例 P1 所有权残余」，并写明需 #2416 先合入后 rebase |
| P3-1 | `terrain.py` 注释声称 `= ResourceEnvelope.hard_max_cells`，该描述符并未声明 | 采纳：注释改为「硬顶只在实现常量上」 |
| P3-2 | `expected_revision` 注释机理不准（pydantic 不校验缺省值） | 采纳：改为线上 schema 层面的准确表述 |
| P3-3 | 改写了 12-06 波（已合并、非 open PR）的历史文档以过文档门 | **保留原处置**：门契约要求 `planning/**` 不含该字面量，不愿为历史文档给门开豁免；改述时就地注明，PR 正文单列披露 |
| P3-4 | `test_skill_api` 夹具向全局库写入且不清理 | 采纳：改 yield 夹具，只删自己建的行 |
| P3-5 | gpu 派发断言由相位改为事件+离开 queued（认定合理，仅记录） | 无动作 |
| P3-6 | `findings-baseline.json` note4 只列 4/5 处工具面缺陷 | 采纳：补齐 |

## D27. 终验新增（分片 6，三遍稳定红）：`test_cancellation_resource_certification::test_certification_tables_current`

- **分类**：派生物 staleness（本波自己造成；WP6 的盲区）。
- **现象**：`docs/quality/certifications/RESOURCE_SAFETY.md` 与 `generate()` 字节不一致。
- **根因**：该表由算法注册表内省而来；本波为 4 个重算法补 `backend_variants`（清
  `ALGO_HEAVY_NO_VARIANTS`）后 `algorithm_backend_variants` 由 42/274 变 46/274。
  `artifact_graph.DECLARED` 里两张认证表的输入只声明了 `cancellation` +
  `geo_analysis`，不含算法注册表 / 域包 / `json_size` / 其余扫描根 —— 账本报
  fresh，刷新链阶段 2「按账本 stale 再生成」直接跳过，preflight 的
  `generated_staleness` 同盲（V2 检出上 preflight 6/6 PASS 而表是陈旧的）。
- **证据**：`generate()` 对检出文件的 unified diff 仅 1 行（42 → 46）；
  `CANCELLATION_COVERAGE.md` 字节一致。逐生成器字节闸
  `python scripts/gen_resource_certification.py --check` 在 V2 检出上 exit 1
  （`stale: …/RESOURCE_SAFETY.md`）—— 它抓得住，但不在本波此前的验收命令里。
- **处置**：
  1. 根因：`app/lib/quality/artifact_graph.py` 新增 `_CERTIFICATION_INPUTS`
     （取消扫描根 ×6 + 内省代码 + `json_size` + 算法注册表 + `app/lib/gis/algorithms`），
     两张认证表共用；`tests/quality/test_generated_artifact_graph.py` 加守卫
     `test_certification_tables_declare_their_real_inputs`（与
     `certification.HEAVY_SCAN_ROOTS` 同步，漏声明即红）。写法沿用同文件 R1-M3
     对 `BENCHMARK_MANIFEST.md` 的同类修复。
  2. 再生成：rebase 后跑完整刷新链，阶段 2 按账本再生两张表，阶段 3 记账。
- **复验**：补全声明后，未再生前 `test_ledger_is_current` 与 preflight
  `generated_staleness` 立刻把两张表判 stale（盲区已消除）；再生后转绿。
- **声明里的一个保守多余项**（第三轮 review P3-2）：`app/lib/cancellation.py`
  并不是生成器的真实读取面（seam 字符串硬编码在 `certification.py`），属沿袭旧声明
  保留的「seam 契约源」语义声明。保留不改：去掉它要再动已进入终验的 app 文件，
  而它只会让表多再生一次，不产生错误内容。
- **教训**：验收命令必须有完整的 `python scripts/refresh_derived_artifacts.py
  --check`（逐生成器字节闸），不能只看 preflight；账本输入面漏声明 =
  闸失明，发现一处要按「生成器真实读取面」补全。

## D28. 终验新增（分片 2，三遍里两遍红）：`tests/unit/test_pi_bridge_concurrency.py::test_concurrent_pi_bridge_turns_isolation_and_no_crosstalk`

- **分类**：harness 顺序泄漏（基线既有；D18 / D25 同族）。
- **现象**：`AssertionError: assert None == 'sess-concurrency-B'`（第 139 行：
  单一在飞 turn 时 `active_turn_correlation(session_id=None)` 应回 B）。
- **根因**：`tests/test_runtime_chaos_pi.py::test_abort_toctou_sid_flip_logs_warning`
  在 abort RPC 期间往进程级 `_active_turns["sess-A"]` 栽了一条别的会话的条目
  （模拟交接）；按 G22-P1 身份契约，旧 turn 的注销因 turn_id 不匹配弹不掉它，
  测试结束也不还原 —— 该模块 autouse 夹具只清 `_session_executed_sets` /
  `_dispatch_result_cache`。受害测试断言过「A 已清、B 仍在」，表里实际 2 条 →
  返回 None。
- **为何基线不见**：轮转清单位移（D25 教训再次应验）。三遍里 pass2 绿不是测试
  时序而是 xdist 动态分派把两模块拆到了不同 worker。
- **证据**：
  - 纯净树（55aff956c）单进程 `test_runtime_chaos_pi.py → test_pi_bridge_concurrency.py`
    **确定性 1 failed**（同一断言）；逆序 23 passed。
  - 按 worker 重建三份 `-v` 日志的执行序：两遍红的共同前序模块 24 个，其中触及
    在飞 turn 表的只有 `test_runtime_chaos_pi.py`。
- **处置**（只改 harness）：`test_runtime_chaos_pi.py` 的 autouse 夹具对
  `_active_turns` 快照 / 还原。产品侧行为正确（后来的 owner 必须扛住旧 turn 的
  清理 —— 受害测试所在文件里的
  `tests/unit/test_pi_bridge_concurrency.py::test_route_turn_fixture_cleanup_preserves_other_owners`
  钉住了这一点），`app/` 零改动。
- **未加全局护栏的理由**：逐文件核对 `register_active_pi_turn` / `_active_turns`
  的全部写入点，均在测试体内或函数级夹具里成对注销，全仓无跨测试共享在飞 turn
  的宽作用域夹具；把 P5 域模块引进 `tests/conftest.py` 的耦合代价大于收益。
- **复验**：两种顺序各两遍，4/4 全绿（23 passed）。

## D29. 终验新增（分片 3，三遍里一遍红）：`tests/unit/temporal_media/test_faults.py::test_resource_measurement_unique_frames_vs_encoded_frames`

- **分类**：harness 量具缺陷（D17 `test_scale` 同族）。
- **现象**：`assert 2280892 < 2 * 1024 * 1024`。
- **根因**：`resource.getrusage(RUSAGE_SELF).ru_maxrss` 是 worker 进程**生命期**
  高水位，不是本测试管线的内存；同 worker 先序重测试的堆被整笔记到本测试头上。
- **证据**（真实复现：仓库外临时件占 2.4 GiB 后释放，把进程高水位抬上去）：

  | 场景 | 旧量具（生命期峰值） | 新量具（管线自身增量） |
  |---|---|---|
  | 单跑 | 411,936 KB | 3,384 KB |
  | 前面有重测试 | 2,526,640 KB → **同一断言红** | 3,400 KB |

- **处置**（只改 harness）：量具改为「进入时 RSS 为基线的增量峰值」（采样线程
  50ms + 末次采样 + 高水位抬升，三者取大），阈值 2 GiB 不变；证据 JSON 改记
  `pipeline_rss_growth_kb` 与 `process_lifetime_peak_rss_kb` 两个显式键（原
  `peak_rss_kb` 无消费方）。
- **为何不是放宽**：旧断言在单跑时量的是「解释器 + 导入 + 管线」，在分片里量的
  是「同 worker 历史」，两者都不是注释所称的「管线预算」；新量具量的才是管线
  自身。阈值数值未动。

## D30. 终验一次性事件（分片 2 首趟作废）：worker 段错误

- 12-13 13:00–13:40，V2 检出分片 2 pass1 跑到约 96% 时 gw1 `Segmentation fault`
  （线程池线程、`concurrent/futures/thread.py:59 run` 之下的 C 可调用），随后
  控制器挂死 → 驱动 `timeout` 收口，该遍判 VOID（日志留存
  `sh2-pass1.log.segv-void`）。
- 复现尝试：尾部 45 个文件单跑 670 passed 无崩溃；带 `-v` 重跑分片 2 三遍未再现。
- 嫌疑点（未证实）：`app/services/chat/pi_rpc_client.py:1385` 的
  `run_in_executor(None, proc.stderr.readline)`（P5 域）。
- 处置：**不声称已修**。驱动加固（异常 rc 重试一次、CRASH 行入 driver.log）；
  后续复跑带 `PYTHONFAULTHANDLER=1`，再现时留 Python 栈。

## D31. 交付形态变更：#2417 已按早期快照合并，剩余工作 rebase 后另开 PR

- 12-13 13:16（本地）#2417 被合并，head = `8dfa2f8df`（12-12 23:31 的快照：
  3 个测试文件的断言对齐 + 早期规划文档，1 提交 10 文件）。本波主体 V2
  （`1363af3c4`，71 文件）当时未推送，**不在 master 里**。
- 同批合并：P1 #2416 / P3 #2418 / P4 #2419 / P5 #2420 / #2421 / #2435 / #2436，
  origin/master → `d018321bb`。
- 处置：`git rebase origin/master`（派生物冲突取上游后重生成；规划文档取本波
  新版；`portable_session.py` 两侧改不同区域），rebase 后重跑 WP6 与六分片终验，
  以新 PR 交付。基线表仍是 55aff956c（任务书钉死）；终验表改为新头部。
- P1 的 debt 基线已随 #2416 重钉（`scripts/debt_ratchet_baseline.json` 在新
  master 上有改动）→ 唯一残余 `test_debt_ratchet` 预期 rebase 后消失，以实测为准。

## D32. rebase 后新头部：上游既有红对照（纯净 `d018321bb` 实测）

rebase 后在闸门面先做一次「上游既有 / 本分支引入」对照。**纯净 origin/master
`d018321bb`**（独立干净检出）实测：`test_debt_ratchet` + `test_live_registry_audit` +
`test_ci_workflow_governance_contract` 合计 **5 failed / 74 passed**；
`gen_release_readiness.py --check` exit 1；`gen_resource_certification.py --check` 当前。
即批量合并后的 master 自身带红，与本分支无关。逐项处置见 D33–D36。

| 项 | 纯净 master | 本分支 rebase 后 | 处置 |
|---|---|---|---|
| `test_ci_workflow_governance_contract` ×3 | 红 | 绿 | 本分支修（D33） |
| `RELEASE_READINESS` 陈旧 | 陈旧 | 当前 | 本分支再生（D36） |
| `test_live_registry_completeness_ratchet` | 257 > 255 | 256 > 254 | 残余，#2421 所有（D34） |
| `test_debt_ratchet` | 3 条违规 | 同 | 残余，P1 基线所有（D35） |

## D33. 他波合并缺陷：`.github/workflows/derived-artifacts-refresh.yml`（#2436）治理契约 ×3

- **分类**：他波合并缺陷（与 D24 `model-catalog-refresh.yml` 同类）。
- **现象**：`concurrency.cancel-in-progress: false` 未含 PR 条件式；顶层
  `permissions.contents: write`（治理契约：顶层最小权限 read，写权限只给显式 job）。
- **处置**：顶层 `contents: read` + 推分支的 job 显式 `contents: write`；
  `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`。该 lane 只
  `workflow_dispatch`，表达式恒为 false —— 行为与原字面量一致。
- **复验**：`test_ci_workflow_governance_contract` 10 passed ×2；yaml 解析：顶层
  read / job write / 条件式。

## D34. rebase 后 `binding_unbacked` 256 > 254（#2421 所有，残余）

- **数值链**：基线 255（上限 254，基线红）→ V2 254（本波真实绑定 −1）→ 批量合并后
  master 257（上限被早期快照 `8dfa2f8df` 误钉成 255 —— 那是本波后来在 D11 撤回的
  误诊重钉，但快照已随 #2417 合入）→ rebase 后本分支 256 / 上限 254（撤回误钉）。
- **+2 的来源**：#2421 的 `execute_python` / `python_workspace`
  （`capabilities=["python_code_execution"]`，无算法链）。`_audit_planner` 的
  docstring 自述「声明无算法链支撑 = warning（合法态：交互/编排/巡检工具）」，先例是
  由所属波次披露进位。#2421 合并时该测试已是基线红，未被拦住。
- **不上调的理由**：任务书「棘轮上限只降不升」。
- **对冲扫描（未采纳）**：256 个未绑定工具里，自身源码引用算法 id 的只有
  `cluster_stability` / `density_edge_diagnostic` —— 均为科学评测原语（读描述符做
  诊断，不是执行入口；真正的候选是 `spatial_cluster` / `kde_surface`）。把它们登记成
  候选 = 向规划器谎报能力，且 `tool_candidates` 顺序参与运行时清单指纹。
- **处置**：残余，如实列入红灯清单；跨波请求见 PR 正文（由 #2421 owner 披露进位
  254 → 256，或经明确授权后由本 PR 代改一行）。

## D35. rebase 后 `test_debt_ratchet`（P1 基线所有，残余）

- 纯净 master：`unannotated_defs 1878 > 1870 (+8)`、`dict_str_any 9629 > 9530
  (+99)`、`god_modules NEW app/api/routes/atlas_jobs.py (2161)`。P1 #2416 重钉的基线
  被其后合并的 P3 / P4 / P5 / #2421 顶破。
- 本分支未触碰 `scripts/debt_ratchet_baseline.json`（边界）；本波 diff 中
  `dict[str, Any]` 行 +3 / −3（签名重排带来的位移），零净增。
- **处置**：残余；基线归 P1。

## D36. rebase 后 `RELEASE_READINESS` 陈旧（上游既有）

- 纯净 master 上 `gen_release_readiness.py --check` exit 1；刷新链阶段 4 只校验不重写。
- **处置**：显式再生（入库语义：无车道证据快照 —— gates 全绿 + 车道 not-run +
  verdict NOT-READY）+ 账本 `--update`。diff 仅 preflight 的 `generated_hand_edits`
  由 fail 转 pass 与生成时 commit 标识（`--check` 比对时剔除该字段）。
- **复验**：干净检出上 `--check` → ok；账本复核 fresh。

## D37. 终验 A（新头部 `9d8a41803` 干净检出）暴露的批量合并后红：总览

并行波次全部合入后的 master 自带一批交叉缺陷（纯净 `d018321bb` 逐例同红）。
终验 A 六分片 × 三遍逐例分诊如下；除两条残余（D34 / D35）外均已修。

| 分片 | 失败项 | 分类 | 处置 |
|---|---|---|---|
| 2（三遍稳定） | `test_adr_numbering::test_ubiquitous_language_adr_section_attribution` | 测试过期（他波合并缺陷） | D38 |
| 3（仅逆序遍） | `test_pi_bridge_leak::test_no_retained_objects_or_memory_growth` ×2 | harness 顺序泄漏 | D39 |
| 6（pass1 / pass2 稳定） | `test_quality_v3_coordination::test_referenced_files_ratchet_no_new_dangling_on_master` | 基线只降（两波修复的汇合） | D42 |
| 6 | `test_alembic_metadata::test_alloc_check_passes_on_current_tree` | 跨波合并面（领号登记） | D41 |
| 6 | `test_prompt_tool_name_integrity_438::test_backticked_tool_references_resolve` | 测试过期（白名单未随动） | D43 |
| 6 | `test_audit4_catalog_and_discovery::test_schema_budget_bounds_tier2_bytes` | 测试过期（预算契约已变） | D40 |

## D38. 术语表 ADR 归属矩阵未随动（P3 #2418 / P4 #2419）

- **现象**：`术语表 ADR section 归属漂移`，actual 比 expected 多 2 项。
- **根因**：两波各自在 `UBIQUITOUS_LANGUAGE.md` 新增了带 ADR 归属的 section
  （`Yearbook & Local Cartography Workbench (ADR-0340)`、`Workflow Runtime v6
  (ADR-0341)`），测试里的「人工复核矩阵」`GLOSSARY_SECTION_ADRS` 要求新增 section
  必须显式登记，未随动。
- **处置**：补两项，归属按 `docs/adr` 标题核验（0340「年鉴与本地制图工作台」、
  0341「工作流运行时 v6」）。纯净 master 同红。
- **复验**：该文件 9 passed ×2。

## D39. 终验 A 分片 3 逆序遍：`tests/unit/test_pi_bridge_leak.py::test_no_retained_objects_or_memory_growth` ×2

- **分类**：harness 顺序泄漏（与 D18 / D25 / D28 同族；D28 的另一处受害面）。
- **现象**：正向两遍全绿，逆序遍 `tracemalloc current=26454838` > 4.5MB。真正的
  泄漏守卫（dispatch 结果 retained ≤5）通过，红的只是「字节足迹量级」这道次级断言。
- **根因**：`tests/test_logging_config.py::TestSetupLoggingFromEnv` 调
  `setup_logging_from_env()`，非 production 环境下直接把**根日志器**设为 DEBUG，
  三个用例调完不还原。同 worker 后续的 `test_pi_bridge_leak` 在测量窗口内被捕获
  13,781 条 aiosqlite DEBUG 记录（+1,057 条 INFO），这些 LogRecord 在用例结束前
  一直被捕获器持有，全被计成「保留内存」。
- **证据**：两模块同进程串行 —— `test_logging_config.py → test_pi_bridge_leak.py`
  **确定性失败**（`current=26441462`，与分片内同量级）；逆序 14 passed。
  按 worker 重建逆序遍执行序：gw1 上 174 个前序模块里触及全局日志配置的只有它。
- **处置**（只改 harness）：`tests/test_logging_config.py` 加 autouse 夹具，还原根
  日志器级别。受害测试不动（它的量具没有错，错的是被泄漏的输入）。
- **复验**：两种顺序各两遍，4/4 全绿（14 passed）。

## D40. tier-2 schema 预算断言只钉固定常量（P5 ADR-0342 WP5）

- **现象**：`tier-2 schema 增量 20779 字节超过硬预算 18432`。
- **根因**：P5 #2420 把 tier-2 预算改为按相关域数自适应
  （`_tier2_schema_budget_bytes`：基础 18KB + 每多一个相关域 2KB，封顶 +6KB）。
  该查询命中 4 个域（chinese / osm / raster / statistics），产品实际预算 24,576；
  20,779 在预算内。测试仍钉固定常量，对新契约误红。
- **归因**：基线同一查询 18 件 / 15,755 字节；新头部 27 件 / 20,779（多出的是
  chinese 域 9 件工具）。纯净 master 20,785（本分支反而小 6 字节）—— 超出不是
  本波引入。
- **处置**：断言拆成两条，**原断言强度保留** —— ① 默认口径 ≤ 自适应预算且预算
  不超过封顶；② `TOOL_SCHEMA_TIER2_ADAPTIVE=0`（P5 自己的回滚开关）固定预算口径
  下 ≤ 基础预算 18KB（原断言原样）。tier-1 必发不截断断言不动。
- **复验**：1 passed ×2。

## D41. alembic 0119 并行撞号未登记（P3 #2418 / P4 #2419）

- **现象**：`alloc_migration.py --check`：`0119_workflow_v6_governance.py` 与
  `0119_yearbook_local_cartography.py` 均报「前缀 0119 未在任何段位/legacy 登记」。
- **事实**：两波各自落了 0119 前缀的迁移；P3 的 `down_revision` 已线性挂在 P4 的
  `0119_workflow_v6_governance` 之后 —— revision id 全局唯一、`alembic heads` 单头，
  不需要 merge revision。缺的只是登记。
- **处置**：`migrations/.alloc.json` 的 `legacy_merged`（登记簿自带的「历史撞号块」
  位，0034 / 0035 两次撞号即如此收敛）登记 0119 并写明来由。沿上一个 P2 波
  `9709eae29`「alembic 0118 补领号（P4 合并面）」的先例。不重编号：重编号要改
  P3 迁移的 revision id，属 P3 owner 的决定（见 PR 正文跨波请求）。
- **复验**：`--check` → `OK: 111 个迁移通过领号/唯一性/单头检查`。

## D42. 悬空引用基线第 6 条已可解析

- **现象**：`存量悬空应恰为 5 条，实际 6`。
- **根因**：P3 在其分支给 `docs/integration/adr-link-baseline.json` 加了第 6 条
  （ADR-0339 → `scripts/model_catalog_drift_check.py`），因为该脚本当时被
  `.gitignore` 吞掉未入库。本波已把脚本入库（WP6），这条登记变成多余的。
- **处置**：删除该条（基线 6 → 5，只降不升；当前树实际悬空 0 条）。
- **复验**：`test_quality_v3_coordination` 整文件绿（两遍）。

## D43. 系统提示词反引号 `input_refs` 未入非工具术语白名单（#2421）

- **现象**：`SYSTEM_PROMPT: input_refs` 被判为「解析不到已注册工具」。
- **根因**：#2421 的 Python 编程提示段以反引引用了 `execute_python` 的参数名
  `input_refs`；该测试的白名单 `NON_TOOL_BACKTICKED_TERMS` 正是为此而设
  （既有先例 `show_refs`），未随动。
- **处置**：白名单补一项并注明来由。
- **复验**：该文件绿（两遍）。

## D44. 第三轮独立 review 清偿（12-13；范围 = 第二轮之后的增量 `095d2ff61` + `9d8a41803`；结论 ACCEPT，P0 0 / P1 0 / P2 0 / P3 3）

| 条目 | 意见 | 处置 |
|---|---|---|
| P3-1 | `_RssGrowth` 50ms 采样间隙的理论盲区；「与 test_scale 同一量具」措辞略夸大（多一项高水位抬升） | 措辞采纳（改为「同族量具」；AST 除 docstring 外与已验提交逐字等价）；采样间隔不改（reviewer 自认现实不可达，且改间隔是行为改动） |
| P3-2 | `app/lib/cancellation.py` 不是认证表生成器的真实读取面 | **保留**并记录（D27）：去掉要再动已进入终验的 app 文件，而它只让表多再生一次 |
| P3-3 | D28「见同文件」指代易误读 | 采纳：改为明确路径 |

- reviewer 明确声明**无法只读复核**的两项：逐生成器 `--check` 18/18（运行时声明）、
  未绑定工具的全量对冲扫描 —— 以本波实测为准（`refresh-post-rebase-check.log`；
  D34 的扫描输出）。

## D45. 终验 A 分片 5：`tests/unit/local_cartography/test_batch.py::test_submit_yearbook_batch_returns_durable_job`（三遍稳定红）

- **分类**：测试缺陷 —— 夹具打桩点与代码绑定不符，依赖 import 顺序（P3 #2418 的测试）。
- **现象**：eager 任务里 `AlreadyFinished: job N not found`，N 逐遍不同（21 / 10 / 1）。
  连全新库的第一条（N=1）都「查不到」→ 不是 id 问题，是提交侧与任务侧读写的不是
  同一个库。
- **根因**：夹具只打桩源头 `app.tools._utils.db_session`。`app/services/jobs/submit.py`
  在**模块导入期**就把 `db_session` 绑进自己的命名空间（`from app.tools._utils
  import db_session`），打桩对提交侧不生效 → 提交写全局库（id 是全局库的自增）；
  `worker.py` 是函数内惰性 import，拿到的是桩 → 任务读临时库。
  **单跑能过纯属巧合**：那时 submit 模块尚未导入，首次导入落在打桩之后，
  绑定到的恰好是桩；分片里该模块早被别的测试导入 → 必红。
- **证据**：在测试之前先 `import app.services.jobs.submit` 再跑该用例 →
  **确定性复现** `job 1 not found`；纯净 master 单跑通过（同样靠巧合）。
- **处置**（只改该测试的夹具）：按同类 `job_env` 夹具的既有写法，显式打桩
  `submit_mod.db_session` 与 `worker_mod.db_session`。产品代码零改动。
- **复验**：整文件 9 passed ×2；「先导入再跑」的复现用例 1 passed。

## D46. 终验 A 分片 5：`test_model_metadata_registration::test_alembic_env_imports_every_table_module`（三遍稳定红）

- **分类**：他波合并缺陷（与 V2 里 P4 #2413 的那例同类，换了一批模块）。
- **现象**：`migrations/env.py 缺少模型模块 import: ['workflow_governance',
  'workflow_notifications', 'yearbook_publication']`。
- **根因**：P3 #2418（`yearbook_publication`）与 P4 #2419（`workflow_governance`、
  `workflow_notifications`）新增模型模块未接入 `migrations/env.py` 的显式清单。
  纯净 master 上缺 5 个（另 2 个 `atlas_approval` / `workflow_budget` 本分支在 V2 已补）。
- **风险口径**（第四轮 review P2-1 更正）：初稿照抄了测试的报错文案「autogenerate
  会生成 drop_table（数据丢失）」，这在当前树上**不成立** —— `migrations/env.py`
  另有 `pkgutil.walk_packages(app.models.__path__)` 兜底循环，在设 `target_metadata`
  之前把全部模型子模块导入，metadata 实际恒完整。显式清单是
  `test_model_metadata_registration` 静态检查强制的**防御纵深契约**，不是真实的
  丢表防线（测试文案与 env.py 的注释都沿用了兜底循环出现之前的旧前提）。
  本例性质是「新模型模块漏接显式清单」的契约缺口；处置不变。提交 `a28a7a3cf`
  的说明里沿用了同一句夸大表述，以本条为准。同 D4 补注。
- **处置**：`migrations/env.py` 补 3 行 import（不触碰 `migrations/versions/0118_*`）。
- **复验**：`test_model_metadata_registration` + `test_alembic_metadata` 绿（两遍）。

## D47. 终验 A 分片 5：`test_structural_perf_gates::test_context_schema_bytes_gate[multi_domain_turn]`（三遍稳定红）

- **分类**：两笔叠加 —— 他波 +10（残余，#2421 所有）+ 本波 +10（有意的能力变更，
  已在本波内抵消）。
- **基线机制**：`tests/quality/structural_baselines.json` 的
  `context_chars_multi_domain_turn = 39459`，由 P5 `a3c388714`（ADR-0342）在其分支上
  钉定；闸的语义是「上下文膨胀必须显式抬基线」。
- **逐工具归因**（与闸同口径的测量，逐棵树对照）：

  | 树 | 总字符 | 与前一列的差异 |
  |---|---|---|
  | 55aff956c | 34,698（51 件） | — |
  | 纯净 master `d018321bb` | 39,469（55 件） | 新增 5 件工具、`list_available_tools` 692 → 702 |
  | 本分支（修前） | 39,479 | `ts_smooth_gapfill` 807 → 817 |
  | 本分支（修后） | **39,467** | `ts_smooth_gapfill` 805 |

- **本波的 +10**：D19 把 `ts_smooth_gapfill.values` 放宽为可空（让文档承诺的
  「null = 缺口」在 dispatch 面可达），wire schema 的 `items.type` 由 `"number"` 变为
  `["number", "null"]`。
- **处置**：任务书禁止抬基线，所以在本波自己的改动范围内抵消 —— 该参数的描述
  `数值序列（JSON 数组；NaN/null 视为缺口）` 精简为 `数值数组（null 视为缺口）`
  （−12）：「JSON 数组」与 schema 的 `type: array` 重复，「NaN」在 JSON 线上本就
  无法表达（这正是 D19 那个缺陷的成因）。语义更准确，本波对该闸净 **−2**。
  派生面：质量链四个文件随之再生。
- **残余（#2421 所有）**：`list_available_tools` 的域枚举因 #2421 新增 `python` 域
  多了 10 字符（定义文件 `app/tools/meta_tools.py` 在基线之后未变），而 P5 的基线
  钉在 #2421 合并之前 → 任何树上都 39,467~39,469 > 39,459。
  **需 P5 / #2421 显式抬基线**（`STRUCTURAL_UPDATE_BASELINES=1` + PR 说明）。

## D48. 终验 A 收尾：残余汇总更新为 3 例

| 残余 | 分片 | 归属 | 需要的动作 |
|---|---|---|---|
| `test_debt_ratchet::test_checked_in_baseline_passes` | 1 | P1 基线 | 在新头部重钉（3 条违规来自其后合入的波次） |
| `test_live_registry_audit::test_live_registry_completeness_ratchet` | 4 | #2421 | `binding_unbacked` 披露进位 254 → 256 |
| `test_structural_perf_gates::test_context_schema_bytes_gate[multi_domain_turn]` | 5 | #2421 / P5 | 结构闸基线 39,459 → ≥ 39,469 |

三例的共同点：清偿方式都是「抬一个基线 / 上限」，而任务书约束本波只降不升。
本波自身对三者的贡献分别是：零净增（`dict[str, Any]` +3/−3）、−1（255 → 254）、
−2（结构闸）。

## D49. 第四轮独立 review 清偿（12-13；范围 = `a28a7a3cf` 的九处修复；结论 ACCEPT，P0 0 / P1 0 / P2 1 / P3 4）

| 条目 | 意见 | 处置 |
|---|---|---|
| P2-1 | D46 的风险陈述夸大：`migrations/env.py` 有 `pkgutil.walk_packages` 兜底循环，metadata 恒完整；显式清单只是静态测试强制的防御纵深契约 | 采纳：D46 改写（见上）。env.py 里那段沿用旧前提的注释是仓内既有文字，本波不改已进入终验的 app 文件，记为后续建议 |
| P3-1 | 年鉴夹具里对 `worker_mod.db_session` 的打桩是冗余的（`worker.py` 只在函数内惰性 import 源模块） | **保留**：与仓内 8 个同类 `job_env` 夹具的既有写法一致，纯防御、无害 |
| P3-2 | tier-2 预算测试的第一条断言接近同义反复；建议补 `assert relevant >= 2` 钉住夹具确实走自适应路径 | **未在本 PR 落地**（加固建议成立，但本 PR 不再改动已进入终验的测试文件）；记为后续建议。reviewer 同时确认：该断言即使漂移也只会向假红方向出错，且真正的约束在固定口径那条 |
| P3-3 | 把线性收敛的 0119 撞号放进「历史撞号块」对脚本文档的语义有轻微拉伸 | **保留**：`--check` 对 legacy 条目只做未知前缀豁免与同号重复文件豁免；备选的「两波各登记一个 segment」被跨段位同号规则结构性挡死。建议在脚本文档补一句，记为后续建议 |
| P3-4 | `ts_smooth_gapfill` 的新描述丢掉了实现内部仍有的 NaN 语义 | **保留**：wire 是 JSON，NaN 本就不可表达，新描述更贴近线上文档；reviewer 对「用描述精简抵消增长」的定性是「正当工程而非做账」 |

- reviewer 独立核实为真的关键项：年鉴夹具的诊断成立且不是掩盖产品缺陷（生产两侧
  用的是同一个工厂）；结构闸剩余 +10 的归因（`list_available_tools` 的域枚举从活
  registry 派生，#2421 新增 `python` 域恰为 10 字符；基线由 P5 `a3c388714` 钉定且
  该提交不是 #2421 的祖先）；三例残余「没有能在不违反约束的前提下修掉的」——
  结构闸理论上可以继续裁他波工具的描述凑 10 个字节变绿，但那会把 #2421 的增长从
  闸上摘掉，违背该闸自身的语义。
- reviewer 声明**无法只读复核**的项：各闸与审计的绝对实测值（结构闸
  39,469 / 39,467、`binding_unbacked` 256、debt 3 条违规、tier-2 20,779 / 24,576、
  各项复验的 passed 计数）—— 以本波实测为准。

## D50. 收尾复核：分片 1 / 4 的口径缺口 → 终验 C → 抓到测试侧跨秒竞态（12-13 晚）

**缺口**：回填红灯清单时发现，提交 `a28a7a3cf` 上分片 2 / 3 / 5 / 6 各有三遍，而分片 1 / 4
只补了一遍逆序——另外三遍读数来自上一棵提交 `9d8a41803`。`9d8a41803 → a28a7a3cf` 没有
触及这两个分片清单里的任何模块（交集为空），但改了两个任何分片都可能读到的代码文件
（`migrations/env.py`、`app/tools/science_temporal_tools.py`）与 `migrations/.alloc.json`。
按任务书「每分片两遍 + 逆序」的口径这不算齐 → 终验 C：同一提交上给分片 1 / 4 各补两遍
正向（21:29–21:57）。

**结果**：

- 分片 4：`1 failed / 5576 passed / 31 skipped` ×2（仅 `binding_unbacked` 残余）。
- 分片 1 pass1：`1 failed / 5438 passed / 12 skipped`（仅 `test_debt_ratchet` 残余）。
- 分片 1 **pass2：`2 failed`** —— 多出
  `tests/unit/workflow_runtime/test_p4_webhooks.py::test_replay_with_swapped_delivery_id_still_409`：
  `assert 202 == 409`。

**分诊**（测试缺陷，产品行为正确）：

- 签名格式 `t=<epoch>,v1=HMAC(key, signature_message(ts, body))`，签名覆盖时间戳；重放
  判定绑定 `(hook_id, sig_sha256)`（`app/api/routes/workflow_hooks.py` 里
  `sig_hash = sha256_hex(f"{hook.id}.{v1}")`，`record_delivery` 的唯一约束兜底）。
- 测试辅助函数 `_post()` 每次调用都用 `int(time.time())` 就地重签。两次请求落在同一秒 →
  同一签名 → 409；跨过秒边界 → 两份不同的合法签名 → 两笔不同投递 → 202。同文件的
  `test_trigger_replay_409` 复用同一个 `headers` 字典，所以稳定。
- 受影响：`test_replay_with_swapped_delivery_id_still_409` 与
  `test_replay_without_delivery_id_server_derived_409`（同一辅助函数、同样两次请求）。

**复现与证据**：

- 确定性复现：临时探针（不入库）把 `_sig_header` 换成「每次调用时间戳 +1 秒」的时钟
  （显式传入的 `ts` 照旧尊重）。探针有三部分：对两个重放用例的直接调用；一条不经辅助
  函数的机理对照（同一 body 换时间戳 → 202，再重放原签名头 → 409）；对全文件每个只
  依赖 `api` 夹具的用例的逐例扫描。原文件：16 个探针用例里 **4 failed / 12 passed**，
  失败的恰好是这两个重放用例（直接调用与扫描各红一次）；修后 **17 passed**（多出新增
  的契约用例，全部通过）。提交 `db12b2f58` 的说明里只写了这两个合计数，口径以此处为准。
- 原文件单跑 4 次：3 次 `14 passed`、1 次 `1 failed`（那次只留了汇总行，没记下是哪一例；
  按机理应是这两例之一）。
- 这是 P4 #2419 的测试文件（12-13 批量合并后才进入 master），基线 `55aff956c` 不含它；
- 分片 1 在修掉之前的 6 遍（终验 A ×3、B 逆序、C ×2）里只红过 1 遍。

**修复**（`db12b2f58`，只动这一个测试文件；产品代码零改动）：

- `_post()` 改为必须携带给定的签名头，去掉「就地重签」的缺省路径——日后漏传也无法
  悄悄回到竞态；
- 两个重放用例各签名一次，两次请求共用同一份已签名材料；原有断言一条未动
  （删 0 / 增 3）；
- 新增 `test_same_body_re_signed_at_new_timestamp_is_new_delivery_202`：把「换时间戳重签
  是新投递」这条此前只隐含在实现里的契约边界写成用例。
- 验证：文件单跑 `15 passed` ×2；ruff 通过。

**流程失误（如实记录）**：终验 C 的第一个驱动脚本在 `passes=2` 分支只跑了 pass1 就进入
下一个分片，pass2 没跑；由补写的第二个驱动接续完成。没有作废、重试或降串行任何一遍，
`driver.log` 原样保留（其中 `[shN forward-only: pass1+pass2]` 两行是第一个驱动的
误导性标注）。

**后果**：`a28a7a3cf` 不再是分片 1 的取数提交——分片 1 在 `db12b2f58` 上重跑三遍
（终验 D），读数见红灯清单 §一。分片 2–6 的读数为何可以沿用，见 D51。

## D51. 分片 2–6 的读数沿用 `a28a7a3cf`：判定与机械核对

`db12b2f58` 相对 `a28a7a3cf` 只有一个文件的改动。沿用分片 2–6 的三遍读数，依据三条可
机械核对的事实（每条后面附复核命令；生成本波红灯清单的脚本是执行机上的临时件，对
这三条逐项断言，不入库）：

1. **改动面**：`git diff --name-only a28a7a3cf db12b2f58` =
   `tests/unit/workflow_runtime/test_p4_webhooks.py`，仅此一个文件；它只出现在分片 1 的
   清单里（六分片清单命中数 1 / 0 / 0 / 0 / 0 / 0）。
   复核：跑上面这条 `git diff`；再对六份清单 `grep -c test_p4_webhooks`。
2. **无 import 方**：全仓（py / toml / ini / cfg / yml / yaml / json）没有任何文件引用
   `test_p4_webhooks`。复核：`git grep -n test_p4_webhooks`（除该文件自身与 Markdown
   文档外应无命中）。
3. **清单不变**：在 `db12b2f58` 的干净检出上重跑 `scripts/backend_test_shards.py --shard N`，
   六份清单与 B / C 轮实际使用的清单逐字节相同（各 494 模块）。
   复核：在两棵提交的干净检出上各生成六份清单（`--output`），逐份 `cmp`。

分片的执行由「仓库树 + 该分片清单」决定（按清单收集、`--dist loadfile`）。对分片 2–6
而言，两者相对 B / C 轮都没有变化——多出的那个文件既不被收集，也不被 import。

`db12b2f58` 之后只有 Markdown 改动（本清单与规划文档）。读取 `docs/**` 与
`planning/**/*.md` 的测试只有文档门 `tests/test_docs_no_absolute_file_links.py`（另两处
`rglob` / `glob` 是 ADR 目录与 skills 目录，不在改动面内）。派生账本里没有任何制品以
这两棵目录树为输入（`generated-artifacts.json` 零命中）。

这两点的实测（在包含全部未提交文档的最终内容上，22:33–22:42，日志在执行机
`/tmp/p2zero/scratch/final-accept.log`）：

- 文档门 `7 passed` ×2。文档定稿之后与文档提交之后各再跑一遍，留痕见 D53。
- `refresh_derived_artifacts.py --check`：**18 PASS / 1 FAIL**。唯一的 FAIL 是
  `lockfile-freshness`——这一步要联网重新解析 `requirements.txt`（`uv pip compile … -o
  /tmp/requirements.lock.fresh && diff`），收尾时网络不通，报
  `Failed to fetch: https://pypi.org/simple/scikit-learn/`。本分支没有触碰
  `requirements.lock` / `requirements.txt` / `pyproject.toml`，这一项的状态与 master 相同；
  **网络恢复后需要复跑一次**。
- 更正一处此前的表述：LEDGER 第 12 / 16 轮与 PR 正文旧稿里的「`refresh --check` 18/18」
  是用剔除 `lockfile-freshness` 步的同一套逻辑跑的（该步 P1 所有）。派生物 18 项 PASS 的
  结论不变，但「完整脚本 exit 0」在收尾时并没有测到，PR 正文已改为如实表述。

**没有做的事**：没有在 `db12b2f58` 上把六个分片整体重跑（约 2.3 小时）。如果 owner
要求字面意义上的「六个分片都在最终提交上跑过」，驱动脚本与清单都在，一条命令即可
补跑；在此之前，红灯清单的终验表逐分片标明取数提交，不把沿用说成重跑。

## D52. 第五轮独立 review 清偿（12-13；范围 = `db12b2f58` + 文档增量；结论 ACCEPT-AFTER-FIXES，P0 1 / P1 3 / P2 2 / P3 4）

| 条目 | 意见 | 处置 |
|---|---|---|
| P0-1 | PR 正文「终验树 `a28a7a3cf` 之后的提交只含文档」是错误陈述——其后还有 `db12b2f58` 这个测试文件提交 | **已改正**（复核进行期间已改，reviewer 读到的是旧稿）：纪律一段不再有这句，并加粗声明「分片 2–6 的读数取自 `a28a7a3cf`，没有在 `db12b2f58` 上整体重跑」 |
| P1-1 | 产品文件 `app/services/gis_harness/representation_binding/taxonomy.py` 在逐文件修复表里零覆盖 | 采纳：补「产品词表」一行（分类表补登记 3 个 intent kind，D3） |
| P1-2 | 「文档门 / refresh 在最终提交上复跑两遍」当时没有留痕，而且文档增量尚未提交，字面上测不到 | 采纳：在含全部未提交文档的最终内容上实跑并留日志（文档门 7 passed ×2；`refresh --check` 18 PASS / 1 FAIL，FAIL 是联网的 `lockfile-freshness`）；红灯清单与 D51 的措辞改为「在包含这些改动的最终内容上」。顺带更正了此前「`refresh --check` 18/18」的不实表述（见 D51） |
| P1-3 | 「本清单由脚本生成…不成立即拒绝生成」指向不在库里的工件 | 采纳：红灯清单头部与 D51 改为列出可独立复核的命令，并写明生成脚本是不入库的临时件 |
| P2-1 | 探针计数按单次运行读不通（4 + 12 = 16 ≠ 14；17 ≠ 15） | 采纳：D50 写明探针三部分与算术；LEDGER 第 18 轮同步。提交 `db12b2f58` 的说明不改——改写会换掉终验 D 取数提交的哈希，口径以 D50 为准 |
| P2-2 | 「及基线期 18 个文件」把 14 个未点名的测试文件与本波 6 个 planning 文档藏在聚合短语后面，且「18」对不上任何清点口径 | 采纳：逐文件修复表补「基线期既有测试随动（逐名）」14 个文件与「本波文档」一行；聚合行只留点名的 4 个；派生物一行由通配改为逐名。改后用脚本核对：88 个改动文件逐个按完整路径出现在正文里 |
| P3-1 | 红灯清单 §五 未注明口径不含 xfail | 采纳：补一句 |
| P3-2 | §二 multi_pod 行把产品侧提交 `6777ad508` 写成了断言改钉的提交（实际在 `8dfa2f8df`，已随 #2417 入 master） | 采纳：改写该行，并在 §二 引语里说明三处早期快照已入 master |
| P3-3 | PR 标题后缀是 12-12 旧基线叙事残留 | **保留**：标题是任务书逐字指定的；正文首段写明「归零尚差 3 例」 |
| P3-4 | 「15 类红」的类别拆分有重叠嫌疑 | 采纳：改为「抓到 16 类、清偿 15 类」并按红灯清单 §三 的行数拆分（4 + 1 + 10 + 1，结构闸一类只清偿一半）。原拆分把 rebase 后的两类漏在了三类之外 |

- reviewer 独立复算为真的主张：竞态诊断逐环成立（签名覆盖时间戳；`(hook_id,
  sig_sha256)` 唯一索引与路由实现）；修复只动测试文件、断言删 0 / 增 3；新增契约用例与
  路由实现逐行对得上；全仓没有残留的「逐次重签却期望 409」写法。终验表逐格与 18 个
  取数 junitxml 一致，四个 `driver.log` 的启动行对应各自提交，合计 113,286，失败并集
  恰为 3 例；A 轮对照表与 `final2` 一致；§五 202 条 skip 逐条一致；基线列与
  `baseline/` 的 12 个 XML 一致。沿用论证的三条事实为真，并独立重算六份清单逐字节
  相同，间接依赖排查未发现依赖。88 个文件的计数与 P1 所有权文件零触碰。13 处
  `file:line` 引用全部命中。
- reviewer 声明**无法只读复核**的项与处置：探针实测数（见 D50）；最终工作树上的文档门
  与 `refresh --check`（见 D51 / D53）；各闸绝对实测值（以本波实测为准，见 D53）；
  新增测试的参数化展开数（已用 `pytest --collect-only` 补测：22 / 17 / 21 / 28 / 7 / 10，
  共 105 例）。

## D53. 收尾留痕：网络阻断、lockfile 步与最终内容上的复跑（12-13 晚）

**网络**：约 21:20 起本机到 GitHub 不通。现象：`github.com` / `api.github.com` 被解析到
`2001:2::9x`（TUN 设备 `Meta` 的 fake-IP 段），TLS 握手直接 EOF；`pypi.org` 同样不通，
国内站点正常；直连真实地址也经由同一个 TUN 设备转发，同样失败。这是本机代理上游的
问题，本波无法修复，只能持续重试（后台每 20 秒一次）。后果：

- `git fetch origin` 失败 → **master 是否在 `d018321bb` 之后再次前移，收尾时无法确认**。
  网络恢复后的第一步是重新 fetch；若 master 又前移，需要 rebase，并按 D51 的口径重新
  核对取数提交。
- 推送与新开 PR 被阻塞。分支上的提交完整保存在本地工作树。

**`lockfile-freshness`**：联网步，收尾时无法测量；本分支未触碰 `requirements.lock` /
`requirements.txt` / `pyproject.toml`。详见 D51。

**最终内容上的复跑**（`db12b2f58` + 本次文档提交；文档提交不涉代码）：

- 验收命令块（22:33–22:42，日志在执行机 `/tmp/p2zero/scratch/final-accept.log`）：
  文档门 7 passed ×2；鉴权 + 边界 59 passed ×2；闸门组 36 个文件 3 failed / 465 passed /
  1 skipped ×2（3 例即三例残余）；`check_import_boundaries.py` OK；ruff 全过；
  preflight PASS；`alloc_migration --check` OK（111）；`refresh --check` 18 PASS / 1 FAIL
  （`lockfile-freshness`）；`git diff --check` 干净。
- 该命令块跑完之后文档又有一轮改动（第五轮 review 的清偿）。文档门因此在定稿内容上
  再跑两遍，文档提交之后对着提交本身再跑一遍；这两次的读数写在回合报告里，不写在本
  文件里（本文件属于被测内容）。

## D54. 收尾：网络恢复、master 第二次前移、第二次 rebase 与派生物再生成（12-13 深夜）

**网络**：22:55 恢复（后台重试第 98 次成功）。D53 里「master 是否再次前移无法确认」随即
有了答案：`origin/master` = `029fc4c79`，比 `d018321bb` 多一个合并 #2437（12-12 波合并后
重新生成派生文件），只改 7 个派生物，没有代码 / 测试改动。

**处理**：`git rebase origin/master`（rebase 前的顶端 `944c51969` 留在本地备份分支
`p2-backup-pre-rebase2-20261213`）。7 个重叠文件里 6 个冲突，一律取上游版本，其余自动
合并。上游版本是在没有本分支改动的 master 上生成的，在 rebase 后的树上有 4 项陈旧
（QUALITY_MANIFEST / QUALITY_REPORT / generated-artifacts 账本 / RELEASE_READINESS）→
用同一套刷新链再生成（剔除 P1 所有的 lockfile-freshness 步），提交 `afb730091`。

**rebase 前后的提交对应**（本文与红灯清单里凡称「取数提交」均指左列）：

| rebase 前（取数 / 记账所用） | rebase 后（PR 历史） | 内容 |
|---|---|---|
| `dddcdc4df` | `412f62cbf` | 基线期 42 例 + findings + 工具面 + harness + 派生物 |
| `095d2ff61` | `fcd1b8883` | 终验第一轮 3 类 |
| `9d8a41803` | `cf5cc40b1` | 第一次 rebase 后派生物 + #2436 |
| `a28a7a3cf` | `dc58fbb07` | 合并后 9 类 |
| `db12b2f58` | `4a9b082d1` | webhook 跨秒竞态（测试侧） |
| `944c51969` | `43d4f3f72` | 文档收尾 |

**取数树 → 再生成后的树**：与 rebase 前的 `944c51969` 相比，QUALITY_MANIFEST.md /
quality-manifest.json / quality-report.json **逐字节相同**；RELEASE_READINESS.{json,md}
各差一行（「生成时的提交号」），generated-artifacts.json 差两行（账本里对应的两个
content_fingerprint）。所以在 D55 的修复之前，最终提交相对取数树的差异 = 分片 1 的
一个测试文件 + 本波文档 + 这 3 个派生物各一行。

**读取这 3 个派生物的测试**：机械排查（点名文件名，或经派生脚本 / 账本模块间接读取）共
5 个文件——`tests/integration/test_quality_v3_coordination.py`、
`tests/integration/test_quality_v3_release.py`、`tests/quality/test_generated_artifact_graph.py`、
`tests/quality/test_integration_platform_gate.py`、
`tests/unit/test_integration_preflight_snapshot.py`——全部含于复跑组。其中
`test_quality_v3_release.py` 是守卫拦下来才补进清单的（它加载 RELEASE_READINESS 的生成
脚本）；守卫最初还报了两个误报（数据生命周期域里同名的 `build_artifact_graph`），已从
判定里排除。

**复核命令**（取数提交只在执行机本地，先确认 `p2-backup-pre-rebase2-20261213` 存在）：

```
git diff --name-only a28a7a3cf 331d22e5d            # 13 个文件（含本波文档与 3 个派生物）
git diff --stat 944c51969 331d22e5d -- docs/integration docs/quality/generated-artifacts.json
for f in docs/quality/QUALITY_MANIFEST.md docs/quality/quality-manifest.json \
         docs/quality/quality-report.json; do git rev-parse 944c51969:$f 331d22e5d:$f; done
```

**`lockfile-freshness`（联网步，已实测）**：FAIL，且与网络无关——按 CI 同款命令重新解析
`requirements.txt`（`uv 0.13.1`、`--python-version 3.12`）得到 `filelock==4.5.3`、
`soupsieve==4.1.5`，仓库里的 `requirements.lock` 钉的是 4.5.1 / 4.1.4（上游 PyPI 新发版）。
本分支未触碰 lock / requirements / pyproject，master 上同样红；P1 所有，需重钉。

**`afb730091` 上的验收命令块**（23:11–23:20）：复跑组（40 个文件）×2 —— 第一遍 4 failed
（三例残余 + D55 的间歇红），第二遍 3 failed（仅残余）；文档门 7 passed ×2；鉴权 + 边界
59 passed ×2；import boundaries OK；ruff 全过；preflight PASS；alloc OK（111）；
`refresh --check` 18 PASS / 1 FAIL（仅 lockfile-freshness）；`diff --check` 干净。

## D55. 收尾复跑抓到的间歇红：会话目录对交付作业的两次并发读（12-13 深夜；产品侧）

**现象**：`afb730091` 上的验收复跑组第一遍多出一例 ——
`tests/test_generated_files_journeys.py::test_j1_j2_delivery_generation_to_verified_download`：
`assert any(item.startswith(f"delivery:{job_id}") for item in early_ids)` 失败（:189）。
第二遍通过。此前的记录：12 遍取数（V2 轮 ×3 时该文件还在分片 6 的清单里，其后 A ×3、
B 逆序、C ×2、D ×3 在分片 1 的清单里）与验收组 4 遍均未出现；在未修复的干净检出上单跑 40 遍 + CPU 争用下 40 遍也未复现。合计约 100 次
运行里 1 次。当时机器上另有 P1 / P3 两个会话在各自的 worktree 里跑测试。

**根因**（`app/services/generated_files/catalog.py::list_session_files`）：

- 目录对交付作业的投影由两个独立查询拼成：「已完成交付」（`status == "completed"`，
  再从磁盘读回执取成员）与「未完成作业行」（`status != "completed"`）。
- 两者经 `asyncio.gather` 在两个线程里各自执行，不是同一快照。
- 写入侧（`app/services/data_delivery/service.py::_finalize_delivery`）的顺序是
  回执落盘 → `mark_succeeded_sync` 提交。若「已完成」读在该提交之前执行、「未完成」读
  在之后执行，作业在两侧都不出现。更精确地说：回执在阶段 B 就写进 staging 目录并随
  `atomic_publish` 的目录改名一起可见（`service.py` 的 `write_receipt(staging, …)` →
  `atomic_publish(delivery_id)`），阶段 C 只是重写它以补 durable / artifact_ref 字段，
  之后才提交状态。所以凡是走到 completed 的写路径（正常 finalize 与收尾降级的
  `_converge_completed_after_publish`），回执都先于状态提交在盘上。端点文档写着「单请求内聚合一致」，测试断言的是
  「不隐身」——按契约为准，这是产品缺陷，测试没有问题。本波此前没有碰过这个文件。

**确定性复现**（临时探针，不入库）：把 runner 卡在执行体内（状态 running）→
「已完成」读先执行（读不到）→ 放行 runner 至 completed →「未完成」读才执行（也读不到）。
原用例在同一处断言失败，3/3。对照组只换读序（「未完成」读先于放行）：全程通过。

**修复**（`331d22e5d`）：

- 先读未完成行、再读已完成交付（顺序 await）。此后才完成的作业已在未完成读里；此前
  已完成的作业，其回执先于状态提交落盘，已完成读必然读到。
- 两次读之间完成的作业两侧都有：以带回执的已完成视图为准，去掉过期的未完成行
  （`_drop_completed`）。回执缺失的已完成作业在已完成侧本就不可见，其未完成行保留。
- 两条查询本身一字未改（过滤、限额、授权语义不变）。
- 回归测试 3 例：`tests/test_session_generated_files.py`（钉住读序；钉住去重）、
  `tests/test_generated_files_journeys.py`（端到端：作业恰在两次读之间完成时，目录
  仍可见且不留过期的未完成行）。

**检验**：

- 未修复的代码上 3 例全部失败，失败原因即修复点：读序 `['completed', 'pending']`；
  未完成行 `['job-1', 'job-2']` 未去重；端到端只看到过期的 `delivery:1`。
  第一次做这个检验时 3 例也「失败」，但原因是我的测试桩写错了（`temporal_list_items`
  返回二元组而被桩成列表）——那一轮作废，修桩后两边重跑，端到端那例还修了一处
  自己的笔误（`sessionmaker` 少了一对括号）。
- 修复后：3 例通过；两个测试文件整跑 31 passed ×2。
- 可达范围：`list_session_files` 的入口有三处（`/files/sessions/` 路由、工具
  `list_generated_files`、chat session views 的 `generated-files` 路由）。按文本可达判定，
  tests/ 下点名任一入口的文件共 6 个（分片 1 / 2 各 1，分片 4 / 5 各 2）；
  已核对仓内没有「遍历注册表并逐个执行工具」的测试，所以不存在不点名入口的执行路径。
  R = 这 6 个 + 1 个只用到目录模块分页 / 过滤的 `tests/test_generated_files_scale.py`
  + 2 个 cartography 标记的 atlas_batch 测试（CI 的 marker 过滤下 0 例）——R 实际执行
  7 个文件。在 `331d22e5d` 与最终代码提交 `1c0dabae2` 的干净检出上各跑三遍（两遍
  正向 + 一遍逆序）：每遍 73 passed，顺序独立性裁决 OK。六份分片清单在 `1c0dabae2` 上
  逐字节不变。
- `331d22e5d` 干净检出上的验收命令块（23:55–00:05，日志在执行机
  `/tmp/p2zero/scratch/verify-fix-chain.out`）：复跑组 49 个文件 3 failed / 623 passed /
  1 skipped ×2（失败即三例残余）；文档门 7 passed ×2；鉴权 + 边界 59 passed ×2；import
  boundaries OK；ruff 全过；preflight PASS；alloc OK（111）；`refresh --check` 18 PASS /
  1 FAIL（仅 lockfile-freshness）；`diff --check` 干净。修复后派生物没有变陈旧
  （没有哪个登记的输入覆盖到 `catalog.py`）。
- `1c0dabae2`（只动两个测试文件的加固提交）干净检出上的验收命令块（00:41–00:52，日志
  `/tmp/p2zero/scratch/verify-fix-chain2.out`）：复跑组 49 个文件 3 failed / 623 passed /
  1 skipped ×2；R ×3 每遍 73 passed、裁决 OK；文档门 7 ×2；鉴权 + 边界 59 ×2；其余同
  上一条。产品代码自 `331d22e5d` 起未变（`git diff --quiet 331d22e5d 1c0dabae2 -- app/`）。
- 没有做的事：六分片没有在最终代码提交上整体重跑；修复后没有再做自然抽样的发生率
  对比（修前约 100 次里 1 次，样本量不足以在统计上显示差异——证据是确定性复现与
  回归测试）。
- **中止运行披露**：23:27–23:29 有一次 41 文件复跑组的运行在主工作树（当时带着未提交
  的修复）上启动，63% 处中止、无汇总行，只有一个 F；它不是本记录里的步骤（同目录下
  23:21 新建了三个 shell 快照，即有三个会话在那时启动，来源无法确认），未计入发生率。
- **复核命令**：

```
git diff --name-only afb730091 331d22e5d            # 修复提交改动的 3 个文件
git diff afb730091 331d22e5d -- app/services/generated_files/catalog.py
grep -rlE "/files/sessions/|list_generated_files|generated-files|list_session_files|list_session_generated_files|get_session_generated_files" tests --include='*.py'   # 6 个
grep -rnE "pytestmark" tests/unit/atlas_batch/test_atlas_jobs_index_map.py tests/unit/atlas_batch/test_qa_report.py
```

- **证据留痕**（本波执行机 `/tmp/p2zero/scratch/`）：确定性探针在未修复 / 已修复检出上
  各有日志（`evidence-probe-unfixed.log`、`evidence-probe-fixed.log`）——未修复检出上
  3/3 复现（抛错行逐字核对到上面那条断言），已修复检出上该读序构造不出来（未完成读
  先执行并等到超时）；加固后的回归测试对未修复产品代码的失败输出在
  `evidence-mutation.log`（读序、去重、端到端三例都因预期断言失败）；两个测试文件
  整跑 `31 passed ×2` 的日志 `tests-hardened-x1.log` / `tests-hardened-x2.log`。

**范围说明**：这是数据交付 / 生成文件域（GOAL-20261130-02）的既有代码，不在任务书的
禁触清单内；修复是单独的提交，便于该域 owner 复核或拆出。

## D56. 第六轮 review：D55 回归测试的加固（12-14 凌晨；仅测试）

第六轮独立 review 只审 D55 修复引入的 3 个回归测试，发现三处「测试对被审模式不敏感」：

- **P2-1**：读序用例的 `_pending` 桩无让出点——「先入 gather、仍并发」的写法记录到的
  调用序与顺序 await 相同，断言失效。清偿：读中间 `await asyncio.sleep(0)`，断言序
  `pending:start → pending:end → completed`（`tests/test_session_generated_files.py`）。
- **P2-2**：去重用例两侧都给字符串，`_drop_completed` 里的 `str(row.id)` 被删也通过。
  清偿：作业行主键用 `int`（101 / 202）、视图 `job_id` 用字符串（"101" / "202"），
  与真实类型一致，钉住字符串化对齐。
- **P3**：端到端门控用例断言提前失败时 runner 卡在执行体、占用模块级
  `_WRITER_SEMAPHORE` 留给后续用例；docstring 夸大未修复代码的失败形态。清偿：
  `finally` 放行 + `_ACTIVE_RUNNERS` 有界等待（15s）；docstring 改如实。

三项均为仅测试改动，提交 `1c0dabae2`（与 `331d22e5d` 分开，保持修复提交单一职责）。

**`1c0dabae2` 干净检出上的验证链**（`/tmp/wt-final-1c0dabae2`，00:41–00:52，日志
`/tmp/p2zero/scratch/verify-fix-chain2.out` 与 `/tmp/p2zero/final7/`）：

- R（点名 `list_session_files` 任一入口的 7 个文件 + 2 个相关测试）×3：每遍
  73 passed，`ORDER-INDEPENDENCE OK: failure sets identical`。
- 复跑组 49 文件 ×2（CI 同款命令 `-n 2 --dist loadfile`）：各 3 failed / 623 passed /
  1 skipped，失败集逐遍一致且恰为三例残余。
- 文档门 7 passed ×2；鉴权 + 边界 59 passed ×2；`check_import_boundaries.py` OK；
  ruff 全过；preflight PASS；`alloc_migration --check` OK（111）；`refresh --check`
  18 PASS / 1 FAIL（仅 `lockfile-freshness`，上游 PyPI 发版，P1 所有）；`diff --check`
  干净；`git diff --name-only origin/master...HEAD | wc -l` = 89。

至此 PR_BODY 的「验证命令均在修复提交干净检出上执行」的表述按实际执行树回填为
`331d22e5d` 与 `1c0dabae2` 各一遍（其间只有测试加固与文档，无产品代码改动）。

## D57. 第六轮补充：文档层面的复核与清偿（12-14 清晨；仅文档）

第六轮的独立复核分两段：接续会话审了 3 个回归测试（D56），另一段审未提交的文档增量，
在文档里发现 4 条错误陈述与 2 条证据缺口（它们随文档一起进了推送，是本次补记的直接原因）：

| 条目 | 意见 | 处置 |
|---|---|---|
| P0-1 | 红灯清单把修复涉及的两个测试文件写成了分片 1 的 webhook 文件（「其一即上面那个」），与同段「13 个文件」自相矛盾 | 采纳：改为「分片 1 与分片 4 的清单内各一个」；差异段改为「产品 1 + 测试 2」 |
| P0-2 | R 的构成描述不实：点名入口只有 6 个文件（`test_generated_files_scale.py` 只用分页 / 过滤），另 2 个是 cartography 标记、0 例 | 采纳：如实描述 6 + 1 + 2；守卫改为逐项断言这三个例外 |
| P0-3 | 逐文件表与 diff 成员不一致：`ALGORITHM_CATALOG.md` 已被 #2437 吸收（不在 diff 内），`tests/test_import_boundaries.py` 漏进表 | 采纳：表内改正（计数仍 89），并注明 #2437 |
| P0-4 | LEDGER 完结行提交数多算（「9 个 + 文档提交」） | 采纳：改为 8 个非文档提交 + 2 个文档提交，共 10 个 |
| P1-1 | 文档门的证据早于文档定稿 | 采纳：定稿内容上 ×2、提交之后 ×2，日志见 LEDGER 第 24 轮 |
| P1-2 | 「复核命令见 D54 / D55」悬空，且「经脚本核对」指向不入库的脚本 | 采纳：D54 / D55 补上可独立复核的命令；红灯清单头部说明脚本是执行机临时件 |
| P2-3 | 兼容性一节没提目录读序带来的可见变化 | 采纳：补三点（瞬时重复消失、过期 running 行消失、多一次串行查询） |
| P3 | 措辞与计数（「各差一行」实为账本差两行、根因 6 条实为 7 条、回滚漏第一个文档提交、D55 的「12 遍」标签、中止运行未披露） | 采纳：逐处改正；中止运行见 D55 |

- 未改的三条 P3（保留并记录理由）：去重判据 `receipt is not None` 比渲染条件宽（不可达
  组合）；`_MAX_PENDING_DELIVERIES` 帽下恰有作业完成时可见行少 1 条的边角；未完成行读
  与已完成读之间既有的授权不对称（不是本修复引入）。三条都不改——产品修复已进入
  「取数树 → 最终提交」的等价论证，改产品文件会让该论证失效。
- 复核为真的关键项：竞态诊断逐环成立；**没有找到反例**（能把 data_delivery 作业写成
  completed 的只有 `_finalize_delivery` 与 `_converge_completed_after_publish` 两处，
  都在 `atomic_publish` 之后；取消落的不是 completed；幂等复用不改状态）；去重语义安全
  （`str(row.id)` 与 `job_id` 都是十进制整数字符串，主键无跨租户同 id）；两条查询本身
  一字未改；可达集合 6 个文件确实都在 R 里；不越界（数据交付域不在禁触清单内）。
- 本补充的清偿随文档提交落入 PR #2438；产品代码未动。
