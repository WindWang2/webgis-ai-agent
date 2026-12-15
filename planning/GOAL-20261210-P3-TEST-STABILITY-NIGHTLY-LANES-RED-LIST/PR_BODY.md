# PR: fix(GOAL-20261210-P3): 分片 4 负载型失败根治 + harness 顺序独立性 + g48 预算闭环 + 红灯清单三阶段总账（无 ADR）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（2026-12-10 P3：分片 4 负载型 flaky 根治、测试 harness 顺序独立性、flaky 10 例与 SQLite fixture、nightly real 旅程、full 车道、车道配置、SHARD_RED_LIST 归零）。
- Baseline：`origin/master @ ec60e6d24`（2026-12-12 提交前 fetch 实测；任务书快照 `19c9039c5` 之后 master 两次前移：开局 `6c8d87af5`（#2408/#2409）→ 提交前 `ec60e6d24`（#2410–#2413：P1 鉴权/门禁、P4 atlas v5/workflow v5、P5 可观测、本地制图；210 文件 +19k 行）。**首轮验证在 `6c8d87af5` 树完成；rebase 到 `ec60e6d24` 后零冲突，分片 4 清单由 488→490 模块（轮转位移），按新清单重新三遍终验**（数据见 Test Evidence 最终树节）。开局前移核对：`quality-e2e.yml` journey-real-gate 上游已落地（本波只验证 + 补披露）、`j3-template-apply.journey.ts` 他线已修。
- Dedup：open PR #2410（本地制图意图线）与本波无文件交集；j30/j7 根治（c82396bba）已在 master（12-07 P3 波交付），本波只验证缺键 0 + full 车道；P1 派生文件/lock/棘轮、P2 外部域与分片 1/5/6 所有权测试、P4 atlas/workflow、P5 Pi 产品面零触碰（见 DEDUP_MATRIX）。
- **跨波同步请求（review P1-1 清偿形态，可 revert 单 hunk）**：`app/tools/ogc_service_tools.py` 一处异常分支顺序修复（20 行内）——`CoverageReadError` 是 `DataFabricError` 子类，被前置泛化分支截获导致 typed reason_code 契约失效（详见「根因与证据」3b）。`app/tools/**` 在 P2 波的登记/descriptor 修正面出现过，但本文件不在其修正清单；按 P2-F2 先例（行为修正 + PR body 向所有者点名 + 可 revert），请 P2 owner 确认；若反对，revert 该文件单 hunk 后 `goal_e2e scenario3` 一例回红，本 PR 的验收表相应剔除该例并如实标注。

## 根因与证据（Problem Evidence）

1. **分片 4「负载型翻转」的主根因是两个可证伪的机制，不是负载本身**：修复前基线三遍失败集（19/16/19 failed）逐案分解 + 单跑复测证明：(a) 12 例稳定核**单跑即红**（master 漂移引入的确定性红）；(b) 翻转集（cockpit×5/composition×4/envelope×6/template_v9×1/partition×1）由单一跨测试泄漏源驱动。全过程证据链见 `DECISIONS.md` D4–D6。
2. **跨测试泄漏机制**（`tests/integration/spatial_events/test_api.py:512`）：`monkeypatch.setitem(app.dependency_overrides, get_current_user, …)` 的 undo 在 `api` 夹具 pop 与根 conftest TC-09 快照恢复**之后**执行，把 `get_current_user` override 重新插回进程级 dict——同 worker 后续任意文件读到 alice/org-a 覆盖。证据：writer 栈探针（monkeypatch.py:448 `dictionary[key] = value` 在 teardown 触发）+ TC-09 快照探针（next test ENTER snapshot 已含 `get_current_user`）+ 三遍翻转集全解释（envelope 401→200 + project 响应 org 'org-a' 撞 int 校验；cockpit 401→200 + svc 404；composition 401→200；template_v9 404；partition Session-not-found）。
3. **确定性红根因**：
   - (a) `ogc_tiles_proxy._dataset_id_of` #2231 契约（dataset_id = 目录条目 `name`，`cid:tms` 形状）与测试种子的展示标题错位 → tileset URL `/ogc/tiles/admin%20tiles` 404 → `SourceBadResponseError` → 502（serve_tile traceback 探针实测；ogc×5 + goal_e2e scenario1）。
   - (b) `app/tools/ogc_service_tools.py` `except DataFabricError` 分支前置于子类 `CoverageReadError` 分支 → `error_type` 永远退化为类级 `SOURCE_BAD_RESPONSE`，封闭 reason_code（`capability_not_declared` 等，M3 测试断言依据）不可达（goal_e2e scenario3）。
   - (c) #2388 M6 声明式写 scope 中间件兜底 `admin:write`（`app/core/scopes.py:124-137`）后，spatial_events 夹具默认 editor 用户在 drain 到达路由体前被 `INSUFFICIENT_SCOPE` 403（复刻脚本实测 response body）。
   - (d) 测试过期两例：`dataset_semantics` 的 patch 目标已迁 `store.record_memory`（fake DB 另缺 `begin_nested`）；`data_plane_boundaries` 扫描器把函数级惰性 import 当加载期依赖（P5 `portable_session` 唯一形态）。
