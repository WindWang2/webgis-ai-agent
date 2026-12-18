# PR: p1(goal-20261217-p1): 门禁可信化与队列治理——过期运行分诊工具 + 头部验证结果落盘 + 429 响应头可读 + 依赖复核 + CHANGELOG 0.1.16 + 台账补账（无 ADR，不新增）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG`（P1 基础完善：门禁可信化与队列治理；六工作包 WP1–WP6；并行波次 p，本目标为 `scripts/ci_queue_triage.py`、`docs/quality/MASTER_CI_STATUS.md`、`app/main.py` CORS 段、派生文件、CHANGELOG、`.goal-loop-ledger.md` 的唯一所有者；不新增 ADR）
- Baseline：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-17 开局实测 `git fetch` + `git rev-parse origin/master`；与任务书快照比对：**无漂移**。open PR 快照已前移：检查时 0 → 开局时 1 条（#2462 并行波已发车），master 本身未动，按协议只如实记录）
- Dedup：`314a441fa..origin/master` = 6 个合并提交（12-15 波 5 条 + #2461），本波不与其重叠；P2–P6 占用面零交集（逐文件比对见 planning/DEDUP_MATRIX.md）；open PR #2462 属并行 P 波，合并顺序见文末

## 根因与证据（Problem Evidence）

1. **队列堵塞使头部验证排不上队**：账号级自托管执行器实际约 1 个并发；开局实测 `gh run list --branch master`——CI/CD Pipeline 头部运行 49756620547（@ b828b3f9）**queued 31h+ 未开始**，quality-e2e 49809795630 queued；分诊实测仓库内有 5 条已合并 PR 分支的运行仍在排队（R1 过期）。工作流并发组 `cancel-in-progress` 只对 pull_request 为真（`tests/test_ci_workflow_governance_contract.py` 锁定的不变量），master push 与 schedule 运行不会被自动取消——「取消」只能来自人工或工具分诊。
2. **无分诊工具**：仓库 scripts/ 无任何调用 gh 的脚本（全量 grep 零命中，subagent 实测），过期运行清理此前靠临时手工命令、无回归测试、无可复用入口。
3. **头部验证结论无处落盘**：CI/CD Pipeline 自 12-13 以来没有一次完整跑完，master 门禁是否可信无人能从仓库内回答；`docs/quality/` 无 master 头部运行状态文件。
4. **12-15 P1 遗留项 P3-3**：`X-RateLimit-Bucket` / `Retry-After` 不在 CORS `expose_headers`（改动前 `app/main.py:1258` 仅 `["X-Request-ID", "X-Trace-ID"]`），429 拒绝头（`app/main.py:1149-1152`）浏览器脚本读不到——其 PR_BODY 明文「补 expose_headers 属 API 可见面变更须走契约面，归属后续波次」，本波收口。
5. **CHANGELOG 0.1.15 停在 12-15**：`314a441fa..origin/master` 的 6 个合并提交（含 #2461 qa 视觉闭环 V2，Case 9/10 未完全达标）未入账；12-15 波五条目标在共享总账 `.goal-loop-ledger.md` 无完结行（grep 实测 P1 仅存在于 12-14 补账节引言、P2–P5 完全无出现）。

## 改动清单（Architecture & Files）

