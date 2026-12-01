# TESTS — 真实命令、退出码、数量

> 全部在本 worktree 执行。BASE 列 = 未改动 `bdda4a03c` 同环境同命令。既有失败的归因一律以 clean BASE 同命令对照（见 §3）。

## 1. 后端

| 套件 | 命令 | BASE | HEAD |
|---|---|---|---|
| （待填） | | | |

## 2. 前端

| 套件 | 命令 | BASE | HEAD |
|---|---|---|---|
| vitest comparison/frames | `node node_modules/vitest/vitest.mjs run components/map/comparison lib/map/comparison-export-registry.test.ts components/sidebar/layers-tab.compare.test.tsx lib/store/slices/workbenchSlice.test.ts components/map/frames lib/cartography/frame-sync --maxWorkers=1` | exit 0；10 files / 93 passed | |
| typecheck | `node node_modules/typescript/bin/tsc --noEmit && node node_modules/typescript/bin/tsc -p tsconfig.test.json --noEmit` | exit 2；2 个唯一错误（j28:26/31/32） | exit 2；归一化错误集合与 BASE 完全一致 |
| eslint（改动文件） | `node node_modules/eslint/bin/eslint.js <changed frontend files> --max-warnings 0` | — | exit 0 |
| ci-local --fast | `bash scripts/ci-local.sh --fast` | exit 1（repo-wide Ruff 25 既有错误） | exit 1（Ruff 25 错误归一化与 BASE 完全一致；后续门禁单独运行） |
| mypy | `python -m mypy` | — | exit 0；38 source files |
| debt ratchet | `python scripts/debt_ratchet.py check` | exit 1（既有 god_modules） | exit 1（同 BASE） |
| dependency bounds | `python scripts/check_dependency_bounds.py` | exit 1（5 既有击穿/漂移） | exit 1（同 BASE） |
| repo ESLint | `node node_modules/eslint/bin/eslint.js . --max-warnings 0` | exit 1（rasterize.test.ts:45 no-this-alias） | exit 1（同 BASE） |
| contract tier | ci-local 精选 8 文件 | 7 failed / 90 passed / 1 skipped | 7 failed / 90 passed / 1 skipped；FAILED 名单完全一致 |
| import boundaries | `python scripts/check_import_boundaries.py` | exit 1（print_layout_schema 既有违规） | exit 1（同 BASE） |
| skills lock | `python scripts/verify_skills_lock.py` | exit 1（既有 skill 清单漂移） | exit 1（同 BASE） |
| source registry | `python scripts/check_source_registry.py` | — | exit 0 |

## 3. 既有失败 triage（clean BASE worktree 同命令对照）

- clean BASE worktree：`.scratch-goal-contextual-map-comparison-20261201T155904Z/base-worktree` @ `bdda4a03c`。
- `test_map_command_manifest.py::test_every_backend_command_literal_is_in_manifest`：BASE 与 HEAD 同样唯一失败 `{'steer': app/api/routes/pi_interactions.py}`（既有扫描器把 Pi steer 字段当 map command）；零新增。
- `scripts/generate_endpoint_scope_matrix.py --check`：BASE 与 HEAD 同样因 `GET /api/v1/files/sessions/{session_id}` 无 DOMAIN_RULES 退出 1；零新增。
- 双 tsconfig：BASE 与 HEAD 归一化错误集合完全一致（j28 的 `mapspec` / `_cartographic_mutation_revision`，2 个唯一错误、3 行）。
- repo-wide Ruff：BASE 25 / HEAD 25，归一化 `(file,line,col,message)` 集合完全一致；本线改动文件 Ruff 全绿。

## 4. 真实 / 模拟分类

| 层 | 分类 | 说明 |
|---|---|---|
| 后端单测（场景/可比性/权限） | 真实服务 + 合成 fixture | 真实 store/engine，零外部服务 |
| 后端目标回归 | pytest | 220 passed / 1 既有失败（manifest steer，BASE 同失败） |
| 前端目标回归 | Vitest | 18 files / 232 passed（左窗格接入前）；左窗格追加后 14 files / 195 passed |
| Pi 真链 | 真实 vendor RPC + 受控 provider stub | 1 passed，34.15s；656 工具 surface、CAS 拒绝、父 MapSpec 零突变 |
| Playwright J61 | 真实浏览器 + mock API | 3 passed，38.0s；32 cycles，attached listeners 687→687 |
| Pi 旅程 | 真实 vendor RPC + 真实 dispatcher + **受控 provider stub** | 非 live 外部模型；非全 mock |
| Playwright 旅程 | 真实浏览器 + mock API（mock 档） | 明确标注 mock 档 |
| 性能 | 真实浏览器 / 真实 Node 进程测量 | 不以 jsdom 代替 |
