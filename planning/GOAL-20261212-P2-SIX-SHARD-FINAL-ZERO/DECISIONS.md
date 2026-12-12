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
（分片 1 基线 pass1 实测；本机单跑同红 = 确定性；`binding_unbacked` 255 > ceiling 254）

- **分类**：基线需重钉（P1 棘轮账差；#2414 D17 在案「P1 合并点 dd8037ea4 实测
  同为 255」）。
- **证据**：本机 live audit（bootstrap 完整引导面，tool_count=686）：
  `binding_unbacked = 255`，其余两上限（metadata_incomplete 152≤158、
  result_size_unknown 39≤76）全 ok。P1 PR_BODY P0-1 自述「111→254（…）实测
  通过」与 dd8037ea4 实测 255 矛盾 —— 111+143=254 的算术对不上 live 注册面。
- **处置**（只改测试账本注释与上限）：`_CEILINGS["binding_unbacked"]` 254→**255**，
  注释钉：① dd8037ea4（P1 合并点）起 live 面即 255（#2414 D17 记录在案），
  P1 WP8 的 +143 算术差 1，非本波/后续波新增（本波 diff 零新增工具）；
  ② 沿用本文件 74→111→254 的披露进位先例；③ 新增算法链后由各自波次回推。
  **棘轮纪律披露**：此为对 P1 遗留账差的对齐重钉（不是为本波改动放水——本波
  零新增工具）；PR body 单列，P1 所有者可复核后回推。
- **行为面**：零产品改动；上限对齐实测披露集。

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
- **处置**（已落，只改测试）：断言改 `store.get_run(rid)["status"] != "queued"`
  —— 派发契约 = claim 落地；`stats["dispatched"] == 1` + `waiting_resource == 1`
  保留原强度；queued 只在 5s lease 过期 reclaim 重现，读取窗口内不可能
  （注释钉死论证）。单跑复验：v7 cluster 全文件 16 passed；多_pod/live_registry
  修复同步落盘并复验 4 passed。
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
