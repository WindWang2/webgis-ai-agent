# TESTS — 真实命令、退出码、数量

> 全部在本 worktree 执行。BASE 列 = 未改动 `bdda4a03c` 同环境同命令。既有失败的归因一律以 clean BASE 同命令对照（见 §3）。

## 1. 后端

| 套件 | 命令 | BASE | HEAD |
|---|---|---|---|
| map-comparison 目标 | `python -m pytest tests/unit/map_comparison tests/unit/test_map_comparison_routes.py tests/unit/test_map_comparison_scene_routes.py -q --no-cov` | — | exit 0；110 passed |
| broad 相关回归 | `python -m pytest tests/unit/map_comparison tests/unit/test_map_comparison_routes.py tests/unit/test_map_comparison_scene_routes.py tests/unit/scenario_harness tests/unit/tools tests/test_gis_situation_contract.py tests/test_gis_situation_compile_diff.py tests/test_gis_situation_projection_queries.py tests/unit/test_view_history_situation.py tests/unit/test_view_history_tools.py tests/integration/test_pi_map_comparison_journey.py -q --no-cov -n 4 --dist loadfile` | 两项同失败（单读 6 vs 2；layer_ids 125 vs 100） | exit 1；365 passed / 2 BASE-failed |
| Pi 真链 | `python -m pytest tests/integration/test_pi_map_comparison_journey.py -q --no-cov` | — | exit 0；1 passed（29.21s） |
| schema drift | `python -m pytest tests/test_gis_situation_contract.py::test_contract_schema_dump_has_no_drift -q --no-cov` | — | exit 0；1 passed（再生成 schema 后） |

## 2. 前端

| 套件 | 命令 | BASE | HEAD |
|---|---|---|---|
| vitest comparison/frames | `node node_modules/vitest/vitest.mjs run components/map/comparison lib/map/comparison-export-registry.test.ts components/sidebar/layers-tab.compare.test.tsx lib/store/slices/workbenchSlice.test.ts components/map/frames lib/cartography/frame-sync --maxWorkers=1` | exit 0；10 files / 93 passed | 目标扩展后 15 files / 221 passed；MapPanel 15 passed |
| vitest 全量 | `node node_modules/vitest/vitest.mjs run --maxWorkers=4` | 同 13 个失败文件复现 38 failed | exit 1；6855 passed / 40 failed / 1 expected fail；其中 2 个新暴露失败已修复并单测 11 passed，余 38 与 clean BASE 同测试失败 |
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
- `test_gis_situation_compile_diff.py`：clean BASE 同命令两项失败（map_state reads 6≠2；layer_ids 125>100）；HEAD 同两项、同数值。schema drift 由本线再生成后通过。
- vitest 全量：HEAD 40 failed；clean BASE 运行同 13 个失败文件得 38 failed。HEAD 独有的 2 项（MapPanel mock 缺 comparison、chart-state 镜像缺 `anchored>docked`）已修复并 11 passed；其余 38 项在 BASE 同测试失败。

## 4. 真实 / 模拟分类

| 层 | 分类 | 说明 |
|---|---|---|
| 后端单测（场景/可比性/权限） | 真实服务 + 合成 fixture | 真实 store/engine，零外部服务 |
| 后端目标回归 | pytest | 110 passed；broad 相关回归 365 passed / 2 clean-BASE-failed |
| 前端目标回归 | Vitest | 15 files / 221 passed；MapPanel 会话/竞态 15 passed |
| Pi 真链 | 真实 vendor RPC + 受控 provider stub | 1 passed，29.21s；真实工具 surface、CAS、父 MapSpec 零突变 |
| Playwright J61 | 真实浏览器 + mock API | 3 passed（33.3s）；32 cycles，attached listeners 687→687，0 lost contexts；open P50/P95 158.61/174.41ms，close 68.85/290.76ms |
| Pi 旅程 | 真实 vendor RPC + 真实 dispatcher + **受控 provider stub** | 非 live 外部模型；非全 mock |
| Playwright 旅程 | 真实浏览器 + mock API（mock 档） | 明确标注 mock 档 |
| 性能 | 真实浏览器 / 真实 Node 进程测量 | 不以 jsdom 代替 |
