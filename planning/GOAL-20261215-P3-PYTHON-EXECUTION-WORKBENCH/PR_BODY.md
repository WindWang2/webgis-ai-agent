# PR: p3(GOAL-20261215-P3): Python 执行工作台——执行接口产品化 + 单元格工作台 + 产物入库上图 + MapSpec 联动（ADR-0345）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261215-P3 任务书（10 工作包；建议模式 /goal-loop；基线 origin/master `314a441fa`）
- Baseline：`origin/master @ 314a441fa`（2026-12-15，执行时实测未前移；开局三读：`git log origin/master --first-parent -10` 头恰为 314a441fa，open PR 0 / open issue 0）
- Dedup：无重叠 PR（open 列表为空）；python_exec 服务面（runner/workspace/staging/artifacts）与 `python_tools.py` 均只读复用零改动；`app/main.py` 仅 +2 行（inline import + include_router，照 local_yearbook 先例）；迁移号 0121 经 `migrations/.alloc.json` 领号（段位 `zcode/p3-python-execution-workbench-20261215-314a441f`，down=`0120_yearbook_local_cartography`）；ADR 0345/0346/0347 分属 P3/P4/P5 无碰撞。

## 根因与证据（Problem Evidence）

1. Python 执行只有 Agent 工具形态：`app/tools/python_tools.py:202`（`execute_python`）是唯一入口，无 HTTP 面（基线 `app/api/routes/` 无 python 相关路由）；用户不能直接运行代码。
2. 运行无记录：`app/services/python_exec/runner.py` 的 `PythonExecOutcome` 即用即弃，无持久化（无历史/审计/复用面）。
3. 产物无上图入口：`artifacts.py` 的登记结果只回给 agent 工具响应；前端无组件消费（基线 `frontend/components`、`frontend/lib` python/named 检索为 0）。
4. 前端无工作台：单元格式代码执行、输出渲染、产物下载/上图全缺位。

## 改动清单（Architecture & Files）

- **单一沙箱入口**：路由层只编排；执行一律转发 `run_python_in_session`（沙箱/资源上限/路径围栏/产物登记全既有实现）；`_sandbox_entry.py` 与 `python_tools.py` 零改动，不另建第二沙箱。同步执行模型（POST 等终态 ≤120s）；cancel 为尽力而为收口（终态 typed 409）。
- **运行记录**：`python_exec_runs` 表（迁移 0121）——状态闭词表 CHECK（running/succeeded/failed/cancelled/timeout）、代码只存 sha256 指纹、stdout/stderr 有界摘要、脱敏公开错误、产物投影冻结；runner 崩溃也收口（`PYTHON_RUN_INTERNAL`）。
- **端点 6 个**（全部 `require_owned_session`，scope 走既有 `sessions` 域规则）：
  - `POST /api/v1/sessions/{session_id}/python/runs`（运行，同步终态 + 产物登记投影）
  - `GET  …/python/runs`（会话历史，200 帽）
  - `GET  …/python/runs/{run_id}`（详情）
  - `GET  …/python/runs/{run_id}/outputs`（产物清单：`ref:export/*` 短时下载 + geojson_ref）
  - `POST …/python/runs/{run_id}/cancel`
  - `GET  …/python/workspace`（只读文件树，200 帽）
- **WP2 上图**：GeoJSON 产物「加入图层」复用 `useHudStore.addLayer`（引用式 FC source `metadata.ref_id`，与 `lib/chat/adapters.ts:462` 同形状）；「用于制图」= 挂图层草稿 + `setActiveLeftTab('export_layout')` 打开既有制图面板；表格产物诚实禁用（无空间锚不给假入口）。
- **WP3 输入引用**：`input_refs` 透传 `stage_inputs`（服务端解析 ref/upload id；越界路径 fail-closed）。
- **WP4/WP6 前端**：`frontend/components/python-workbench/**`（workbench/cell/outputs/run-status/run-history + workbench-cache 会话态缓存，tab 切换不丢单元格）；代码编辑 textarea + 既有零依赖 `CodeBlock` 高亮预览（**不新增前端依赖**）；i18n `pythonWorkbench`（zh/en 同键集）；「另存为工作流步骤」生成 WorkflowStepSpec 形状草稿（from_session 参数模板化口径）。
- **WP7 旅程**：j78（写单元格→Ctrl+Enter→表格输出→产物入库）、j79（GeoJSON→加入图层→用于制图）。
- **WP9 文档**：ADR-0345、用户指南 zh/en、UBIQUITOUS_LANGUAGE 6 词条、CONTEXT.md 节。
- 新增：上列新文件 + `migrations/versions/0121_python_exec_runs.py` + `tests/unit/python_exec/`（6 文件）+ 前端组件 6 文件。
- 修改（最小接触面）：`app/main.py`（+2 行）、`app/models/__init__.py`（+3 行）、`migrations/env.py`（+1 行）、`context-panel.tsx`（import+2 块）、`nav-rail.tsx`（+2 行）、`nav-rail.test.tsx`（explore 词表断言补 python，append-only）、`hud-types.ts`（LeftTab append-only +1）、`workbenchSlice.ts`（MODE_TABS 三模式尾追 'python'）、`lib/i18n/messages.ts`（+5 行注册）、`layout.json` zh/en（+4 键）、`registry.ts`（末尾 +2 行）、派生工件（openapi 快照/field-contract/api-docs/execution-catalog/scope 矩阵/RELEASE_READINESS/generated-artifacts/QUALITY_MANIFEST/QUALITY_REPORT/drift-report/frontend-behavior——`scripts/refresh_derived_artifacts.py` 及各 owning 脚本再生成）。
- 收尾全量 test:ci 修复的 3 处计数/棘轮：nav-rail explore 词表 11→12（含 TAB_LABELS）、run-status 状态文案模板串 → 静态映射（ADR-0330 WP6-2 动态键棘轮 ①封闭枚举口径）；batch-run-panel 全量并行下 1 处失败经隔离复跑 9/9 全过判定为偶发 flake（非本波改动面），如实披露。

