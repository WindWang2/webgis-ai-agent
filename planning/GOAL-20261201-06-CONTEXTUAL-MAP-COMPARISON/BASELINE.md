# BASELINE — GOAL-20261201-06 情境化多地图对比、跨视图联动与人机协同分析 Harness

> 执行时实测（2026-12-01/02，本机 Git Bash + Windows）。任务书快照仅作线索，以下全部为实时核实值。

## 1. 仓库与基线

| 项 | 值 |
|---|---|
| remote | `origin https://github.com/WindWang2/webgis-ai-agent.git`（目标 WindWang2/webgis-ai-agent ✔） |
| BASE `origin/master` | `bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`（2026-12-01T14:47:55+08:00，"Merge pull request #2315"） |
| 远端默认分支 | `refs/remotes/origin/HEAD -> refs/remotes/origin/master`（无变化） |
| branch | `zcode/goal-contextual-map-comparison-20261201-20261201T155904Z` |
| worktree | `C:/Users/wangj.KEVIN/projects/webgis-worktrees/goal-contextual-map-comparison-20261201T155904Z`（sibling；主检出 357 个本地改动未被触碰） |
| Pi pin | `git ls-tree origin/master vendor/pi` → `160000 commit fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0 stable，协议 floor v1.5.1；本线不改 pin/vendor） |
| `.gitmodules` | 仅 `vendor/pi` → `https://github.com/earendil-works/pi.git` |
| 主检出状态 | `git status --short` 357 行（他人/用户在途改动，本线零触碰） |

## 2. PR / 分支排重（`gh` 已认证 WindWang2）

- open：仅 **#2314**（draft，`03｜专业 GIS 属性表、字段操作与空间联动 Harness`，head `22fd6780e`，0 reviews / 0 review comments）。其 55 个文件全部回避（清单见 `OWNERSHIP.md` §4）。
- merged 最近 40：#2315 纸面直接编辑（04 线）、#2313 Pi 能力代际（01 线）、#2312 参数化批次（05 线）、#2311 生成文件（02 线）、#2305–#2310 dependabot、#2304 raster cube、#2303 空间查询视图、#2302 制图验收、#2301 Pi 续作、#2300 时变网络、#2298 Pi v1.7.0 host、#2297 视图历史、#2296 精确分区、#2295 制图验收 …
- 远端分支（fetch 时）：无 `*20261201*` 的其他五条开发线分支（尚未推送）；提交前会再次 `git fetch --prune` 复核。
- issues：未作为 backlog 使用；本线不关闭/不修改任何 issue 或他人 PR。

## 3. 仓库约定（实读）

- `CLAUDE.md`：skill 路由为建议；**Never wait for CI**（不等线上 CI、不设 watcher）。
- 无根级 `AGENTS.md`；`PROJECT.md` 是 UI/UX overhaul 期文档（前端栈 Next 16 + React 19 + MapLibre）；`CONTEXT.md` 720 行领域上下文。
- 被跟踪的 `.goal-loop-ledger.md` 是跨目标「总账」（只增不改；目标级明细在 planning 目录；完结补一行 `完结 | …`）。
- 门禁：`scripts/ci-local.sh --fast`（ruff / mypy allowlist / debt ratchet / dependency bounds / eslint / 双 tsconfig typecheck / vitest / 契约层 pytest / import boundaries / skills lock / source registry）；全量另有 next build、backend pytest、perf、cartography。`scripts/quality_gate_local.sh` 是制图质量 lane（golden/ratchet/trend），与本线改动面无直接关系。
- 生成物：`python -m app.contracts.map_commands`（地图命令清单 → `frontend/lib/map-commands/manifest.generated.ts`）、`python -m app.lib.gis.execution_catalog_docs`（execution catalog 文档，drift 测试锁定）、`scripts/gen_api_docs.py`、`scripts/generate_endpoint_scope_matrix.py`。
- ADR 编号：`docs/adr/` 现至 0313（`0313-batch-production-parent` 与 `0313-generated-files-delivery` 已重号）；本线取用前再查占用。E2E 旅程由 `playwright.config.ts` 的 `testMatch: '**/*.journey.ts'` 自动收集；`e2e/helpers/registry.ts` 在 #2314 的 diff 内（回避）。

