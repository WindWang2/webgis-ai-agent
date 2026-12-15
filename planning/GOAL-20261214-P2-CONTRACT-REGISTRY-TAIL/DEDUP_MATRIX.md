# DEDUP MATRIX — 并行波次占用面核对

本目标（P2-tail）将触碰的文件 vs P1/P3/P4/P5 占用文件：

| 本目标可能触碰 | P1 | P3 | P4 | P5 | 结论 |
|---|---|---|---|---|---|
| tests/unit/gis_tool_conformance/test_live_registry_audit.py（WP1 残余相关 app 侧文件） | — | — | — | — | 无冲突 |
| tests/quality/structural_baselines.json（仅 WP3 判定刷新时） | P1 占派生文件/CHANGELOG/台账 | — | — | — | structural_baselines.json 不在 P1 清单；刷新前再核对 P1 PR diff |
| app/tools/python_tools.py（仅当 WP3 走瘦身路线） | — | — | — | — | 无冲突（#2421 后归本目标域） |
| app/services/chat/portable_session.py（WP6） | — | — | — | P5 占 session_fork.py、continuation_checkpoint.py、session_cancellation.py、agent_pi_bridge.py、harness_kernel/settle.py | portable_session.py 不在 P5 清单，无冲突 |
| docs/quality/quality-manifest.json（不动；若派生刷新按脚本再生成） | P1 占派生文件 | — | — | — | WP2 已确认无需再生成；收尾 staleness 检查通过即可 |
| planning/GOAL-20261214-P2-CONTRACT-REGISTRY-TAIL/** | — | — | — | — | 本目标专属目录 |

P1 占用（不碰）：Schemathesis 测试、派生文件、CHANGELOG、台账。
P3 占用（不碰）：分片剩余红灯测试、年鉴文件。
P4 占用（不碰）：数据访问适配器、地形、瓦片、FAISS、GeoAI 前端。
P5 占用（不碰）：session_fork.py、continuation_checkpoint.py、session_cancellation.py、agent_pi_bridge.py、harness_kernel/settle.py。