- **WP1 分诊工具**：新增 `scripts/ci_queue_triage.py`（纯函数 `parse_active_runs`/`triage` + 薄 `gh_*` IO 封装；R1=PR 分支最新 PR 已合并/关闭（取编号最大一条）、R2=默认分支运行提交 ≠ origin 头部（schedule 同规，DEC-1）、R3=同工作流同提交重复保留最早；`FULL_SHA_RE` 强制完整 40 位哈希，位数不足拒绝比较并保留（禁止短哈希/前缀比较）；默认只读打印建议清单，`--json` 机器可读（stdout 即契约，`--apply` 进度走 stderr），`--apply` 才取消且只取消清单内运行；退出码 0/1/2 入 docstring 且两个出口一致；gh 行数据异常降级不崩（缺 id 跳过、null 字段按无法判定保留）；`.gitignore` 按仓内惯例加 `!/scripts/ci_queue_triage.py` 豁免）。新增 `tests/test_ci_queue_triage.py` 22 测试（固定 gh JSON 夹具 + monkeypatch，零触网：三规则、头部运行不误判 push@tip/schedule@tip/OPEN PR/无 PR 分支、前缀哈希不误等、短哈希拒绝比较、--apply 只取消清单、CLI 退出码 0/1/2、--json --apply 组合 stdout 纯净、null 行降级）。`docs/quality/README.md` 追加「CI 队列分诊」节（账号级执行器约 1 并发、合并多个 PR 后**先分诊再等结果**）。
- **WP2 头部落盘**：新增 `docs/quality/MASTER_CI_STATUS.md`——两条头部运行（run 49756620547 / 49809795630）的 run id、提交（b828b3f9）、三次读取时间（16:20Z / 17:06Z / 01:34Z）、各 job 结论表、失败步骤与首批错误行（**均如实标注未完成/queued，无失败步骤**——运行未开始执行）；contract 49756620371 success 作对照；附「队列治理落地记录」（含常规 cancel 未落地 → force-cancel 补刀 4 条卡死 stale run 的实情，清理后只读分诊建议清单为空）。
- **WP3 CORS**：`app/main.py` 仅 CORS 配置段 `expose_headers` 加 `Retry-After`、`X-RateLimit-Bucket`（一行 + 注释；中间件顺序/`_CORS_ALLOW_CREDENTIALS`/威胁模型注释零改动）；`tests/test_main.py::TestMiddleware` 新增实际 GET 响应断言（CORSMiddleware 只在真实响应回 expose 头）。契约面：`expose_headers` 不进 `app.openapi()`（DEC-8）→ OpenAPI/字段契约快照零漂移即 BREAKING=0，双快照测试 + `refresh_derived_artifacts.py --check` 收口，零手改快照。
- **WP4 依赖复核**：三项校验结果入 planning/BASELINE.md；`refresh_derived_artifacts.py --check` 基线 3 项漂移按工具打印命令刷新——`gen_frontend_behavior.py`（#2461 加 `frontend/tests/behavioral/map-behaviors.test.ts` 后旧文件是 0 行为空壳，补 2 行为）、RELEASE_READINESS 不动点配方（DEC-5）、`--lock` 两次时间耦合重编译（相对 master 累计 19 项版本前移全部 patch/minor + 2 处 via 重挂，无大版本/无回退，DEC-4）。
- **WP5 CHANGELOG**：`## [0.1.16] - 2026-12-17` 收录 `314a441fa..origin/master` 全部 6 个合并提交；#2461 按「视觉闭环 V2」单独成条并注明 Case 9/10 未完全达标。
- **WP6 台账补账**：`.goal-loop-ledger.md` 文末追加「12-15 波 GOAL-20261215-P1…P5 合并未记账」节——5 完结行 + 1 补账核验行（沿 12-13/12-14 先例，核验行不计入任务口径），diff 纯追加。
- 新增：`scripts/ci_queue_triage.py`、`tests/test_ci_queue_triage.py`、`docs/quality/MASTER_CI_STATUS.md`、`planning/GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 修改：`app/main.py`（一行 + 注释，仅 CORS 段）、`tests/test_main.py`（+1 测试）、`docs/quality/README.md`（+1 节）、`CHANGELOG.md`（+1 节）、`.goal-loop-ledger.md`（纯追加 18 行）、`.gitignore`（+3 行：按仓内惯例给新脚本加 `!/scripts/ci_queue_triage.py` 豁免 + 注释）、`requirements.lock`（派生重编译：累计 19 项版本前移 + 2 处 via 重挂）、`docs/integration/frontend-behavior.json`、`docs/integration/RELEASE_READINESS.json/.md`、`docs/quality/generated-artifacts.json`（均派生刷新）

## 分诊建议清单（`python scripts/ci_queue_triage.py` 默认只读实测，2026-12-17T16:4xZ，未带 --apply）

```
== CI 队列分诊：只读（加 --apply 才会取消） ==
仓库 WindWang2/webgis-ai-agent ｜ 默认分支 master ｜ origin/master 头部 b828b3f904d0…
活动运行（queued/pending/waiting/in_progress）共 10 条
建议取消 5 条：
  gh run cancel 49710211996 --repo WindWang2/webgis-ai-agent  # R1 分支 zcode/p2-shard-redlist-final-20261215-314a441f 的 PR #2460 已合并
  gh run cancel 49710611270 --repo WindWang2/webgis-ai-agent  # R1 分支 zcode/p3-python-execution-workbench-20261215-314a441f 的 PR #2457 已合并
  gh run cancel 49711892644 --repo WindWang2/webgis-ai-agent  # R1 分支 zcode/p4-ramp-editor-approval-countersign-20261215-314a441f 的 PR #2458 已合并
  gh run cancel 49712393482 --repo WindWang2/webgis-ai-agent  # R1 分支 zcode/p5-pi-budget-governance-fork-merge-20261215-314a441f 的 PR #2459 已合并
  gh run cancel 49745866409 --repo WindWang2/webgis-ai-agent  # R1 分支 feat/qa-visual-autofix 的 PR #2461 已合并
