# PR: feat(goal-20261220-p4): Python 执行工作台 v4——排队行续租 + 环境锁文件 + 运行对比与回放 + 单元格依赖图 + 整页刷新恢复（ADR-0358）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261220-P4-PYTHON-WORKBENCH-V4`（P4 并行波；无 issue）。清偿 v3（ADR-0354）明确后置的 R3-2 残余并补三块可复现性能力；依赖顺序：基线即 v3 合并后的 master，无前置未合并依赖。
- Baseline：`origin/master @ 345d3c4aa`（2026-12-20 夜实测；与任务书快照比对：无漂移，执行全程未 rebase）。
- Dedup：开放 PR 2487（P1 流水线）/ 2488（P2 head-green）/ 2489（P3 公开 API 第二批）为并行兄弟波，占用面与本 PR 零交集（DEDUP_MATRIX.md 逐项核查：未触碰 package.json / pnpm-lock / eslint / playwright.config / i18n messages.ts / jobs/store.py / `_sandbox_entry.py` / `python_tools.py` / P1/P2/P3/P5 占用文件）。工作台能力与 v1-v3 已有面（env 声明、出版、轮询恢复）互补不重复，详见 `planning/GOAL-20261220-P4-PYTHON-WORKBENCH-V4/DEDUP_MATRIX.md`。

## 根因与证据（Problem Evidence）

1. **R3-2（v3 PR_BODY.md:63 / DECISIONS.md D13 原文）**：`_build_run_row`（`app/services/python_exec/runs.py:466-467`）给 queued 行的租约只有 `ORPHAN_SWEEP_GRACE_S`=15s；`execute_queued_run` 的排队心跳（runs.py:899-906）只覆盖**已出队**的行；仍在进程内 FIFO（`executor._QUEUES`）里的行没有任何续租，而清扫白名单（`executor.tracked_run_ids`）是进程内的——多实例下该会话任意读写被路由到另一实例时，对方 `sweep_stale_runs`（runs.py:1023+）会把排队行扫成 `PYTHON_RUN_EXECUTOR_LOST`（单实例不受影响）。
2. **环境只检查不可复现**：`env_check.py` 只做提交前可用性检查；运行结束后没有环境固化物，历史运行无法按环境复跑验证。
3. **运行间不可对比、历史不可回放**：运行行有投影列（`input_refs`/`outputs`/`state`/`code_sha256`）但没有结构化对比面；代码原文不落库（`python_exec_run.py` docstring），回放需要诚实的数据面设计。
4. **单元格流跨整页刷新即失**：`workbench-cache.ts` 模块缓存只覆盖 tab 切换（卸载不刷新）；v3 PR_BODY 残余 ③ 明示该边界。

## 改动清单（Architecture & Files）

**后端**
- 新增 `app/services/python_exec/env_lock.py`：`build_env_lock_from_state`（数据源 = 沙箱既有内省 `state.packages`：sys.modules exec 前后差集 + `importlib.metadata` 版本；内省缺席 → None，调用方 typed 422 不伪造锁）+ `verify_env_lock_against_runtime`（只读 `importlib.metadata` 逐项对照；missing / version_mismatch 含 locked/installed 对；`version=None` 条目只查存在性）。**不安装任何包**。
- 新增 `app/services/python_exec/run_compare.py`：两次运行的只读差异投影（脚本指纹相等且非空才 same / 输入引用 / 产物清单 / 变量名+类型 / 包名+版本 / 耗时 delta）。
- 新增 `app/services/python_exec/replay.py`：回放草稿（不建行不执行）；script_path 读工作区（字节帽 256KiB；sha256 与行上指纹比对，漂移 → `workspace_script_drifted` 披露）；inline 运行 `code_available=false`（代码不落库口径不变）。
- `executor.py`：`_LEASE_RENEWERS`/`_ensure_lease_renewer`/`_run_lease_renewer`/`lease_renewer_task()`（与 dispatcher 同构记账；enqueue 拉起；CancelledError re-raise）。
- `runs.py`：`renew_queued_rows_lease_loop`（宽限期 1/3 周期，条件 UPDATE 仅 `status='queued'`，队列空即退、RuntimeError 静默退化）；`_build_run_row` 落 `env_requirements`/`replay_of_run_id`；`create_run`/`create_run_async` 接入 `verify_env_lock_run_id`（失败行 `PYTHON_ENV_LOCK_MISMATCH` 逐项差异）与 `replay_of`（`_validate_replay_source` typed 404）；`RunReferenceError` typed 引用异常。
- `to_workflow.py`：`preview_flow_graph`（与另存工作流共用 `build_steps_from_cells` AST 推导，只读不落库）。
- `app/api/routes/python_exec.py`：4 新端点（`POST runs/{id}/env-lock`、`GET runs/{a}/compare/{b}`、`POST runs/{id}/replay`、`POST workflow/preview`），全部 `require_owned_session`；`_http_from_run_reference_error` typed 404/422 翻译。
- `app/schemas/python_exec_schema.py`：8 新模型；`PythonRunCreateRequest` +`verify_env_lock_run_id`/`replay_of`（extra=forbid 保持）；detail +`env_lock`/`env_requirements`/`replay_of_run_id`。
- `app/models/python_exec_run.py` + 迁移 `0127_python_workbench_v4`（领号登记 `.alloc.json` 段位）：3 nullable 列 `env_lock`/`env_requirements`(JSON)、`replay_of_run_id`(String36)；幂等守卫 DDL，downgrade 对称，无 Boolean 列。

