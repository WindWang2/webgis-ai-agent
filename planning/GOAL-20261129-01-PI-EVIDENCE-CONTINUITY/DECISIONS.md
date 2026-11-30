# DECISIONS — GOAL-20261129-01

## D1｜共享基线根因修复：14 条 dangling capability id（2026-11-29，commit 8b7e697ef）

- **事实**：BASE 5c3d95a4f 上 `compile_runtime_manifest().fatal_issues()=14`
  （capability_id_dangling）；`GIS_MANIFEST_STRICT` 默认 1 → app 启动 fail-fast。
  #2298 正文披露属实，当前 HEAD 重验仍存在。
- **根因**：#2274（paper_scale_tools）、#2275（scenario_harness_tools）、
  #2287（diagram_symbol_tools）声明了 capability id，但对应
  CapabilityDescriptor 在任何分支都未提交（`git log --all -S` 三处全空）。
- **裁决**：按 `capabilities/platform.py` 包既定口径登记 5 条
  `status="planned"` descriptor（工具面真实存在；算法级 producer 契约未建立，
  resolver 不当可执行分析派发；同包 `gis_context_revalidation` 完全同款先例）。
  不改绑既有 id（三族是真实独立能力，非 scale_* 的别名）。
- **证据**：fatal 14→0；`test_runtime_v2_manifest.py`+
  `test_capability_binding_conformance.py` 2 failed→20 passed；
  `tests/unit/gis/` 失败 56→53（余者为 BASE 既有，与本次改动无关，
  stash 对照验证）。
- **归属**：共享基线协调，非本线功能；PR 单列说明集成点。

## D2｜tests/unit/gis/ 与 ruff 的 BASE 既有红（共享故障，不修复）

- ruff 全仓 26 errors（lakehouse/rs_cube E741×5、raster_tile_service F401、
  多个其他线测试文件 F401/F841）——全在本线 ownership 之外。
  本线承诺：自己触碰的文件零新增 ruff 错误。
- tests/unit/gis/ 53 failed + 4 errors（methodology/test_graph 等）为
  BASE 既有（stash 对照），疑似环境/依赖面共享问题，非本线修复目标。
  本线只跑与 Pi/continuity 相关的目标子集 + 车道级门禁。

## D3｜`get_session_stats` 消费点事实修正（2026-11-29）

- 兼容矩阵 §7 正确：宿主已有消费点 `app/api/routes/session_model_views.py:337`
  （`bridge.rpc.request("get_session_stats", {})`，经
  `GET /chat/sessions/{id}/runtime` 有界投影）。
- 深读 agent 报告"宿主从不调用"有误——WP3 直接消费该既有投影，
  不新增 RPC 面。

## D4｜WP2-WP5 复用 vs 新建边界（依据 Agent A 现状清单）

- **复用（不重建）**：turn_journal durable 账本 + `build_recovery_plan_sync`
  分类；`HarnessTurnContext hk.ctx.v1`；durable_context 分层词表 +
  source_fingerprints；resume_anchor v2 + `resume_from_anchor` owner 门；
  resume_verify verify-not-assume；settle 协调器 lease/CAS；
  `decide_continuation` 预算裁决；TurnUsageCollector；
  context_assembly 域表/预算报告；GisStateRebuildProvider；
  recovery_summary + recovery-banner。
- **新建（本线主体）**：
  1. 版本化续作检查点单一投影（continuation checkpoint schema，含
     目标/未完步骤原因/MapSpec revision/refs+hash/receipts/锁/job id/
     预算范围 + 内容指纹 + 版本兼容）——WP2
  2. compaction 事件语义消费（现在 mapper 只发两条中文 SSE 行、
     result.summary/tokensBefore/estimatedTokensAfter/firstKeptEntryId
     全部丢弃）→ 落账 + 触发检查点刷新 + token 报告——WP3
  3. WP4 词表对齐：unchanged/rebind_required/stale/revoked/unknown
     （resume_verify 是 live/stale/unknown，需平移+扩充 revoked 与
     job 终态再校验）
  4. 跨 turn CAS gate：用户改图层/模型后不重复已完成写操作
  5. 四态任务位置 UI（已完成/待执行/需重新验证/无法恢复）+
     inspect/continue/revalidate 工具（native additive descriptor）——WP5
- **不做**：compaction 自定义 summary 注入（ADR-0288 W09：扩展
  `session_before_compact` 只记账 return {}，事实话语权归
  GisStateRebuildProvider 重建）；OSC 7577；prompt-cache 节省宣称
  （无 usage 字段证据 → unknown）；mid-turn 模型切换。

## D5｜ADR 编号

- 当前 `docs/adr/` 存在双 0306 冲突（project-package-exchange 与
  moving-object-trajectory-events，2026-11-29 新增）；
  `tests/test_adr_numbering_contract.py` 会红。
- 本线 ADR 使用 **0308**（`0308-pi-continuation-checkpoint-harness.md`），
  不动 0306 冲突（属已合并线的文档遗留，单列 evidence；若 review 需要
  再最小处理）。

## D6｜测试车道选择

- 本线目标子集：tests/unit/test_pi_*、tests/unit/turn_journal/、
  tests/unit/context_assembly/、tests/unit/gis_harness/、resume*、
  tests/integration/test_pi_vendor_contract.py、
  tests/integration/test_pi_schema_coercion_golden.py、
  PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py、本线新增车道。
- 不跑全仓 backend lane（BASE 既有大面积红 + 五线共享资源约束）；
  PR 披露完整门禁未证明项。
