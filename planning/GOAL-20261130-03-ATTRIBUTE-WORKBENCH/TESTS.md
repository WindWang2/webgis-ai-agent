# TESTS — GOAL-20261130-03-ATTRIBUTE-WORKBENCH

所有命令在本 worktree（BASE 316d8d159 + 分支提交）执行；时间为 2026-11-30/12-01 本地。

## 基线（PR 前留存）

| 命令 | 结果 |
|---|---|
| `pytest -q tests/unit/test_feature_pages.py tests/unit/test_spatial_query_views_route.py tests/data/test_field_compute_api_v1.py --no-cov` | 25 passed（11.4s，exit 0） |
| `pnpm vitest run components/table lib/selection/selection-store.test.tsx` | 34 passed |
| `pnpm typecheck` | **基线失败**：j28 journey 3 个 TS2339（pristine 316d8d159 复验）＋ tsconfig.test.json 2 个既有错误（frame-observation / outbox，pristine 复验 2=2） |
| `ruff check app/ tests/ scripts/ main.py manage.py`（同版本二进制） | 25 errors（基线 25 = 分支 25，零新增；版本差异下数量一致） |

## 本线新增/修改后的门禁（当前分支证据）

| 套件 | 命令 | 结果 |
|---|---|---|
| 前端全量（本线相关） | `pnpm vitest run components/table lib/attribute-table lib/map-components lib/selection lib/i18n test/i18n tests/e2e-lanes` | 全绿（含 attribute-table 33、panel V8 11+编辑 5+详情 4、paged/table-panel 回归、key-completeness、registry 一致性 37） |
| 主 tsc | `npx tsc --noEmit` | **0 errors**（j28 基线红已修：最小类型安全投影修复，运行时行为不变，见 commit） |
| test tsc | `npx tsc --noEmit -p tsconfig.test.json` | 2 errors = 基线既有（他线文件 frame-observation/outbox），零新增 |
| eslint（本线文件） | `pnpm exec eslint <本线文件清单>` | 0 errors 0 warnings |
| ruff | 同基线命令 | 25=25 零新增 |
| 生产构建 | `NEXT_PUBLIC_API_URL=… pnpm build` | **EXIT=0**（j28 修复解锁；基线 build 红） |
| e2e mock | `E2E_PORT=3318 pnpm exec playwright test -g "journey-53"` | **3 passed**（9.4s；分页+typed 下推+handle+保存视图 / 409 恢复 / 100k 虚拟化+翻页+窄屏） |
| 后端回归 | `pytest -q tests/unit/test_feature_pages.py tests/unit/test_spatial_query_views_route.py tests/data/test_field_compute_api_v1.py tests/unit/test_layer_browse_tools.py --no-cov` | 待终验轮（WP6）回填 |

## real 档（真实栈：uvicorn:8011 + SQLite（独立端口，避开他线 8001）+ llm-stub:8767 + 生产构建前端:3318 + vendor Pi fb0fe823）

运行方式（nightly 契约对齐）：fresh DB → 后端启动 → create-admin → llm-stub → `E2E_MODE=real pnpm exec playwright test -g "journey-53"`。
（证据行在 R1/R2 完成后回填；含手算 oracle 断言与对抗 409/400。）

## 已知基线失败（非本线）

1. `pnpm typecheck` 基线红（j28 3 + test-config 2）。本线修复 j28 3 个（解锁 build），test-config 2 个保留原样（他线文件，2=2 持平）。
2. `pnpm build` 基线红（由 1 的 j28 引起）——本线修复后 EXIT=0。
3. Redis/Celery 本机不可用 → health 警告为预期（无 Redis 的最小 real 栈；durable job 走 eager）。

## 性能（WP6 回填位）

- vitest 100k 虚拟化窗口断言（attribute-table-panel.test.tsx + v8 journey 100k test）通过；
- 真浏览器 100k journey：DOM 行窗口 < 120、翻页累计 400、窄屏 390px 可用。
