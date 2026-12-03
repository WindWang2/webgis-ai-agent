# DEDUP_MATRIX — 排重证据（2026-12-01 基线）

扫描：open PRs（仅 #2314）、merged 30（#2315/2313/2312/2311/2304/2303/2302/2301/2300/2299/2298/2297/2296/2295…）、ADR 至 0306、gis-harness.md、DATA_READINESS_CONTRACT.md。

| 目标能力 | 现状 | 证据 | 本线动作 |
|---|---|---|---|
| 五态资格 + 角色绑定 + 预检 | **已有** | dataset_semantics/（ADR-0296）、data_qualification.py | reuse；deepen 三级证据分级 |
| CRS 轴序/单位/Z 契约 | **已有** | coordinate_operations/crs_contract.py | reuse |
| 空间语义 preflight（SSC_*，4 工具接线） | **已有** | gis_harness/spatial_semantics/（ADR-0279） | deepen：工具覆盖面、证据分级披露 |
| 量算库 | **已有** | app/lib/gis/measurement.py、geo_analysis/measurements.py | deepen：单位权威换算 oracle、foot 变体、量纲出入一贯检查 |
| 语义指纹/失效 | **已有** | semantic_fingerprint、qualification_bridge、evaluate_reuse | reuse；补 revision 冲突回归 |
| 修复管线（几何/CRS/属性） | **已有** | spatial_repair_pipeline.py、data_quality/ | deepen：修复→同 readiness 再验证闭环回执 |
| 分析工作流信封 v2（分母 qualifier、nodata、aggregation_basis） | **已有** | analysis_workflows/（ADR-0284） | reuse |
| 属性表/字段编辑 UI | **#2314 开发中** | PR #2314 file list | 回避全部文件 |
| 空间查询视图 | **已合 #2303** | merged | 不重做 |
| 精确分区 | **已合 #2296** | merged | 不重做 |
| 批量参数化分析 | **已合 #2312** | merged | 不重做 |
| 方法实验引擎 | **已有 ADR-0300** | method_experiment/ | 不重做 |
| georeferencing | **已有 ADR-0293** | | 不重做 |
| 三级证据分级（metadata-only/sampling/真实几何）边界诚实化 | **部分** | dataset_semantics preflight 全 metadata-only；spatial_semantics inspect ≤200 采样；真实几何检查散落 | **本线核心缺口①** |
| 修复后再验证统一回执（同一 readiness 重核） | **部分** | repair 产生新 artifact，但未见自动 re-qualification 回执链 | **本线核心缺口②** |
| 量纲出入一致性（工具输入输出单位披露贯穿） | **部分** | spatial_semantics result_semantics 4 工具；其余工具族未接 | **本线核心缺口③** |
| 普通用户与 Agent 同口径就绪 UI | **部分** | Agent 有 inspect_spatial_semantics；用户面只有 data-import 质量面板（待普查确认） | **本线核心缺口④** |

结论：不重造任何已有系统；聚焦上述 4 个真实缺口 + WP10 场景矩阵补齐。