**前端**
- 新增 `draft-store.ts`（localStorage 草稿：按会话键控、帽 30 格/256KB、可清除；运行代码本机记忆帽 50；回放前原工作流暂存/撤销）；`run-compare.tsx`（并排视图）；`dependency-graph.tsx`（原生 SVG，节点 tabIndex + 方向键导航 + aria）。
- 修改 `workbench.tsx`（恢复横幅与 pristine 守卫、回放横幅 + 撤销、依赖图开关、清除入口、提交携带 replay_of、锁不一致提示）；`run-history.tsx`（对比两次点选 / 环境锁生成查看复制 / 回放为草稿按钮）；`python-exec.ts`（4 新函数 + 6 类型）；`workbench.test.tsx`（beforeEach 补 localStorage 清理，1 行）；`workbench-v4.test.tsx`（新增 18 用例）；i18n `pythonWorkbench.json` zh/en 仅新增键（键集一致已核）。
- 旅程 `j95-python-compare-replay-restore.journey.ts`（mock 档 smoke：两次运行 → 对比断言 → 回放 → 刷新恢复）+ `registry.ts` **末尾追加 1 行**。

**文档**：`docs/adr/0358-python-workbench-v4.md`（Status: 已实现）、用户指南 zh/en 各 6 节、`UBIQUITOUS_LANGUAGE.md` v4 六术语、`CONTEXT.md` v4 段、派生面（api-docs / OpenAPI 快照 / scope 矩阵 / RELEASE_READINESS / QUALITY_MANIFEST / contract-drift / generated-artifacts 账本）按命令刷新至 fresh。

## 验证命令与输出摘要（Test Evidence）

