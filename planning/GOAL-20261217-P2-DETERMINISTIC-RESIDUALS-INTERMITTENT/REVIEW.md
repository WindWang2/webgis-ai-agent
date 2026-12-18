# REVIEW — GOAL-20261217-P2-DETERMINISTIC-RESIDUALS-INTERMITTENT

## 最终分片归属复审（2026-12-18）

**最终 reviewer 结论：内容层面可收尾；P0 ×0 / P1 ×0 / P2 ×0 / P3 ×1。** 唯一 P3 为暂存区仍停留在旧 j84 状态；已执行 `git add -A` 并确认暂存区为 j86，P3 清零。

第二轮独立只读 review 核对六分片数字、失败并集与归属日志，确认：3010 模块、18 个唯一失败、38104 passed，`18 = 10 基线同红 + 2 分片时派生物 + 6 分片级未复现` 与日志一致；chaos 原断言未弱化；基线两键只减不增。

| # | 级别 | 意见 | 清偿 |
|---|---|---|---|
| F-P1-1 | P1 | P3 占 j82/j83、P4 占 j84、P5 占 j85，P2 原 journey 编号连续碰撞 | **已清偿**：扫描 P1–P6 后最终改号 j86（文件/注释/注册表/计划文档同步），Playwright 8.9s 绿；DEDUP_MATRIX 记录编号避让 |
| F-P1-2 | P1 | P6 实际分支同样修改 `pi_surface_budget_report.py` / `pi_tool_description_budget.py`，原 Dedup 只列任务书三文件，且未提交态用 `origin/master...HEAD` 证明零交集无效 | **已披露并实测合并形状**：Dedup 改为工作树文件清单；`git merge-tree` + cherry-pick 到 P6 `da7853583` 实测：报告文件自动合并，脚本仅 `_guardrail_check` 签名一处冲突，保留 P6 新函数并采用 P2 注解；解决态 `test_param_description_guardrail` 10 passed、budget --check exit 0；建议 P6 先合并、P2 后 rebase。P2 hunk 仅注解级，无产品语义重叠 |
| F-P2-1 | P2 | worker 转储只能定位现场，不能证明 GC/pydantic 是根因；6 项只有单文件绿证据，不能直接证明负载型 | **已清偿**：D4/红灯清单/PR body 统一降级为「崩溃现场 GC/pydantic，根因未定」「分片级未复现，疑似负载/顺序相关」 |
| F-P2-2 | P2 | 分片时 routes/schema 注解触发 2 项派生物指纹红，原 Dedup 否认触发，且 P1 接管无闭环 | **已清偿**：最终 diff 将全部 34 处转换移出 routes/schema 输入，落在 7 个非输入 app 文件；`test_preflight_full_pass_on_master` 与 `test_ledger_is_current` 定向复跑 **2 passed**；P1 派生物零改动 |
| F-P3-1 | P3 | D4 仍写「待补齐」，PLAN/LEDGER 仍停在进行中 | **已清偿**：D4 补定向结果与根因边界；PLAN 全部完成；LEDGER 增加六分片、归属、review 清偿行 |

第二轮复审后最终残余：六分片观测 18 → review 修复 2 → **最终残余 16**（10 基线同红 + 6 分片级未复现），无归属失败项。最终验收：debt exit 0（9526/9526）、结构门+鉴权+导入边界 66 passed/1 skipped、最终改动文件 ruff 0、全仓仅 master 既有 P3 DTZ001、j86 8.9s 绿、typecheck exit 0、lanes 19 passed。

## Reviewer 结论

独立只读对抗 review subagent（与实现者隔离；实测/实读于工作树未提交态，未做任何修改）：
**总体判断：本波改动面干净、边界纪律成立、无 P0–P2 问题，可进入收尾流程。** 计数：**P0 ×0 / P1 ×0 / P2 ×0 / P3 ×6**。

## 逐项意见与清偿

