# PR: p4(goal-20261209-p4): 图集出版工作台 v4 + 工作流运行时 v4 + 前端质量全量守卫（ADR-0336）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P4 ｜ 增加功能（for 制图与 WebGIS）：图集出版工作台 v4 + 工作流运行时 v4 + 前端质量全量守卫」（12 个 WP）；前置：#2380（图集 v3）/ #2381（工作流 v3）已合并，其 PR body 明示残余（from_node UI 入口、台账 skipped 词表预留）由本波闭合。
- Baseline：`origin/master @ b89447ec8`（2026-12-09，开局实测 first-parent 无前移）。
- Dedup：open PR #2404（P1：门禁/派生工具/lock——其 `refresh_derived_artifacts.py` 仅在其分支，本波手动刷新快照；`tests/quality/snapshots/*` 与 `app/models/__init__.py`、`migrations/env.py` 双方均为加性接触，rebase 双保留）；#2405（P5：Pi 面 + `docs/dev/endpoint-scope-matrix.csv`——本波新增行与其行加性共存）；P2/P3 无 open PR（其占用面：分片测试、`SHARD_RED_LIST.md`、`quality-e2e.yml`、既有旅程修复、`messages.ts` j30/j7 缺键——本波零接触）。ADR 编号 0336（0337 归 P5，无冲突）。

## 根因与证据（Problem Evidence）

1. `app/services/atlas_batch/`（b89447ec8）12 模块无模板/对比/报告面：分幅配置每次手填；`AtlasQaReport`（qa.py:46）只在 manifest/result_summary 落账，无产品化出口；索引图为静态页（index_map.py），无交互面。
2. `app/services/workflow_runtime/schedules.py:685`（b89447ec8）：`_ledger_insert` 仅 `will_run` 分支调用——misfire skip 丢掉的到期时刻不留痕；`WorkflowScheduleRun` 模型 docstring（app/models/project.py:600-603）明示「skipped 词表预留、当前 tick 不写」。
3. `frontend/lib/api/project.ts:411-423`（b89447ec8）：`resumeWorkflowRun` body 仅 `{allow_rerun:false}`——ADR-0334 的 `from_node` 后端通路（workflow_run_recovery.py:130）无任何前端入口；`RecoveryActions` 只有无锚点续跑按钮。
4. `frontend/e2e/a11y/smoke.axe.ts:291`（b89447ec8）：路由清单硬编码 4 条——新路由加进 frontend/app 不会自动纳管；`frontend/test/i18n/key-completeness.test.ts` DYNAMIC_QUOTA 99 处/56 文件只有「只减不增」，own 目录无收敛口径。

## 改动清单（Architecture & Files）

