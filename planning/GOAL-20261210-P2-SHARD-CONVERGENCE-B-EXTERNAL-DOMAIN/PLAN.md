# PLAN — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

方向：基础完善 ｜ 分片收敛 B = 任务书 WP1–WP9 外部域 + 分片 5/6 所有权面按域清零。

## 工作包 → 实际处置映射（执行时核对后）

| WP | 任务书枚举 | 执行时实测（tip 6c8d87af5） | 处置 |
|---|---|---|---|
| WP1 | raster_runtime_v3×8、fabric_arrow_lane×6、geocompute 组×6、export_geojson×4、calc.tif | raster×8 + fabric×6 红（D1/D2）；geocompute 域实际红 5 例（authz×1、v7_cluster×3、v6_chaos×1 负载）；export_geojson 基线已绿 | 修复 |
| WP2 | ogc_tiles×5、tier_guardrail×3、spatial_events×3 | ogc_tiles 已绿；tier×3（D3）；invalidation_e2e×3（D4） | 修复 |
| WP3 | project_runtime_routes×6、project_data_refresh×6、ingest_seam×5 | refresh_routes×6（D5）、ingest_seam×5（D6）；runtime_routes/merge/diff 已绿 | 修复 |
| WP4 | env/fonts/CJK×4、extensions worker×2 | env_hygiene 4 键（D11）；worker×2 产品回归（D7） | 修复 |
| WP5 | issue543×6 | ×6 红（D8） | 修复 |
| WP6 | pi_extension×1、mapspec jiti | pi×1（D9）；mapspec 已绿且 CI lane 已装 frontend（D12） | 修复/核对 |
| WP7 | terrain_profile 词表、300k CSV RSS | 两者已被 origin（6c8d87a 等）清偿（D12） | 核对 |
| WP8 | 分片 1/5/6 其余残余 | 本地复现清单 = 上述各域 + P1 归属 1 例（D13） | 逐例 |
| WP9 | 两遍 0 失败 | 见 LEDGER 终验表 | 验收 |

## 验证协议
- 逐文件：`pytest <file> -q --no-cov -p no:cacheprovider`，关键项两遍。
- 分片：`pytest -n 2 --dist loadfile --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE "@shard-N.txt"`（与 CI 命令一致，仅 coverage 收集换 --no-cov —— 失败判定面与 CI 相同，开销差在 PR body 披露），连续两遍。