- `python -m pytest tests/unit/python_exec --no-cov -q -p no:cacheprovider` → **225 passed**（基线 181 → 新增 **44**：续租 15 = 单进程 14 + 真实两进程 1；环境锁 10；对比 8；回放 7；依赖图 preview 3；迁移护栏 +1）
- `python -m pytest tests/test_api_auth_required.py tests/unit/test_python_exec_adversarial.py --no-cov -q` → **54 passed**（auth 扫描 + 沙箱对抗原样通过）
- `python scripts/alloc_migration.py --check` → **OK: 117 个迁移通过领号/唯一性/单头检查**；`DATABASE_URL=sqlite:////tmp/p4-alembic.db python -m alembic upgrade head` 全链成功 → `alembic heads` **恰 1 个（0127_python_workbench_v4）**
- `python -m pytest tests/quality/test_api_compatibility.py --no-cov -q`（API_SNAPSHOT_UPDATE=1 后）→ 14 passed, 1 skipped
- `python scripts/refresh_derived_artifacts.py --check` → **全部派生文件 fresh ✓**
- 新增子集连续两遍：`pytest tests/unit/python_exec/test_runs_queued_lease_renewer.py tests/unit/python_exec/test_queued_lease_two_process.py tests/unit/python_exec/test_runs_v4_compare_replay_envlock.py tests/unit/python_exec/test_migration_python_exec_runs.py --no-cov -q` 两遍一致（44/45 passed 每遍，末态含 drift 用例后 45）
- `cd frontend && pnpm run typecheck` → **退出码 0**；`pnpm vitest run components/python-workbench` → **83 passed**（新增 18）
- `pnpm run test:ci --maxWorkers=2` → **退出码 0**（review 清偿前 1 次 + 清偿后最终代码 1 次，均绿）
- Playwright（mock 档）：`j95` passed (17.0s/16.7s 两遍)；回归 `j82`+`j83`+`j91` → **3 passed**
- `rg -n ": any"` 对本波新增/修改前端文件 → **0 命中**；`git diff --check origin/master...HEAD` 通过
- `pnpm run lint` → **退出码非 0，2 个问题均为干净 master 原样文件**（`components/map/profile-cursor-overlay.test.tsx` require 导入、`components/map/map-components/legend-authored-items.test.tsx` 未用 import；由 qa-openapi-b2 并行内容带入 master，属 P3 占用面，本波被任务边界禁止触碰；文件与 `origin/master` 逐字节一致已验证）
- 本机限制：无 docker / PostgreSQL server（无 sudo），迁移验证 = SQLite 全链 + alloc check + 迁移护栏静态测试；真实 PostGIS 由 CI db-migrations lane 覆盖；测试套件口径 SQLite（conftest 每用例临时库），与 CI 主 lane 一致。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（对抗评审，与实现者分离）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×2 / P2 ×4 / P3 ×11
- 逐条清偿（全部 P1/P2）：
  - `P1-1 回放无确认覆盖用户工作簿` → 替换前暂存原工作流 + 横幅「撤销回放」一键找回 + vitest 专测
  - `P1-2 回放丢弃 input_refs` → 代码格载入 `input_refs.join(', ')` + vitest 断言
  - `P2-1 compare 守卫断言被并进相邻测试` → 补回独立 `test_compare_session_guard`
  - `P2-2 >256KiB 脚本全文读入越响应模型 500` → 字节帽 + typed `workspace_script_too_large`
  - `P2-3 回放不与指纹复核（漂移冒充原脚本）` → sha 比对 + `workspace_script_drifted` 披露 + 专测
  - `P2-4 j82 旅程截图二进制副产品` → git checkout 还原
- P3：清偿 5（拒绝行透传 env_requirements / 剪贴板失败不冒充已复制 / hasMeaningfulDrafts 纳入 inputRefsText / ADR 计数更正 / 提交时点语义披露），披露 6（env-lock 重生成覆盖审计时间戳、依赖图节点 role 语义、MAX_BYTES 命名口径、conftest teardown await、打开态不自动重刷、临界区 metadata 查询）——逐条理由见 `planning/GOAL-20261220-P4-PYTHON-WORKBENCH-V4/REVIEW.md`
- 未清偿项：无阻塞项。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：**全 additive** —— 3 个 nullable 列 + 4 个新端点 + 请求/响应新可选字段（extra=forbid 保持、空值不携带即 v3 形状）+ typed 词表 4 个新码；状态机 / 既有端点行为零变化（续租是新增后台面，清扫口径与宽限期不变）；沙箱入口与工具契约零改动；不新增前端依赖（`git diff` 不含 package.json / pnpm-lock）。
- 回滚开关：无 env 开关——回滚方式 = revert 单 commit（迁移 downgrade 对称 drop 3 列；`.alloc.json` 段位随 revert 一并消失，冲突面最小）。
- 残余风险（如实披露）：① 按锁校验为**提交时点**语义——异步排队期间环境漂移不在认领时复检（ADR 已披露）；② 续租与跨实例运行锁是两套租约面（行租约 / 锁租约），队列清空到 dispatcher 认领之间的接力由等待环心跳承接，单实例语义零变化；③ 本机草稿记忆仅限本浏览器（跨设备不可迁移，横幅如实披露「取自本机」）；④ 会话未选中时的恢复采取「恰一个会话有草稿才恢复」的保守策略，多会话时不猜。

## Out of Scope

- 不提供包安装接口（环境锁校验只读）；不延长孤儿清扫宽限期（只加排队期续租）；不做交互式内核常驻 / 协作编辑；不改 `_sandbox_entry.py` 隔离约束与 `python_tools.py` 工具契约；不改 `app/services/jobs/store.py`；代码不落库隐私口径不变（回放原文仅来自工作区文件或本机记忆）；不合并 PR、不等线上 CI。

---

字段核对清单：[x] 标题含 goal-id 与 ADR 编号 [x] 来源可追溯 + baseline 比对 + Dedup [x] file:line 级证据 [x] 改动清单齐全 + 关键契约成文 [x] 验证命令可复跑 + 多遍一致 [x] Review 三级逐条清偿 + 未清偿项 [x] 风险回滚 + 残余披露 [x] Out of Scope
