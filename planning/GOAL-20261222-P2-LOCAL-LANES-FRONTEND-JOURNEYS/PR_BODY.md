# PR: p2(quality): 其余七条本地车道与旅程全档首次实测 + 负载敏感测试加固（固定等待清零 + 守卫棘轮）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P2 波任务书（GOAL-20261222-P2-LOCAL-LANES-FRONTEND-JOURNEYS，建议模式 /goal-loop，45 轮上限）；P1 占 backend 车道与 runner 核心，本波只管 backend 之外的七条车道与旅程全档。
- Baseline：`origin/master @ 5b4e8b45b`（2026-12-22，Merge PR #2500；执行时实测头部一致，无漂移）。
- Dedup：同波 P1（runner backend 条目+运行器核心+README 分诊前各节+SHARD_RED_LIST+派生文件+CHANGELOG）、P3（storymap 面+j96+registry）、P4（通知投递面+迁移 0129）、P5（vendor pi/model_runtime 面）——本波 diff 与四者零交叠（见 planning/GOAL-20261222-P2-LOCAL-LANES-FRONTEND-JOURNEYS/DEDUP_MATRIX.md）。

## 根因与证据（Problem Evidence）

1. **七条非 backend 车道从未在集成后主干上完整实测过**（#2499/#2500 只跑过定向集）；本波首跑暴露：
   - perf 两处**过期断言**（确定性失败，非负载 flake）：① `tests/benchmarks/test_lakehouse_v6.py:111` 仍按「整行组返回 400」断言，而 45393a075 起 `scan_parquet_window` 是点级 `geometry intersects` 窗口语义（窗口内恰 101 点，产品行为正确）；② `tests/perf/test_harness_v6_perf_contracts.py:378` 假设 visible≤512，registry 扩容后 699 可见工具撞上产品文档化的 `_MAX_INDEXED_TOOLS=512` 截断设计（`app/services/chat/tool_semantic_retrieval.py:44`），三断言在 >512 时互斥不可能同真。
   - data 一处**测试隔离缺陷**：`tests/data/test_lifecycle_policy_v9.py::test_assess_prefetched_row_avoids_duplicate_object_selects` 的全局 SQL 计数被共享文件 sqlite 里其他数据面测试文件的残留登记对象污染（车道内 4=3+1 稳定复现、隔离 4.44s 必过）。
2. **e2e 固定等待 5 处存量**（j24/j70/j61），其中 j70 的 400ms 盲等是「时间基守卫无 DOM 信号」的既登记豁免——本次给 ConfirmAction 补了生产可见信号后彻底清零。
3. **负载敏感形态确认**（与 12-20 P5 波记录同构）：本波同机 5 prompt 并行，frontend 车道 run2 在带载窗口出现 4 个 vitest 未处理错误（832/836 文件、7777 测试全过但 exit 1；run1 在更高等_-18→25_ 载窗口反而干净）。

## 改动清单（Architecture & Files）

- **ConfirmAction 新增守卫 DOM 信号**（`frontend/components/shared/confirm-action.tsx`，非行为性）：arm 后 250ms 保护窗一过 `data-confirm-guard-passed` 翻 "true"（未 arm 恒 "true"），Date.now() 守卫逻辑保持不变；j70 旅程改为「arm 断言（aria-label 切确认文案）→ 守卫属性轮询 → confirm 点击」。
- **j61 静息窗确定性化**（`j61-map-comparison.journey.ts`）：新增 `expectSceneSyncsSettled`（sceneSyncs 计数跨 ≥3 次探测/间隔 500ms 不增长才算收敛）替代 600/800ms 盲等；32 轮压力后的拆卸窗改为 attached 监听回落到 baseline+2 的轮询。
- **j24 重试退避确定性化**（`j24-g44-field-contracts.journey.ts`）：5s 盲等改为「UI 转闲信号（发送按钮回可见）门控」的有界重试。
- **守卫棘轮收口**：`no-fixed-sleep-budget.json` 6 处/4 文件 → **0/0**（清理过期 j9 条目）；`no-fixed-sleep-budget.test.ts` 扩展第二条棘轮——单元测试真实固定延时（`setTimeout(fn, ms>0)`、假定时器文件豁免、0ms 冲刷不计）入库基线 **83 处/41 文件**（`unit-fixed-delay-budget.json`，与测试同逻辑扫描生成，只减不增）。
- **两个 perf 测试过期断言修复**（对齐产品文档化语义，注释含出处）；**lifecycle 计数按 kind 参数收敛**（守卫力不变、对跨文件残留免疫）。
- **README「旅程车道」**：「当前已知未运行项与边界」更新为 12-22 口径（registry 74 条=73 j 前缀+g48、固定 sleep 棘轮收口、负载敏感口径）。
- 新增：`frontend/test/quality/unit-fixed-delay-budget.json`、`planning/GOAL-20261222-P2-LOCAL-LANES-FRONTEND-JOURNEYS/**`
- 修改：上列 9 个文件 + `docs/quality/README.md`（单节）。

