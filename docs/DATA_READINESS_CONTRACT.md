# DATA_READINESS_CONTRACT — 数据准备与资格判定链契约（G03 / ADR-0296）

> 状态：随 zcode/goal-geodata-readiness-fabric-20261107 PR · 基线 master 585812ee4
> 权威实现：`app/services/gis_harness/data_qualification.py`（五态资格）、
> `app/services/dataset_semantics/`（身份证/预检/绑定/闸门）、
> `app/services/data_ingest/pipeline.py`（摄入管线）

## 1. 词表映射（验收词表 ↔ 仓库权威词表）

本仓库**不新增**资格枚举。任务侧的 readiness 词汇按下表映射到既有五态
（`QUALIFICATION_STATES`，G01 稳定契约，测试锁定）：

| 任务验收词 | 仓库权威态 | 依据与判据 |
|---|---|---|
| ready | `eligible` | `qualify_data_role` 全判据通过（科学前置/角色/单位/密度） |
| needs_mapping | `transform_required`（修复操作 `derive_field`/`aggregate`） | 角色绑定 ambiguous / 字段提案 needs_clarification |
| needs_reprojection | `transform_required`（修复操作 `reproject`） | CRS 判据 + `crs_safety` 等价集外 |
| needs_cleaning | `transform_required`（`repair_geometry`/`normalize`/`filter_null`） | quality issues（nodata/空值/几何无效） |
| unsafe | `blocked` | 反幻觉守护网关 BLOCK、GD-09 守卫拒绝、单位维度矛盾 |
| unavailable | `unknown`（画像缺事实）或 `SourceUnreachableError` | 画像缺席 ≠ 数据不合格；源不可达是 typed 异常非资格态 |

修复操作词表 `REMEDIATION_OPS`（8 种）与实现背书
`REMEDIATION_OP_BACKING` 在 `data_qualification.py:45-73`——经
CapabilityRegistry 对账，非平行词表。

## 2. 语义身份证（GISDatasetDescriptor，ADR-0265 扩展）

维度级证据三态（G03 GD-01）——`dimension_provenance: Dict[str, str]`：

| 维度 | observed | inferred | unknown |
|---|---|---|---|
| geometry_type / feature_count / bbox | 实际扫描 | — | 无扫描证据 |
| crs | 载荷声明/来源声明 | 坐标域识别（推导入口显式传入；**reserved——本 PR 尚无生产者传 inferred，坐标域识别入口接入时启用**） | 未声明（**不虚构 4326**） |
| fields | fields_status=explicit | — | unknown |
| temporal | has_time_field=True | — | 无证据 |
| license / attribution | 声明通道非空 | — | 缺省（"" ≠ 未知许可证名） |

契约：
- 三态封闭（`PROVENANCE_STATES`），非法值在校验器静默剔除；
- **不入语义指纹**（证据分级变化 ≠ 语义身份变化，与 license 同理）；
- 字段级置信（role_confidence 等）仍在 FieldEntry——维度级是汇总非替代。

## 3. 数据资格闸（工具分发面，ADR-0296 D4）

`app/services/dataset_semantics/dispatch_gate.py`，接线于
`tool_dispatch_service` 1.45 反幻觉网关之后：

| 记录状态 | 裁决 | 码 |
|---|---|---|
| ok + 指纹与记录面一致 | pass + `qualification_context`（crs/要素数/bbox/kind，模型可见） | — |
| ok + 期望指纹不一致 | **blocked** | `DATA_QUALIFICATION_STALE` |
| corrupt / unsupported | **blocked** | `DATA_QUALIFICATION_DESCRIPTOR_CORRUPT` |
| missing | pass + 披露 `descriptor_missing`（strict 模式 blocked） | `DATA_QUALIFICATION_DESCRIPTOR_MISSING` |

- 豁免命名空间：`ref:raster/`、`ref:profile-`、`ref:redis-unavailable-`；
- kill switch：`DATA_QUALIFICATION_GATE=0`；严格模式：`DATA_QUALIFICATION_GATE_STRICT=1`；
- 闸门 fail-open（自身异常 = 放行 + best_effort 日志）；
- 期望指纹来源：`qualification_bridge.recorded_fingerprints`（recovery
  source_fingerprints，记录面权威）。

## 4. 任务范围（GD-05）

- `preflight_multi_dataset(..., task_scope={place?, bbox?})`：
  dataset bbox 与任务 bbox 不相交 → `PREFLIGHT_SCOPE_MISMATCH`；
  bbox 未知 → `PREFLIGHT_SCOPE_UNVERIFIABLE`（披露不硬失败）；
  未声明 scope → 不检查（向后兼容）。
- `task_scope.scope_fingerprint(place, bbox)`：范围指纹（place 与 bbox 是
  不同资格粒度）；`evaluate_scope_staleness(recorded, current)`：城市/视口
  切换 → stale + 可解释 reason（消费面：MapSpec 复用门对账）。
- 零记录诚实：空 FC 源如实零要素（`feature_count=0, truncated=False`），
  绝不合成数据；源不可达是 `SourceUnreachableError` 不是空结果。

## 5. 恶意输入守卫（GD-09，`data_ingest/geojson_guard.py`）

| 输入 | 拒绝码 |
|---|---|
| NaN/±Inf 坐标（含 GeometryCollection 内层成员，复审 N1） | `INVALID_COORDINATES_NONFINITE` |
| 嵌套深度 > 64（属性树 **与** 坐标树共用） | `STRUCTURE_TOO_DEEP` |
| 单属性字符串 > 256KB | `PROPERTY_STRING_OVERSIZED` |
| 病态宽结构烧穿扫描预算 | `GUARD_BUDGET_EXCEEDED`（类型化拒绝，绝不静默跳过） |