| # | 级别 | 意见 | 清偿 |
|---|---|---|---|
| P3-1 | P3 | `j86:74` tab 选择器 `[role="tab"][aria-label*="数据"]` 子串匹配会同时命中「数据」与「数据湖」，当前仅因 tab 顺序 + `.first()` 才确定性正确 | **已清偿**：改 `getByRole('tab', { name: '数据', exact: true })`，复跑 j86 绿 |
| P3-2 | P3 | console error 守卫收窄后，不含关键词的 motion 相关 console.error 可能漏报（pageerror 全量兜底 + 注释/D5 已披露） | 不清偿（记录性）：smoke:false 按需旅程可接受，缺口已在 journey 注释与 DECISIONS D5 披露 |
| P3-3 | P3 | `expect(typeof regInertSeen).toBe('boolean')` 恒真（软读数无断言价值；硬保障由命中测试断言承担） | 不清偿（记录性）：注释已明示软读数语义，保留作为 trace 报告读数 |
| P3-4 | P3 | 归属口径微偏差：pi_abi_models.py 的债由 a8f5401b7 引入（范围内、非 #2457–#2459 merge），任务书口径「#2457–#2459 已合并文件」略欠精确 | **已清偿**：DECISIONS D2 表本就如实标注 a8f5401b7；PR_BODY 措辞改为「#2457/#2458/#2459 合并及 a8f5401b7」 |
| P3-5 | P3 | `_spy` 的字符串返回注解保留 `Dict[str, Any]` 字样但未被 ratchet 计数（指标对字符串注解不敏感）——指标盲点非门禁漏洞 | 不清偿（记录性）：无净增影响；ratchet 对字符串注解不计数是既有口径（P1 #2456 同款） |
| P3-6 | P3 | 收敛窗 deadline 检查在 sleep 之后，窗满时最多多睡一个 50ms 周期 | 不清偿：可忽略（10s 窗的 50ms 尾差） |

## Reviewer 逐项复核结论（a–f 全过）

- **a. Diff 审读（初审）：通过**——当时 9 个 app 文件 + 脚本全部注解级；最终 review 后调整为 7 个 app 文件（routes/schema 已移出），性质仍为注解级。基线 JSON 仅 2 行且只减不增；chaos 三处最终断言与 master 逐字一致；j86 registry 条目一致。
- **b. 边界（初审）：通过；最终 review 补充**——任务书列明 P1–P6 文件均未触碰；最终 review 另发现 P3 实际 journey 编号与 P6 实际预算文件重叠，已分别通过 j86 改号与 merge-tree/cherry-pick 冲突形状披露处理，见上表 F-P1-1/F-P1-2。
- **c. 抽样实测：全绿**——debt check exit 0、结构门 7 passed/1 skipped、chaos 单跑与 `-n 2` 4 passed、ruff 恰 1 个 DTZ001 且 `git show b828b3f90` 314 行逐字节相同（master 既有）、guardrail 测试 2 passed。
- **d. j86 审读：结构可靠无假绿路径**——容器唯一性、`:scope > div` 正确、文案键落实、hitAfterClose 不会假绿（退出元素若仍可命中必红）。
- **e. 有界收敛窗：实现正确**——窗满后由原文断言以完整残留集报错（泄漏只是晚 10s 变红，不是被吞）。
- **f. 文档抽查：一致**——plan_mode CONC-F4 注释、结构门读数、ratchet 七键、TaskCard 未 forwardRef（explorer-progress-panel.tsx:33 / popLayout :118）、framer-motion 15.0.2 已装、a8f5401b7/127cfde21 均为 b828b3f90 祖先。

## 复核命令（可原样复跑）

- `python scripts/debt_ratchet.py check` → exit 0（dict_str_any 9526/9526、pct 7.06/7.06）
- `pytest tests/quality/test_structural_perf_gates.py -q --no-cov` → 7 passed / 1 skipped
- `pytest tests/test_runtime_chaos_plan_mode.py -q --no-cov`（×2）与 `-n 2 --dist loadfile`（×2）→ 4 passed ×4
- `pytest tests/unit/workflow_runtime/test_countersign_workflow_routes.py -q`（×4）→ 5 passed ×4
- `pytest tests/unit/test_pi_surface_metrics.py -q`（单跑 ×2、`-n 2` ×2）→ 8 passed ×4
- `pnpm exec playwright test --project=journeys -g j86 --workers=1` → 1 passed（选择器修复后再验一遍）
- `ruff check app/ tests/ main.py manage.py`（0.16.8）→ 1 error（master 既有 P3 域 DTZ001，D6）；本波改动文件单独检查 0
- 未提交态：`git diff --check` + `{ git diff --name-only; git ls-files --others --exclude-standard; }` 对照 DEDUP_MATRIX；提交后另跑 `git diff --check origin/master...HEAD`