## 验证命令与输出摘要（Test Evidence）

- `python scripts/quality_runner.py frontend` → 第 1 次 **PASS**（vitest exit0 193.7s + typecheck exit0 70.8s，总 264.5s）；第 2 次 FAIL（4 个 vitest 未处理错误；测试本体 832/836 文件、7777 passed | 1 expected fail 全过；待收尾 ci-local --fast 决定性读数）。
- `python scripts/quality_runner.py science,data,security,quality` → **合并验收 PASS**（2026-12-23 01:05，762.7s，load 19.35 带载窗口）：science exit0（290.8s，3740 过/2 跳过）、**data exit0（219.3s）**、security exit0（24.3s）、quality exit0（228.3s）；首跑 data FAIL 的归因与修复见上。
- `python scripts/quality_runner.py cartography` → **PASS**（3287 过/29 跳过/2 xfailed，861.5s；librsvg 2.63.5/poppler 26.12.0/GDAL 3.13.4/CJK 81 字体探测输出见 BASELINE §3；golden digest 与像素探针全过，未触发生成）。
- `python scripts/quality_runner.py perf` ×3 时间点 → A（load 1.21 干净窗）2 失败/172 过 → 两失败均确定性复现并归因过期断言（修复后 2 passed）；B（load 2.22）**174 过/2 跳过 PASS**；C（load 8.42 带载窗）**174 过/2 跳过 PASS**；分类表：两失败项=三次全败类→归因过期断言→修复后两点全过；时过时败 **0 项**；预算线与阈值未动。
- 冒烟 ×3（E2E_PORT=3321，串行）→ **53 passed / 2 skipped ×3**（4.0m/5.5m/4.0m，全 exit 0；另有一次 3310 残留 server 碰撞与一次 artifacts 目录共享碰撞均为无效读数、如实记录于 BASELINE §冒烟）。
- 全档（--grep-invert journey-61，单 worker，4h 帽）→ **78 passed / 24 skipped**（5.4m，exit 0；24 跳过=real-only 腿 mock 档跳过）。
- j61 单跑 → **3 passed**（48.8s）；j61×5 串行 → **5/5**；j70×5+10× → 修复后 **15 次连续有效执行全过**（1 次 server 启动失败 0 用例执行；另有 1 次双循环争用窗口失败已如实记录）。
- j4 / j92 / j93 / j94 / j95 单独 → **全部通过**（13.5s/8.5s/6.9s/14.7s×3/9.2s）。
- `pnpm run test:a11y` → **5 passed**（15.6s，exit 0；前两次失败=Next dev worktree 单实例锁碰撞，非测试失败）。
- `bash scripts/ci-local.sh --fast` → **9/10 步绿**：ruff✓ mypy✓ dependency-bounds✓ eslint✓（--max-warnings 0 零问题）typecheck✓（tsc×2）vitest✓（**test:ci 836/836 文件、7804 passed | 1 expected fail、0 未处理错误**——frontend 车道 run2 的 4 个未处理错误在此读数下不复现=带载瞬态）契约层✓ import-boundaries✓ skills-lock✓；**debt ratchet 1 步红为 master 既有**：`git stash`（干净 master）同口径重跑失败输出逐字节一致，违规全在他波已合并文件（notification_delivery.py→P4；python_exec replay/run_compare/lease_renewer 测试→P5 12-19 python-workbench-v3，master log 345d3c4a）；本波 10 个触碰文件零出现在违规清单；基线文件属 gate-tail/P1 治理线（ed6e7907c 先例），本波不越界上调。
- `pnpm run build` → **Compiled successfully**（37.6s，exit 0；产品面改动过 ConfirmAction，收尾一次）。
- `rg -n "waitForTimeout\(" frontend/e2e` → **0 命中**（修复前 5 处）；守卫测试 2/2 过（e2e 0 基线 + 单测 83/41 基线）；守卫测试 8 路并行 stress 全净。
- 修复面连续通过验证：lifecycle 含干扰对 **5/5**；j61 6 次连续执行全过（含 32 轮压力）；ConfirmAction+recovery-actions 单测 20/20。
- 纪律：本地串行 + 并行度≤2；retries=0 全程未动；性能车道独占窗口；**未使用 CI，验收全部来自本地命令**。
- 关键 Oracle 验证连续两遍一致：data 失败两态（隔离过/车道挂）各 2 遍实测后修复、修复后全车道 1 遍过；perf 两失败隔离+车道各 1 遍同结果、修复后 B/C 两点过；冒烟三读数 53/2 一致；frontend 车道 run1 与 run3（vitest）两次全绿。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（与实现者分离）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×5
- 逐条清偿：P3-2（j24 重试门控 15s→30s 对齐旧行为隐式上界）→ 已修 + j70 链路复跑；P3-3（j70 点击前补 aria-label 复核闭合 3s 自动还原二义窗口）→ 已修 + 单跑通过；P3-4（lifecycle 参数过滤加 isinstance 命名参数方言防御）→ 已修 + 文件 12/12；P3-1/P3-5（棘轮扫描覆盖面演进：AST 化、spec 命名面）→ 未清偿，理由=「少计」方向不破坏只减不增契约、当前零实存盲区，记后续守卫工具演进。
- 加固后验证：j70 1 passed（9.2s）、lifecycle 12/12（5.39s）、typecheck exit 0。
- 全文见 planning/GOAL-20261222-P2-LOCAL-LANES-FRONTEND-JOURNEYS/REVIEW.md。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：ConfirmAction 仅新增 data-* 属性与一次 250ms 定时器翻转（非行为性；既有双击守卫语义、aria 语义不变）；三个旅程是测试面；两 json 是棘轮基线（只减不增）；两个 perf 测试断言对齐现有产品行为；lifecycle 测试计数口径收敛。无 schema/API/DB 变化，无 flag。
- 回滚：整体 revert 即回到 12-22 状态；无数据/迁移牵连。

