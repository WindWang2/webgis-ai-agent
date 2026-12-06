# DECISIONS — 逐条裁决（判定以 ADR/描述符/本体为准，不以「变绿」为准）

## WP4 性能基准域

1. **geocompute 复用 0/50（test_data_control_plane_v5::test_dag_50_and_100_node_completion_and_reuse、test_geobench_v3::test_executor_reuses_nodes_on_second_identical_run）→ 测试过期（契约已变）**。
   根因：`f1a53effb`（SEC 加固）引入 `cache_owner_isolated`——owner 域 `anonymous` 按设计绝不入复用库（executor.py:197 注释明示 SEC 语义）；两基准以匿名身份 `execute_plan(plan)`。修复：基准以显式 `caller={"user_id": ...}` 执行（SEC 不变量零弱化）。
2. **corpus 冻结表/矩阵更新 ×3 → 显式重新审计（docstring 授权路径），非照抄运行时**：
   - od-flow/od-matrix nominal_polygon `degraded→preferred`、工具类 `(geojson_fc,stats,table)→(geojson_fc)`、预算 `5120→8192`：ADR-0092 D7（`0e40829e0`）明示「网络成本矩阵不是流量前置」→ stats/table 类工具移出 OD 计划；od_flow_edges 随 atomic OD product lifecycle 有意扩 operation 面（schema 实测 6805B+1004B=7809B）。20/22 行与冻结表吻合，仅 polygon 行/工具类行漂移。注：schema 预算放宽的根治（od_flow_edges 描述符瘦身）属 `app/tools/flow_tools.py` = P5 占用面，本波不动。
   - rs-cube-joint-analysis 工具类 `geojson_fc→analysis_artifact`：**在校准提交 `6777ad508` 上复现实证** resolved 类当时已是 {stats,list,analysis_artifact}（4537B≤5120）——该行按更早编译器状态撰写、校准时即陈旧；geojson_fc 在当前链从未解析。
   - **未更新（记录为残余）**：hotspot-significance geometry_line `degraded vs minimal`——校准提交实测该行由 reroute→point_density（getis 几何阻断）达成 'degraded'；现 getis 已按冻结表应然语义放宽（修复 spatial-regression/local-autocorr 的 point 行，它们在校准提交实测为红=应然语义），两族对 line 语义诉求冲突（spatial-regression-line 需 getis-on-line=minimal，hotspot-line 需密度回退=degraded）。正确机制=按**触发条件**求值已声明回退（getis 声明 fb→visual_density 且 kde_contours 已在计划；terrain DEM_WF_POLICIES 同机制但冻结行要求 minimal 优先）——需逐策略触发求值设计，属审定级特性改动，非最小修复；武断实现将翻转 slope/hillshade 等 20+ 绿行。证据链完整（12-04 CI 同红、机制分析如上），归属后续专项。
3. **统计 KNN 族 recipe 几何门放宽（global_moran/local_moran/geary/getis/general_g）→ 产品回归修复**：`required_geometry=["Polygon","MultiPolygon"]` 与 (a) 算法描述符（narrated 实现内部 to_utm_gdf 自动投影 + KNN k=8 权重，crs_class=GEOGRAPHIC_OK）、(b) 本体任务 geometry_expectations=("polygon","point")、(c) 冻结表（moran 在 point 数据上 degraded 而非换方法）三者矛盾；点数据被硬阻断后 reroute 到 point_pattern_quadrat（换统计量）。修复：四族 recipe 几何门清空/注释，降档由角色级资格裁决承担（实验证：nominal_point 契约与冻结表逐字节吻合 11/12，第 12 例 missing_required_field 由 reroute 抑制后同样吻合）。
4. **plan_candidates reroute 语义收窄（science_blocked 不再改选）→ 产品回归修复**：`science_blocked` 仅源于 on_violation="block_method" 的义务（workflow_schema 只收 block_method 进 method_blockers），其 DSL 语义=「保留方法、tier=blocked、披露」（compile 侧 fallback 消费 blocked_reasons）；改选=悄悄回答另一个问题。既有 reroute 测试（test_reroute_disclosed_when_semantic_top1_blocked）只锁 data_blocked 场景，不受影响。缺失数值字段的 autocorr 显式编译实证：tier=blocked + 冻结表逐字节吻合。
5. **planner memo（test_manifest_same_content_recompile_keeps_memo）**：单独跑绿；全量集待复验（顺序耦合假设）。→ 见 LEDGER 后续轮。
