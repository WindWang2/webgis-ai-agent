# LEDGER — GOAL-20261219-P1 门禁收尾

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | 开局：worktree + 三读 + 四项基线检查 | refresh --check：漂移仅剩 lockfile-freshness（任务书 6 项中 5 项已被 12-18 晚 6 PR 清零）；debt_ratchet：except_silent 358>354、注解 3 文件、dict_str_any 9654>9526、god_modules 2 个超 slack；staleness 脚本无 `--check` 旗标（exit 2） | 未通过 | WP2 先行（WP1 剩余项与 WP2 同源） |
| 2 | 锁文件诊断：本地 uv 0.13.1 等价重编译 + 逐行 diff | 4 包新鲜度差异（cuda-pathfinder/filelock/regex/starlette，全部补丁级）；二次重编译仅头部注释不同=解析确定 | 通过（诊断） | 重编译 + 步骤可见性 |
| 3 | `refresh --lock` 重编译 requirements.lock；production.yml `diff -q`→`diff` | `diff -I '^#'` exit 0；check_dependency_consistency exit 0（55 需求全钉版满足）；改动前后输出对比存档 | 通过 | WP3 六处 except |
| 4 | except_silent 6 处收敛：decision_log_index×2（debug 日志）、pi_native_surface（探针结构化）、runner（debug 日志）、_sandbox_entry×2（探针结构化 + debug 日志） | measure：except_silent 358→352（基线 354，已低 2） | 通过 | WP3 注解 3 文件 |
| 5 | unannotated_defs：store.py `_stale_heartbeat_clause -> ColumnElement[bool]`；series_production 两 helper 补 `Select`/`Optional[AnalysisTask]`；runs.py `_session_factory -> AsyncSession` | check（过滤 dict_str_any/god_modules 后）无其他失败行；except/注解两类归零 | 通过 | WP3 god_modules |
| 6 | god_modules 最小拆分：`app/pi_bridge_timeouts.py`（超时常量块，agent_pi_bridge 5228→5188）；`app/lib/harness/retention_projection.py`（#797 保留投影段，pi_agent_harness 2305→2255）；原名重导出 | ruff 清 5 个 F401/F811 后全绿；test_pi_bridge_lock + test_harness_interaction_v3 + test_audit2_perf 50 passed（patch 路径保持实证） | 通过 | WP3 dict_str_any |
| 7 | dict_str_any 具名化：auth.py 落 `CurrentUser`；project.py 48 处、model_authoring.py 21 处 user-principal 改写；三 schema 落 `JsonPayload`（42/41/35 → 各 1） | measure：9654→9474（需 ≤9526）；全模块导入冒烟 OK；mypy Success（auth.py 在 mypy 面）；project/workflow/model-authoring 路由测试 17 passed | 通过 | 基线下调 |
| 8 | 定向回归补跑：python_exec 108 passed（排除 P5 占用的 known-red e2e）；decision_log/series_production/durable_jobs 45 passed | 三批定向测试全绿 | 通过 | 基线 JSON |
| 9 | 基线下调到实测值（只触及类）：dict_str_any 9526→9474、except_silent 354→352、unannotated_defs 1870→1866、pct 7.06→6.97；格式保持（indent=2/原键序/条目排序） | `debt_ratchet.py check` exit 0 ×2（逐类前后值见 BASELINE）；diff 仅 13 行纯下调 | 通过 | WP1 派生重生成 |
| 10 | WP4/WP5：三 run 单次读取（全 queued 如实记录）+ 必检名单只读对照（Security Scan 已消失）；落盘 MASTER_CI_STATUS.md 两小节 | 文件追加 155→207 行；对照表逐项可查 | 通过 | WP6/WP7 |
| 11 | WP6 CHANGELOG 0.1.18（7 条目 = 7 合并）；WP7 台账补账（6 完结行 + 1 核验行，纯追加 19 行）；WP8 前端锁文件校验 exit 0 | 条目数 7 = `git log --merges --first-parent … \| wc -l` 7；ledger diff 0 删除 | 通过 | 派生重生成 |
| 12 | （后台）refresh 全量重生成 + gen_release_readiness | 待完成 | 进行中 | 双检查归零 |
| 15 | 终验 + commit eb699c3c2 + rebase（origin/master 未前移，no-op）+ push + PR #2479（不合并、不等 CI） | 清偿后终验三绿：`refresh --check` exit 0 ×2、`check_generated_staleness.py --check` exit 0；PR body 附全部验收证据 | **完结** | 仓库管理员按 WP5 清单同步必检名单（移除 Security Scan） |
