# DEDUP_MATRIX — P4 数据访问分页与缓存一致性（2026-12-14，基线 8e78987a1）

执行时实时核对：`gh issue list --state open` 13 个（#2422–#2434）全 open、无 PR 关联、无手工关闭。逐包去重结论：

| issue | 归属 | 本波动作 | 去重核对 |
|---|---|---|---|
| #2422 | P4-WP1 | 修复 | 无 PR/无重复修复；`manage.py:93-95` 现状与 issue 一致 |
| #2423 | P4-WP2 | 修复（GeoJSON + sqlite 分支） | 与 `test_scale_300k_csv` 的关联经审计**证伪**：该测试走 data_import 路径（DataImportService→interpret_table），local_file 不支持 CSV，不同源。scale 基线单文件复核**本机通过**（CI run 49074182547 的 1840.2MB 是 xdist 分片环境 arena 残留的量测结果；#2438 已修量具基线，不属本波文件所有权）——如实记录，不改档位、不动 data_import |
| #2424 | P4-WP3 | 修复 | 旧语义用例（#2233 波次 `test_geopackage_unbounded_scan_budget_unchanged`、`test_geopackage_aspatial...[0]`）按新契约改写并注明 #2424 |
| #2425 | P4-WP4 | 修复 | #2056 修的是 OGC truncated，未覆盖 WFS 本地过滤序——不重叠 |
| #2426 | P4-WP5 | 修复（防御性硬化）+ **实证披露** | **该 issue 的「修复前失败」在本栈（pyogrio 0.13.0 自带 GDAL）不可构造**：实测引擎级 bbox 过滤已是精确相交且回填定长窗口（`bbox max_features=3 → 3 行精确匹配`），`_filter_features_by_bbox` 是包络级（只会更宽松，永不丢行）——旧代码分页计数正确。按 issue 建议落地扩展读循环作为不变量硬化，回归用例钉住「陷阱要素在场时首页/次页/总数/页间不相交」契约（修复前因引擎 RTree 索引序≠文件序的断言失败与修复无关，已改为集合断言）。PR body 如实陈述 |
| #2427 | P4-WP5 | 修复 | #2233 修的是 partial 互踩，未要求获锁重查——本波补齐，回归（并发双请求下载次数=1）修复前失败 |
| #2430 | P4-WP9 | 修复 | 既有 pointercancel 用例在本机 jsdom 不复现（issue 的复现环境差异）——新增 `releasePointerCapture 抛 NotFoundError` 确定性回归，修复前失败/修复后通过 |
| #2431 | P4-WP6 | 修复 | 彩色路径已有指纹（#2331 遗留只差 terrarium 键），不重叠 |
| #2432 | P4-WP7 | 修复 | 工具侧 `_metric_cell_sizes` 已修（#2330），本波只补摄入侧，同口径 |
| #2433 | P4-WP7 | 修复 | 瓦片服务已拒（MISSING_CRS），本波对齐出版窗口（本模块错误词表为 NO_CRS） |
| #2434 | P4-WP8 | 修复 | #1704 只要求落盘，本波补缓存失效 + 成功日志语义（issue 附带的日志问题一并修）；既有 4 个「稳定失败」用例在本机 ns 时间戳下不复现（环境差异，如实记录），新增 os.utime 确定性回归 |
| #2428 / #2429 | P5 | 不动 | 按 sweep 分工归 P5（Pi/harness 文件为本波占用面禁区，未触碰） |

并行波次占用面核对：`git diff --name-only origin/master` 不含 P1（Schemathesis/派生文件/CHANGELOG）、P2（findings 棘轮/结构基线/绑定分类/Pi 表面/portable_session）、P3（分片红灯/年鉴制图）、P5（Pi/harness）任何文件。本波新文件仅 ADR-0343 与契约测试。
