# BASELINE — GOAL-20261201-02 GIS Semantic Readiness

- 分支：`zcode/goal-gis-semantic-readiness-20261201-20261201T162524Z`
- worktree：`/home/kevin/projects/webgis/webgis-gis-semantic-readiness-20261201T162524Z`
- 基线 master：`bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`（2026-12-01，= origin/master，PR #2315 合入后）
- vendor/pi pin：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（submodule，本线不改 vendor）
- venv：worktree 本地 `.venv`（uv, Python 3.12, requirements.lock + requirements-dev.txt）

## 远端状态（2026-12-01 fetch --prune 后）

- Open PR：仅 #2314（属性表/字段操作/空间联动，GOAL-20261130-03）→ **主权回避清单见 OWNERSHIP.md**
- 近期已合：#2315（制图直接交互）、#2313（Pi capability epoch）、#2312（参数化批量）、#2311（生成文件）、#2303（空间查询视图）、#2296（精确分区）、#2304（栅格 cube）

## 既有能力盘点（file:module 级，含状态标签）

### A. 数据语义身份证与资格链（ADR-0265/0296）— reuse/deepen
- `app/services/dataset_semantics/`（13 模块）：store(431)/builder(533)/preflight(624)/role_binding(617)/dispatch_gate(234)/provenance(423)/qualification_bridge(147)/task_scope(141)/reuse(190)/projections(222)/context_bridge(82)/locking(23)
- 五态资格 `QUALIFICATION_STATES`（gis_harness/data_qualification.py）测试锁定
- dispatch gate 接线于 tool_dispatch_service 反幻觉网关后，reason codes `DATA_QUALIFICATION_*`，fail-open + kill switch
- 维度级三态 provenance `dimension_provenance`（observed/inferred/unknown），不入语义指纹

### B. 空间语义与量纲契约（ADR-0279，GOAL-01 交付）— reuse/deepen
- `app/services/gis_harness/spatial_semantics/`（8 模块，~1800 行）：contract v1 / inspect(≤200 采样) / resolve(UTM 单带、3857 失真闭式反算、跨 AM 选带) / validate(五态 + SSC_* 20 码) / tool_gate / units
- 工具消费：buffer_analysis / spatial_join / spatial_aggregate / zonal_stats 过 `preflight_tool_input`
- `inspect_spatial_semantics` tier-1 只读 Agent 工具已存在

### C. 坐标操作 — reuse
- `app/services/coordinate_operations/`（service 1559 / execute 474 / outputs 428 / freeze 336 / candidates 333 / crs_contract 184）：官方轴序 vs always_xy 载体、实际单位、Z 保真、等价 CRS 组、typed 拒绝

### D. 量算 — reuse/deepen
- `app/lib/gis/measurement.py`(691)、`app/lib/geo_analysis/measurements.py`、`measurement_types.py`、`app/lib/gis/crs_safety.py`、`longitude.py`、`scale_semantics.py`、`uncertainty.py`

### E. 数据质量/修复 — reuse
- `app/services/spatial_quality_service.py`（SpatialQualityEngine）、`app/services/spatial_repair_pipeline.py`（8 类修复 → Derived Artifact + provenance）
- `app/services/data_quality/`、`data_preparation/`、`field_contracts/`（见子代理普查）

### F. 分析工作流信封（ADR-0284）— reuse
- `app/services/gis_harness/analysis_workflows/`：envelope v2 实测事实（extent ≤2000 扫描、result_semantics、nodata、aggregation_basis）、typed 衔接门、per-capita 分母 qualifier.field、product_gate

### G. 情境与记忆 — 不属本线主权，仅消费
- `app/services/gis_situation/`（十分区事实 + 投影）、`gis_memory/`

## Baseline 测试状态（实测）

（待后台测试完成后填写：`tests/unit/gis_harness/test_qualification_measurement_guard.py`、`tests/unit/test_measurement_semantics_v1.py` 及 dataset_semantics 全量）

## 风险

- #2314 同期开发中：upload.py / geojson_guard.py / data-sources-tab.tsx 与本线潜在共享 → 终验前重查 concurrent diff
- 五线同机并行：编译/测试错峰，pytest -n ≤2
