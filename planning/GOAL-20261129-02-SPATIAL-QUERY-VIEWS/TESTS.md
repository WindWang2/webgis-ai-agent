# TESTS — GOAL-20261129-02（命令 / 结果 / 证据）

环境：task worktree `.venv`（requirements.lock + dev 工具链），OMP=1，
`-p no:cacheprovider --no-cov`；前端 pnpm（lockfile 冻结安装）。
ruff 版本对齐 CI pin（0.16.8；0.17 产生与本线无关的基线噪音）。

## 后端（全部真实执行，2026-11-29/30，最终态）

最终 PR 前回归（含 R1+R2+R3 评审修复与回归）：本线全家桶
`contract+execute+templates+adversarial+tools+route+service_journey+
r1_regressions+chengdu_journeys+adr+alembic+api_docs`
= **113 passed**（14.52s，OMP=1）。ruff：本线文件干净；`app/ tests/`
剩余 27 处报错与 master 逐条一致（12 处非 rs_cube/raster_tile 计数
两边相同 = 基线既有，零新增）。

| 命令 | 结果 | 时间 |
|---|---|---|
| `pytest tests/unit/test_spatial_query_views_contract.py tests/unit/test_spatial_query_views_execute.py` | **36 passed** | 5.97s |
| `pytest tests/integration/test_sqv_service_journey.py` | **14 passed** | 5.08s |
| `pytest tests/unit/test_spatial_query_view_tools.py` + conformance/annotations 套件 | **48 passed** | 8.01s |
| `pytest tests/unit/test_spatial_query_views_route.py` | **5 passed** | 5.00s |
| `pytest tests/unit/test_spatial_query_views_templates.py` | **8 passed** | 4.27s |
| `pytest tests/acceptance/gis_agent/test_sqv_chengdu_journeys.py`（J1/J2） | **4 passed** | 6.70s |
| `pytest tests/unit/test_spatial_query_views_adversarial.py`（J3 前半） | **9 passed** | — |
| `pytest tests/perf/test_sqv_scale.py -m perf`（J3 规模） | **2 passed** | 5.56s |
| `pytest tests/test_alembic_metadata.py`（迁移单头/领号/唯一性） | 通过（与旅程同跑 22 passed） | — |
| `pytest tests/test_adr_numbering_contract.py tests/unit/project_exchange/test_requirement_contract.py`（WP0 修复） | **13 passed** | 106.36s |
| `pytest tests/test_api_docs_drift.py`（路由面重生成后） | **3 passed** | 9.81s |
| `pytest tests/test_tool_meta_contract.py`（contract tier） | 33 passed / **2 failed（基线既有**：extension_example_names_exist、extension_routes_distribution；master 同红） | 20.16s |
| `pytest tests/integration/test_pi_spatial_query_views_journey.py`（`PI_JOURNEY_E2E=1`，vendor pin fb0fe8235 已构建） | **1 passed**（VERDICT fail=[]，SQV-J1+SQV-J2 全断言绿；模型=stub sqv-a 记录在案） | 25.23s |
| `scripts/check_tool_capability_conformance.py` | 本线 9 工具无新增 fail（master 基线 14 fail = #2298 已披露遗留，未触碰） | — |
| `scripts/alloc_migration.py --check` | OK: 101 迁移通过领号/唯一性/单头 | — |

### 性能实测（单样本，同机 OMP=1，非统计结论）

- 100k 要素：count 0.056s（手算 oracle 400）；repeat 0.056s；
  分页 12 页 0.079s 不漏不重；物化收集 0.074s；RSS 428MB（进程峰值，含导入）。

## 前端（真实执行）

| 命令 | 结果 |
|---|---|
| `pnpm exec vitest run components/query-views/ --project functional` | **5 passed** |
| `pnpm run typecheck` | 本线文件干净（基线既有 outbox.test.ts TS2339 + 主 worktree mdast-util 缺失均非本线） |
| `pnpm exec eslint components/query-views/ lib/api/query-views.ts lib/hooks/use-query-views-panel.ts --max-warnings 0` | clean |
| `pnpm exec playwright test j28-query-views`（mock smoke） | **1 passed**（8.0s） |

## 门禁边界（诚实记录）

- 未跑 `scripts/ci-local.sh` 全量 lane（后端全量 pytest 约 40min+ 且含既有
  基线红）；改动范围 + 关联套件 + contract tier + 迁移/文档/能力一致性
  门禁全绿（既有基线红单列）。
- PostGIS 实测：**blocked**（本机无 Postgres/PostGIS 服务容器）；本地
  确定性口径 + pyproj 独立测地 oracle 代替（±10% 判定余量远离投影误差）。
- 真实 provider LLM：not_run（stub 模型旅程按 journey 家族纪律执行并记录）。
