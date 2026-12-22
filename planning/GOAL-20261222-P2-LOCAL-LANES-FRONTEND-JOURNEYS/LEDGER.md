# LEDGER — P2 本地车道与旅程全档实测（2026-12-22，基线 5b4e8b45b）

worktree: /home/kevin/projects/webgis/wt-20261222-p2
branch: zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45
硬规则：不使用 CI；retries=0；并行度≤2；Playwright 单 worker；全量 vitest≤3（2×runner frontend + 1×ci-local --fast）；Playwright 全档 1、冒烟 3；perf 隔离；共享 .goal-loop-ledger.md 不改。

| 轮 | 改动 | 验证结果 | 通过 | 下一步 |
|---|---|---|---|---|
| 1 | 开局：fetch+核对基线=5b4e8b45b；建 worktree；pnpm install+chromium 完成；venv 安装中；2 个只读 subagent 取证（固定等待清单/车道依赖与 golden）；亲读 quality_runner.py 车道定义 | origin/master 头=5b4e8b45b 与基线一致；frontend 依赖 exit 0 | ✓ | venv 就绪后跑 WP2 四车道 |
| 2 | 依赖探测原文入 BASELINE（librsvg 2.63.5/poppler 26.12.0/GDAL 3.13.4/CJK 81 字体全齐；docker 缺失=real not_run）；注册表核实 73/47 无孤儿；venv 装完（exit 0，pytest 9.2.0 可导入 app）；frontend 车道第 1 次运行中（load 18→25 带载窗口）；WP2 四车道已启动 | BASELINE/PLAN/DECISIONS 落盘；venv python -c "import pytest,app" 通过 | ✓ | 等 frontend run1 + WP2 报告；随后 perf 时间点 A |
| 3 | frontend 车道 run1 **PASS**（vitest exit0 193.7s + typecheck exit0 70.8s，总 264.5s）；WP2：science **PASS**（3740 过/2 跳过/214.6s），data **FAIL**（1 失败/1319 过/14 跳过：test_lifecycle_policy_v9.py::test_assess_prefetched_row_avoids_duplicate_object_selects），runner 失败即停，security/quality 未跑；失败测试隔离运行 4.44s **过**（负载/干扰型）；perf 时间点 A 启动（load 1.34 干净窗口） | runner-report.md：science PASS、data FAIL；隔离单测通过 | ✗（data） | perf A 完成后：复跑 data 取全文→归因修复；security+quality 补跑 |
| 4 | WP7 主体完成：ConfirmAction 新增 data-confirm-guard-passed DOM 信号；j70 盲等 400ms→arm 断言+守卫属性轮询；j24 盲等 5s→UI 转闲信号门控重试；j61 三处盲等→sceneSyncs 收敛轮询/attached 回落轮询；预算 json 降至 0/0（含过期 j9 条目清理）；守卫测试扩展单测棘轮（83 处/41 文件基线入库） | rg frontend/e2e waitForTimeout **0 命中**；守卫测试 2/2 过；ConfirmAction+recovery-actions 单测 20/20 过 | ✓ | perf A 后定向验证三旅程 |
| 5 | perf 时间点 A（load 1.21 干净窗口）：2 失败/172 过/2 跳过；两失败隔离复跑仍失败（确定性）；归因均为**过期断言**（①窗口扫描点级过滤语义 45393a075 起，101 点为正确值；②512 硬顶为文档化设计，registry 涨到 699）→ 修两测试断言；j70 旅程定向验证 **通过**（3.4s）；data 车道全文复跑 + security/quality 补跑启动 | 修复后两 perf 测试 **2 passed/5.94s** | ✓ | 等两车道结果；j61/j24 定向验证；perf B/C |
| 6 | security **PASS**（27.6s）/ quality **PASS**（283.0s）；data 车道全文复跑：同测试确定性复现（4=3+1 条预取 SELECT）；归因=**跨文件残留污染枚举面**（共享文件 sqlite，_setup 只清 lifecycle 三表）→ `_record` 按 kind 参数收敛计数；cartography 车道 + j61 定向验证启动 | data 修复待车道级验证（并入最终四车道合并跑） | ✓ | cartography/j61 结果；四车道合并验收跑 |
| 7 | j61 定向验证 **3 passed**（48.8s，含 32 轮压力）；j24 mock 编译+跳过验证通过；文件级 lifecycle 12/12 过；cartography **PASS**（3287 过/29 跳过/2 xfail，861.5s，无 golden 重生成）；perf 时间点 B 启动（修复后首次完整 perf 读数） | 三旅程加固全部闭环；WP3 完成 | ✓ | perf B 结果；冒烟 3 次；全档；a11y；j4/j92–j95 |
| 8 | perf B **PASS**（174 过/2 跳过，200.8s，load 2.22）；lifecycle 修复 5/5 连续通过（含 lakehouse 干扰对，18 tests/次）；冒烟第 1 次尝试遇端口碰撞（0 测试执行，无效读数）→ 改用 E2E_PORT=3321 隔离并行波后重启冒烟 | perf B exit 0；干扰对 5/5 | ✓ | 冒烟 1 结果；j70/j61 5×；j4/j92–j95；全档；a11y |
| 9 | 冒烟 1 **PASS**（53 过/2 跳过，4.0m）；j70/j61 5× 循环首轮端口互撞（0 测试执行），重跑串行+门控：j61 5 轮全过（含此前定向=6 次连续执行）、j70 4/5 过（run3 纯 server 启动失败）；frontend 车道 run2 **FAIL**：832/836 文件、7777 测试全过但 **4 个 vitest 未处理错误**（runner tail 截断无全文；ConfirmAction 消费面定向 35/35 干净→与本波改动无关，疑带载瞬态；ci-local --fast 全量日志将给决定性读数） | 冒烟1 exit0；j61/j70 5×日志在 /tmp/p2-*-run*.log | ✗（frontend run2） | j4/j92–95 定向中；全档；a11y；冒烟2/3；perf C；四车道合并；ci-local 定夺 |
| 10 | j4/j92/j93/j94/j95 单独 **全部通过**；**全档 PASS**（78 过/24 跳过，5.4m，带载窗口 load 9.4）；j70 十次连跑压力复现启动（归因首轮循环唯一一次真实失败） | 五旅程单独全绿；全档 exit 0 | ✓ | j70 10× 结果；冒烟2/3；a11y；perf C；四车道合并；ci-local |
| 11 | j70 十连跑 **10/10**（修复后累计 15 连过）；首轮循环那 1 次失败记为环境争用事件（日志失，此后 15 连过）；批次 1 启动：冒烟 2 + 四车道合并验收跑 | j70 15 连过；BASELINE §j-矩阵更新 | ✓ | 批次 1 结果；a11y；perf C；ci-local；review/PR |
| 12 | 冒烟 2 **PASS**（53/2，5.5m）；**四车道合并验收 PASS**（science/data/security/quality 全 ok，762.7s，load 19.35 带载窗）；a11y 两次失败=Next dev worktree 级单实例锁（非测试失败）；串行重跑 a11y **PASS**（5 过，15.6s）；冒烟 3 尝试 1 无效（j13 ENOENT=与 a11y 共享 artifacts 目录碰撞）→ 串行重跑 **PASS**（53/2，4.0m）；perf C **PASS**（174 过，206.2s，load 8.42）——三时间点分类：A 两失败=过期断言（修复后 B/C 全过），时过时败 0 项 | 冒烟 3×53/2 一致；a11y exit0；perf C exit0；四车道 PASS | ✓ | ci-local --fast（决定性 vitest 读数）；build；review；PR |
| 13 | ci-local 首跑 exit 127（ruff 不在 venv——环境级工具，主工作区 venv 有）；带主 venv PATH 重跑中；PNG 副作用已 `git checkout -- docs/assets/` 恢复 | 脚本自前置 worktree .venv；ruff 解析自主工作区 venv（既往波次同源） | ✓ | ci-local 结果 → build → review → 收尾链 |
| 14 | ci-local --fast 终局：debt ratchet 1 步红（master 既有，stash 逐字节证明；notification→P4、python_exec→P5 已合并面；基线文件属 P1 治理线不越界）→ 按脚本逐字环境串跑其余 9 步全绿（含 vitest test:ci **836/836 文件、7804 过、0 未处理错误**——run2 的 4 错误证实为带载瞬态）；build **PASS**（37.6s）；独立 review **ACCEPT**（P0/P1/P2 全零，P3×5）；采纳 P3-2/3/4 三条加固（j24 30s、j70 aria 复核、lifecycle isinstance），验证 j70 ✓ lifecycle 12/12 ✓ typecheck ✓；P3-1/5 记后续 | ci-local 9/10+归属；build exit0；review ACCEPT；加固验证全绿 | ✓ | 提交 → rebase → preflight → derived check → simulate_merge → push → PR |
| 15 | 收尾链完成：commit 2247601d0（18 文件 +614/-36）→ rebase（master 未前移）→ preflight **6 闸全 ok** → 派生 --check（uv 0.13.1 实跑：除 lockfile-freshness 外全 PASS，唯一漂移=master 既有 requirements.lock vs 重解析 190 包，未重生成已贴 PR body）→ simulate_merge 对 P3（唯一同波分支，任务书预估 2）**"ok": true** → 边界自检 18 文件零越界 + whitespace exit 0 → push → **PR #2502 创建（未合并，未读取任何 CI 状态）** | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2502 | ✓ | 完成（goal-loop 收官） |

## 结案注记
- 迭代轮数：15 轮（上限 45）。
- 验收清单 14 条逐条状态见 BASELINE.md 各矩阵与 PR body；唯一未达「字面全绿」的验收项为 ci-local --fast 的 debt ratchet 步（master 既有、stash 对照逐字节证明、P4/P5 已合并文件、基线文件属 P1 治理线），其余 9 步全绿并逐命令披露；该归属在 PR body「已知边界」与「ci-local 终局矩阵」两处如实披露。
- worktree 保留：/home/kevin/projects/webgis/wt-20261222-p2
