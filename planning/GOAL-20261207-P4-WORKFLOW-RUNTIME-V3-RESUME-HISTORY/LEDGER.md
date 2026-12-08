# LEDGER — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

第0轮 | worktree + 三读 + 审计 subagent ×2 + planning 落盘 | origin/master=4a73b6787 与任务书一致；主仓 venv 可用（32 既有 schedules/webhooks 测试通过）；P1 #2379 注解改动已核对 | 通过 | WP1+WP3 共享迁移
第1轮 | 迁移 0116（workflow_schedule_runs 表 + workflow_runs 血缘两列 + hook grace 两列）+ 模型同步 | alembic upgrade head 成功、heads 恰 1=0116；drift 测试 + sqlite_fk_noop 7 passed | 通过 | WP1 schedule_jobs 模块
第2轮 | WP1 durable 派发（schedule_jobs.py + worker 任务 finish_job 显式终态）+ WP3 台账写入/列表服务 + WP2 轮换服务 + WP6 序列聚合 + 路由（rotate/历史/bucket） | test_p4_schedule_durable 21 passed + 既有 schedules 18 passed；durable 幂等/重启/重试上限/misfire/时区全覆盖 | 通过 | WP2 测试 + WP3 端点测试
第3轮 | WP4/WP5 全链路：引擎 rerun_steps 泛化 + 溯源参数 + _revision_or_snapshot(prefer_prior_revision) + run_recovery 服务 + resume from_node 分支 + rerun-diff 端点 + WorkflowRunResponse 血缘字段 | test_p4_run_recovery 20 passed（续跑 13 / 差异重跑 7 含引擎 arg_overrides）；既有引擎回归 31 passed（rerun_from_step 委托无行为回归） | 通过 | WP3/WP6 测试 + WP2 已过
第4轮 | WP9 文档（ADR-0334/CONTEXT.md/词表）+ 契约快照重生成（OpenAPI/字段/scope 矩阵/api-docs）+ ruff 清零（含 templates.py instantiate_template 重定义残留清除）+ 前端 lint=0 | alembic heads 恰 1=0116；scope 矩阵 +5 行（3 本波 + 2 master 既有 atlas 漂移）；契约套件 62 passed（BREAKING=0）；drift/scope 测试 13 passed；ruff/lint 全过 | 通过 | 全量验收 test:ci×2 + build
第5轮 | 全量 test:ci 首跑暴露 3 文件失败：i18n 棘轮（4 处动态键拼接）→ 改静态键映射清零；ScheduleMetricsTabs mock 缺 fetchScheduleRuns → 补齐 + 子标签「调度」与外层 tab 同名冲突 → 改「当前」；BreakerPanel 快照 ×3 = lucide 依赖漂移的 master 基线红（干净 master stash 复现）→ 不动（锁文件禁区，归属已合并的 dependabot 波）| 受影响 14 文件 109 测试全过；typecheck/lint 过 | 通过 | test:ci 第二遍 + build + review
第6轮 | 独立 review 清偿：P1×3（fire 消息交叉校验 / 台账已 triggered 跳过重执行 / 部分唯一索引 uq_workflow_run_resume_child）+ P2×8（键宽钳制、diff: 键空间隔离、run_now/tick IntegrityError 守卫、series failure_reasons、bucket 哨兵、前后端校验口径、docstring）+ 回归测试 6 条 | 新增子集 46 passed；drift 测试过（含部分索引）；引擎回归 31 passed；ruff 0 | 通过 | 全量后台复验 + build 终验 + 提 PR
第7轮 | build 首跑抓出 CRON_ERROR_KEYS 动态索引类型错误（tsc 严格索引签名）→ keyof typeof 断言修复；build 重跑 exit 0 | workflow_runtime 全目录复验 571 passed（第二遍，含 P1 修复 + 部分索引 drift）；build 终验通过；typecheck/lint 复验过 | 通过 | 提交 + rebase + PR
完结 | 提交（commit b3c750014，56 文件 +5889/-129）→ rebase origin/master（基线未前移，fast-forward）→ push → PR #2381 创建（未合并、未等 CI） | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2381 | 完成 | worktree 保留（../wt-20261207-p4）
