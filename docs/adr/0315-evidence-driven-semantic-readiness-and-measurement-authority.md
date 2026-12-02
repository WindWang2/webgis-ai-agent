# ADR-0315：证据驱动的多源语义就绪与量算权威（GIS semantic readiness）

日期：2026-12-01 · 状态：已实现 · 关联：GOAL-20261201-02、ADR-0265（语义身份证）、ADR-0279（空间语义与量纲契约）、ADR-0296（数据就绪资格链）、ADR-0207（量纲语义）、ADR-0274（三维量测）

## 背景与问题

2026-12-01 基线（master `bdda4a03c`）已有成熟但**彼此未闭环**的就绪能力：
`dataset_semantics`（descriptor/角色绑定/预检/dispatch gate）、
`gis_harness/spatial_semantics`（CRS/单位/SSС 工具门，4 工具接线）、
`coordinate_operations/crs_contract`（轴序/单位/Z 契约）、
`data_quality`（规则引擎/修复管线）、`analysis_workflows`（信封 v2）。
实证出的真实缺口（详见 `planning/GOAL-20261201-02-GIS-SEMANTIC-READINESS/CALLGRAPH.md`）：

1. `preflight_multi_dataset` 唯一生产调用点从不传 `analysis_kind`/`task_scope`
   —— 密度分母与任务范围两条判据生产休眠；
2. 修复执行（工具/REST）产出新 ref 后**从不复评**，`resolved` 无从谈起；
   `repair_transaction` 的 verify 段零生产调用点；
3. 量算/单位权威三处分裂：`CANONICAL_UNITS` 无 foot、距离词表仅 m/km、
   crs_contract 只披露不换算；国际英尺 vs US survey foot 无权威换算层；
4. `OGC:CRS84` 因前缀未归一被 preflight 误判与 EPSG:4326 不一致；
5. 反经线 bbox 朴素区间判定会伪报 disjoint；分类字段同名产假单位缺口；
6. `temporal_change` 跨期单位/口径漂移静默；`overlay_analysis` 缺兄弟工具
   已有的逐层 preflight；`zonal_stats` 栅格侧 not_evaluated；
7. 出版链不核对记录面 descriptor 指纹（stale 语义可静默出版）；
8. 普通用户 UI 无任何就绪渲染 —— 裁决只到 Agent/LLM。

## 决策

**不新建第二资格词表/第二坐标引擎/平行 gate**。全部改动 = 既有权威的
加性接线、证据分级诚实化与闭环回执：

| 决策 | 内容 | 落点 |
|---|---|---|
| D1 单位权威 | `unit_authority`：Fraction 精确定义（ft=0.3048、ft_us=1200/3937、acre=43560 ft²），封闭词表 + 换算链；spatial_semantics/measurement/terrain 因子全部路由到此 | `app/lib/gis/unit_authority.py` |
| D2 量测主值 | measure_distance/area 主值改 WGS84 椭球测地（pyproj.Geod），球面近似仅作交叉核对披露（`measurement_evidence`） | `app/tools/annotation.py` |
| D3 统一就绪投影 | `dataset-readiness.v1`：descriptor 记录 + 角色绑定 + preflight（显式下传 analysis_kind/task_scope）+ 可选有界抽样质量 gate；`verdict` 是确定性便捷聚合，权威细粒度仍读字段本身；unknown ≠ pass | `app/services/dataset_semantics/readiness_projection.py` |
| D4 双入口同源 | Agent 工具 `inspect_dataset_readiness`（tier-1 只读）与 REST `POST /api/v1/dataset-readiness/preflight` 调用同一投影函数；SEC-08 会话所有权守卫 | `app/tools/semantic_tools.py`、`app/api/routes/dataset_readiness.py` |
| D5 修复闭环 | `remediation-receipt.v1`：before/after 统一质量画像（单趟有界 ≤50k 行步长采样；值样本 ≤200/字段）+ 预览锚冲突（conflict）+ 修复产物 descriptor 铸造；`resolved` 仅在再评 gate=ready 且 addressed 码清零时成立；unknown → unresolved | `app/services/dataset_semantics/remediation_receipt.py`，接工具/REST/artifact metadata |
| D6 执行面证据 | overlay 双层 preflight（与 spatial_join 同款）；temporal_change 跨快照量纲裁决（field_missing/kind_changed/unit_changed/scale_suspect≥100×/unverified/consistent）；zonal 栅格侧有界元数据（crs/分辨率/nodata/对齐/非面积加权披露） | `app/tools/{advanced_spatial,temporal_tools}.py` |
| D7 出版披露 | `publication-readiness.v1`：逐 geojson 源对账记录面指纹 vs store 当前头（fresh/stale/descriptor_missing/not_ref），fail-open 不阻断但 stale 不静默 | `app/services/publication_export.py`、series 出版链 |
| D8 预检诚实化 | CRS 前缀归一（OGC:CRS84/URN 等价 EPSG:4326）；反经线贴边 bbox 降级 unknown；分类/序数字段不参与单位冲突判据 | `app/services/dataset_semantics/preflight.py` |
| D9 UI | 侧栏数据源检视器内嵌 `ReadinessPanel`（与 Agent 同投影；loading/error/empty/采样开关/键盘可达；zh/en 新 namespace `dataReadiness`） | `frontend/components/readiness/` |

## 不变量

- 证据分级显式（`evidence_tiers`：metadata / bounded_sample / not_run）；
- 失败/冲突/证据不足保留原资产与可追溯状态（before/after digest、reason codes）；
- 加性兼容：新参数/新字段全部缺省缺席 = 基线行为；词表扩展（ft/ft_us）不放宽
  fail-closed 纪律（词表外仍 ValueError）；
- 只读工具零持久写；跨会话 ref 一律 `not_in_session`/404（不泄露存在性）。

## 后果

- 修复/量测/出版三条链首次共享同一 readiness 证据面；
- 代价：修复与抽样多一次有界扫描（单趟 ≤50k 行步长采样，独立于修复本身的扫描），
  以 `evidence_tier` 披露；纯 metadata 路径不扫描数据；
- 回退：revert 本 PR，无 schema 迁移（全部加性）。

## 验证

`tests/unit/gis/test_unit_authority.py`（精确分数 oracle）、
`tests/unit/tools/test_annotation_geodesic_oracle.py`（Simpson 子午线弧/闭式带面积）、
`tests/unit/dataset_semantics/test_readiness_projection_v1.py`、
`test_remediation_receipt_v1.py`、`test_wp10_scenarios_v1.py`（成都双口径手算/
反经线/并发）、`tests/unit/tools/test_execution_evidence_wiring.py`、
`tests/unit/test_publication_readiness.py`、
`frontend/components/readiness/readiness-panel.test.tsx`。
