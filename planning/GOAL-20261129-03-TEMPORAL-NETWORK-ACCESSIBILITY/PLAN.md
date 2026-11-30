# PLAN — GOAL-20261129-03｜时变交通网络、公共服务可达性与供需分析

状态图例: implemented / partial / absent / blocked / superseded —— 逐条在 DECISIONS.md 裁决并给文件:行证据。
本 PLAN 是活文档：每个 WP 完成后更新状态与证据指针。

## WP → 验收 → 依赖

### WP1｜时间网络数据契约与资格
- 内容: `app/services/network/temporal/`（暂定名，落点按实读裁决）新增时间网络契约：时刻表（stops/trips/routes/stop_times/calendar/calendar_dates 合法组合）、服务日/时区/跨午夜/DST 规则、边通行窗口、piecewise FIFO 分时道路成本、设施开放区间与容量/需求时段、图版本与来源许可。
- 资格规则: 非 FIFO 输入显式拒绝或用可证明算法；25:xx GTFS 时间、缺表、重复 ID、停站顺序错误 → typed 拒绝；限制文件/行数；安全 CSV/ZIP（路径穿越/大小上限）。
- 验收: 契约单测 + 非法输入 typed 拒绝测试 + 合成 GTFS fixture（明确版本/许可标注）。
- 依赖: 无（首切片）。

### WP2｜精确时变最短路 + 多模式连接
- 内容: FIFO earliest-arrival 道路搜索（time-dependent Dijkstra，可证明 FIFO 约束）；公交 CSA 或 RAPTOR（按数据结构裁决）；步行连接、换乘上限、候车、方向、可达时间；完整几何存 ref、路径摘要有界。
- 验收: 小图穷举/时间展开图 oracle；FIFO 违例、边封闭、跨午夜、错过班车、无路径、zero-duration 边、绕路（最短距离≠最短时间）用例全绿。
- 依赖: WP1。

### WP3｜时段可达性、供需与公平性
- 内容: 多 departure windows 的可达性/OD/等时圈/服务覆盖；复用 2SFCA/E2SFCA 框架做分时供给；可达机会指标与容量分配分离；区县/组群覆盖差异指标。
- 验收: 固定时段小图人工手算（4–8 需求点）与实现一致；指标口径单测；无数据不产出公平性结论。
- 依赖: WP1、WP2。

### WP4｜执行计划、性能与增量复用
- 内容: durable jobs 批量求解；cache key 含网络/时刻表版本、departure/timezone、mode、算法版本与指纹；时间敏感结果不得复用静态 cache；OD 预估与超大拒绝/分批。
- 验收: cache 语义测试（不同 departure 不命中）；取消/断点重启仅复用已完成纯节点；静态行为回归；route/批量耗时报告（not_measured 如实标注）。
- 依赖: WP2、WP3。

### WP5｜UI+Pi 专业工作流与地图
- 内容: temporal 工具 descriptor（合法 deferred exposure、Pi 先发现后调用）+ 前端 network 时变子面板（departure/时段、方式、步行半径、换乘上限、营业时间、阈值）+ 地图 route/等时圈/覆盖专题层与早晚对比。
- 验收: 同一领域服务双入口一致性；手动设定时间与 Agent 下一轮共用版本；导出含完整时间条件与数据版本。
- 依赖: WP1–WP4。

### WP6｜验收场景 J1–J4
- J1 合成公交时刻: 8:00 vs 8:20 最优路线不同、跨午夜、错过班车、换乘等待 → 实际地图路径+到达时间。
- J2 成都教育/医疗（合成/授权数据）: 步行+公交 15/30 分钟覆盖、营业/容量变化、人工可核算需求点、主题图与分时表一致。
- J3 真 Pi+backend+browser 自然语言旅程: 规划→选时段→计算→地图图例→导出；普通 UI 可复现；记录 stub 模型。
- J4 对抗: 权限、无效 GTFS、non-FIFO、stale ref、取消并发、跨会话隔离、超预算拒绝。
- 依赖: WP5。

## 基线裁决（当前 HEAD 复验）

- [ ] GIS_MANIFEST_STRICT=1 启动是否仍被他线 dangling capability_id 阻断（#2298 披露）
- [ ] test_sse_contracts 词表测试是否仍红（#2298 披露）
- [ ] api-docs 漂移是否仍在（813→831）
- [ ] 本线新增工具必须 0 新增 dangling；共享故障只记 evidence

## 完成条件（对应 goal 第 7 节）

1. ≥1 种真正按时间变化的道路求解 + ≥1 种时刻表公交求解，oracle 可验证到达/等待/方向/不可达
2. 可达性/供需指标在明确时间口径下可复现，地图+表格+Pi/UI 双入口展示；容量、覆盖、可达机会不混用
3. 原 network API、静态算法、#2292 轨迹工具保持稳定
