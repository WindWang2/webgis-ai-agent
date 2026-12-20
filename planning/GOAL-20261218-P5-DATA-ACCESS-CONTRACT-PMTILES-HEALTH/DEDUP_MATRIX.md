# DEDUP MATRIX — P5 vs 并行波次（2026-12-19）

基线 `fe917e044`；开放 PR：#2472(P1)、#2473(P4)、#2474(P6)。已合入：#2462(P4 issue sweep)、#2469/#2471(P3 trust-boundary/worldbank hotfix)。

| 本波文件 | P1 (#2472) | P2 | P3 | P4 (#2473) | P6 (#2474) | 结论 |
|---|---|---|---|---|---|---|
| `app/services/data_fabric/query/cursor_contract.py`（新增） | — | — | — | — | — | 无主，本波独占 |
| `app/services/data_fabric/manager.py` | — | — | — | — | — | 本波独占（P3 占 security.py/network.py，不相交） |
| `app/services/data_fabric/adapters/{local_file,geopackage,postgis,ogc_api,wfs,arcgis,stac,flatgeobuf,geoparquet,geojson_url,stats_api,wms_wmts,s3_storage_seam,pmtiles}_adapter.py` | — | — | — | — | — | 本波独占（WP2 显式赋值点）；P3 已合入部分不改 |
| `app/services/data_fabric/connection_manager.py`（generic demo 赋值） | — | — | — | — | — | 本波独占 |
| `app/schemas/data_fabric_schema.py` | — | — | — | — | — | 本波独占 |
| `app/api/routes/data_fabric.py`（/features 端点 + descriptor 透传） | — | — | — | — | — | 本波独占（P3 的 #2469/#2470 文件不含该文件——其占面是 security/network/worldbank） |
| `app/api/routes/public_source_status.py`（新增） | — | — | — | — | — | 无主 |
| `app/main.py`（include_router 1 行） | — | — | — | — | — | 本波最小接线 |
| `app/lib/public_api_cache.py`、`app/services/provider_health.py` | — | — | — | — | — | 本波独占（#2462 引入后无人动） |
| `tests/unit/test_data_fabric_cursor_invariant.py`、`test_query_result_default_governance.py`、`test_pmtiles_metadata.py`、`test_public_source_status.py`（新增） | — | — | — | — | — | 无主；不改 P2 红灯清单（test_model_metadata_registration.py 等） |
| `tests/unit/test_data_fabric_pagination_contract.py` | — | — | — | — | — | **零接触**（P4 已合入的既有用例原样保留；next_cursor 不变量断言由本波新文件 test_data_fabric_cursor_invariant.py 承担） |
| `frontend/components/sidebar/data-sources*/`、`data-sources/catalog-item-card.tsx`、新增 `public-sources-section.tsx` | — | — | — | — | — | 本波独占 |
| `frontend/lib/api/data-fabric.ts` | — | — | — | — | — | 本波独占 |
| `frontend/messages/{zh-CN,en-US}/sidebar.json`（ds 块新增键） | — | — | — | — | — | 本波独占 |
| `frontend/e2e/journeys/j90-*.journey.ts`（新增） | — | — | — | P4 占 e2e/**（j87–j89 + 既有旅程） | — | 任务书明确豁免：本波只新增 j90 |
| `frontend/e2e/helpers/registry.ts`（末尾 1 行） | — | — | — | P4 #2473 亦追加 j87–j89 行 | — | **已知冲突面**：rebase 时同区域追加，按「j90 行置尾」解冲突 |
| `docs/adr/0352-*.md`、`UBIQUITOUS_LANGUAGE.md`、`CONTEXT.md`、`docs/data-plane/v3-foundation/architecture.md` | — | — | — | — | — | 本波独占；不改 CHANGELOG.md（P1 占） |

**零越界确认**：不改 `app/services/data_fabric/security.py`、`app/core/network.py`（P3）；不改 P1 工作流/派生文件/CHANGELOG.md/.goal-loop-ledger.md；不改 P2 红灯用例；不改 #2469/#2470 文件；不改 j87–j89 与既有旅程；不改 vendor pin/scripts/pi_*/model_runtime/pi_* 工具清单（P6）；不新增前端依赖（package.json/pnpm-lock.yaml 不入 diff）；不做瓦片渲染；不做外部数据源管理界面；新端点不进 PUBLIC_MUTATING_ALLOWLIST。
