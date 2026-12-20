# PR: feat(GOAL-20261219-P5-PYTHON-WORKBENCH-V3): Python 执行工作台 v3——异步投影 + 执行时指纹复核 + 跨实例运行锁 + 环境声明单元格 + 产物直接出版（ADR-0354）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261219-P5-PYTHON-WORKBENCH-V3`（九个工作包：WP1 异步投影 / WP2 指纹复核 / WP3 跨实例运行锁 / WP4 环境声明单元格 / WP5 产物出版 / WP6 界面收尾 / WP7 旅程 j91 / WP8 测试 / WP9 文档）。前置：ADR-0348（工作台 v2，已合并）明确留白的四项与残余风险（多实例串行尽力而为）。
- Baseline：`origin/master @ d8cd41025`（2026-12-19，执行时实测头部一致，无漂移）。
- Dedup：开局实测开放 PR ×4（2478 qa-batch2 / 2479 p1 门禁 / 2480 p3 流水线 / 2481 p4 出站防护）与 0 issue；逐一比对占用面（`planning/.../DEDUP_MATRIX.md`）：全部落在兄弟波次文件，与本波所有权（python_exec 服务面 + 工作台前端 + j91）零交集。

## 根因与证据（Problem Evidence）

1. 异步投影缺失：基线 `app/services/python_exec/runs.py` `_finalize_with_outcome` 不落 staged_inputs / created_files / modified_files，outcome 随协程消亡；`outputs_view` 硬编码空表（基线 runs.py:818-819）；前端 `pollRunUntilTerminal` 合成空投影（基线 workbench.tsx:205-207）。
2. 指纹无复核：基线 `execute_queued_run`（runs.py:527-567）认领后直接调 runner，无任何比对——`script_path` 在提交→执行之间被改仍会执行。
3. 跨实例互斥缺口：busy 检查在 DB（基线 runs.py:349）与执行互斥在进程内（基线 executor.py:118 `submission_lock` = WeakValueDictionary[asyncio.Lock]）不在同一把锁下，两实例可同时各跑一个同会话沙箱；cancel 跨进程仅 typed `PYTHON_RUN_CANCEL_BEST_EFFORT`。
4. 环境声明 / 出版面缺失：无 env 声明单元格；工作台产物无出版入口（基线 outputs.tsx 无 publish）。

## 改动清单（Architecture & Files）