预算语义（评审 F1 修复后）：坐标扫描（1,000,000 步/要素 ≈33 万顶点，
真实重几何不误拒）与属性扫描（20,000 步/要素）**独立预算**；任一耗尽
即类型化拒绝——不存在静默跳过检查的路径（LIFO 垫料绕过已封）。
拒绝发生在 store 之前（无 ref 铸造）。

## 6. 协作取消与幂等（GD-06）

- `ingest(..., cancel_event=...)`：阶段边界检查；store 后取消先回滚孤儿
  ref（`rollback-on-cancel` 步）；取消码 `INGEST_CANCELLED`；
- 重试幂等：同载荷指纹 dedup 复用（取消→重试不产生重复逻辑对象，测试锁定）。

## 7. 既有 API 兼容性证据

- `QUALIFICATION_STATES` 五态词表 characterization 测试锁定（本 PR 未增删）；
- `preflight_multi_dataset` 新参数全部缺省，旧调用行为逐位不变（scope 不
  检查测试锁定）；
- `IngestPipeline.ingest` 新参数（license/attribution/cancel_event）全部
  缺省 None；`IngestResult` 新字段缺省空——`to_dict()` 键值 `None` 化向后
  兼容；
- 上传路由表单新字段可选；`GISDatasetDescriptor` 新字段默认空 dict，
  旧载荷 from_dict 兼容（无迁移）；
- 既有 43 项 qualification/ingest 测试与 113 项 dataset_semantics/explorer
  测试全绿（见 LOOP_LEDGER）。

---

## 8. 统一就绪投影与双入口（GOAL-20261201-02，ADR-0314）

`app/services/dataset_semantics/readiness_projection.py`（`dataset-readiness.v1`）
把既有权威组合成**同一份**会话级裁决，Agent 与普通用户消费同源：

- 组合：`collect_session_evidence`（descriptor 记录面）→ `session_role_binding`
  （角色）→ `preflight_multi_dataset`（**显式下传** `analysis_kind` 与
  `task_scope` —— 修复此前唯一调用点不传导致的密度/范围判据生产休眠）→
  可选 tier-2 `build_profile_for_payload`（单趟有界扫描 ≤50k 行；值样本 ≤200/字段）；
- `verdict`（ready/gaps/unknown/blocked）是**便捷聚合**，权威细粒度读
  `preflight`/`refs`/`roles` 字段本身；`unknown` 绝不等于 pass；
- 证据分级 `evidence_tiers`：descriptor/preflight = metadata；
  quality = bounded_sample（opt-in）或 not_run；
- 跨会话 ref → `not_in_session`（fail-closed，不泄露存在性）；证据面不可用 →
  `EVIDENCE_UNAVAILABLE` + unknown。

入口：

| 入口 | 位置 | 鉴权 |
|---|---|---|
| Agent 工具 | `inspect_dataset_readiness`（tier-1 只读，capability `dataset_profiling_quality`） | 会话上下文注入 |
| REST | `POST /api/v1/dataset-readiness/preflight` | SEC-08 会话所有权（登录 user_id / 匿名 X-Session-Token） |
| UI | 侧栏数据源检视器 `ReadinessPanel`（zh/en `dataReadiness`） | 同上（owner token 透传） |

## 9. 修复 → 同一 readiness 再验证（`remediation-receipt.v1`）

`app/services/dataset_semantics/remediation_receipt.py`，接
`repair_spatial_dataset` 工具与 `POST /projects/{id}/repair`（加性、fail-open）：

- before/after 双画像（`build_profile_for_payload`，bounded）；
- `resolved` 仅在再评 gate=ready 且 addressed 码清零时成立；unknown →
  `unresolved`（证据不足不冒充解决）；blocked → unresolved；
- 预览锚（`expected_content_digest`）≠ 执行输入锚 → `conflict`（旧预览的
  修复不得标 resolved）；
- 修复产物 best-effort 铸造 descriptor 入语义 store（失败披露
  `descriptor_error`，不否定修复产物）；
- 有界状态（status/after_gate/version）随 artifact metadata 持久化。

## 10. 量算/单位权威与执行面证据（ADR-0314 D1/D2/D6）

- 单位：`app/lib/gis/unit_authority.py`（Fraction 精确定义；
  `ft`=0.3048、`ft_us`=1200/3937、`acre`=43560 ft²；封闭词表 + 换算链）——
  spatial_semantics 距离/面积词表、measurement CANONICAL_UNITS、terrain Z
  词表全部路由到此；词表外仍 fail-closed；
- 量测：`measure_distance`/`measure_area` 主值为 WGS84 椭球测地，
  球面近似仅作交叉核对（`measurement_evidence.sphere_delta_pct`）；
- 执行面：`temporal_change` 披露跨快照量纲裁决
  （`temporal-semantics.v1`：field_missing/kind_changed/unit_changed/
  scale_suspect≥100×/unverified/consistent）；`zonal_stats` 栅格侧披露
  crs/分辨率/nodata/对齐关系与「非面积加权」；`overlay_analysis` 与
  `spatial_join` 同款双层 preflight；
- 出版：`publication-readiness.v1`（记录面指纹 vs store 当前头：
  fresh/stale/descriptor_missing/not_ref；fail-open 不阻断，stale 不静默）。