**图集 v4（WP1-4）**
- 新增 `app/models/atlas_template.py` + `migrations/versions/0117_atlas_templates.py`（additive 幂等 create_table；down_revision=0116）：`atlas_templates`（policy JSON + param_schema JSON + created_by/owner_token 归属列）。
- 新增 `app/services/atlas_batch/atlas_templates.py`：CRUD（jobs store 同款 OR 归属谓词，无证明恒假）+ 参数校验（复用 workflow templates `validate_param_values`——同一 schema 形状与错误词表）+ `{{param}}` 标记替换（整值标记按 schema 类型化、`default` 兜底、残余标记 typed 拒绝）。
- `app/api/routes/atlas_jobs.py`：+`templates_router`（`/atlas/templates` 5 端点，CRUD 同步端点走 `Depends(get_db)` 与 workflow_schedules 同款；apply 走会话归属 + `_policy_from_request` 同一归一化路径 + `dry_run_plan` 计划草稿不建 job）；+`GET /{job_id}/plan-diff`（双侧属主 404/自比 422/未完成 409）；+`POST /{job_id}/qa-report`；`GET /{job_id}` 响应加性 `index_map_source`。
- 新增 `app/services/atlas_batch/plan_diff.py`：`diff_atlas_plans` 纯函数（compare.diff_runs 同风格：typed pydantic/列表按键排序/dump 逐字节确定）；取数面双侧一致（计划快照面 ↔ 渲染页面，`sheet_set_source` 披露）。
- 新增 `app/services/atlas_batch/qa_report.py`：`atlas_qa_report.v1`（8 门 + 现场重跑 run_preflight，committed spec 不在 → unavailable 降级）；JSON 串行；PDF 走 `assemble_pages_pdf`，血缘按 `count_pdf_pages` 真实页数。
**工作流 v4（WP5-8）**
- `app/services/workflow_runtime/schedules.py`：`_ledger_insert` 加 status/error_code；tick skip 分支落 `skipped`+`misfire_skipped`（认领事务内，slot 唯一约束幂等）；新增 `preview_next`（n 钳 1..20、逐点 compute_next_run 与 tick 同面、纯读）与 `describe_schedule`（结构化人话字段：五字段集合 + `*_all` 布尔 / interval 秒数——后端不出句子）。
- 新增 `app/services/workflow_runtime/portable.py`：`workflow_bundle.v1` export/import；webhook 段仅 algo/enabled（token/secret 摘要即凭证，永不出包）；三冲突策略（冲突键=目标项目同名工作流；skip 连调度/钩子段一并跳过；overwrite 原位改写保留 id/version/既有调度钩子）；调度导入 parse_schedule 校验 + next_run_at 按导入时刻重算；钩子导入走既有 `create_hook` 重建凭证（明文一次性随响应）；往返 = canonical 图指纹逐字节相等。不改 reuse.py/fingerprints.py 语义（只读调用 `compute_graph_fingerprint`）。
- `app/api/routes/workflow_schedules.py`：+`GET …/schedules/{schedule_id}/preview`（本地 response_model）。
- 新增 `app/api/routes/workflow_portable.py` + `app/main.py` 2 行 include（每波一行的既有惯例）。
**前端（WP4/5/7 + 守卫 WP9/10 + 旅程 WP11）**
- 新增 `components/atlas/index-map-interactive.tsx`（SVG roving tabindex、方向键格网移动跳过禁用格、Enter 打开成员页回调）、`components/atlas/atlas-template-panel.tsx`（列表/保存/参数化 apply）、`components/atlas/atlas-job-extras-panel.tsx`（索引图挂载 + QA 导出 + 计划对比）；`components/atlas/grid-sheeting-form.tsx` 挂载两面板 + `lastAtlasRequest` 快照。
- WP5：`lib/api/project.ts` `resumeWorkflowRun` 可选 `fromNode`（缺省逐位不变）；`lib/hooks/use-workflow-workspace.ts` resume 透传；`lib/workflow/recovery.ts` +`failedStepsOf`；`components/sidebar/workflow/recovery-actions.tsx` 从此节点续跑流（可选 prop，缺省入口不渲染）；`run-inspector.tsx` 透传；`project-tab.tsx` 两处接线（编辑器内嵌 slot + run 视图）。
- WP7：新增 `components/workflow/schedule/ScheduleCalendar.tsx`（列表时间线 + SVG 轴 aria-hidden + 人话行）；`SchedulePanel.tsx` 第三 tab；`lib/workflow/schedules.ts` +`previewSchedule`/`describeScheduleParts`。
- WP9：`e2e/a11y/smoke.axe.ts` 路由表派生（`enumerateAppRoutes` + `ROUTE_FIXTURES`）+ 派生守卫用例（未纳管即红）+ color-contrast 显式清零门；`a11y-baseline.json` 锁点 2026-12-10（moderated 桶保持全 0）。
- WP10：`components/workflow/editor/RunCompareView.tsx` 拼接点 → 静态映射表；`test/i18n/key-completeness.test.ts` DYNAMIC_QUOTA 删行（99→98/56→55）+ 逐条理由 + own 三目录清零专用用例。
- WP11：新增 `e2e/journeys/j69-atlas-template-diff-report.journey.ts`、`j70-workflow-resume-calendar-export.journey.ts`；`e2e/helpers/registry.ts` 末尾追加 2 行。
- i18n：`messages/{zh-CN,en-US}/atlasGrid.json` +4 段（indexMap/templates/diff/qaReport）、`sidebar.json` +3 键、`workflowSchedule.json` +calendar 段（两语种键集一致）。
**文档与契约（WP12）**
- 新增 `docs/adr/0336-atlas-workbench-v4-workflow-runtime-v4-frontend-guards.md`（Status: 已实现）、`docs/user-guide/atlas-workbench-v4.md`、`docs/user-guide/workflow-runtime-v4.md`；`UBIQUITOUS_LANGUAGE.md` +8 词；`CONTEXT.md` Workflow 段 +v4。
- `tests/quality/snapshots/openapi.json`（+1496 行）与 `api_contract_fields.json`（+68 行）按既有刷新命令重生成；`docs/dev/endpoint-scope-matrix.csv` +10 行（auth_user 列经 matrix 测试校准）。
- planning/ 目录 6 文件（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/PR_BODY）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q` → 基线 183 + 新增 **38**（模板 11 / 对比 12 / QA 报告 9 / 清偿 2 直驱面）→ 两遍累计口径见下行。
- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch tests/unit/workflow_runtime --no-cov -q`（三目录一次跑）→ **pass1 777 passed / pass2 783 passed EXIT=0**（差值 = review 清偿 +7 测试；远超任务书 ≥66 / ≥95 门槛）；导入导出往返指纹一致测试通过（两遍均含）。
- `alembic upgrade head && alembic heads` → 单 head `0117_atlas_templates`；`tests/test_deploy_migration_wiring.py`、`tests/test_sqlite_fk_noop_contract.py` 通过（随 contract 批次 94 passed）。
- `pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py tests/unit/api_contract/test_response_model_coverage.py --no-cov -q` → **20 passed**（刷新后验证模式）；`pytest tests/test_endpoint_scope_matrix.py --no-cov -q` → **15 passed**。
- `pnpm vitest run`（新增面）→ 索引图 6 / 模板面板 6 / 工具面板 6 / 日历 4 / key-completeness 12（含 own 目录清零新用例）= **新增 ≥30 用例**。
- `pnpm run test:ci --maxWorkers=2` → 第一遍（修复 3 组回归后）**788 文件 / 7290 例全过 EXIT=0**；第二遍首跑 1 例与本波无关的既有 flaky（`components/data-import/import-workbench`：隔离复跑 2×13 全过 + `git diff origin/master...HEAD` 对 data-import 零触碰），复跑 **788 文件 / 7290 例全过 EXIT=0**——flake 证据链如实披露。
- `pnpm run lint`、`pnpm run typecheck` 退出码 0（review 清偿后复验）。
- `pnpm run test:a11y` → **5 passed**（路由派生守卫 + `/`、`/geoai`、`/story`、`/p/[code]`→夹具 a11ysmoke01；全部 critical=0 serious=0 color-contrast=0，reader 深层 tabs=4）。
- Playwright：`npx playwright test --project=journeys e2e/journeys/j69-* e2e/journeys/j70-* --workers=1` → **2 passed**（j69 8.0s / j70 7.3s）。
- `rg -n ": any" frontend/components/atlas frontend/components/workflow frontend/lib/workflow` → **0 命中**。
- `pnpm run build` → 终验一次通过（`BUILD_EXIT=0`，Compiled successfully）。
- `git diff --name-only origin/master...HEAD` 不含 `frontend/package.json`、`pnpm-lock.yaml`、`quality-e2e.yml`、既有旅程（j1/g48/j30/j7）、CHANGELOG、`.goal-loop-ledger.md`、chat.json、P5 Pi 面。
- `ruff check app/ tests/ main.py manage.py` → All checks passed!（退出码 0）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（独立上下文，逐文件审查 + 运行时验证）；结论：**ACCEPT-AFTER-FIXES**（P1 全清偿后可合入）
- 计数：P0 ×0 / P1 ×4 / P2 ×8 / P3 ×4（详见 planning/REVIEW.md）
- 逐条清偿（commit 0c4ea2271）：
  - `P1-1 包导入可把调度挂到模板行（绕过 template 守卫）` → 调度/钩子段对哨兵行拒绝（`template_requires_instantiation` 披露跳过）+ `test_import_schedule_to_template_row_disclosed` / `test_import_hook_on_template_row_disclosed`
  - `P1-2 导入事务性（create_hook 中途 commit 使回执与库态背离）` → 钩子段 no-commit 内联创建（凭证 helper 单源复用），全程单事务一次 commit；docstring 承诺同步修正
  - `P1-3 内嵌标记缺值静默留 {{param}} 入 spec` → `_sub` 缺值计入 missing 走 typed 抛错 + `test_substitute_embedded_marker_unresolved_typed`
  - `P1-4 面板参数全按字符串发送（integer/boolean 必 422）` → `coerceParamValues` 按 schema 类型收口 + 面板测试断言 `param_values` 真类型
  - P2 即修 6 项（preview/导入首算 typed 422、docstring 漂移、日历首选拉取、bundle is_template bool + 段基数上界、identical 口径文档化、空 ids 422）+ P3 3 项（HTML 元素守卫/create 匿名 401 对齐/QA 门口径注）；P2-1（overwrite 复导入复制调度/钩子）披露为有意语义归属后续、P2-8 无需修