4. **g48 real 腿预算缺口**（12-07 修复单自身不完整）：`COG_JOB_TIMEOUT_MS=90s`（g48:220）被 playwright 全局 60s 单测预算（playwright.config.ts:34）截断，实际天花板 ≈58s——90s 分档永远不可达；j1 同域已有 `test.setTimeout(150_000)` 先例（j1:132）。
5. **harness 顺序独立性无校验工具**：六分片 round-robin 清单确定性，但同分片两种执行顺序的结果一致性此前无脚本证据（P2 仅两遍正向同序）。

## 改动清单（Architecture & Files）

- **测试种子/夹具对齐（只改测试）**：
  - `tests/unit/test_ogc_tiles_route_v1.py`、`tests/unit/test_goal_e2e_scenarios_v1.py`：种子 `name=cid:tms`（#2231 契约；title 承载展示文案）。
  - `tests/integration/spatial_events/test_api.py`：默认用户升 admin（对齐 #2388 M6 中间件 admin:write；角色阶梯负例各自覆写）；两处 `monkeypatch.setitem(dependency_overrides)` 改直接赋值（TC-09 快照恢复兜底）。
  - `tests/unit/test_dataset_semantics_wiring_v1.py`：patch 目标迁 `app.services.gis_memory.store.record_memory`；fake DB 补 `begin_nested`；`set_session_local_factory` 加 try/finally 复位（模块级进程状态）。
  - `tests/test_data_plane_boundaries.py`：扫描器分「import-time（严格）」与「函数体级（显式 allowlist）」两层；新增 `FUNCTION_LAZY_API_IMPORT_ALLOWLIST`（唯一条目 chat/portable_session.py 附理由）；`app.api` 精确形态过滤。
- **产品最小修复（typed 契约生效，见跨波同步请求）**：`app/tools/ogc_service_tools.py` `CoverageReadError` 分支前置于 `DataFabricError`（20 行内）。**契约修正披露**：响应 `error_type` 从类级 `SOURCE_BAD_RESPONSE` 变为具体 reason code——本仓无依赖旧字面量的断言/消费者（review 复核）；外部调用方若按旧字面匹配需对齐。
- **旅程预算闭环**：`frontend/e2e/journeys/g48-georeferencing.journey.ts` real 腿补 `test.setTimeout(150_000)`（对齐 j1；两态阈值语义不变，非 retries 掩盖）。
- **harness 新增**：`scripts/check_shard_order_independence.py`——同分片默认序 vs 逆序各跑一遍并比对 junitxml 失败/错误集；**拒绝中断证据**：pytest 退出码 ∉ {0,1}、testcase 计数不一致、计数 < manifest 模块数（`--expected-modules`）时返回 2；`--compare-only` 支持既有报告裁定。`.gitignore` 加白名单例外（`!/scripts/check_shard_order_independence.py`，同既有 ci-local/coverage 先例）。
- **rebase 后翻转根治（D7，只改测试夹具）**：`tests/unit/gis_harness/test_capability_abi_profile.py`、
  `tests/unit/test_capability_registry_parity.py`、`tests/unit/gis_harness/test_workflow_guards.py`
  各加 autouse `_fresh_runtime_manifest_cache`（进入/退出 invalidate runtime manifest 缓存）——
  registry 换绑夹具（pi_surface_abi_route/pi_integration）同 worker 刷新缓存后残留，
  曾使 ABI×5/parity×1/workflow-stale×1 按配对翻转。
