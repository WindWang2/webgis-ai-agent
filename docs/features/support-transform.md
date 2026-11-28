# 统计支撑转换（Support Transform，GOAL-20261128-02）

面→面统计支撑转换（areal interpolation / MAUP 重编）：把旧区划面上的可加
总量（人口/户数/设施计数）按 ∩面积权重（Tobler 1979）转换到真分区目标层
（新区划/规则网格），产出**估计语义显式标注**的目标面要素层。UI 与 Pi
工具共用同一 service 实现（零分叉）。

- 数值内核：`app/lib/geo_analysis/support_transform.py`（唯一数值权威；
  手算 oracle conformance）
- 合同/编排：`app/services/support_transform/`（contracts 封闭词表 /
  eligibility 纯几何裁决 / plan 内容 hash / execute 指纹复核 /
  compare 描述性协议 / service 薄编排）
- 工具面：`support_transform_inspect` / `support_transform_plan` /
  `support_transform_execute` / `support_transform_compare`（tier=2，
  statistics 域）
- 路由：`/api/v1/support-transform/sessions/{session_id}/
  {inspect,plan,execute,compare}`
- 前端：`frontend/components/support-transform/support-transform-panel.tsx`
- 算法登记：`interpolation.support_transform`（`docs/science/
  ALGORITHM_CATALOG.md` 面插值族；出处 `tobler1979`）

## 方法与假设

- 权重 = ∩面积 / 源面积（面积守恒重分配）；源面内部密度均质是方法上界；
- 只作用于**面积可加语义**（extensive/count）；率字段 = 分子、分母各自
  转换后逐目标相除，绝不直接面积加权率值；
- 分母 ≤ 0 或缺失 → 率 = null（no_value：零分母不是零率，不冒充 0）；
- 整数计数可用最大余数法舍入（余数并列按 target_id 升序决胜），
  float 估计值恒在场；
- plan_id = sha256(合同 + 内核版本 + 容差 + 双层指纹)——输入几何/合同
  任何变化都换计划，execute 复核指纹漂移（`version_drift` 拒绝）。

## 限制（诚实边界）

- **估计非观测**：产物 estimate=true 恒在 metadata；逐目标携带
  `{field}_coverage` / `{field}_method` 标签，不可删；
- **真分区要求**：目标层任一两两相交面积 > tolerance →
  `target_overlap` 结构化拒绝（边界接触面积≈0 不算重叠）；
- **单 UTM 带**：经度跨度 > 6° 或 |lat| > 84° → `extent_unsupported`
  诚实拒绝（跨带/极区面积失真可达数十个百分点，v1 不近似）；地理输入
  经 to_utm_gdf 自动投影后执行，工作帧记入 `lineage.area_crs`；
- **残差不强行守恒**：目标层未覆盖的源区域全部进残差账本，
  `source = target + residual` 恒等式逐字段闭合；
- **比较协议描述性**：不做跨尺度显著性检验、无概率设计绝不生成置信
  区间（回执 `descriptive_only=true`）；
- 率语义（每万人学校数等）v1 工具面不合成：分子/分母分别转换后由字段
  层计算，点计数走既有 `spatial_aggregate`（点真值精确聚合）。

## Journey 示例（tests/unit/support_transform/test_tools_e2e.py）

J1（oracle 全链）：旧区划 3 面（pop/households，EPSG:32648 米制 oracle）
→ 新区划 3 真分区，`support_transform_execute`（confirm 两段式）→ 每目
标 pop 与手算 oracle 一致（1e-6）；学校点层经 `spatial_aggregate` 聚合
到同目标（分母 = 转换后 pop），断言分子（numerator）与分母同场。

J2（MAUP）：同源 × 1km 4×4 / 2km 2×2 精确嵌套网格 →
`support_transform_compare` → 嵌套验证通过（nested_aggregation）、
Spearman=1（单调构造）、每变体守恒误差≈0、回执无 confidence/ci95。

J3（部分覆盖）：目标层只盖源域一半 → 残差 > 0，
`source = target + residual` 恒等式断言，残差账本在场。

J4（负例矩阵）：rate 语义 / EPSG:4326 跨带直喂 / 重叠目标 / NaN 值字段
全部结构化拒绝（typed reason_code：`not_areally_additive` /
`extent_unsupported` / `target_overlap` / 缝级 NaN 闸 +
内核 `non_finite_value`（inf）与 NaN→missing 披露）。

J5（幂等存储）：同 session 两次 execute（none vs largest_remainder）→
两次产物 ref 不同、旧产物仍可读、回读值不同。

J6（会话隔离）：他 session 的 ref 在本 session 不可见 → 生产 dispatch
缝直接拒绝；REST 层归属守卫见
`tests/unit/support_transform/test_rest_journey.py`（未归属 → 404
Session not found，跨租户掩蔽）。
