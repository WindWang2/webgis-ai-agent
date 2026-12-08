# DEDUP_MATRIX — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

| 文件 | 本目标 | P1（#2379 open） | P2 | P3 | P5 | 冲突处置 |
|---|---|---|---|---|---|---|
| `app/services/workflow_runtime/schedules.py` | WP1 durable dispatch + WP3 台账写入 | 注解 + except SQLAlchemyError 收窄（已读其 diff） | — | — | — | 我在 P1 改动行之上叠加（tick 回填段即 P1 收窄处——保留其收窄与日志，台账补丁沿用同段）；rebase 后复检 |
| `app/services/workflow_runtime/webhooks.py` | WP2 轮换 + 宽限验签 | `__init__` 返回注解 | — | — | — | 注解行避开即可 |
| `app/services/workflow_runtime/metrics.py` | WP6 时间序列 | 无 | — | — | — | 无重叠 |
| `app/services/workflow_runtime/compare.py` | WP5 只读调用 diff_runs | 无 | — | — | — | 无重叠 |
| `app/services/workflow_runtime/templates.py` | 不改（WP7 纯前端校验） | 无 | — | — | — | — |
| `app/services/workflow_runtime/recompute.py` / `recovery.py` | 不改（V5 面，续跑走引擎面） | 无 | — | — | — | — |
| `app/services/workflow_runtime/schedule_jobs.py`（新）/ `run_recovery.py`（新） | 本目标独占新文件 | 无 | — | — | — | — |
| `app/services/workflow_runtime/schedule_tasks.py` | WP1 worker 任务（模块已在 celery include） | 无 | — | — | — | 非 P1 注解目标；additive |
| `app/services/workflow_engine.py` | `_execute` 溯源参数 + `rerun_steps` 泛化（D11） | 无 | 无 | 无 | 无 | 无并行占用者；additive 可选参数 |
| `app/api/routes/workflow_schedules.py` | WP3 runs 端点 + WP6 bucket 参数 | 8 处返回注解 + TYPE_CHECKING | — | — | — | 新端点为新增代码块，不与注解行交叠 |
| `app/api/routes/workflow_hooks.py` | WP2 rotate 端点 | 返回注解 4 处 + TYPE_CHECKING | — | — | — | 同上 |
| `app/api/routes/workflow_run_recovery.py`（新） | WP4 校验助手 + WP5 rerun-diff 端点 | 无 | — | — | — | — |
| `app/api/routes/project.py` | WP4 resume 端点 from_node 分支（~10 行） | 无 | — | — | — | 非禁区、无并行占用；最小增量（D12） |
| `app/schemas/workflow_schedule_schema.py` | WP2/WP3/WP6 契约模型 | 无 | — | — | — | — |
| `app/schemas/project_schema.py` | `RunResumeRequest.from_node` 一个字段 | 无 | — | — | — | 最小增量 |
| `app/models/project.py` | WorkflowRun 两列 + WorkflowScheduleRun 新模型 + hook grace 两列 | 无 | — | — | — | — |
| `migrations/versions/0116_*.py`（新） | 本波唯一迁移 head | 无 | — | — | — | down_revision=0115 |
| `frontend/components/workflow/**`、`frontend/lib/workflow/**` | WP3 历史标签 / WP6 折线 / WP7 校验面板 | 无 | — | atlas 归 P3 | — | j66/j67 与 atlas 组件归 P3，不触碰 |
| `frontend/messages/*/workflowSchedule.json`、`workflowEditor.json` | 只增键 | 无 | — | messages.ts 归 P3（不动） | — | 键集两语种一致 |
| `frontend/e2e/journeys/j68-*.ts`（新）+ registry.ts 末尾 1 行 | 本目标 | 无 | — | j66/j67 归 P3 | — | j68 在 j65 后追加；rebase 时若 P3 行已入则顺延其后 |
| `.github/workflows/**`、`tests/quality/**`、`CHANGELOG.md`、`.goal-loop-ledger.md` | **禁区** | P1 | | | | 不触碰 |
| `frontend/package.json` / `pnpm-lock.yaml` / `eslint.config.mjs` / `playwright.config.ts` / `frontend/lib/i18n/messages.ts` | **禁区** | | | P3 占 messages.ts | | 不触碰 |
| atlas、`frontend/components/atlas/**`、j66/j67、`quality-e2e.yml` | **禁区** | | | P3 | | 不触碰 |
| Pi 文件 | **禁区** | | | | P5 | 不触碰 |
| P2 分片残余测试（workflow_run_transactions） | **禁区** | | P2 | | | 不触碰 |

**结论**：唯一需要 rebase 时手工保双方的文件 = P1 注解触及的 4 个所有权文件；其改动均为注解/except 收窄，与本波行为增量正交。
