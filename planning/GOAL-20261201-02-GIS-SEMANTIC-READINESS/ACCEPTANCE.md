# ACCEPTANCE — WP12 验收矩阵（GOAL-20261201-02）

| 验收锚点 | 证据（测试/代码） | 状态 |
|---|---|---|
| ≥6 工具族消费同一就绪/量纲证据 | buffer_analysis（preflight+ft 换算+spatial_semantics）；spatial_join；spatial_aggregate（preflight+分母）；zonal_stats（preflight+栅格元数据）；overlay_analysis（双层 preflight）；measure_distance/measure_area（测地+证据）；temporal_change（量纲溯源）；repair_spatial_dataset（再验证回执）；inspect_dataset_readiness（投影本体）——共 9 族。证据：`test_foot_units_wiring`、`test_execution_evidence_wiring`、`test_annotation_geodesic_oracle`、`test_repair_readiness_recheck`、`test_readiness_projection_v1` 等 | ✅ |
| ≥3 类数据形态 preflight→实际分析 | ① vector inline：overlay/buffer 工具链（真实 registry dispatch）；② vector ref：会话 ref 投影+有界抽样+修复产出 descriptor（store 集成）；③ raster：zonal raster 侧元数据 + nodata 披露（rasterio fixture）。证据：`test_execution_evidence_wiring::TestOverlayPreflightWiring/TestZonalRasterSideFacts`、`test_readiness_projection_v1`、`test_scenarios_chengdu_v1` | ✅ |
| ≥2 种真实修复→再验证链 | ① make_valid（自交 bowtie → invalid_geometry resolved）；② make_valid+remove_empty（空几何剔除 → resolved/partial）。证据：`test_repair_readiness_recheck.py` | ✅ |
| 1 条不可修复诚实拒绝链 | 空数据集 EMPTY_PAYLOAD（non-repairable）→ after_gate=blocked → `unresolved`，绝不 resolved。证据：`test_unfixable_dataset_honest_unresolved` | ✅ |
| 1 条普通用户+Agent 同口径旅程 | REST `POST /dataset-readiness/preflight` 与 Agent 工具 `inspect_dataset_readiness` 调用同一投影函数；测试断言 verdict/refs/evidence_tiers 完全一致。证据：`test_agent_tool_matches_route_projection`；UI 组件消费同一响应形状（`readiness-panel.test.tsx`） | ✅ |
| 科学 oracle | 单位精确分数（Fraction）/pyproj 轴交叉核对；椭球测地（Simpson 子午线弧、闭式带面积、赤道解析弧）；成都双口径手算（2/km²、4/万人）；反经线最短弧；ft buffer 测地半径。证据：`test_unit_authority`、`test_annotation_geodesic_oracle`、`test_wp10_scenarios_v1`、`test_execution_evidence_wiring` | ✅ |
| 权限 | 投影 REST SEC-08 属主守卫（守卫先于投影测试）；跨会话 ref → not_in_session；exporter readiness 评估前 verify_session_owner；跨租户 ref 不进报告。证据：`test_dataset_readiness_route`、`test_pdf_export_auth`（既有）、`test_role_binding_v1`（out-of-scope） | ✅ |
| revision / stale | descriptor store 并发写回归；preview 锚冲突 → `conflict`；role stale → 不 ready；publication stale 源披露。证据：`test_wp10_scenarios_v1::TestScenario7StoreConcurrency`、`test_remediation_receipt_v1`、`test_readiness_projection_v1::test_stale_role_binding_downgrades_ready`、`test_publication_readiness` | ✅ |
| 异常/降级 | 证据面不可用 → unknown/EVIDENCE_UNAVAILABLE；抽样失败 → unknown；descriptor 铸造失败 → descriptor_error 不否定修复；出版评估 fail-open；不可读栅格 → honest error。证据：对应测试族 | ✅ |
| 兼容 | 新参数/字段缺省 = 基线行为；payload 键保留；词表扩展不放宽 fail-closed；OpenAPI additive 快照刷新；旧客户端不受影响（route response extra 字段 optional）。证据：`test_api_compatibility`、`test_preflight_v1`、全量受影响回归 | ✅ |
| 不新增平行字段编辑器/不占 #2314 文件 | 与 #2314 文件交集为空（`comm` 验证）；无属性表/字段编辑实现 | ✅ |
| 独立 review | R1（P1×3/P2×4/P3 若干）→ 修复 → R2 验证 P1 全修复 + 1 项 P2 残留 → 修复 → R2 终审（见 REVIEW.md） | ✅ |

## 已知限制（诚实披露）

1. 修复预览锚：仓库暂无独立"修复预览"端点产出规范 `expected_content_digest`；
   调用方可从上次执行回执的 `content_digest_before` 取证，或省略（不检测冲突）。
2. 出版 freshness 以记录面 descriptor 指纹 vs store 头为准；in-place ref 编辑
   不改 descriptor 的数据内容变更不在该判据内（已在契约文档注明）。
3. `task_scope` 对 RFC 7946 倒置 bbox 只能给 unverifiable（不实现跨线范围判定）。
4. 全量 Playwright 浏览器旅程未新增（UI 由组件测试 + REST 路由测试覆盖；
   仓库 e2e 需要独立 stub 服务与浏览器栈）。
5. 基线既有红灯未修（clean origin/master 复现）：详见 TESTS.md；本线不集中
   修其他线 issue。