保留：run 49756620547（CI/CD Pipeline push @b828b3f9，当前头部）、run 49809795630（quality-e2e schedule @b828b3f9，当前头部）、
     run 50083665823/50083665973/50083666126（open PR #2462 feat/qa-open-api-scenes，OPEN 保留）
```

`--apply` 执行时点：独立 review 通过后、本 PR 创建前，一次性执行且仅针对以上 5 条（协议第 6 条）；执行结果见「验证命令与输出摘要」末行。

## 验证命令与输出摘要（Test Evidence）

- 命令：`pytest tests/test_ci_queue_triage.py -q -p no:cacheprovider --no-cov` → **22 passed**（5.65s；覆盖三类过期规则、头部运行不误判、重复保留规则、退出码 0/1/2 契约、--json --apply 组合、gh 行异常降级）
- 命令：`pytest tests/test_ci_queue_triage.py "tests/test_main.py::TestMiddleware::test_cors_exposes_rate_limit_headers_on_actual_response" -q --no-cov` 连跑两遍 → 两遍均 **23 passed**（9.63s / 9.57s）
- 命令：`pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py -q --no-cov` → **16 passed**（快照字节闸含 BREAKING 分类，漂移 0 = BREAKING 0）
- 命令：`pytest tests/test_main.py tests/test_cors_prod_startup_audit.py tests/unit/core/test_rate_limit_envelope.py -q --no-cov` → **25 passed**（CORS 相邻面回归）
- 命令：`python scripts/check_dependency_consistency.py` → exit 0（55 个需求全部被钉版满足；lock 重编译后复跑仍 0）
- 命令：`corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend/）→ exit 0（Done in 420ms，lockfile 零 diff）
- 命令：`python scripts/refresh_derived_artifacts.py --check` → 基线 3 项漂移刷新后**连续两次 exit 0 全 fresh**（`gen_release_readiness.py --check` exit 0，NOT-READY+not-run 为本机诚实态）
- 命令：`python scripts/ci_queue_triage.py`（只读）与 `--json` → exit 0，stale_ids=[49710211996, 49710611270, 49711892644, 49712393482, 49745866409]（与上方清单一致）
- 命令：`uvx ruff@0.16.8 check scripts/ci_queue_triage.py tests/test_ci_queue_triage.py tests/test_main.py app/main.py` → **All checks passed**（本 PR 改动面）
- 命令：`ruff check app/ tests/ scripts/ main.py manage.py`（CI 同款命令）→ exit 1，唯一违规 DTZ001 @ `tests/unit/python_exec/test_runs_orchestration.py:314`——**master 基线残留**（#2457 合入、其 Pipeline 被取消无人看到；CI pin 0.16.8 与 venv 0.17.6 双确认），该文件属并行 P3 波 python_exec 占用域，按边界让步不碰（DEC-7），归属 P3 清偿
- `--apply` 执行记录（独立 review 通过后一次性执行）：**exit 0，5/5 条全部落地 completed/cancelled**——常规 `gh run cancel` 接受 5 条（进度走 stderr，stdout 零污染），1 条（49745866409）32 分钟后落地；其余 4 条（49710211996 / 49710611270 / 49711892644 / 49712393482）被残留 queued `Backend Tests` job 卡死未落地，对同一批准清单经 GitHub **force-cancel** 端点补刀后 10 秒内全部落地；清理后只读分诊复核**建议清单为空**（13 条活动运行全为保留项；头部运行 49756620547/49809795630 与 open PR 的运行未被触碰）。force-cancel 运维坑已写入 `docs/quality/README.md` 分诊节与 MASTER_CI_STATUS.md
- 纪律：本地串行、单文件定向命令、10 分钟超时；未构建前端、未跑后端全量测试；不等线上 CI（协议第 5 条）；关键 Oracle（新增 pytest 子集）连续两遍一致

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（独立于实现者，51 次工具调用全部本地只读命令复核实证）；结论：**ACCEPT-AFTER-FIXES**（P0-1 修复后可交付；全明细见同目录 REVIEW.md）
- 计数：P0 ×1 / P1 ×1 / P2 ×3 / P3 ×6
- 逐条清偿：
  - `P0-1`（`scripts/ci_queue_triage.py` 被 `.gitignore` 的 `/scripts/*` 吞掉，干净检出 18 error）→ 按仓内惯例加 `!/scripts/ci_queue_triage.py` 豁免（带理由注释）；验证 `git check-ignore` exit 1（不再忽略），pytest 22 passed
  - `P1-1`（`--json --apply` 组合下取消进度污染 stdout，破坏「stdout 即契约」）→ apply 进度/确认/失败消息全部改走 stderr；验证 `test_main_json_apply_stdout_is_pure_json`：stdout `json.loads` 单文档成功、stderr 含「已取消 run」
  - `P2-1`（`gh_default_branch_tip` 的不变量出口返回 1 而非 docstring 承诺的 2）→ 第一个 try 改为 `except TriageInvariantError`（返回 2）先于 `except TriageError`（返回 1）；验证 `test_main_tip_invariant_returns_two`
  - `P2-2`（`triage()` 内 `gh_latest_pr` 失败 → `TriageError` 裸逃逸 main）→ 第二个 try 同样加 `except TriageError` 分支统一错误消息路径（与 P2-1 同段修复）
  - `P2-3`（gh 行数据异常崩：headSha=null → TypeError、缺 databaseId → KeyError）→ `parse_active_runs` 加固：缺 id 跳过 + warn 告警回调、null 字段降级空串（后续按无法判定保留）；验证 `test_gh_row_anomalies_degrade_without_crash`
  - `P3-1` → 采纳：`gh_latest_pr` 加 `@lru_cache`（同分支多运行只反查一次）+ `triage()` 对 R3 已判过期的重复运行短路（不再反查 PR/比对头部）
  - `P3-2` → 采纳：`createdAt` 缺失在排序中按最晚处理（`not created_at` 键），时间未知的重复运行保守取消、有据可查的保留
  - `P3-3` → 采纳：脚本 docstring 与 docs/quality/README.md 措辞修正为「头部提交的运行至少保留一条（重复时按 R3 留最早）」
  - `P3-4` → 采纳：补 4 条测试（退出码 2 路径、--apply 部分失败退出码 1、--json --apply 组合、null 行降级），18 → 22 条
  - `P3-5` → 采纳：DEC-4/BASELINE/PR_BODY 口径改为「17 项版本前移（patch/minor）+ 2 处 via 重挂（初次共 19 对变更行）」；收尾前时间耦合闸再吸收 3 项，最终累计「19 项版本前移 + 2 处 via 重挂」（LEDGER 第 25 轮）
  - `P3-6` → 采纳：MASTER_CI_STATUS.md 判读节改为「`--apply` 取消后队列**预期**让位给头部运行（实际让位结果由后续波次重读时如实记录）」
