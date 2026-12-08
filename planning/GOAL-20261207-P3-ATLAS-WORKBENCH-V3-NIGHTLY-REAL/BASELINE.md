# BASELINE — GOAL-20261207-P3 图集出版工作台 v3

基线：`origin/master @ 4a73b6787`（2026-12-07，#2378 合并点；开局 `git fetch` 实测与任务书快照**无漂移**）。
Worktree：`../wt-20261207-p3`，分支 `zcode/p3-atlas-workbench-v3-nightly-real-20261207-4a73b678`。

## 开局三读（2026-12-07 实测）

1. **最新 master**：`4a73b6787`（#2378 pnpm-lock overrides hotfix），前移检查与任务书一致。
2. **open PR / issues**：0 / 0（P1–P5 并行波次尚未开 PR，无文件占用冲突）。
3. **相关文档**：ADR-0330（v2 全量决策）、BASELINE.md（v2 修复单：j30/j7 缺键清单、j1/g48 分诊、j61 隔离建议）、atlas_batch 11 文件、atlas_jobs.py 665 行、quality-e2e.yml、registry.ts 已读/在读。

## 环境实测

- **docker：不可用**（`docker: command not found`；redis-server/postgres 服务端均无）→ WP6 real 车道走任务书授权的回退口径：**修复单逐项证据 + mock 车道同路径通过**，如实披露。
- **psql 客户端在、服务端无**：不可绕道本地原生栈。
- venv：复用主仓 `.venv`（pyproj 3.8 / shapely / weasyprint / pypdf 可用）。
- 内存 64GB（可用 ~47GB）、16 核（并行度仍按任务书 ≤2）。

## 改动前读数（验收对照基线）

- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q`：**147 passed**（53.7s）。
- QA 门现状：6 门（完整性/页数/分类一致/范围在场/`index_page_present`/`sheet_grid_complete`）。
- `_ALLOWED_POLICY_KEYS` = `{driver, layerId, categoryProperty, featuresPerPage, pageBudget, includeCover, includeIndex, atlasTitle, grid_sheeting, grid_edits, corridor_sheeting}`。
- ADR 编号：最大 0332（0331 workflow schedules、0332 Pi strict closure）→ 本目标用 **0333**（空闲确认）。
- `corridor_sheeting.py` 现口径：`rows` Field(ge=1, le=1) 恒 1；宽度超横向幅面 → typed 拒绝 `corridor_width_exceeds_page`（WP2 取代点）。
- 索引图渲染：`render_grid_index_svg`（网格示意 + 灰显禁用格），无图例/比例尺/指北针/清单表（WP5 增强点）。
- nightly 失败（run 47639661195，e99fd986）：real j1 22.3s 超时、g48 46.6s 失败（修复单在 v2 BASELINE.md）。

## WP 与落点对照（实施地图）

| WP | 后端落点 | 前端落点 | 测试落点 |
|---|---|---|---|
| 1 多边形范围 | `grid_sheeting.py`（polygon 参数 + 裁剪 + 2 拒绝码 + `grid_cells_clipped`）、`atlas_jobs.py`（preview/submit 放行） | 绘制工具（零依赖 MapLibre click） | `test_grid_sheeting.py` +≥6 |
| 2 走廊多排带 | `corridor_sheeting.py`（多排 + S-<row>-<seq> + 排间邻接）、`page_compiler.py`（排 r/n 标注） | — | `test_corridor_sheeting.py` +≥5 |
| 3 标注覆写 | `AtlasPolicy.label_overrides` + planner 应用 + QA 第 7 门 `label_overrides_consistent` | 结果面板逐幅编辑 | +≥5 |
| 4 出版预检 | 新 `preflight.py` + REST `/atlas/jobs/preflight` + QA 第 8 门 `preflight_passed` | 预检面板 | +≥6 |
| 5 索引图增强 | `index_map.py`/`page_compiler.py`（图例/比例尺/指北针/清单表） | — | +≥3 |
| 6 real 旅程 | 修复单取证（无 docker → mock 同路径口径） | j1/g48 旅程 | nightly 车道 |
| 7 隔离+缺键 | `quality-e2e.yml`（j61 隔离） | `messages.ts` + chat 最小修复 + messages JSON 补键 | key-completeness |
| 8 前端质量 | — | 主题变量/i18n 拼接清零/深层 a11y 全 tab | test:a11y |
| 9 旅程 | — | j66/j67 + registry +2 行 | Playwright |
| 10 文档 | ADR-0333 | 用户指南 | 词表 |

## 契约与边界备忘

- 新契约字段全部加性：`polygon`（grid_sheeting 块）、`label_overrides`（atlas 策略块）、preflight 端点与响应、index_map_source 加性键、grid_summary 多排带字段。
- 禁改面照任务书：`frontend/package.json`/`pnpm-lock.yaml`/`eslint.config.mjs`/`playwright.config.ts`/`production.yml`/`CHANGELOG.md`/workflow_runtime/**/components/workflow/**/Pi 文件。
- 契约快照重生成：`API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py --no-cov -q`。

## WP6 nightly real 旅程修复 — 取证与落地（2026-12-08）

### 执行机约束（如实披露）

- **docker 不可用**（redis/postgis 服务端均无、无 docker CLI）→ real 车道
  compose 栈无法本地起。按任务书授权回退口径：**修复单逐项证据 + mock
  车道同路径通过**。

### 取证纠错（对 v2 BASELINE 修复单的两点修正）

1. **失败 HEAD 误记**：v2 BASELINE 记「失败 commit e99fd986」——静态取证
   实测 nightly 触发时刻 master HEAD = **c8b93d7b4**（#2364 合并点；
   e99fd986 在时间线上仅停留 24s，cron 不可能落进去）。正确的两态 A/B
   对 = `fdb208fb4`（上一个绿 nightly）vs `c8b93d7b4`。
2. **`--project=journeys` 有效**：分诊曾报 playwright.config.ts 无 named
   projects —— 实测 config:51-57 定义了 `journeys` project（testMatch
   `**/*.journey.ts`）。`--project=journeys` 与 j61 隔离的 CLI grep 均有效。

### 嫌疑裁决（静态证据）

- **#2363 strict-tools**：`PI_PROVIDER_STRICT_TOOLS` 在 nightly real env
  **未设 = 缺省关**（strict_compat.py:84-106），改动惰性 → 排除。
- **#2364 记账**：改动全在 chat 回合路径（resp 后 fire-and-forget）；
  j1 失败点在 sendChat 之前的 upload 腿 → 物理不相交 → 排除。
- **georeferencing COG 队列**：execute 走进程内 runner
  （`submit_async_job`，非 celery），#2363/2364 未触碰 georeferencing →
  排除。
- **结论：环境型**（冷 runner 的 geopandas/GDAL 冷 import + 单 uvicorn/
  SQLite/默认线程池上的全量旅程并发）。j1 22.3s ≈ 上传腿 2×15s 内超；
  g48 46.6s ≈ 前奏 1.6s + 45s 空烧。

### 落地（两态口径阈值，显式常量 + 环境依据注释；非 retries 掩盖）

- `j1-upload-analyze-export.journey.ts`：`UPLOAD_DONE_TIMEOUT_MS`
  （mock 15s / real 45s）用于两处上传腿断言；real 变体
  `test.setTimeout(150_000)`。
- `g48-georeferencing.journey.ts`：`COG_JOB_TIMEOUT_MS`（real 90s /
  mock 45s）；超时失败消息自带 `georef-job-status` 当前文本 ——
  「快速终态失败 vs 真超时」报告内可分辨（组件禁改面零触碰）。

### mock 车道同路径证据（本地实测 2026-12-08）

- `E2E_MODE=mock pnpm exec playwright test j1-upload-analyze-export.journey.ts
  --project=journeys --workers=1` → **1 passed / 1 skipped**（12.8s）——
  上传→分析→制图→导出同 UI 路径绿。
- g48 real-only 无 mock 双胞胎（旅程 `test.skip(MODE !== 'real')`）→
  后端回归网：`pytest -k georeferencing` → unit/cartography 面
  **60 passed**；`tests/integration/test_georeferencing_api.py` 3 failed
  （401 UNAUTHORIZED，**master 基线 stash 复跑同红**；该文件归 P2 分片
  残余测试域，本目标不改）。
- 两态 A/B（fdb208fb4 vs c8b93d7b4 各 dispatch 一轮 quality-e2e）需线上
  CI 权限，本环境不执行（任务书禁等线上 CI）；阈值口径 + 静态取证即
  本目标的落地证据，PR body 如实披露。