## 已知边界（诚实披露）

- real 档：执行机无 docker（`docker info` = command not found 实测）→ `not_run`，未以 mock 冒充。
- j24 real 腿、j86 按需定向旅程：同口径 not_run / smoke:false 不在快门（README 12-22 节已写明）。
- frontend 车道 run2 的 4 个 vitest 未处理错误：测试本体全过、错误全文被 runner tail 截断；同机并行波带载窗口出现、run1 更高载反而干净；{{CI_LOCAL_FOLLOWUP}}
- 单元测试 83 处真实固定延时存量：本波锁基线不全量翻动（无失败证据的大规模翻动风险>收益，DECISIONS D4）；守卫棘轮保证只减不增。
- j62 冒烟旅程按设计重截 `docs/assets/adr-0324-*.png`（字节非确定）；本波未改工作流编辑器 UI → 提交前恢复，不入 diff（先例 ffe4faad3：仅产品面变化才重截入库）。

## Out of Scope

backend 车道条目与 runner 核心（P1）；storymap/j96/registry（P3）；通知投递面（P4）；vendor pi/model_runtime（P5）；单元测试 83 处存量的全量假定时器化（棘轮已锁，另行治理）；real 档落地（无 docker）。

## 派生文件漂移清单（refresh_derived_artifacts --check，未重生成）

- 命令：`.venv/bin/python scripts/refresh_derived_artifacts.py --check`（uv 0.13.1 = CI pin，装入 worktree venv 后实跑）。
- 结果：**除 lockfile-freshness 外全部 PASS**（api-docs、endpoint-scope-matrix×2、execution-catalog-docs、mypy-allowlist-ratchet、QUALITY_MANIFEST、CONTRACT_DRIFT_REPORT、QUALITY_REPORT、四个 certifications、frontend-behavior.json、generated-artifacts.json staleness、RELEASE_READINESS）。
- 唯一漂移：**lockfile-freshness** —— `requirements.lock` 与 uv 0.13.1 全量重解析（`Resolved 190 packages`，写 `/tmp/requirements.lock.fresh`）不一致，差异起于 `typing-inspection==0.4.5` 段（via fastapi/pydantic/pydantic-settings）。**本波 diff 零触碰 requirements.txt / requirements.lock / pnpm-lock.yaml**，漂移为 master（5b4e8b45b）既有状态；按本波纪律未重生成派生文件，归属收尾/派生治理线（P1 面）处理。

## 同波合并模拟（simulate_merge）

- `python scripts/simulate_merge.py --branches zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45,origin/zcode/p3-storymap-tour-editor-20261222-5b4e8b45 --stdout` → **"ok": true**（migration_same_file / migration_sequence_collision / migration_forked_down / registry_id_collision / algorithm_id_collision 等全轴 clear；not_checked 的 semantic_api_breaking / runtime_behavior_conflicts 由合并后 integration lane 兜底）。
- 同波分支实况：任务书预估「恰两个」，执行时点远端同波开放分支=**1 个（P3）**，已对其模拟 OK；push 前已 `fetch --prune` 复核。
