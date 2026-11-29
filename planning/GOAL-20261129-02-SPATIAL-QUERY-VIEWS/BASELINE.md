# BASELINE — 02 可复用空间查询、派生图层与数据探索 Harness（GOAL-20261129-02）

建立时间：2026-11-29T14:00Z（全部真实执行）

## 仓库基线

- clone：`/home/kevin/projects/webgis/.bare`（bare）+ 主 worktree `/home/kevin/projects/webgis/webgis-ai-agent`（用户在 `zcode/docs-showcase-wechat-20261129`，clean，未触碰）
- 本任务 worktree：`/home/kevin/projects/webgis/webgis-spatial-query-views-20261129T140039Z`
- 本任务分支：`zcode/goal-spatial-query-views-20261129-20261129T140039Z`
- **BASE_SHA = `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`**（= 任务书快照 origin/master，无漂移）
- `vendor/pi` gitlink = `fb0fe823539f6d04850f6e34748c01f01f212e1f`（= 任务书快照 Pi v1.7.0 pin，本线不改）
- 环境：repo `.venv`（Python 3.12，requirements.lock 冻结安装，uv venv + uv pip install -r requirements.lock，exit 0）

## PR 去重（gh 真实查询 2026-11-29）

- open PR = `[]`（空）。
- 最近合并：#2299 docs showcase、#2298 Pi v1.7.0 host（01 线）、#2297 view history（GOAL-20261128-04）、
  #2296 exact partition compute（GOAL-20261128-05）、#2295 cartographic acceptance（GOAL-20261128-03）。
- 与本线同词的历史 PR：#2169（G46 多图联合筛选+持久探索视图，已合并）、#2285（多源联动探索，已合并）、
  #2105（query truncation 修复）。详细去重裁决见 DEDUP_MATRIX.md。

## 本线已核实的现状证据（file:line，读取自 BASE_SHA 内容）

- `app/tools/layer_browse_tools.py:88-400`：webgis_layer_features_page / aggregate / feature_detail。
  where=typed 属性谓词 AST（JSON 字符串），bbox 粗滤 'w,s,e,n'，fields CSV 投影，cursor 分页，
  revision guard（v 参数 + 取数后双查），total_matching 仅在可证时精确。
- `app/services/feature_pages.py`：where AST 词表 `_LEAF_OPS = eq|ne|in|between|contains|startswith|gte|gt|lte|lt`
  + `and|or|not`（:297-299），约束 2048B/深度4/16 terms/64 values（:60-64）；
  bbox=包络粗滤（:607-621）；稳定 id 链 `_wfid` 链首（:79-81, :521-547）；
  派生 LRU 缓存 (ref, revision, spec)（:86-128）；TOTAL_EXACT_LIMIT=250_000。
  **无任何空间谓词（within/intersects/distance）——本线核心增量空间。**
- `app/services/mapspec_filter.py`：MapLibre filter 有界子集（all/any/!/==/!=/>/>=/</<=/in/has/match），
  未知节点整层拒绝；null 语义与 evaluate_where 逐算子对齐（:107-118）。
- `app/services/selection_handles.py`：服务端不透明选择集（scope 封闭词表 bbox/where/ids，
  绑定 (session, ref, content_revision)，TTL 600s，单会话 64 配额，物化上限 10k）。
- ADR 编号：docs/adr 最高 **0306，且 0306 已撞号 ×2**（0306-moving-object-trajectory-events.md、
  0306-project-package-exchange.md）。

## 基线测试（真实执行，2026-11-29T14:05Z，主 worktree .venv）

- `pytest tests/test_adr_numbering_contract.py` → **1 failed**（`test_adr_numbers_are_unique`：
  `{'0306': 2}` 撞号）、2 passed（95.17s）。
  根因：两条已合并并行线各自新增了 0306 号 ADR（5407386c4 project-exchange 与 moving-object 线）。
  → 共享跨线故障：本线新 ADR 用 **0309**（0307 已被 pi-v170 占用、0308 给撞号修复），并以最小根因修复解决撞号
  （重编号 project-exchange 0306→0308 + 更新引用），不关闭 guard、不 skip。已修复并验证（13 passed）。注意：初次编号审计在旧树执行漏掉 0307-pi-v170，被契约测试抓住——编号裁决必须以测试验证收尾。

## 基线补充（门禁执行中核实，均与 master 同态对账，非本线引入）

- 前端 vitest 全仓：master 基线 **51 failed**（13 文件）；本线分支
  52 failed/12 文件 —— 逐文件对账差异仅为 master 侧两个
  generated-files 测试（主 worktree node_modules 不全所致），本线零新增失败。
- `tests/unit/gis_tool_conformance/test_live_registry_audit.py` 两项
  （no_structural_fail / completeness_ratchet）+ `test_e2e_raster_ndvi_scenario`
  —— master 与本线同红（capability 14 dangling 遗留）。
- `tests/unit/test_tool_meta_contract.py` 两项 extension 契约 —— master 同红。
- master 主 worktree 前端 typecheck 另有 mdast-util 缺失（该 worktree
  安装不完整；本 worktree 全量安装无此错误）。

- `tests/test_deploy_migration_wiring.py::test_migrated_schema_matches_models`
  —— master 同红（lifecycle_policies 模型索引漂移，遗留）；本线
  spatial_query_views 表在漂移清单中**无条目**（模型↔迁移一致）。

## 环境与资源

- 编译/测试资源上限：-j4（默认 -j2）；pytest 单进程或 `-p no:randomly` 顺序跑；
  OMP/OPENBLAS/MKL_NUM_THREADS=1。前端 vitest 1-2 workers，Playwright 1 worker。
- 无共享可写 DB/Redis：测试一律走仓内 fixture（SQLite/内存 store）。
