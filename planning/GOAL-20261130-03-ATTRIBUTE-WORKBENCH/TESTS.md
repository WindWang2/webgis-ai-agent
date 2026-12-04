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

## real 档（真实栈：uvicorn:8011 + SQLite + 内存会话 store（USE_REDIS=false）+ llm-stub:8767 + 生产构建前端:3318 + vendor Pi fb0fe823 已构建）

编排：`scripts/j53-real-stack.sh reset|status`（fresh DB → 后端 → create-admin → 健康检查；uvicorn 必须 cd worktree——会话 cwd 曾导致加载错仓库代码）。

### 已验证（真实栈证据）

1. **共享 P1 修复（真实复现 + 修复 + 回归红→绿）**：`ijson 3.x`（yajl2_c 后端）把浮点解析为 Decimal → 上传 register_ref 的 ingest lane `STORE_FAILED: Object of type Decimal is not JSON serializable` —— 任何含浮点坐标的真实 GeoJSON 上传全部踩中（pristine 316d8d159 即在；真实 curl 复现 `ref_registration_error`）。修复 `_load_geojson_features`（Decimal→float 归一）；`tests/test_upload_geojson_decimal_regression.py` 2 passed。修复后真实栈 curl 上传 200。
2. mock 档 j53 三旅程（真实浏览器 + 真实应用壳）：全部通过（3 passed / 9.4s）。

### 未验证 / 阻塞（如实披露）

- **real 档 j53 两条旅程（R1 手算 oracle 全链 / R2 对抗契约）未能本地跑绿**。阻塞链（均为环境/基础设施项，非属性表代码）：
  1. 本机无 redis/docker：USE_REDIS=false 内存 store 可用（已用）。
  2. GIS_MANIFEST_STRICT fatal（环境可选依赖缺失面）→ 应用文档化逃生阀 `GIS_MANIFEST_STRICT=0` 已用。
  3. **Pi 子进程在无 Redis/完整依赖面下不稳定**：mount turn `llm_rounds=0 / tool_calls=0`（stub 侧直接 curl 验证 tool_calls 返回正确 —— LLM 请求从未到达 stub，`/tmp/j53-llm-stub.log` 零调用记录）；同栈暖机 turn 亦未走 LLM。nightly real lane 有真实 Redis + 完整依赖面（生产 workflows provision），本线未复现其完整前提。
  4. 上传 UI 真实模式缺 session_id（既有行为，与 #2303 夜间旅程同样依赖后端会话预建立）—— 本线改走 API 播种（真实 /upload + register_ref）。
- 结论：real 档 R1/R2 的**旅程编排与网络契约断言已就位**（registry modes: mock+real；nightly real lane 有完整 provision 后即可执行），本地未验证项如实标注，不以 mock 冒充 real。

## 性能（WP6）

- vitest 100k 虚拟化窗口断言（attribute-table-panel.test.tsx）通过；
- 真浏览器（prod build）100k journey：DOM 行窗口 < 120、翻页累计 400、窄屏 390px 可用（j53 test 3 通过）；
- 后端分页预算：WINDOW_SCAN_BUDGET/TOTAL_EXACT_LIMIT 为既有权威（本线未放宽）。

## 已知基线失败（非本线）

1. `pnpm typecheck` 基线红（j28 3 + test-config 2）。本线修复 j28 3 个（解锁 build），test-config 2 个保留原样（他线文件，2=2 持平）。
2. `pnpm build` 基线红（由 1 的 j28 引起）——本线修复后 EXIT=0。
3. Redis/Celery 本机不可用 → health 警告为预期（无 Redis 的最小 real 栈；durable job 走 eager）。

## 性能（WP6 回填位）

- vitest 100k 虚拟化窗口断言（attribute-table-panel.test.tsx + v8 journey 100k test）通过；
- 真浏览器 100k journey：DOM 行窗口 < 120、翻页累计 400、窄屏 390px 可用。
