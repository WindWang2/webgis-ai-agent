# PR: feat(p4-20261207): 工作流运行时 v3——调度 durable job 化 + Webhook 密钥轮换 + 执行历史台账 + 失败节点续跑 + 对比差异重跑 + 指标时间序列 + 模板实例化校验（ADR-0334）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY`（P4 波；前置 = 已合并 #2368 ADR-0331，其 PR body 明示本波三项后续）。
- Baseline：`origin/master @ 4a73b6787`（2026-12-07，执行时实测；与任务书快照比对：**无漂移**）。
- Dedup：open PR 仅 #2379（P1，CI 门禁与派生文件）。它对本波 4 个所有权文件的改动全部为**注解 + except SQLAlchemyError 收窄**（无行为变化）：本波已在 `schedules.py` 的回填/台账收尾处主动采用同款收窄口径，rebase 冲突面最小化。其余兄弟波（P2 测试隔离 / P3 atlas+j66/j67+messages.ts / P5 Pi）零文件交叠（详见 planning/DEDUP_MATRIX.md）。

## 根因与证据（Problem Evidence）

1. **调度触发 at-most-once**：`schedules.py` tick 认领提交后同步执行整个 run，触发失败 = 该次执行丢失（原 docstring 自承 + `TickResult.run_id=None` 为唯一账目）。
2. **Webhook 轮换 = 删钩子重建**：`webhooks.py` 无 rotate 通路（`secret_sha256` 单字段，无宽限），调用方断链。
3. **调度历史仅 last_run_id 指针**：`workflow_schedules.last_run_id` 单列，无逐次触发行级台账。
4. **失败 run 只能整跑重放**：`workflow_engine.resume_run` 无节点锚点（`start_from_step` 仅接受根步）；RunCompare 差异无法一键重跑（`workflow_compare` 只有只读 diff）；指标仅窗口标量（无时间序列）；模板实例化无参数校验（错误延迟到运行时）。

## 改动清单（Architecture & Files）

