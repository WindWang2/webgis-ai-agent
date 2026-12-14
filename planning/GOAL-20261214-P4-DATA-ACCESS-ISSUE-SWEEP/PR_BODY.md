# PR: fix(p4-issue-sweep): 数据访问分页契约统一、缓存键一致性与首个管理员口令策略(#2422 #2423 #2424 #2425 #2426 #2427 #2430 #2431 #2432 #2433 #2434,ADR-0343)

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P4 ｜ 基础完善（issue 清偿）：数据访问分页与缓存一致性」；清偿 2026-12-13 新开的 13 个 issue 中归属数据访问、栅格与缓存域的 11 个（#2422–#2427、#2430–#2434），新增 ADR-0343。
- Baseline：`origin/master @ 8e78987a1`（2026-12-14，执行时实测 `git log --first-parent` 一致，无漂移）。
- Dedup：执行时 `gh issue list --state open` 13 个全 open、无 PR 关联、无重复修复；并行波次 PR #2441(P1)/#2442(P3) 的占用面与本分支零交集（见 planning/GOAL-20261214-P4-DATA-ACCESS-ISSUE-SWEEP/DEDUP_MATRIX.md）。#2428/#2429 归 P5，未触碰。

Closes #2422
Closes #2423
Closes #2424
Closes #2425
Closes #2426
Closes #2427
Closes #2430
Closes #2431
Closes #2432
Closes #2433
Closes #2434

## 根因与证据（Problem Evidence）

1. **#2423**：`app/services/data_fabric/adapters/local_file_adapter.py`（基线 216–233）GeoJSON 查询构造 `QueryResult` 时不设 `returned_count/total_matching/has_more`，落到 schema 默认 `0/0/False`（`app/schemas/data_fabric_schema.py:139-148`）——多页数据被谎报成已结束（静默截断），真实总数只在 `metadata.total_matched`；sqlite 分支 `has_more` 从未设置，LIMIT/OFFSET 翻页永远谎称末页。
2. **#2424**：`geopackage_adapter.py`（基线 202–222、258–270）`limit=0` 落入「不限」分支读出整层（受 50k 预算帽），与 local_file 空页语义相反；legacy `QuerySpec` 路径不经 `normalize_query_spec` 的钳制。
3. **#2425**：`wfs_adapter.py:602` 用**过滤后** `returned` 与远端 `numberMatched` 比较——末页被本地余项过滤丢行时（远端窗口 5、limit=10、numberMatched=5、返回 3：`5 > 0+3`）误报 `has_more=True`。
4. **#2427**：`flatgeobuf_adapter.py` `_cached_remote_flatgeobuf`（基线 50–105）拿到 `dl_lock` 后直接下载，不重查 `_FGB_CACHE`，并发等待者重复下载。
5. **#2431**：`raster_tile_service.py:811` terrarium 缓存键 `(path, z, x, y, tile_size, "", (), "terrain")` 无文件指纹——DEM 原地覆盖后仍返回旧地形编码 PNG（彩色路径 440–451 已有 `_raster_file_fingerprint`）。
6. **#2432**：`terrain_ingest.py:185-197` `_gsd_meters` 对 EPSG:3857 只乘线性单位——投影米冒充地面米（45°N 的 10 投影米报 10.0，实际 ≈7.07），进入出版晕渲 `cell_size` 后中高纬坡度/晕渲偏平。
7. **#2433**：`publication_window.py:244-248` 无 CRS 仍假定 EPSG:3857，早退（294/296）notes 被替换成 `no_overlap_with_view`、连说明都不剩——经纬度被当 3857 米时与视图不相交导出透明图假成功。
8. **#2434**：`faiss_store.py` 恢复逻辑写盘成功后不清 `_metadata_cache`，`load_metadata` 只看 `st_mtime_ns`——同一时间刻度内替换 `metadata.json`（inode 已变、mtime 未变）后 `add_vectors` 以 `ntotal != chunks` 误拒（issue 列的四个用例即此症状）。
9. **#2422**：`manage.py:93-95` 只查 `len(password) < 8`——注册路径会拒绝的常见弱口令（`password123` 在 `COMMON_PASSWORDS` 表内）可经 CLI 创建生产管理员。
10. **#2430**：`geoai-panel.tsx:385-388` `pointercancel` 先 `releasePointerCapture` 再 `cancelDrag`——浏览器已释放 capture 时前者抛 `NotFoundError`，异常发生在清理之前，预览框粘在 SVG 上。
11. **#2426**：`flatgeobuf_adapter.py` `_execute_real` 精确 bbox 过滤在定长读窗口之后、offset 切片之前（#1788 残留窗口序问题）。**实证披露**：本栈（pyogrio 0.13.0 自带 GDAL）引擎级 bbox 已是精确相交且回填定长窗口，旧代码分页计数不漏行——修复按 issue 建议落地为不变量硬化（见「风险与回滚」）。

