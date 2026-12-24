# PLAN — P2 本地车道与旅程全档实测（2026-12-22）

基线：origin/master `5b4e8b45b`（已核对，与目标一致）。worktree：`../wt-20261222-p2`。

## 顺序与节流预算（全量预算一次性分配，不超支）
1. **WP1 取证**（先行，已基本完成）：车道命令、注册表 73/47、依赖探测 → BASELINE.md。
2. **frontend 车道第 1 次**（quality_runner；与 venv 安装并行，负载≈18-22 带载窗口）——先跑是为了尽早暴露面、给 WP6/WP7 留修复时间。
3. **WP2**：venv 就绪后 `python scripts/quality_runner.py science,data,security,quality`（四车道一条命令，runner 报告为准）。
4. **WP3**：`python scripts/quality_runner.py cartography`；失败三分法（产品回归/环境字体/golden 过期）。
5. **WP4**：perf 第 1 次（时间点 A，记录 loadavg）；第 2、3 次穿插在后续阶段（时间点 B/C），每次记录 `uptime` 读数区分窗口。
6. **WP7 加固**（在 WP5 的第 2/3 次前端读数之前做，让后续读数反映修复后状态）：
   - j24/j61/j70 三旅程 `waitForTimeout` → 确定性信号（按 subagent 逐条方案）；
   - 旅程单独跑验证（定向，不计入冒烟/全档预算）；
   - 前端单元测试真实固定延时 → 假定时器/确定性等待（只动失败过或与旅程相关的面；76 处存量中与本次失败无关的记录不动，避免大规模无证据翻动）；
   - 新增守卫测试（棘轮基线入库：e2e waitForTimeout=0 + 单测固定延时 ≤ 基线数）。
   - 修复的负载敏感测试连续 5 次通过（定向重跑）。
7. **WP5**：冒烟 3 次（第 1 次在加固后；若失败修复后补读数仍受 3 次帽约束——冒烟帽=3 次含修复验证，故第 1 次尽量在加固完成后跑）→ 全档 1 次 → j61 1 次 → j4/j92–j95 单独各 1 → a11y 1 次 → frontend 车道第 2 次（runner）。
8. **WP6**：失败清偿随各步骤即时做；归属记录进 BASELINE.md。
9. **WP8**：BASELINE.md 汇总、README「旅程车道」12-22 口径（只动该节；「CI 队列分诊」之前各节除旅程车道外不动）。
10. **收尾**：`bash scripts/ci-local.sh --fast`（=frontend 第 3 次；含 ruff/mypy/eslint/契约层）→ 若改了产品代码跑一次 `pnpm run build` → 独立 review（subagent）→ rebase → preflight → `refresh_derived_artifacts.py --check`（只记录）→ simulate_merge 对两个同波分支 → push → PR（不合并）。

## 风险与对策
- **同机 5 波并行，负载 18-22**：每次全量读数记录 loadavg；负载敏感失败先隔离重跑再归因；「干净窗口 vs 带载窗口」写进 BASELINE。
- **vitest 全量帽 3 次**：修复尽量定向验证；第 3 次（ci-local --fast）只安排在收尾。
- **playwright 全档帽 1 次**：全档前先确认冒烟 3 次全过 + 各定向旅程过，避免烧掉唯一全档。
- **j96 / registry.ts / P1/P3/P4/P5 文件禁改**：修复只动本波占用面（journeys 除 j96 与 registry、e2e helpers 除 registry、非占用面的前端单测）。
- **golden**：只有像素差异+归因证据才重生成，贴前后样本。
- **mock 冒烟端口冲突**：CI=1 时 webServer 不复用已有 server，各 Playwright 运行严格串行。