- 未清偿项：无 P0/P1；P2-1 与 P3-缩进（实检未复现）见 REVIEW.md 处置记录

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive——新表（0117）、新端点（response_model 齐全 + scope 矩阵登记）、既有响应仅加性键（job detail `index_map_source`，None=无快照）；台账 skipped 行是既有 CHECK 词表的实装（无 schema 变化）；`resumeWorkflowRun` 可选参数缺省行为逐位不变。OpenAPI 快照 BREAKING=0（兼容性闸测试通过）。
- 回滚方式：单 revert 三个提交（eaa62776f / 12c1a5fcd / 7639036c6）即可整体回退；0117 迁移带幂等 downgrade。无 env 开关（无行为 toggle 面——词表实装与端点新增不构成可开关行为）。
- 残余风险：QA 报告 PDF 依赖 WeasyPrint（缺席 typed 409 降级，JSON 通路不受影响）；`test_tick_misfire_skip_durable_no_dispatch` 断言按新契约更新（skip 落账）——ADR-0334 残余的**有意**语义变更，消费方（历史面板）按 status 渲染，无 schema 破坏。

## Out of Scope

- 跨项目共享模板市场 / 模板版本化（归属后续方向；本波模板为创建者私有单版）。
- 工作流包的项目级 ZIP 通道（`project_exchange` 体系不变；本波 JSON bundle 面向工作流子面）。
- 调度日历的月历视图 / SLA 告警 / 第二调度器（ADR-0331 单 tick 语义不变）。
- 图集模板的 agent 工具暴露（REST/前端入口先行；工具注册表归 P2 面）。
- 非本波所有权目录（chat/cockpit/sidebar 等 55 文件）的动态键收敛（DYNAMIC_QUOTA 棘轮保留 + 逐条理由，收敛方向已标注）。
- CHANGELOG 登记（P1 占用；条目草稿见下）。

## CHANGELOG 条目（草稿，供 P1 合入时登记）

```markdown
### Added (0.1.10)
- 图集工作台 v4：图集模板（保存/参数化 apply 计划草稿）、两版计划对比（图幅/覆写/页码/QA 四维）、QA 报告产品（8 门+预检 → JSON/PDF，进生成文件血缘）、交互式 SVG 索引图（键盘可达）（ADR-0336）
- 工作流运行时 v4：从失败节点续跑 UI 入口（编辑器 + run inspector）、misfire-skip 执行历史台账实装、调度日历（下次 N 次运行预览 + 表达式人话解释）、工作流包导入/导出（workflow_bundle.v1，三冲突策略，凭证不导出）（ADR-0336）
- 前端质量：a11y 路由表派生全量守卫 + color-contrast 显式清零门；i18n 动态键 own 目录（atlas/workflow/lib-workflow）清零钉扎（ADR-0336）
```
