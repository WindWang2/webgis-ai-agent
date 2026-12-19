# DEDUP_MATRIX — 与并行波次/既有 PR 的去重

| 面 | 占用方 | 本目标动作 |
|---|---|---|
| 工作流文件/分诊脚本/派生文件/CHANGELOG | P1（开放 PR #2472） | 不碰；6 项派生漂移经 stash 对照证实 master 既有，归属 P1 写明 |
| 六分片残余测试 | P2 | 仅适配 test_local_stats_data::test_poi_online_fallback（UA 契约），红榜未认领 |
| frontend/e2e、quality-e2e.yml | P4 | 不碰 |
| data_fabric 路由/适配器/元数据/查询契约 | P5 | 只动 security.py（fake-ip 原件平移 kernel，face 再导出） |
| vendor pin、scripts/pi_*、model_runtime | P6 | 不碰；model_runtime 出站只在 DECISIONS.md §C 登记豁免 |
| #2469/#2470 分支 | 已合并 | 不推送分支、不合并；复跑+补测进本目标自己的 PR |
