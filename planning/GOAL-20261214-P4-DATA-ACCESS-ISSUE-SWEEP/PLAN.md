# PLAN — P4 数据访问分页与缓存一致性

九个工作包 + ADR-0343,每个工作包 =「定位引入提交(已在 issue 正文)→ 修复 → 修复前失败/修复后通过的回归用例 → PR body Closes」。

## WP 清单与落点

| WP | issue | 修复文件 | 回归用例落点 |
|---|---|---|---|
| WP1 | #2422 | `manage.py` cmd_create_admin 调 `validate_password_strength` | `tests/test_manage_cli.py` |
| WP2 | #2423 + scale | `local_file_adapter.py` GeoJSON 分支四字段;sqlite 分支补 total_matching/has_more;data_import 降峰(如基线复核仍超档) | `tests/data/test_ads_local_adapters.py` |
| WP3 | #2424 | `geopackage_adapter.py` limit=0 → 空页(+1 行探针判 has_more) | 同上 + 更新既有 `test_geopackage_aspatial_query_returns_null_geometry_features` 的 limit=0 参数(旧断言钉的是「不限」旧行为) |
| WP4 | #2425 | `wfs_adapter.py:602` `total_matched > offset + returned` → `offset + remote_window`(过滤前窗口口径,与 STAC 同) | `tests/unit/test_ogc_wfs_arcgis_v2.py` |
| WP5 | #2426/#2427 | `flatgeobuf_adapter.py` `_execute_real` bbox 精确过滤改为「扩展读窗口至凑满 offset+limit+1 匹配或读完」;`_cached_remote_flatgeobuf` 获锁后重查缓存 | `tests/unit/test_data_fabric_p2_review_regressions.py` / `tests/unit/test_issue_2233_fabric_data_20261118.py` |
| WP6 | #2431 | `raster_tile_service.py:811` 缓存键加 `_raster_file_fingerprint`;docstring 8 元组→9 元组 | `tests/unit/test_raster_tile_service.py` |
| WP7 | #2432/#2433 | `terrain_ingest.py:_gsd_meters` 3857 cos(lat) 校正(与 `_metric_cell_sizes` 同口径);`publication_window.py` 无 CRS → `MISSING_CRS` typed 拒绝(与瓦片服务同口径) | `tests/unit/test_terrain_ingest.py` / `tests/unit/raster_authoring/test_publication_window.py` |
| WP8 | #2434 | `faiss_store.py` 恢复写盘成功后 `_metadata_cache = None`;成功日志只在写盘成功后打 | `tests/unit/test_rag_durability.py` |
| WP9 | #2430 | `geoai-panel.tsx` pointercancel 先 cancelDrag 再 try/catch release | 既有 `geoai-panel.test.tsx` pointercancel 用例(基线上失败) |
| ADR | — | `docs/adr/0343-data-fabric-pagination-contract.md` + 一致性测试(五适配器 × 首页/中间页/末页/limit=0) | `tests/unit/test_data_fabric_pagination_contract.py` |

## ADR-0343 契约草案(依据审计)

- `returned_count` = 本页 features 数,恒精确。
- `total_matching`:可证总数(int);不可证 → `None`,绝不 0 占位。local_file=过滤后精确计数;GeoPackage=非 bbox 用 read_info 计数、bbox None;WFS=numberMatched,本地余项时 None;FlatGeobuf=未截断时窗口内精确、截断 None;STAC=numberMatched,本地过滤时 None(+remote_scoped_matched)。
- `has_more`:翻页还能取到行。总数已知 → `offset + returned_count < total_matching`;未知 → 哨兵(+1 行/前过滤窗口/next_link 权威)。`truncated` 与 `has_more` 在五适配器上同值。
- `limit=0`:仅 legacy 本地适配器可达(V2 normalize `or 100`)。语义=空页;has_more:local_file=`total > offset`(免费可证);GeoPackage bbox 用 1 行探针、非 bbox 用计数;V2 侧文档说明不可达。
- 过滤后窗口:WFS/STAC 的 truncated 用过滤前远端窗口(#2425);FlatGeobuf 扩展读窗口至凑满(#2426)。

## 验证命令(收尾各跑、子集两遍)

1. `pytest tests/unit/test_data_fabric_adapters.py tests/unit/test_file_adapters_v2.py tests/data/test_ads_local_adapters.py tests/data_operations/test_scale.py -q`
2. `pytest tests/unit/test_raster_tile_service.py tests/unit/test_terrain_ingest.py tests/unit/raster_authoring/test_publication_window.py -q`
3. `pytest tests -k faiss -q`
4. `pytest tests/test_manage_cli.py tests/integration/test_manage_offline_commands.py -q`
5. `pnpm run typecheck && pnpm run lint && pnpm exec vitest run components/geoai -q`
6. `python scripts/alloc_migration.py --check`;`alembic heads` 恰 1
7. `python scripts/refresh_derived_artifacts.py --check`
8. `pytest tests/test_adr_numbering.py -q`
9. 一致性测试 + 新增回归两遍
