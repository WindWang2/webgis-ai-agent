# CALLGRAPH 证据 — WP01（子代理普查 B：测试/前端/API/store 面 + 主代理一手阅读）

## 权威调用图（实测，file:line）

```
数据进入 → ingest/upload (geojson_guard GD-09)
  → descriptor 铸造 builder.derive_descriptor/with_fingerprints（≤200 采样/字段）
  → DatasetSemanticStore（文件内容寻址 head.json+fingerprint.json，≤8 版本，锁 locking.py）
  → role_binding（ambiguous/not_found/not_authorized/partial/stale）
  → data_qualification.qualify_data_role（五态 + scientific/unit_dimension/semantic 守卫）
  → preflight_multi_dataset（metadata-only 七判据，unknown≠pass）
  → dispatch_gate.evaluate_dispatch_data_gate（tool_dispatch_service.py:851-892，
     pass 附 qualification_context / stale|corrupt BLOCK / missing 披露）
  → 工具执行（4 工具过 spatial_semantics preflight_tool_input：buffer/spatial_join/
     spatial_aggregate/zonal_stats；blocked → SpatialSemanticBlocked → ValueError）
  → 结果：ref + qualification_context + spatial_semantics 证据块
  → MapSpec 绑定（mapspec_store.py:321-376 descriptor_fingerprint 加性证据；
     :393-470 H08 rebind 门 evaluate_reuse_with_history + task_scope CAS）
  → publication（_structural_fingerprint 含 fingerprint —— 仅身份用途，无资格门）
```

## 关键服务实测清单

| 能力 | 位置 | 状态 |
|---|---|---|
| 五态资格 | gis_harness/data_qualification.py:404 qualify_data_role | ✅ 已有 |
| 量纲守卫（count≠density、rate 需时间证据） | 同上 _unit_dimension_guard:320 | ✅ 已有（仅 harness 面） |
| 修复事务状态机（verify/rollback/residual） | data_quality/repair_transaction.py:376-463 | ✅ 实现完整但 **0 生产调用点** ❗ |
| 生产修复路径 | app/tools/project_tools.py:384 repair_spatial_dataset；app/api/routes/project.py:1238 POST repair | ⚠️ 直调 execute_repair，无修复后再核 |
| 数据质量规则引擎 | data_quality/rules.py（16 规则型）+ engine.py 持久化 | ✅ 已有；**无单位/量纲规则型** ❗ |
| 时区/单位/角色语义检查 | data_quality/semantic_checks.py（timezone_missing/unit_ambiguous/...） | ✅ 已有 |
| REST /data-quality/* | app/api/routes/data_quality.py（evaluate/reports/autofix/profile） | ✅ 已有 |
| preflight REST 面 | **不存在**（只内嵌 compile_workflow_semantics 工具）❗ | 缺口 |
| 前端 readiness 渲染 | **不存在**（import-workbench 只有批次回执；dataset-inspector 只有裸 descriptor 事实）❗ | 缺口 |
| Agent 检视工具 | inspect_spatial_semantics（spatial_semantics_tools.py:38）、profile_dataset_semantics（semantic_tools.py:144）、compile_workflow_semantics（:284） | ✅ 已有 |
| 量测工具 | measure_distance/measure_area（app/tools/annotation.py:107,159）haversine/球面，松 sanity-band oracle，无轴序守卫 ❗ | 缺口（深化） |
| publication 资格门 | 无（仅 fingerprint 身份）❗ | 缺口 |
| descriptor store CAS 并发测试 | 无直接测试 ❗ | 缺口（回归补齐） |
| 反经线 in dataset-semantics preflight | 无 ❗（coordinate_ops + spatial_semantics 有） | 缺口（回归补齐） |

## 量纲缺口（一手核实）

- `spatial_semantics/units.py`：距离仅 m/km；面积仅 m²/km²/ha。**无 foot / US survey foot /
  acre 权威换算**；crs_contract.py:8 明言「metre / US survey foot / degree 的换算因子原样披露，
  不做静默换算」→ CRS 层能检测 ftUS 但无权威换算服务衔接量算参数。
- coordinate_operations 测试已有手算 ftUS=0.30480060960121924 oracle（test_kernel_and_candidates.py:126）
  → 权威因子在测试里，不在生产代码里。
- measure_distance/measure_area 无 geodesic 对照、无轴序防御。

## 结论 → 工作包落点确认

1. **R1 修复→再验证闭环（G2）**：把 repair_transaction 的 verify 段接进生产 tool+REST 修复路径，
   产出统一 readiness recheck 回执（resolved 仅在再核通过时）。
2. **R2 统一 readiness 投影 + REST 面（G1/G4）**：新端点（bounded、owner-scoped）汇聚
   qualification + preflight + spatial_semantics + quality gate，普通用户 UI 与 Agent 同源同口径。
3. **R3 线性/面积单位权威（G3）**：international foot vs US survey foot 精确定义 + 独立数值
   oracle；接入 CRS 轴单位披露与量测工具；data-quality 增补单位量纲规则型（若 rules 架构允许加性扩展）。
4. **R4 量测工具深化（G3）**：geodesic 对照披露 + 轴序守卫 + 独立 oracle。
5. **R5 publication readiness 门（G4/诚实化）**：发布时读资格证据，stale/blocked 披露（按既有
   fail-open 纪律或 strict bit）。
6. **R6 回归补齐**：descriptor store 并发 CAS、反经线 bbox、ftUS 量纲规则、publication 门。

## 子代理 A 补充实证（2026-12-01）

1. `preflight_multi_dataset` 唯一调用点 semantic_tools.py:427 **从不传 analysis_kind/task_scope**
   → PREFLIGHT_DENSITY_NEEDS_DENOMINATOR 与 PREFLIGHT_SCOPE_MISMATCH 生产休眠 ❗
2. 五态资格仅 compile/finalize 时（workflow_compiler.py:281、planner.py:1946 best-effort）；
   原始工具执行路径无资格裁决，unknown≠pass 契约在执行面不可达 ❗
3. 量算三权威不协调：spherical（annotation.py:53-92）/ 单 UTM 平面（core.py:646，
   >6° 仅 log :607-615）/ geodesic（aggregation.py:250-298）。buffer/length 无测地选项。
4. foot 词表三处不一致：CANONICAL_UNITS 无 foot（measurement.py:101-119）；距离词表 m/km
   （units.py:26）；crs_contract 披露 US survey foot（crs_contract.py:8,171-179）；terrain Z
   仅国际 ft 且明确排除 ftUS（measurements.py:92-94）❗
5. measure_area/distance：自述近似球面公式、无 spatial_semantics/scientific_evidence 证据块。
6. preflight 单位冲突 = 裸字符串相等（preflight.py:422-425）→ "m" vs "meter" 假冲突；
   CANONICAL_UNITS 规范化未接入。
7. zonal_stats raster 侧显式 not_evaluated（advanced_spatial.py:132-140）；无面积加权语义披露。
8. temporal_change 无逐快照单位溯源（change.py:47-97）——万人 vs 人跨期静默失真 ❗
9. overlay_analysis 缺 spatial_join 同款逐层 preflight（advanced_spatial.py:2278 vs 2361）。
10. 修复后无任何生产路径重跑 preflight/qualification（与 B 报告一致）❗
11. spatial_aggregate count 路径无 rate_kind 标注（aggregation.py:352-355 有 ratio 词但默认
    count 路径裸计数）。
12. dispatch gate 对无语义记录数据 pass+披露（tier-0 证据直接进分析，除非 STRICT=1）。
