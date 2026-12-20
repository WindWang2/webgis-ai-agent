# PLAN — GOAL-20261219-P1 门禁收尾

基线：`origin/master d8cd41025`（Merge PR #2476，2026-12-19T11:04Z = 19:04 +0800）。
worktree：`../wt-20261219-p1`，分支 `zcode/p1-gate-tail-derived-lock-debt-20261219-d8cd4102`。

## 工作包

### WP1 派生文件漂移归零
开局实测漂移只剩 lockfile-freshness（其余 5 项已被 12-18 晚 6 PR 清零）；
WP3 的 app 代码收敛会二次触发 RELEASE_READINESS / strict-tool-manifest 指纹
过期——顺序：**先做完全部 WP3 代码改动，再一次性跑
`refresh_derived_artifacts.py`（重生成）+ `gen_release_readiness.py`
（RELEASE_READINESS 不在自动重生成面）+ `check_generated_staleness.py --update`，
最后 `--check` 双跑归零**。

### WP2 锁文件新鲜度根因与可见性
- 根因：requirements.txt 对 cuda-pathfinder / filelock / regex / starlette
  为浮约束，上游 12-10→12-19 间发新版本，新鲜重编译自然前移。
- 可见性：production.yml「Lockfile Freshness (Backend)」步骤 `diff -q` →
  `diff`（逐行输出差异包与版本；`-I '^#'` 保留滤 uv 头注释）。
- 处置：`refresh_derived_artifacts.py --lock` 重编译 requirements.lock
  （--python-version 3.12 + 先删旧文件，等价 CI 口径）；逐行核对 diff 仅
  4 包补丁/日戳级升版，无大版本跳变；`check_dependency_consistency.py` 通过。

### WP3 Debt Ratchet 新增债务收敛
逐类（实测口径见 BASELINE）：
1. `except_silent` 6 处：探针型（loop 探测 / zoneinfo 探测）改结构化变量
   赋值；清理型（临时文件 unlink / 后代 kill / 索引缓存降级 / 包差集）
   按仓内既有 `logger.debug` 惯例补日志或 debug 级观测。
2. `unannotated_defs` 3 文件：`_stale_heartbeat_clause -> ColumnElement[bool]`、
   series_production 两 helper 补 `Select` / `Optional[AnalysisTask]`、
   `_session_factory -> AsyncSession`。
3. `god_modules` 2 个最小拆分（行为零变化）：
   - `agent_pi_bridge.py`：超时常量块 → 新叶子 `app/pi_bridge_timeouts.py`，
     原名重导出（测试 `monkeypatch.setattr(bridge_mod, "PI_*")` 路径不变）；
   - `pi_agent_harness.py`：#797 保留投影段 → 新叶子
     `app/lib/harness/retention_projection.py`，原名重导出。
4. `dict_str_any` −180（需 −128）：接缝具名化——`app/core/auth.py` 落
   `CurrentUser`（正宗缝），project.py 48 处 / model_authoring.py 18 处
   user-principal 改写；三个 schema 落 `JsonPayload` 全量改写。
5. 基线下调到实测值（只减不增，仅触及类）：dict_str_any 9526→9474、
   except_silent 354→352（2 个既有文件余量条目）、unannotated_defs 1870→1866
   （4 个余量条目）、unannotated_defs_pct 7.06→6.97；god_modules 走 slack
   带不动；frontend_explicit_any / assertless_tests 非本波面不动。

### WP4 头部验证落盘
单次 `gh run view` ×3（Pipeline/contract/CI Queue Triage @ d8cd41025），
追加读取记录小节到 `docs/quality/MASTER_CI_STATUS.md`（不改写历史；
未完成如实标注）。

### WP5 必检名单核对
只读 `gh api …/required_status_checks` 与 production.yml 作业显示名逐项
对照；变更清单写入 MASTER_CI_STATUS.md 新小节 + PR body；不修改仓库设置。

### WP6 CHANGELOG 0.1.18
`## [0.1.18] - 2026-12-19`：收录 `fe917e044~1..origin/master` 全部 7 个
first-parent 合并（#2472/#2475/#2474/#2473/#2477/#2476 12-18 波 + #2471 安全
热修移植），沿用既有分组格式；条目数 = 合并提交数 = 7。

### WP7 台账补账
`.goal-loop-ledger.md` 追加「12-18 波补账」节：六个目录各 1 行完结 +
1 行补账核验（沿用 12-17 波补账节格式）；只追加不改写。

### WP8 静态检查复核
四项各一次（ruff / mypy / dependency-consistency / corepack pnpm@10
--frozen-lockfile --lockfile-only），退出码写 BASELINE.md。

## 风险与回滚
- 派生面：全由刷新工具与 gen 脚本产出，可重跑覆盖。
- 锁文件：仅 4 包新鲜度升版；revert 单文件即回滚。
- 具名化别名：运行时与原注解同一对象（FastAPI/pydantic 不感知差异）；
  定向测试已覆盖（见 LEDGER）。
- god-module 拆分：纯搬运 + 重导出，测试的模块属性 patch 路径保持。
- 合并顺序：本 PR 最后合并；其余在途 PR 合并后 rebase 并再刷一次派生文件。
