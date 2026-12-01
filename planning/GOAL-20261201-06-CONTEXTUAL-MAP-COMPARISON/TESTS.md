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
| typecheck | `node node_modules/typescript/bin/tsc --noEmit && node node_modules/typescript/bin/tsc -p tsconfig.test.json --noEmit` | | |
| eslint | `node node_modules/eslint/bin/eslint.js . --max-warnings 0` | | |
| ci-local --fast | `bash scripts/ci-local.sh --fast` | | |

## 3. 既有失败 triage（clean BASE worktree 同命令对照）

（待填：FAILED/ERROR 名单 `comm` 对照结果）

## 4. 真实 / 模拟分类

| 层 | 分类 | 说明 |
|---|---|---|
| 后端单测（场景/可比性/权限） | 真实服务 + 合成 fixture | 真实 store/engine，零外部服务 |
| Pi 旅程 | 真实 vendor RPC + 真实 dispatcher + **受控 provider stub** | 非 live 外部模型；非全 mock |
| Playwright 旅程 | 真实浏览器 + mock API（mock 档） | 明确标注 mock 档 |
| 性能 | 真实浏览器 / 真实 Node 进程测量 | 不以 jsdom 代替 |