- **WP1 durable 触发**：新模块 `app/services/workflow_runtime/schedule_jobs.py`（slot = 被认领到期时刻；幂等键 `wf-schedule:{schedule_id}:{slot}` 直写 `analysis_tasks.idempotency_key`）；`schedules.tick` 缺省投递 durable job、`trigger=` 注入保留同步通路（既有单测钉扎面）；worker 任务 `schedule_tasks.workflow_schedule_fire`（`durable_job()` 上下文 + `finish_job` 显式终态）；崩溃恢复继承 lifespan stale 清扫 + `start_retry`（上限 3）。
- **WP2 轮换**：`webhooks.rotate_hook`（旧摘要入 `grace_secret_sha256`/`grace_until`，deliveries 记 `rotated`）+ `verify_signature_with_grace`；端点 `POST …/hooks/{hook_id}/rotate`。
- **WP3 台账**：新表 `workflow_schedule_runs`（唯一 `(schedule_id, slot)` 与 durable 键互为第二道锁）；端点 `GET …/schedules/{schedule_id}/runs`；前端 SchedulePanel「历史」子标签（分页）。
- **WP4 续跑**：`workflow_runs` += `parent_run_id`/`resume_from_node`；引擎 `rerun_from_step` 泛化为 `rerun_steps(from_steps, arg_overrides)`（单步逐位等价）；resume 端点 body 增可选 `from_node`（仅 failed；422 NODE_NOT_FOUND/CYCLE_DETECTED；幂等 = 同 (parent, from_node) 非 failed/cancelled 子 run 直接返回）。
- **WP5 差异重跑**：新端点 `POST /projects/{p}/runs/{run_id}/rerun-diff`（同 workflow 守卫 422 WORKFLOW_MISMATCH；选中步必须在 diff 内 422 STEP_NOT_IN_DIFF；peer 参数缺失 422 PEER_PARAMS_UNAVAILABLE）；改参图落 throwaway revision（INV-SNAP1 如实快照）。
- **WP6 时间序列**：`metrics.workflow_run_metrics_series`（hour/day UTC 桶界、空桶补齐、桶级口径与窗口一致）；metrics 端点 `bucket` 参数（additive，缺省响应零变化）；前端 MetricsPanel 原生 SVG polyline（role="img" + 峰值摘要，零依赖）。
- **WP7 校验面板**：模板 wire += `inputs_schema`；instantiate 请求 += `param_values`（服务端权威校验 422 TEMPLATE_PARAMS_INVALID + 落草稿 `metadata.param_values`）；前端 `validateTemplateParams` 纯函数（同规则同词表）+ 实例化前参数表单（校验失败零请求）；i18n 两语种同键集。
- **WP8**：Playwright `j68-workflow-resume-history`（mock 有状态路由：调度 → run-now 失败 → 历史行 → from_node 续跑血缘断言 → 指标折线）；registry.ts 末尾 1 行。
- **WP9**：ADR-0334（Status: 已实现）；CONTEXT.md「Workflow & WorkflowRun」补运行时 v3 段；UBIQUITOUS_LANGUAGE.md 增 5 词条（调度槽位/执行历史/密钥轮换/续跑/差异重跑）。
- 迁移 `0116_workflow_schedule_runs_and_run_lineage`（纯 create_table/add_column + 幂等守卫，down_revision=0115，heads 恰 1）。
- 新增：`workflow_run_recovery.py`（路由）/ `run_recovery.py`（服务）/ `schedule_jobs.py` / 上述迁移 / 4 个 pytest 文件 / 4 个前端测试文件 / j68。修改：`workflow_engine.py`（additive 参数 + 泛化）、`project.py`（resume 分支 ~15 行）、`_project_route_helpers.py`（continuing 元组 +1 项）、`project_schema.py`（from_node 字段 + WorkflowRunResponse 血缘两字段）、scope 矩阵 / OpenAPI / 字段契约 / api-docs 快照（派生重生成）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/workflow_runtime --no-cov -q` → **571 passed**（review 清偿后全目录复验；新增：durable 15 / 轮换 6 / 续跑+差异重跑 22 / 时间序列+历史端点 9 / wiring+FK 7）
- `alembic upgrade head` + heads → 恰 1 = `0116_workflow_schedule_runs_run_lineage`；`tests/test_deploy_migration_wiring.py::test_migrated_schema_matches_models` + `tests/test_sqlite_fk_noop_contract.py` → 7 passed
- `python scripts/generate_endpoint_scope_matrix.py --check` → ok（新端点 3 行：rerun-diff=projects:write / rotate=projects:write / schedule runs=projects:read；另 2 行 atlas 为 master 既有代码的矩阵漂移，非本波引入）
- `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` → 14 passed（BREAKING=0）；`API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py` → 通过（快照 +33 键）；`pytest tests/unit/api_contract -q --ignore=…schemathesis.py` → 62 passed；`tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py` → 13 passed
- `ruff check app/ tests/ main.py manage.py` → All checks passed（过程中清除了一个 `instantiate_template` 重定义残留）
- `pnpm run lint` → 退出码 0；`pnpm run typecheck` → 退出码 0
- `pnpm vitest run components/workflow lib/workflow …`（本波域）→ 109 passed；`pnpm run test:ci --maxWorkers=2` → 7192+ passed，仅 BreakerPanel 快照 ×3 失败（**基线红**：干净 master stash 复现——lucide 依赖升级后的 SVG 属性渲染漂移，锁文件属禁区不修，归属已合并的 dependabot 波 #2372/#2378）
- `pnpm exec playwright test --workers=1 e2e/journeys/j68-…` → 1 passed（J68_MOCK_MEASUREMENTS: schedulesCreated=1, resumed=true, historyRows=2, metricRunCount=2）；j64 回归 → 1 passed
- `pnpm run build` → 终验通过（exit 0；首跑抓出 CRON_ERROR_KEYS 动态索引的 tsc 严格索引签名错误 → keyof typeof 断言修复后重跑通过——`tsc --noEmit` 与 next build 的类型上下文差异被 build 闸兜住）
- 关键 Oracle 两遍：本波域 vitest 连跑两遍一致；pytest 新增子集（durable/recovery/rotation/series）多轮重跑一致

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（非实现者）；结论：见 planning/REVIEW.md
- 计数与逐条清偿：见 planning/REVIEW.md（P0/P1 全清偿后方可合并）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive——新表/新列（nullable 无 FK）/新端点（response_model 全配 + scope 矩阵覆盖）/既有响应新可选字段（`bucket`/`series`/`parent_run_id`/`resume_from_node`/`inputs_schema`）；OpenAPI BREAKING=0 由快照闸钉住；tick 缺省通路变为 durable（无 Redis 时 eager 内联执行，行为等价同步）；`trigger=` 注入路径逐位保留（既有 18 个调度单测不变全过）。
- 回滚：revert 单 commit 即回 0115 之前语义（迁移含 downgrade()；台账表留存无害）；无新 env 开关（durable 化无 flag——如需回退触发通路，revert 即可）。
- 残余风险：from_node 续跑目前 API-first（run inspector「续跑」按钮保持无锚点恢复语义不变；from_node 的编辑器 UI 入口不在本波所有权面，j68 经页面 fetch 直驱 mock 断言）；台账 `skipped` 状态为词表预留（misfire-skip 当前不写行）。

## Out of Scope

- 不建第二调度器；不做跨项目共享调度、SLA 告警、OAuth 回调型 webhook（边界延续 ADR-0331）。
- 不改 V5 instance 面（driver/recovery 的节点级复用不接入 WorkflowRun 面——两套执行域的分界见 ADR-0331 D1）。
- 不动 P1（CI 门禁/派生文件基线）、P2（测试隔离）、P3（atlas/messages.ts/j66/j67）、P5（Pi）的占用面；BreakerPanel 快照基线红不修（锁文件禁区）。
- 不新增任何前端依赖；`frontend/package.json`/`pnpm-lock.yaml` 零改动。

## 与兄弟波的重叠记录

- P1 #2379：对 `schedules.py`/`webhooks.py`/`workflow_hooks.py`/`workflow_schedules.py` 的注解改动——本波改动均在注解行之外叠加；`schedules.py` 回填处已按 P1 口径收窄（SQLAlchemyError + debug 日志），rebase 保留双方。
- scope 矩阵重生成含 2 行 atlas 路由（master 既有代码、矩阵基线漂移）——与 P1 的派生文件清零目标重叠，rebase 时以其为准或并集。
- map/comparison 两个测试文件的未使用 import 清理（lint --max-warnings 0 阻塞项，master 既有漂移，行为中立）。
