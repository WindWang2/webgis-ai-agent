# TESTS — GOAL-20261130-05-BATCH-GIS-PRODUCTION

> 全部为本地实测；commit `80f238cc7`（HEAD）；worktree `webgis-parameterized-batch-20261130T184953Z`；Python 3.12.15 venv；Node 24 / pnpm 10。

## 测试矩阵（真实命令 + 退出码 0）

| 套件 | 命令 | 结果 |
|---|---|---|
| 批次全套（合同/planner/store/executor/routes/tools/summary/scale） | `pytest tests/unit/batch_production/` | **84 passed** |
| 真生产旅程 J1-J3（heavy；真实模板模型 + eager Celery + 真实 geopandas） | `pytest tests/integration/test_pi_batch_production_journey.py` | **5 passed**（J1×2、J2×2、J3×1） |
| workflow_runtime 回归（含跨会话复用新回归） | `pytest tests/unit/workflow_runtime/` | **402 passed**（新增 test_reuse_cross_session_materialize 1） |
| durable jobs 回归 | `pytest tests/jobs/` | 261 passed |
| model_authoring 回归 | `pytest tests/unit/model_authoring/` | 144 passed |
| 契约/文档门 | `pytest tests/test_adr_numbering_contract.py tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py tests/quality/test_api_compatibility.py` | **全过**（scope matrix 8/8 —— 基线为 1 failed/385 端点未标注，本线修复 20+ 缺失域规则后全绿） |
| 受影响域合计 | 上述后端合并 | **921 passed**（203s） |
| 前端批次/i18n/侧栏 | `pnpm vitest run components/batch test/i18n components/sidebar` | **450 passed** |
| 前端 lint | `pnpm exec eslint components/batch lib/api/batch-runs.ts --max-warnings 0` | clean |
| 前端 typecheck | `pnpm typecheck` | 与基线持平（仅既有 j28 3 处 TS2339；test-config 2 处同为基线既有） |

## 真实性边界（诚实声明）

- **worker simulation**：Celery eager（USE_REDIS=false，memory://）——任务体全代码路径/durable 状态机/看门狗/取消传播真实；无独立 worker 进程、broker 重投、prefork（同 tests/jobs/test_job_celery_e2e.py §47 惯例）。真实 Redis/Postgres/Celery worker 链未跑（本机无 Redis 服务）→ `real_services` marker 自跳，未验证项如实标注。
- GIS oracle：J1 手算计数（4/7/9）、J2 缓冲多边形数与指纹互异、J3 同 ref overwrite 补数 —— 构造数据手算，非第三方库交叉验证；shapely/geopandas 为被测实现依赖，matplotlib 渲染 blob 在场断言。
- Playwright 真浏览器旅程未跑（属 02/03 线共享 e2e 通道；本线前端以 vitest 行为测试 + typecheck 覆盖）。

## 基线失败对照（master `316d8d1590` 同环境）

| 门禁 | 基线 | 本分支 | 归因 |
|---|---|---|---|
| `pnpm typecheck` | 3 errors（j28 journey） | 同 3 errors | master 既有 |
| `pnpm vitest run`（全量） | 50 failed/6522 passed | 未重跑全量（基线失败集中于 map-panel 系既有缺陷；本线新增 450 全绿且不触碰其文件） | master 既有 |
| scope matrix | 1 failed（385 端点未标注） | **8 passed**（修复 generator 缺失域规则 + 重生成 CSV） | master 既有缺陷，本线修复 |
| tool descriptor capabilities | FAIL 79%/140 | 同 79%/140 | master 既有 |
| pytest jobs+ADR | 258 passed | 405 passed（jobs+ADR） | 无回归 |

## 性能实测（perf 脚本 /tmp/perf_batch.py；单进程 eager；机器负载有波动，取本轮数字）

- plan 展开：10=11ms / 50=21ms / 100=**31ms**（目标 <300ms ✓；组合数先算后展开）
- submit→eager 执行→finish 端到端 wall：10×4=1982ms ≈ 串行基线 10 children 1958ms（9 点小缓冲，开销主导）；50×4=15.4s（~307ms/child）；100×4=27.5s（~275ms/child，子线性、有界）
- 100-child job：completed，result_summary 完整（slim rows + counts + children_omitted），全量 receipts 在 summary ref
- 取消路径：FakeJob cancel_after 注入 → 在跑 child cancelled + 未启动 skipped + OperationCancelled 收敛（单测断言）；取消延迟=watchdog 周期(2.5s)+child 终态收敛（设计值；未单独秒表实测）

## 本轮发现并修复的真实缺陷（证据在测试）

1. **driver 跨会话复用假失败**（共享基建）：REUSE_HIT 产物 ref 属产生会话，下游按当前会话绑定必 BLOCKED —— 修复为命中时物化到当前会话 + 回归 `test_reuse_cross_session_materialize`。
2. **runner 未传 param_values**：批次 sweep 子实例全部按默认参数执行（指纹相同 → 假复用）—— 修复 + J2 指纹互异断言。
3. **jobs redaction 20 项截断**：>20 child 的 manifest 在行内 JSON 被静默截断（perf 脚本暴露）—— manifest 改走 session ref + sha256 指纹校验（MANIFEST_FINGERPRINT typed 拒绝）。
4. **manifest_ref 进幂等键**：重复提交不再复用（ref 每次不同）—— ref/fp 移入 task_kwargs（dispatch_spec 落行，retry 可见）。
5. **终态 result 16KB 字节闸**：>~40 child 的 receipts 在 finish_job 被截 —— final 投影 slim 行 + children_omitted + 全量 receipts 落 summary ref；reconcile 三源合并（row ∪ result_ref ∪ batch.summary_ref）。

## 迁移实测（补录）

`alembic -c <scratch> upgrade head`（SQLite，exit 0）→ `PRAGMA` 断言 `workflow_instances.batch_job_id/batch_child_key` 列与 `ix_workflow_instances_batch_job_id` 索引在场 → `downgrade -1`（exit 0，列/索引移除）→ `upgrade head`（exit 0，re-entrant 重入成功）。真实 PostGIS 未跑（本机无服务；如实标注）。