## 4. 本机环境

- Python：复用主检出 `.venv/Scripts/python.exe`（3.13.9；pytest 9.1.1 / pydantic 2.13.5 / fastapi 0.141.1），只读使用、不安装；`pytest.ini` 的 `pythonpath = .` 使 `import app` 解析到本 worktree（已实测 `app.__file__`）。
- Node v24.14.0 / pnpm 12.3.4。前端依赖按 worktree 安装（`--no-frozen-lockfile --config.minimum-release-age=0 --prefer-offline`，1m36s；仅 `frontend/pnpm-lock.yaml` 被本地改写，提交前还原）。`pnpm exec` 会复核 release-age 策略 → 直接 `node node_modules/<bin>` 运行。
- 重任务错峰：`webgis-worktrees/.host-lock/hostlock.py exec heavy -- <cmd>`（exit 3 = 占用，退避重试）。`OMP/OPENBLAS/MKL_NUM_THREADS=1`；vitest `--maxWorkers=1`；pytest 串行。
- Playwright：`webServer` 以 `pnpm exec next dev` 启动在 Windows 上会 WinError 2 → 手动起 dev server（`reuseExistingServer`）。

## 5. 既有测试基线（未改动 BASE，同 worktree）

| 套件 | 命令 | 结果 |
|---|---|---|
| vitest comparison/frames | `node node_modules/vitest/vitest.mjs run components/map/comparison lib/map/comparison-export-registry.test.ts components/sidebar/layers-tab.compare.test.tsx lib/store/slices/workbenchSlice.test.ts components/map/frames lib/cartography/frame-sync --maxWorkers=1` | exit 0；**10 files / 93 tests passed**（231s，environment 129s 冷启动） |

（后续各套件的 BASE 结果追加于 `TESTS.md`。）

## 6. 既有 / 部分 / 缺失能力摘要（细节见 `COMPARISON_COVERAGE.md`）

- **已有（复用，不重做）**：swipe + 真 side-by-side 双图；pan/zoom 双向相机同步（`resolveSyncPair` 幂等 + `isSyncing` 防回环）；副图层族过滤（同一 committed MapSpec）；LegendStack 副图图例；活地图实例登记预算；swipe 导出合成；scenario_harness（候选隔离 / 基准 / staleness / 锁 / 采纳）；view_history（史代 / 命名锚点 / 数据版本 pin / checkpoint 探测）；selection-store / Interaction IR；多画幅 `FrameViewport` / `FrameCameraHub`；temporal 纯过滤编译器。
- **部分**：相机同步只有 pan/zoom 两维（bearing/pitch 捆绑在 pan）；导出合成不分 kind 且无来源/时间/可比性披露；`comparison-export-registry.ts` 注释称"仅 swipe"与实现不符。
- **缺失**：有身份的 pane binding（当前数据 / 时相 / 候选 / 历史锚点）；副图时间过滤（parity 缺陷）；独立时相窗格；副图点选/悬停与 pane-aware 选择归属；候选只读地图预览接口；pane 级可比性证据与指标；Agent 对比工具与 GISSituation 投影；命名比较现场的保存/恢复；候选视图的导出阻断。

## 7. 风险

1. 共享文件并发：`app/tools/__init__.py`、`app/tools/categories.py`、`app/lib/gis/capabilities/platform.py`、`app/contracts/map_commands.py`、`app/services/gis_situation/{contract,compiler}.py`、`app/main.py`、`frontend/lib/store/slices/workbenchSlice.ts`、`frontend/components/map/map-panel.tsx`、`frontend/components/map/frames/frame-viewport.tsx`、i18n、生成物 —— 全部 append/最小接线，提交前对比他线 diff。
2. ADR 编号 / journey id 与并行线撞号：取用前查远端分支。
3. 真浏览器与真实 Pi 旅程在本机的稳定性（记忆：Pi 旅程需 vendor 构建、`GIS_MANIFEST_STRICT=0`、合成 POI fixture）。
4. `map-panel.tsx` 2274 行、共享面大：本线对它的改动限制为「传参 / 一处只读挂钩」。