- **WP1 输入与产物投影**：`python_exec_runs` 加 3 个 JSON 列（迁移 **0124**）；`_finalize_with_outcome` 落库，detail / outputs / 历史读同列（异步与同步同一口径）；畸形 staged 条目逐条容错。
- **WP2 执行时指纹复核**：提交与复核共用 `_script_fingerprint`；`execute_queued_run` 认领后复核，不一致 → 条件收口 `failed` + typed `PYTHON_RUN_FINGERPRINT_MISMATCH`（runner 不被调用）。脚本文件按**原始字节** sha256（`decode(errors="replace")` 会把不同非法 UTF-8 序列折叠成同一替换符，改动不可检）。inline 不漂移、指纹缺席诚实放行。
- **WP3 跨实例会话运行锁（DB 租约行）**：新模块 `run_lock.py` + 表 `python_exec_session_locks`（acquire = INSERT + 租约过期接管、仅捕 `IntegrityError`、takeover 零行重试一次；renew = 条件续约；release = 幂等删除）。同步路径他实例持锁 → 409 `PYTHON_RUN_LOCK_BUSY`；异步认领前有界等待并给 queued 行**续租约**（防被持锁实例的清扫器误扫）；续约看门狗丢失 → 取消本进程任务 + typed `PYTHON_RUN_LOCK_LOST`，**用户主动取消优先**（不误标）。**清理纪律**：任何持锁出口都经 finally 释放，且先 rollback 再释放（PG 上 aborted 事务内 DELETE 必败）；清理异常不得取代取消或原始异常（`_drain_session` 显式重抛 `CancelledError`——开发期实测的挂起根因）。锁存储失联 ≠ 锁被占用：同步 503 / 异步 typed 失败 `PYTHON_RUN_LOCK_UNAVAILABLE`（等待环内先退避重试 2 次）。单实例行为不变。选型理由（不复用 Redis 变异锁）见 DECISIONS D1。
- **WP4 环境声明单元格（只检查不安装）**：新模块 `env_check.py`（`packaging` Requirement 解析 + `importlib.metadata` 只读检查；服务进程 ≈ 沙箱同解释器前缀）。解析从严：超长行 typed 400 拒绝不截断、URL 直链拒绝、环境 marker 按当前解释器求值、行尾注释按 pip 规则剥离、数量帽由服务层统一 400。不满足 → `failed` 行 + `PYTHON_ENV_UNSATISFIED` + `env_check` 结构化清单，不进沙箱不取锁。前端 env 单元格 + 上方声明收集 + `runAll` fail-fast。
- **WP5 产物直接出版（转发既有出版链）**：新模块 `publish.py` + `POST /sessions/{sid}/python/runs/{run_id}/publish`。`plan_publication_from_session` → `create_draft` → publish_blockers / license 门 → `submit_durable_job`（同一 durable 任务类型）→ 血缘补边 `publication:{id}`。工作台特有：fresh 会话先用真实规划链对**未保存**的 spec 离线预演再落最小 spec（不残留）；**出版范围恰为所选产物**（既有链的 `selected_layer_ids` 不限制快照层——spec 还有其他可投影层 → 422 `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS` 引导地图出版面板；建草稿后再核对一次快照层）；会话内互斥封住跨 ref 并发错配；表格 / 图表产物 typed 422 且前端不渲染出版按钮。**前端入口是确认表单**（标题 + 必填 license）：作者门是出版链的真实不变量，由作者显式声明（DECISIONS D9）。
- **WP6 界面收尾**：同步取消 = 前端经 `GET /runs?status=running` 发现 run_id（响应头方案会破坏并发 409 契约，弃用——DECISIONS D5），发现窗口内按钮禁用（不回退 stale id）；轮询恢复 = 在途清单进程内 ref + sessionStorage 双写（只写本会话记录），挂载时同步占位后合并恢复，只轮询不重提交；两条恢复路径共用 `resultFromDetail`；完成结果直接落模块缓存（切 tab 期间完成不丢、不留 running 僵尸单元格）；错误区透出后端 typed 文案。
- 关键契约：投影 = 终态收口单一函数；指纹 = 提交 / 复核同源；锁 = acquire 过期接管 / renew 丢失检测 / 任何出口释放；env = 只读、服务进程、声明不进沙箱；出版 = 零第二流程、作者门不绕过、范围恰为所选产物。详见 ADR-0354 与 DECISIONS D1–D14。
- 新增：`app/services/python_exec/{run_lock,env_check,publish}.py`、`migrations/versions/0126_python_workbench_v3.py`、后端测试 ×5、`frontend/e2e/journeys/j91-python-env-async-publish.journey.ts`、`docs/adr/0354-python-workbench-v3.md`。
- 修改：`runs.py` / `executor.py` / routes / schema / model / `tests/unit/python_exec/conftest.py`（对齐生产 `expire_on_commit=False`）/ 工作台前端（`workbench.tsx`、`outputs.tsx`、`cell.tsx`、`workbench-cache.ts`、`lib/api/python-exec.ts`）/ `registry.ts`（**末尾 1 行**）/ `messages/{zh-CN,en-US}/pythonWorkbench.json`（**仅新增 23 键**，零删除零修改）/ 词表 / CONTEXT / 用户指南 zh+en / 派生面（api-docs、scope 矩阵、RELEASE_READINESS、openapi 与契约字段快照——gen 脚本刷新）/ 一条 v2 存量用例改确定性写法（`test_runs_async.py`，+9/−2）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/python_exec/ --no-cov -q` → **181 passed**（存量 114 + 新增 67），最终代码连跑 **4 遍全过**
- 新增子集：`pytest tests/unit/python_exec/{test_runs_projections_v3,test_runs_fingerprint_recheck,test_run_lock,test_env_declaration,test_runs_publish,test_migration_python_exec_runs}.py --no-cov -q` → **74 passed ×2**（投影 7 / 指纹 8 / 锁 16 / env 19 / 出版 16 / 守卫 8）
- `pytest tests/test_api_auth_required.py --no-cov -q` → **42 passed**（`PUBLIC_MUTATING_ALLOWLIST` 零新增；新端点在 scope 矩阵登记为 `session:write, N, N`）
- `pytest tests/unit/test_python_exec_adversarial.py --no-cov -q` → 11 passed + 1 failed（`test_orphaned_grandchild_holding_pipes…` 本机孙进程存活断言，**干净 master 同口径复现**，CI 专属 lane 覆盖）
- `ruff check app/ tests/ main.py manage.py` → **All checks passed**
- 迁移（SQLite）：`alembic upgrade head` 全链 → 单头 `0126_python_workbench_v3`；`downgrade 0124_notification_subscriptions_deliveries` 对称（锁表 + 三列移除、v2 列保留）；重升与幂等重跑正常；`python scripts/alloc_migration.py --check` → **OK（115）**
- `python scripts/refresh_derived_artifacts.py --check` → 除 `lockfile-freshness`（本机缺 `uv` 的环境限制；CI 有）外全部 PASS；OpenAPI 快照经 `API_SNAPSHOT_UPDATE=1` 刷新后 `test_api_compatibility.py` **15 passed**
- `pnpm run typecheck` → 退出码 0；`pnpm run lint` → 退出码 0
- `pnpm run test:ci --maxWorkers=2` → **7695 passed**，1 failed（`map-action-handler`「V3: export_map failure」：隔离单跑同样 69 passed / 1 failed 的确定性失败，**干净 master 同口径复现**，P3 占用面，不引用本波任何文件），1 expected fail
- `pnpm run build` → 退出码 0（Compiled successfully + TypeScript finished + 6/6 static pages）
- 工作台 vitest → **65 passed**（存量 39 + 新增 26）
- Playwright：`pnpm exec playwright test --project=journeys e2e/journeys/j91-… j82-… j88-…` → **3 passed**（j91 20.0s）
- `rg ":\s*any\b|as any\b|<any>"`（本波前端文件）→ **0 命中**；i18n zh/en 键集 **117/117 对等**，相对 master 仅新增 23 键
- 所有权：`git diff --name-only origin/master` 对 `frontend/package.json` / `pnpm-lock.yaml` / `eslint.config.mjs` / `playwright.config.ts` / `frontend/lib/i18n/messages.ts` / `_sandbox_entry.py` / `python_tools.py` / `app/services/jobs/store.py` / `requirements.lock` / `CHANGELOG.md` → **0 命中**；`registry.ts` 恰 **1 行追加**
- 回归：python_exec 全套 / auth / j82 / j88 全过
- 纪律：本地串行 + `--no-cov`；全量 typecheck / lint / test:ci / build 各在最终代码上跑 1 次收尾（review 清偿改码后旧结果作废、重跑）；不等线上 CI。旅程运行会重写 `docs/assets/adr-0348-j82-async-cancel.png`（j82 既有行为），已恢复到 HEAD——diff 不含该文件。
- 关键 Oracle 两遍一致：python_exec 全套 4 遍、新增子集 2 遍结果一致（见上）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，独立于实现者；10 个对抗面），共三轮
- 计数：第一轮 **FIX-FIRST：P0 ×2 / P1 ×4 / P2 ×15** → 第二轮 **FIX-FIRST：新 P1 ×1 / P2 ×6** → 第三轮 **ACCEPT（无 P0/P1；P2 ×1、P3 ×7 随手清偿，1 条记为残余）**。详见 `planning/.../REVIEW.md`
- 第一轮逐条清偿：
  - `P0-1 异步 claim 出口不释放运行锁（取消后会话被阻塞至租约过期）` → claim 移入 try/finally，任何出口释放 + `test_claim_miss_exit_releases_lock`
  - `P0-2 前端出版请求不带 license，UI 端到端必然 422（单测与旅程双双绕过该门）` → 出版确认表单（license 必填）；vitest `toEqual` 断言真实请求体；j91 的 publish stub 镜像真后端门并断言请求体
  - `P1-1 清理路径 release 未设防` / `P1-2 声明超长行静默截断` / `P1-4 终态恢复分支丢失产物投影` → 逐条修复并各有用例
  - P2 ×15：14 条清偿；`P2-6`（并发双击）我当时判为良性——被第二轮证伪（见下）
- 第二轮逐条清偿：
  - `N1（P1）可投影门对全部层求 any：出版一个产物会把整张图出版` → 精确范围门（所选层不可投影 → 其自身 blocker；其他可投影层 → `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`）+ 2 个用例
  - `N2 清理路径 release 前缺 rollback` / `N3 等待环异常让行滞留 queued、同步变 500` / `N5 fresh 路径仍可能残留最小 spec` / `N6 错误横幅丢掉后端 typed 文案` / `N7 排队等锁的行会被持锁实例清扫` → 逐条修复并各有用例
  - `N4 我写的「用户取消优先」守卫测试是空测` → 重写为强制时序；变异检验确认（守卫移除后用例失败）
  - `P2-6 评判修正`：不同 ref 并发**不是**良性——变异检验实测无互斥时 8 次里 6 次「以 A 的标题出版 B 的数据」；加会话内互斥，写回 DECISIONS D4
- 第三轮随手清偿：`R3-1（P2）门与建草稿之间 spec 仍可能被改` → 建草稿后核对快照层（变异检验通过）；R3-3 / R3-4 / R3-5 / R3-6 / R3-7 / R3-8 均已修
- **未清偿项（残余，如实）**：无 P0 / P1。`R3-2（P3）`未修——本进程 FIFO 队列里尚未出队的行只有 15s 租约，多实例下若该会话轮询被路由到别的实例会被其清扫器扫成 `PYTHON_RUN_EXECUTOR_LOST`（单实例不受影响）；完整修复需要新增一类按会话常驻的后台心跳任务，与本波实测过的「清理路径吞取消 → 进程挂起」同类风险，后置（见 DECISIONS D13）。第一轮未采纳的 P3（空闲时取消按钮可点、恢复循环卸载中止）经 reviewer 评判可接受
- 清偿过程自引入并修掉（如实）：一次 Edit 缩进错位使 queued 取消分支成死代码（3 个存量用例回归，经 `git diff` 复核定位修正）；一次 Edit 吞掉存量用例函数头（靠核对用例个数发现）；3 条自写用例的竞态写法与 1 条空测（均已重写并做变异检验）；一条 v2 存量用例的调度竞态（POST 后立刻 GET，负载下约 1/6 失败）改为确定性写法

## 风险与回滚（Compatibility & Rollback）

- 兼容性：**全 additive**——3 个新 JSON 列（nullable，旧行读作空表）+ 1 张新表 + 请求 / 响应新字段（前端空声明不携带键，请求面保持 v2 形状）+ 1 个新端点 + 同步路径一个新的 503 分支（仅在锁存储失联时出现；旧实现是 500）；`queued` / 状态机词表零变化；沙箱入口与工具契约零改动；不新增前端依赖。
- 回滚开关：无 env 开关——回滚方式 = revert 单 commit（迁移 downgrade 对称：drop 列 / 表）。
- 残余风险（如实披露）：① 跨实例 FIFO 为近序；② **R3-2**：多实例下本进程 FIFO 队列中尚未出队的行仍只有 15s 租约（见上）；③ 单元格流跨整页刷新不恢复（模块缓存只覆盖 tab 切换——历史为权威视图）；④ 环境检查在服务进程进行（与沙箱同解释器前缀，等价性成立但非沙箱内实测）；⑤ 跨实例双标签页并发出版没有共享互斥——建草稿后的核对把后果降为「后到者 422 + 可能多出一个私有草稿」；双击同一产物会产生两个草稿（与 publications 路由同语义，UI 在途期间禁用按钮）；⑥ 本机环境限制：`lockfile-freshness` 需 `uv`、对抗用例 1 条孙进程断言失败（均干净 master 同口径复现，CI lane 覆盖）。

## Out of Scope

- 不提供包安装接口（env 只检查不安装）；不做交互式内核常驻、协作编辑（沿 v2 边界）；不改 `_sandbox_entry.py` 隔离约束与 `python_tools.py` 工具契约；不改 `app/services/jobs/store.py`（只读借鉴）；不在工作台加图层范围选择（多图层由既有地图出版面板承接——DECISIONS D14）；表格 / 图表产物不冒充可出版；单元格流跨整页刷新不恢复（v2 既有边界）；`map-action-handler` 既有失败（P3 占用面）；不合并 PR、不等线上 CI。

---
字段核对清单：[x] 标题含 goal-id 与 ADR 编号 [x] 来源可追溯 + baseline 比对 + Dedup [x] file:line 级证据 [x] 改动清单齐全 + 关键契约成文 [x] 验证命令可复跑 + 多遍一致 [x] Review 三轮逐条清偿 + 未清偿项 [x] 风险回滚 + 残余披露 [x] Out of Scope
