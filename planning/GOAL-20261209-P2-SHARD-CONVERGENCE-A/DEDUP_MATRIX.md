# DEDUP MATRIX — GOAL-20261209-P2-SHARD-CONVERGENCE-A

并行波占用面核对（本目标 diff 不得触碰）：

| 面 | 拥有者 | 本目标处置 |
|---|---|---|
| 派生文件（质量清单再生成类）、requirements.lock、.env.example、migrations/env.py、app/models/__init__.py、tests/quality/test_generated_artifact_graph.py、CHANGELOG.md、.goal-loop-ledger.md | P1 | 不改。test_generated_artifact_graph / test_model_metadata_registration 若在分片 1/3/4 仍红，按任务书计 P1 例外并在 PR body 披露 |
| tests/quality/** 其余 | P1（清单类）/ 本目标 WP9 仅 test_quality_manifest_gate + test_quality_v3_coordination 两文件 | WP9 只按任务书划入的两文件操作；再生成类动作若需要触碰清单派生物，先核对是否与 P1 冲突，冲突则只修脚本 face 不再生成物并披露 |
| 分片 5/6 其余失败（issue543、test_pi_extension_hardening、test_mapspec_store、test_terrain_measurement_tools、test_scale）、SHARD_RED_LIST.md、frontend/e2e/**、quality-e2e.yml | P3 | 不改。本目标只把分片 1/3/4 结果表写进 PR body 交 P3 |
| atlas、workflow_runtime/**、前端组件 | P4 | 不改 |
| app/services/chat/**、model_runtime/**、pi_* | P5 | 不改。index.mjs 仅允许示例名清单段与路由分布相关段 |
| tests/unit/gis_tool_conformance/**、app/tools/**、app/lib/gis/**、app/api/routes/{export,auth,login}*.py、app/services/{retrieval,science_oracles,rate_limit*,runtime_v2*,session_lock*}**、tests/science_oracles/**、tests/test_event_loop_offload_*.py | **本目标唯一所有者** | 按域清零 |

交叉风险点：
- WP5 鉴权若需改 `app/api/routes/export*.py` 守卫：确认 #2388 加固语义，改测试夹具优先于改守卫。
- WP9 test_quality_manifest_gate：gate script 本体可修（import face），再生成 manifest 派生物前必须核对 P1 面。
- WP1 tool_meta_contract 涉 frontend 扩展 `index.mjs`：只改示例名清单段与路由分布相关段（P4 不拥有 index.mjs，P5 本波不改 index.mjs —— 任务书已核）。
- 新增测试文件命名：避开 `test_pytest_module_name_uniqueness` 守卫（改名需查重）。