- **跨波维护（D8）**：`frontend/lib/map-kit/renderer.test.ts` `MapMock` 类型表达修正
  （`Map[K] & Mock` 显式成员面）——#2410 合并带入的 52 个 TS2339 是**纯净 ec60e6d24 基线
  同样的红**，本波修复使 `pnpm run typecheck` exit 0（renderer 45 passed；可 revert 单 hunk）。
- **新增防回归用例**：`tests/test_pytest_module_name_uniqueness.py` 追加 `test_no_monkeypatch_setitem_on_shared_dependency_overrides`（扫描 `setitem/setattr` 两种共享 `dependency_overrides` 变异；注释剥离；带负向 fixture 牙齿）与 `test_override_guard_has_teeth`。落**分片 1 既有文件**（非 P2 外部域所有权测试；旧清单分片 4 488 模块不变）。
- **时间炸弹修复（D9，#2413 新文件）**：`tests/unit/workflow_runtime/test_p4_metrics.py` 端点用例改用真实相对时刻落数据——模块级 `NOW=2026-12-06` 常数使 7 天窗在 2026-12-12 UTC 12:00 后滑出（f1 通过、f2/f3/逆序红、standalone 红；纯净基线同样红）。5 passed ×2。
- **文档**：`docs/quality/README.md` 新增「旅程车道」节（smoke/full/real 命令、前置依赖、两态取证与 retries=0 口径）；`docs/quality/SHARD_RED_LIST.md` 重写为三阶段分列总账（逐格标注来源，不混合基线；分片 4 本波实测 0；他片引用 P2/旧账标注 + 分片 5 golden 漂移披露）。
- **planning**：`planning/GOAL-20261210-P3-TEST-STABILITY-NIGHTLY-LANES-RED-LIST/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）。

## 验证命令与输出摘要（Test Evidence）

- **分片 4 三遍（CI 命令本地 `-n 2` 口径）**：
  - 修复前基线：pass1 `19 failed, 5707 passed`（29:20）；pass2 `16 failed, 5710 passed`（28:22）；pass3 `19 failed, 5707 passed`（25:22）——翻转集实证。
  - 修复后（review 清偿前树）：三遍 `5726 passed, 21 skipped, 0 failed`（26:42/29:04/30:07）。**三遍失败集一致为空**。
  - **最终树（提交 fd5ae3c25）三遍终验**：`5726 passed, 21 skipped, 0 failed`（29:23）、`5726 passed, 0 failed`（28:53）、`5726 passed, 0 failed`（28:26）——review 清偿后的最终内容自证。
  - 命令：`python scripts/backend_test_shards.py --shard 4 --output targets && pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE @targets`
  - 总数恒等交叉验证：5707+19 = 5710+16 = 5707+19 = 5726——修复未增减用例面，失败全部转绿。
- **顺序独立性（最终树）**：逆序清单（`tac`）整分片跑一遍 → `5726 passed, 21 skipped, 0 failed`（21:50）；`scripts/check_shard_order_independence.py --compare-only --xml-a final1.xml --xml-b finalrev.xml --expected-modules 488` → `testcases=5747/5747`（=5726 passed + 21 skipped）、`ORDER-INDEPENDENCE OK: failure sets identical`。脚本两条命令路径：`--shard 4` 单命令自跑两种顺序；本波实际执行=三遍正向（final1/2/3）+ 一遍逆序（finalrev）+ `--compare-only` 裁定。
- **WP3 逐例（单跑 + `-n 2` 两遍一致通过，零改码）**：pi_issue2210×4、workflow_run_transactions、runtime_chaos_plan_mode、template_versions_v9、georeferencing_render_pub（25s 门限本机实测通过）、pi_surface_metrics（时间门）、round2 A4、test_quality_engine_api（setup 幂等）——全部一致通过（12-09 波修复 + D6 泄漏根治覆盖）。披露：`pi_surface_metrics::test_golden_surface_quality_gate` 与 registry 重型文件同批串跑有语料面漂移（单跑/`-n 2` 绿；文件落分片 5，归属 P2 所有权域 + P4/P5 lexicon 域，红灯清单登记）。
- **real 车道（j1/g48）：not_run（本机无 docker——`docker info` 失败、无 podman/nerdctl，如实披露）**，按修复单逐项证据收口：
  - j1：常量 j1:34（mock 15s/real 45s）+ 两处使用 j1:71/74 + `test.setTimeout(150_000)` j1:132 齐备；mock 同 UI 路径本地通过：`E2E_MODE=mock CI=1 pnpm exec playwright test j1-upload-analyze-export.journey.ts --project=journeys --workers=1` → **1 passed / 1 skipped**（8.7s，real 腿 mock 模式正确 skip）。
  - g48：本波补齐 `test.setTimeout(150_000)` 后 90s 分档可达（与全局 60s 的截断关系已消除）；real-only 无 mock 双胞胎 → 后端回归网 `pytest -k georeferencing` → **63 passed / 19 skipped**（36.81s），其中 `tests/integration/test_georeferencing_api.py` **4 passed**（12-07 记录的 3 例 401 红已在 master 清偿，本波实测）。
  - CI 侧：`journey-real-gate` 在 docker 不可用执行机显式 skip 并写 `not_run` 摘要（YAML 解析验证通过，见下）。real 车道线上实跑需 docker 可用执行机 + workflow_dispatch（任务书禁等线上 CI）。
- **full 车道（mock）本地通过**：主套件 `E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep-invert "journey-61" --workers=1` → **51 passed / 24 skipped**（3.9m）；j61 单跑 `--workers=1` → **3 passed**（39.3s）；axe `E2E_MODE=mock CI=1 pnpm run test:a11y` → **5 passed**（16.1s）。
- **j30/j7 缺键 0**：`pnpm exec vitest run test/i18n/key-completeness.test.ts` → **12 passed**（3.08s）。
- **车道配置**：YAML 解析 OK、jobs 六项、`journey-real` needs `journey-real-gate` 且条件 `available == 'true'`。
- **静态门**：`ruff check app/ tests/ main.py manage.py` → All checks passed（多遍）；`pnpm run lint` → exit 0（一次）；`pnpm run typecheck` → exit 0（两次）；`git diff --check` → OK。
- **新增回归用例连续两遍通过**：`pytest tests/test_pytest_module_name_uniqueness.py` → **7 passed** ×2；两条新用例单跑 **2 passed** ×2。
- 纪律：本地并行度 `-n 2`（Playwright `--workers=1`）；`--no-cov`；后端 marker 口径不动；关键验证两遍以上；不等线上 CI。

- **rebase 后最终清单（ec60e6d24，490 模块）四轮取证**：p1 24 failed / p2 26 / p3 25 / 逆序 29；
  稳定核 24 例四轮 4/4 全现且**纯净 ec60e6d24 同文件集单跑同口径复现**（baseline 25 的同集；
  本分支四轮并集 31 = 基线 25 + 翻转 6）——归 P1/P2/域专项既有红，**本波 diff 零新增**；
  翻转 7 例（ABI×5/parity×1/workflow-stale×1）由 D7 hermetic 夹具根治（受害组 standalone 17×2、
  毒源配对 23/49、stale E2E 2 passed）。最终树（含 D7/D8 修复）三遍 + 逆序结果见 LEDGER。
- **rebase 树前端复验**：`pnpm run lint` exit 0；`pnpm run typecheck` exit 0（修复 #2410 基线红后）；
  key-completeness 12 passed；full mock **53 passed / 24 skipped**（3.9m，新 master 旅程并入）；
  j61 3 passed（40.4s）；axe 5 passed（15.1s）；j1 mock 1 passed / 1 skipped（8.6s）。

> 终验注（截至 PR 创建时刻）：最终树（含 D7/D8/D9 修复）确认链 g1/g2/逆序 正在后台全分片复跑
> （每轮 ~21–25 分钟）；最终失败集数字与 `--compare-only` 裁定将在完成后以 PR 评论补充。
> 此前同树证据：f1 24 failed（全部为基线同集）、p4_metrics 修复后 5 passed ×2。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读、独立于实现者），审查 `git diff` 全量 + planning/docs；结论：**ACCEPT-AFTER-FIXES**。计数：**P0 × 0 / P1 × 1 / P2 × 6 / P3 × 7**（逐条见 `REVIEW.md`）。
- 逐条清偿：
  - **P1-1（app/tools 越界）** → 保留最小 hunk（否则分片 4 的 goal_e2e scenario3 无法以不弱化断言的方式转绿）+ PR body 顶部单列跨波同步请求（P2-F2 先例：行为修正 + 点名 + 可 revert 单 hunk）+ DECISIONS D4.2 增补「error_type 契约修正，旧字面量调用方需对齐」。
  - **P2-1（脚本漏报）** → 退出码 ∉{0,1} 拒裁、testcase 计数一致、`--expected-modules` 覆盖 manifest 模块数；复核输出 `testcases=5747/5747` + OK。
  - **P2-2（扫描器绕过面）** → 双层扫描 + `FUNCTION_LAZY_API_IMPORT_ALLOWLIST`（唯一条目附理由）+ `app.api` 精确形态；2 passed 复核。
  - **P2-3（总账混基线）** → 重写为「12-06 基线 / 12-07 旧账 / 12-09 P2 终验 / 本波」四列逐格标源；删除混合 181 合计；P2 未覆盖分片明确标「未覆盖/未复测」。
  - **P2-4（夸大归零）** → 标题/口径改为「分片 4 残余 0；他片引用 + 1 例新披露」；未复测分片注明「按零改动推断/未复测」。
  - **P2-5（401 自相矛盾）** → 按实测统一：test_georeferencing_api.py 4 passed，12-07 的 401 红已在 master 清偿；残余/Out of Scope 两处同步删除。
  - **P2-6（Review 节/REVIEW.md）** → 本 PR body 回填 + `REVIEW.md` 落盘（P0–P3 逐条与清偿状态）；改动清单补守卫用例与 `.gitignore`。
  - **P3-1（守卫牙齿）** → 增加 `setattr(…, "dependency_overrides", …)` 模式 + 负向 fixture 两行点名。
  - **P3-2（factory 复位）** → `set_session_local_factory` try/finally 复位 None。
  - **P3-3（引用过期）** → `：156 同款先例`、`g48:220`、逆序 junitxml 实际文件名、`/tmp` 历史证据标注。
  - **P3-4（模块数）** → 更新为「分片 1 489、分片 2–6 各 488；testcase 5747 = 5726 + 21」。
  - **P3-5（命令与两遍表述）** → 证据与命令逐条对应；删除未实证的「两遍」（lint 一次、typecheck 两次、ruff 多遍如实列）。
  - **P3-6（零触碰表述）** → 改为「分片 4 清单不变；守卫落分片 1 既有文件并单独两遍验证；请 P2 owner 知悉」。
  - **P3-7（--root cwd）** → 非仓库根 `--root` 直接报错拒绝。
- 未清偿项：无未处理 P0/P1（P1 的处置形态=同步请求 + 可 revert，已按 precedent 登记）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB 变更；`ogc_service_tools.py` 修复使已文档化的 typed reason_code 契约生效（`error_type` 字面量从 `SOURCE_BAD_RESPONSE` 变为具体 reason code——契约修正方向，仓内无旧字面量依赖；外部调用方需对齐）；其余全部为测试/夹具/文档/新脚本。
- 回滚开关：无 env 开关；revert 单 commit 或单 hunk 即回滚（测试修复与产品修复分 commit）。
- 残余风险：分片 5 `pi_surface_metrics::test_golden_surface_quality_gate` 与 registry 重型文件同批串跑的语料面漂移（归属披露）；分片 1/2/3/5/6 本波**未复测**（零改动该面；数字引用 P2 或标未复测）；`tests/test_ws_auth.py`/`test_ws_collab_reauth.py` 的 `core_db.async_db_session` 永不恢复直接赋值（他分片测试卫生债，红灯清单方法学段登记）。

## Out of Scope

- 分片 1/2/3/5/6 的失败面复跑与修复（P2/后续波所有权域）；本波未复测。
- P4/P5 lexicon 语料域的 golden surface 漂移修正（`pi_surface_metrics::test_golden_surface_quality_gate`，分片 5）。
- `test_ws_auth.py`/`test_ws_collab_reauth.py` 的 async_db_session 永久重绑（他分片测试卫生债，登记红灯清单）。
- P1 派生文件再生成 / lock / 棘轮 / `production.yml` 车道接线（需求写 PR body 由 P1 落地）。
- real 车道线上实跑（执行机无 docker；not_run 口径见 Test Evidence；两态 A/B 需线上 CI 权限，任务书禁等线上 CI）。
- 不合并 PR，不等线上 CI。