- 未清偿项：master 基线 ruff DTZ001 @ `tests/unit/python_exec/test_runs_orchestration.py:314`（DEC-7，属并行 P3 波 python_exec 占用域，边界让步不碰，归属 P3 清偿；CI pin ruff 0.16.8 与 venv 0.17.6 双确认基线即红）；头部两条运行在本 PR 创建时仍未完成（队列容量事实，非代码缺陷，落盘于 MASTER_CI_STATUS.md，后续波次重读更新）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：**纯加性**。CORS expose_headers 是响应头可见面白名单扩充（不加头、不改行为，浏览器多读两个既有头）；`expose_headers` 不进 OpenAPI schema，契约快照零漂移；分诊工具独立新文件，默认只读，不接任何 CI workflow（工作流治理契约零触碰）；派生文件全部由仓内工具再生（无手改）。
- 回滚开关：无 env/flag 侧开关——revert 本 PR 单 commit 即全量回滚（CORS 一行、新增文件互不依赖、派生文件随 refresh 面自然收敛）。
- 残余风险：① `--apply` 取消运行是一次性运维动作（对象仅 5 条 R1 过期运行，误判风险由 40 位哈希守卫 + OPEN PR 保留 + 只取消清单内运行三重约束兜底）；② lockfile 重编译吸收的 19 项上游 patch/minor 随本 PR 入库，行为风险低（一致性校验 + CI 重装验证）；③ 头部两条运行完成后若出红灯，属 master 既有问题、由后续波次按 MASTER_CI_STATUS.md 跟进。

## Out of Scope

- 不新增 CI workflow 文件（分诊以脚本交付；如后续要自动化分诊，须过 `tests/test_ci_workflow_governance_contract.py` 且 job 显式声明权限）——归属后续波次候选
- 不后台监视线上 CI、不 `gh pr checks --watch`；头部运行结论仅单次 `gh run view` 两轮落盘
- 不改 P2–P6 占用面（六分片/harness/红名单、python_exec、pi_turn_closing*/pi_post_dispatch/地图、评估、Pi 文件）；不碰 master 基线 ruff 红灯文件（DEC-7，归属 P3）
- 不合并本 PR；#2462 等并行 PR 的合并顺序见下

## 合并顺序

**本 PR 先于其余 5 条**（含 open 的 #2462 feat/qa-open-api-scenes）：本波的派生文件刷新（frontend-behavior.json / RELEASE_READINESS / lock 重编译）基于 b828b3f9 + 本波改动生成，先合并可让并行波 rebase 到干净派生面上；并行波合并后若派生面再漂移，由各波按同一工具链自行刷新。