## 改动清单（Architecture & Files）

- **ADR-0343 分页契约**（`docs/adr/0343-data-fabric-pagination-contract.md`）：`returned_count`=本页行数恒精确；`total_matching` 可证为 int、不可证为 `None`（唯一未知表示，0 只表示可证零）；`has_more`=以当前 offset/limit 继续翻页还能取到行（总数已知用比较、未知用哨兵/过滤前远端窗口/next_link 权威）；五适配器上 `truncated == has_more`；limit=0 在 legacy 本地适配器=空页+可证 has_more，V2 路径（WFS/FlatGeobuf/STAC）经 normalize `or 100` 不可达。
- **WP2（#2423）**：`local_file_adapter.py` GeoJSON 分支显式赋值四字段 + `total_matched_exact=True`；sqlite 分支补 `COUNT(*)`（O(1) 内存、无谓词路径匹配总数=表行数）与 `has_more`。
- **WP3（#2424）**：`geopackage_adapter.py` `limit<=0` 早退空页：非 bbox 用 `read_info` 整层计数（零行传输）、bbox 用 `skip_features=offset, max_features=1` 的 1 行探针；删除不可达的全扫分支。全仓 grep 无调用方依赖「limit=0=不限」。
- **WP4（#2425）**：`wfs_adapter.py` numberMatched 比较改用**本地过滤前**定格的 `remote_window`（与 STAC 同口径；无本地过滤时 `remote_window == returned` 行为不变）。
- **WP5（#2426/#2427）**：`flatgeobuf_adapter.py` bbox 分页读前缀按**精确过滤后**匹配行计——倍增扩展读前缀（封顶 `execution.max_rows+1`，超限与谓词路径同口径 typed 拒绝），凑满 `offset+limit+1` 哨兵或读完才切片；`_cached_remote_flatgeobuf` 获锁后经提取的 `_fgb_cache_hit()` 重查缓存（空 validator 既有 miss 语义不变）。
- **WP6（#2431）**：terrarium 缓存键加 `_raster_file_fingerprint(raster_path)`（9 元组，末槽 `"terrain"` 字面量与彩色键 source_crs 槽不相交）。
- **WP7（#2432/#2433）**：`terrain_ingest.py` 新增 `_is_web_mercator_crs`（与工具侧 `_metric_cell_sizes` 同口径），`_gsd_meters` 对 Web Mercator 按中心纬度 cos 校正（纬度退化保持投影米不冒充）；`publication_window.py` 无 CRS → `RasterExpressionError("NO_CRS")`（RASTER_ERROR_CODES 既有码），文案点名旧 `no_crs_assumed_3857` 路径已废。
- **WP8（#2434）**：`faiss_store.py` truncate/pad 两分支改为 `try/except/else`——写盘成功才 `_metadata_cache = None` 才打成功语义日志（issue 附带的「失败也打成功日志」一并修）。
- **WP1（#2422）**：`manage.py` `cmd_create_admin` 调 `validate_password_strength`，弱口令打策略原文 + exit 2（与注册同一文案）。
- **WP9（#2430）**：`geoai-panel.tsx` `onSvgPointerCancel` 先 `cancelDrag()` 再 `try/catch` 释放指针捕获。
- 新增：`docs/adr/0343-*.md`、`tests/unit/test_data_fabric_pagination_contract.py`（五适配器 × 首页/中间页/末页/limit=0 一致性契约，13 用例）。
- 修改（回归测试）：`tests/test_manage_cli.py`、`tests/data/test_ads_local_adapters.py`、`tests/unit/test_ogc_wfs_arcgis_v2.py`、`tests/unit/test_issue_2233_fabric_data_20261118.py`（#2233 波次旧语义用例按 #2424 新契约改写）、`tests/unit/test_data_fabric_p2_review_regressions.py`、`tests/unit/test_raster_tile_service.py`、`tests/unit/test_terrain_ingest.py`、`tests/unit/raster_authoring/test_publication_window.py`、`tests/unit/test_rag_durability.py`、`frontend/components/geoai/geoai-panel.test.tsx`。
- planning：`planning/GOAL-20261214-P4-DATA-ACCESS-ISSUE-SWEEP/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）。

## 验证命令与输出摘要（Test Evidence）

均在 worktree 本地串行执行（`--no-cov`；venv=uv 按 requirements-dev.txt -c requirements.lock 新建，fastapi 0.168.0 与 lock 一致）。

- 修复前/后证据（每包 stash 源码修复跑两遍）：
  - #2422：`pytest tests/test_manage_cli.py::test_create_admin_rejects_weak_common_password tests/test_manage_cli.py::test_create_admin_rejects_short_password` → 修复前 2 failed / 修复后全文件 7 passed；
  - #2423：`pytest tests/data/test_ads_local_adapters.py::test_local_file_geojson_pagination_contract ::test_local_file_sqlite_pagination_contract` → 修复前 2 failed / 修复后 23 passed；
  - #2424：`test_geopackage_limit_zero_is_empty_page_consistent_with_local_file` + 改写的 `test_geopackage_limit_zero_is_empty_page_not_full_scan` → 修复前 2 failed / 修复后三文件 78 passed；
  - #2425：`test_wfs_last_page_has_more_uses_pre_filter_remote_window` → 修复前 1 failed / 修复后 45 passed；
  - #2427：`test_flatgeobuf_download_lock_rechecks_cache` → 修复前 1 failed（下载 2 次）/ 修复后过；#2426 见「风险与回滚」实证披露；
  - #2431：`test_in_place_overwrite_serves_new_terrarium_tiles` → 修复前 1 failed / 修复后 passed；
  - #2432：`TestWebMercatorGsd::test_3857_gsd_is_ground_meters_at_mid_latitude` → 修复前 failed（10.0≠7.07）/ 修复后 19 passed；#2433：`test_crs_less_source_typed_reject_not_3857_assumed` → 修复前 DID NOT RAISE / 修复后 passed；
  - #2434：`test_recovery_invalidates_metadata_cache_on_same_mtime_tick`（os.utime 确定性复现同 tick）→ 修复前 `RagPersistenceError: index ntotal=4 != metadata chunks=2 after recovery`（与 issue 症状逐字一致）/ 修复后 34 passed；
  - #2430：`pointercancel 时 releasePointerCapture 抛 NotFoundError，预览框仍被清除` → 修复前 1 failed / 修复后 vitest 19 passed。
- 收尾子集（两遍一致，结果见下）：
  - `pytest tests/unit/test_data_fabric_adapters.py tests/unit/test_file_adapters_v2.py tests/data/test_ads_local_adapters.py tests/data_operations/test_scale.py tests/unit/test_data_fabric_pagination_contract.py -q --no-cov` → 全过（含 `test_scale_300k_csv_bounded_memory_honest_counts` 本机通过：CI 1840.2MB 为 xdist 分片环境量测，#2438 已修量具基线，本波不动档位、不动 data_import）；
  - `pytest tests/unit/test_raster_tile_service.py tests/unit/test_terrain_ingest.py tests/unit/raster_authoring/test_publication_window.py -q --no-cov` → 全过；
  - `pytest tests -k faiss -q --no-cov` → 全过；
  - `pytest tests/test_manage_cli.py tests/integration/test_manage_offline_commands.py -q --no-cov` → 全过；
  - `pytest tests/test_adr_numbering.py -q --no-cov` → 9 passed；
  - `pnpm run typecheck` / `pnpm run lint` → 退出码 0；`pnpm exec vitest run components/geoai -q` → 任务书命令中的 `-q` 在 vitest 4.1.12 为未知选项（CACError）——按该版本等价调用 `pnpm exec vitest run components/geoai` 执行 → 19 passed（退出码 0）；
  - `python scripts/alloc_migration.py --check` → `OK: 111 个迁移通过领号/唯一性/单头检查`（退出码 0）；`alembic heads` → 恰 1 个（`0120_yearbook_local_cartography`）；
  - `python scripts/refresh_derived_artifacts.py --check` → **3 项漂移，全部为基线继承，非本波引入**：用 `git stash -u` 在干净 `8e78987a1` 上复跑 `check_generated_staleness.py` 与 `gen_release_readiness.py --check`，漂移集合与本分支完全一致（generated-artifacts.json 的 quality 8 文件 + RELEASE_READINESS.json）。派生文件（docs/quality/* 等）为 P1 占用面、其刷新正是 P1 PR #2441 的职责（主 worktree 已有 P1 的未提交刷新可证）；本波遵守「不改 P1 占用文件」边界，如实记录归属。lockfile-freshness 一项按任务书既定口径记 P1 结论。
  - `git diff --check origin/master` → 干净；`git diff --name-only origin/master` 无 P1/P2/P3/P5 占用文件。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（general-purpose，与实现者独立，静态审查 + 只读命令；验证由主会话串行执行）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×1 / P3 ×3
- 逐条清偿：
  - `P2-F-1` W12 cursor-only 端点契约漂移（local_file 现报 has_more=True 但 next_cursor=None；前端安全终止但把「有后续」报成未截断；gpkg 自 #2233 有同款基线漂移）→ **未清偿、有归属**：修复面在 route/manager 层（`app/api/routes/data_fabric.py` 不在本波文件所有权内）；行为变更本身是 #2423 要求的诚实性，仓内消费方全部安全终止（reviewer 验证）。归属后续 route 层契约收口。
  - `P3-F-2` ADR/注释硬化声明偏强 → **已清偿**：ADR §2 / flatgeobuf 注释 / 测试 docstring 措辞对齐（循环防的是「本地过滤升级为精确几何 + 引擎包络级」组合）。
  - `P3-F-3` `_gsd_meters` 退化分支注释「由上层披露」未兑现 → **已清偿**：注释改为如实描述（纯换算无披露通道、中点赤道附近 cos≈1 恰为真值）。
  - `P3-F-4` sqlite 每页 COUNT(*) 开销（300k 行低几十 ms、mode=ro、describe() 同口径）→ 按 reviewer 建议无需改动。
- 未清偿项：仅 P2-F-1（上条，route 层归属后续）。对抗点 a–j 全部通过（明细见 planning/REVIEW.md）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：QueryResult 字段全部 additive 赋值（schema 未改、无迁移、无新端点）；`total_matching` 的 `None`=未知语义沿用仓库既定表示（GeoPackage bbox/FlatGeobuf/WFS/STAC 既有路径），`materialization_service._honest_truncation` 对 None/0 的既有容错不变。**两项行为变更**：① GeoPackage `limit=0` 由「整层」改「空页」（全仓 grep 无依赖方；旧语义用例已按新契约改写并注明）；② 出版窗口无 CRS 由「假定 3857」改 typed 拒绝（与瓦片服务既有 MISSING_CRS 口径一致；此前「假定恰好正确」依赖无 CRS 且真为 3857 的文件走出版导出——该组合此前会经 no_overlap 早退产出透明假成功或错位导出，fail-closed 是修复而非回归）。
- 回滚开关：无 flag——按 revert 单 commit 回滚；各 WP 修复相互独立（分文件），可逐包 revert。
- 残余风险：① **#2426 实证披露**：本栈引擎级 bbox 已精确回填窗口，且本地兜底过滤与引擎同为包络级（包络级组合语义一致、不产生差异信号）——扩展读循环把「窗口按过滤后匹配行计」固化为不变量，回归用例钉契约而非复现历史缺陷（issue 的「修复前失败」在本栈不可构造，实测与 review F-2 措辞对齐记录在 DEDUP_MATRIX、ADR 与测试 docstring）；② `test_scale_300k` 的 CI 分片内存档取决于 xdist 环境 arena 残留，本机两遍通过，CI 结论不等（按纪律）；③ FlatGeobuf 引擎 RTree 索引序 ≠ 文件序（既有行为），契约测试按集合断言不钉内部行序。

## Out of Scope

- #2428/#2429（P5：Pi/harness 域）——归 P5 波次，本波未触碰其占用文件。
- `test_scale_300k_csv_bounded_memory_honest_counts` 的 data_import 路径内存工程（审计确认与 local_file 适配器不同源）：本机基线复核通过、CI 环境量测差异如实记录，不动 data_import 文件（非本波所有权）。
- `QueryResult` schema 默认值（`total_matching=0` 历史包袱）：改动会波及全部适配器与序列化契约面，本波以「适配器显式赋值 + ADR 契约」收口，schema 默认值治理留后续。
- 术语表章节、端点、迁移：均不新增（alloc_migration --check 与 alembic heads 恰 1 头保持）。
