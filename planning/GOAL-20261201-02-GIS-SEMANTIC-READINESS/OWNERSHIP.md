# OWNERSHIP — 主权边界与共享文件白名单

## 本线主权（GOAL-20261201-02）

数据语义/量纲/预检/资格/修复回执与轻量数据就绪交互：
- 三级证据分级（metadata-only → bounded sampling → real-geometry/async）
- 量算一致性（geodesic/planar 选择披露、单位权威、foot 变体、量纲一贯）
- 统计分母/口径可比性裁决
- 修复 → 再验证闭环回执
- Agent typed readiness receipts（深化既有工具）
- 轻量就绪 UI 卡片（挂既有入口，不做属性表/字段编辑）

## 他人主权（本线只消费接口，不改实现）

| 领域 | 主权线/模块 | 本线行为 |
|---|---|---|
| 属性表、字段操作、空间联动 | PR #2314（GOAL-20261130-03） | **禁止改其文件**；跳转复用其入口 |
| 表格 UI | `frontend/components/table/`、`frontend/lib/attribute-table/`、`frontend/components/map/map-components/table-panel.tsx`、`frontend/lib/map-components/table-data.ts`、`paged-table-data.ts` | 禁改 |
| 上传路由/GeoJSON 守卫 | `app/api/routes/upload.py`、`app/services/data_ingest/geojson_guard.py`（#2314 也改） | 如需改先查 concurrent diff，最小接线 |
| 侧栏数据源 tab | `frontend/components/sidebar/data-sources-tab.tsx`（#2314 也改） | 最小 additive 或另选挂点 |
| 表格 i18n | `frontend/messages/*/table.json`、`dataDelivery.json` | 不动；新增键放新 namespace |
| 领域计算 | SpatialAnalyzer / geo_analysis 算法实现 | 只调用 + 包装证据，不改算法内核 |
| Pi host | vendor/pi、pi native surface | 只按既有工具协议消费 |
| MapSpec | lifecycle_engine / mapspec_source | 只读 + 既有 mutation 意图 |
| 制图 | cartography_* | 不动 |

## 共享接线白名单（最小 additive，先查 concurrent diff）

- `app/services/tool_dispatch_gates.py`（如需新 gate 挂点——优先复用既有 dataset_semantics dispatch_gate）
- 工具注册描述符（新增 tier-1 只读工具 via 既有 registry）
- `frontend/messages/*` 新 namespace 文件（新建，不改 table/dataDelivery）
- `docs/DATA_READINESS_CONTRACT.md`、`docs/dataset-readiness-diagnostic-matrix.md`（本线文档主权）
