# REVIEW — P4 数据访问分页与缓存一致性

- Reviewer：独立对抗 review subagent（general-purpose，只读，与实现者独立；逐文件 git diff + 全仓消费方 grep + ast.parse，验证由主会话串行执行）
- **结论：ACCEPT**（P0=0、P1=0；P2×1、P3×3 均不阻断）
- 10 个对抗点（a–j）全部通过：消费方回归（泵 single_page 策略、catalog 前端只读 features/next_cursor、total 逐页恒定不触 drift）、GeoPackage limit=0（无依赖方、分支穷尽、预算守卫保留）、WFS remote_window（无过滤逐位不变、1.0.0 扩窗正确、与 postgis/stac 同口径）、FlatGeobuf 循环终止三路 + 空 validator 语义逐字节一致、NO_CRS（RASTER_ERROR_CODES 在册 + STATUS 422 + 调用方 typed diag）、faiss（else 分支失效位置正确、无测试依赖旧日志）、GSD（消费点纯输入）、manage（顺序不变、空输入 exit 2）、geoai（无竞态、pointerup 未动）、ADR/契约测试（表逐格对实现、STAC fake 走真实 encode/decode_cursor 协议）。

## Findings 与清偿

- **F-1 · P2** `app/api/routes/data_fabric.py:1248-1253`（W12 cursor-only 端点契约漂移：local_file 现报 `has_more=True` 但 `next_cursor=None`；前端 paged-features 安全终止但把「后端明示有后续」报成未截断；gpkg 自 #2233 基线已有同款漂移）→ **未清偿，有归属**：修复面在 route/manager 层，`app/api/routes/data_fabric.py` 不在本波文件所有权内（「已核对事实」清单外）；行为变更本身正是 #2423 要求的诚实性（不再谎报 has_more=False），仓内现有消费方全部安全终止。归属：后续 route 层契约收口（与 #2233 gpkg 漂移同批处理）。
- **F-2 · P3** ADR/注释对扩展循环的硬化声明偏强（本地兜底 `_filter_features_by_bbox` 与引擎同为包络级，「防引擎回退为包络级」不成立）→ **已清偿**：ADR §2、flatgeobuf 注释、测试 docstring 三处措辞对齐（循环实际防御「本地过滤升级为精确几何 + 引擎包络级」的组合）。
- **F-3 · P3** `_gsd_meters` 退化分支注释称「由上层披露」但无披露通道（跨大纬度包络中点近似静默）→ **已清偿**：注释改为如实描述（纯换算无披露通道；中点赤道附近 cos≈1 恰为真值；误差由调用侧同口径承担）。
- **F-4 · P3** sqlite 分支每页新增 COUNT(*)（300k 行低几十 ms、mode=ro 无锁竞争、describe() 基线同口径）→ **按 reviewer 建议无需改动**。
- 行为变更 watch 项（reviewer 已验证安全）：materialize 泵对 local_file 走 single_page 策略（无多翻页风暴，与 gpkg #2233 起对齐）；REST limit=0 变空页（仓内无调用方）；NO_CRS fail-closed；GSD 校正只影响新 receipt。

## 措辞清偿后的复验

F-2/F-3 为纯注释/docstring/ADR 措辞修改（零行为差异），复跑受影响测试面：契约测试 + ADR 编号 + 陷阱测试 + GSD 两用例（见 LEDGER 第 13 轮）。