## CHANGELOG 草稿

- `feat`: Python 执行工作台——执行接口产品化（6 个会话级端点 + `python_exec_runs` 运行记录表 0121）+ 单元格工作台（代码/输出/工作区/历史）+ GeoJSON 产物入库上图 + MapSpec 联动（打开既有制图面板），复用既有 `execute_python` 沙箱零改动（ADR-0345）；旅程 j78/j79；用户指南 zh/en。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/python_exec --no-cov -q` → **51 passed**（编排 + 鉴权 7 + 输入引用 7 + 沙箱 e2e 4 + 迁移 6 + review 清偿新增回归 3）；含越界路径 / 非本人会话 / 匿名三类拒绝用例。
- `alembic upgrade head` → 0119→0120→0121 链式成功；`alembic heads` → 恰 1（`0121_python_exec_runs`）；`python scripts/alloc_migration.py --check` → 111 个迁移通过。
- `pytest tests/test_api_auth_required.py -q` → **42 passed**；PUBLIC_MUTATING_ALLOWLIST 零新增。
- `pytest tests -k "python_exec or execute_python" --no-cov -q` → **76 passed, 15 skipped**（既有测试零新增失败；+3 = review 回归用例）。
- `pytest tests/test_deploy_migration_wiring.py tests/test_sqlite_fk_noop_contract.py --no-cov -q` → 全过（迁移与模型逐列对齐 + FK noop 契约）。
- `pytest tests/quality/test_api_compatibility.py --no-cov -q` → **15 passed**（OpenAPI BREAKING=0）。
- 前端 vitest（components/python-workbench）→ **25 passed**；`rg -n ": any" frontend/components/python-workbench frontend/lib/api/python-exec.ts` → **0 命中**；i18n key-completeness + 动态键棘轮通过（run-status 状态文案静态化为 ①封闭枚举口径）。
- `pnpm exec playwright test --project=journeys j78 j79 --trace on` → **2 passed**（8.6s，mock 档）；末帧截屏入 `screenshots/`。
- `pnpm run lint` / `pnpm run typecheck` / `pnpm run test:ci --maxWorkers=2` / `pnpm run build` → 收尾各 1 次全过（typecheck exit 0；**终局全量 test:ci：810 files passed (810) / 7519 tests passed | 1 expected fail**，solo 无并发负载取得全绿收据；此前两次全量各有 1 处非本波改动面的并行负载 flake——batch-run-panel / import-workbench，二者隔离复跑均全过，如实披露）。
- `pnpm run build` → 编译成功（`next build --webpack`，exit 0）。
- `ruff check app/ tests/ main.py manage.py` → 0 错误（新增文件已定向修至全绿）。
- `python scripts/refresh_derived_artifacts.py --check` → 除 **lockfile-freshness** 外全部 PASS；该项在 HEAD 基线即漂移（uv 0.13.1 pinned 重编译 vs 已提交 lock 不一致，`--no-cache` 复现——PyPI 时间耦合闸，工具 docstring 自述「上游 PyPI 发版即红」，根因登记 planning/GOAL-20261210-P1-*/DECISIONS.md D5）。本分支不改 requirements.lock（目标红线），OpenAPI BREAKING=0。
- `git diff --check origin/master...HEAD` → 0；`git diff --name-only` 不含 `frontend/package.json` / `pnpm-lock.yaml`。
- 关键 Oracle 验证连续两遍一致：`tests/unit/python_exec` 51 passed ×3 轮（改动间复跑）、vitest 25 ×3 轮、j78/j79 通过 ×3 轮、auth 42 ×2 轮。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（与实现者不同上下文）；结论：见 PR 最终评论回填。
- 计数与逐条清偿：见 `planning/GOAL-20261215-P3-PYTHON-EXECUTION-WORKBENCH/REVIEW.md`（随 PR 提交更新）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive（新表/新端点/新组件；既有表与路由零改动）；新端点零进入 PUBLIC_MUTATING_ALLOWLIST；OpenAPI 快照 BREAKING=0；迁移可重复执行（`_table_exists` 守卫），downgrade 对称。
- 回滚开关：无 env 开关——回滚方式 = revert 单个 merge commit（表与数据 additive，回滚不丢既有数据）。
- 残余风险：① 同步执行模型下单会话并发 POST 排队等待 workspace lock（与 Agent 工具同语义）；② cancel 对已开跑进程不可中断（typed 409 诚实披露）；③ lockfile-freshness 为基线既有时间耦合红项（见上）。

## Out of Scope

- 协作编辑 / 交互式内核常驻 / 包安装接口（目标边界明示不做）。
- 表格产物直接绑 MapSpec 数据源（无空间锚，需先转 GeoJSON——UI 诚实禁用 + 提示）。
- python 执行工具契约改动（`python_tools.py` 只读复用）。
- requirements.lock 重编译（基线时间耦合漂移，归属上游 lock-sync 流程）。

## 截图

- 工作台面板：`planning/GOAL-20261215-P3-PYTHON-EXECUTION-WORKBENCH/screenshots/`（j78/j79 trace 截图，见最终评论）。
