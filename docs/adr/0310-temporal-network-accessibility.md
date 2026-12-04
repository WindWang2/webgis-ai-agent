# 0310. 时变交通网络、公共服务可达性与供需分析 Harness（temporal network 域）

**Date:** 2026-11-29
**Status:** 已实现（2026-12-03 状态回填）
**落地证据:** WP5-WP6 台账 + ADR 文档（454f8ccb7）经 PR #2300（goal-temporal-network-accessibility-20261129）合入 master；实现域 `app/services/temporal/`（engine/aggregation/change/filter）在库。
**Branch:** `zcode/goal-temporal-network-accessibility-20261129-20261129T140122Z`
**Baselines:** master `5c3d95a4f` · ADR-0099 §34（算法/能力域包）· ADR-0103（tool descriptor/registry 契约）· ADR-0052（durable job 纪律）· ADR-0284（typed artifact envelope）· `scale_guard.py`（先拒绝后物化）

## Context

既有 `app/services/network/` 的全部求解以**单一静态 `travel_time_s` 边属性**为轴
（`TravelProfile` 无时间字段；transit 只是静态速度标签 `models.py:20`；全仓
无 gtfs/timetable/departure_time 命中）。方向 03 需要的是**出发时间/服务时间
决定网络通达性**：时刻表、分时道路成本、候车/换乘、设施开放与容量进入可核验
的网络分析——不是给静态算法加字符串标签。

## Decision

1. **独立时变子包**：`app/services/network/temporal/` 与静态层严格分层；
   静态图构建（graph_builder/snapping）只读复用，静态 `TravelProfile`/
   `NetworkDataset`/既有工具语义零改动。未列时变 profile 的边回退静态
   `travel_time_s`（既有行为逐字不变，回归基线锁定）。
2. **时间口径冻结**：一切时刻表代数使用「服务日本地钟面秒」（可 ≥86400
   表达 GTFS 25:xx 跨午夜）；时区显式声明（IANA，不猜测）；DST 转换日
   显式 warning，代数不隐式吸收。
3. **可证明的求解器**：道路 = piecewise FIFO 到达函数（分段常速窗口构造期
   自然 FIFO；τ 曲线构造期证明 `1 + dτ/dt ≥ 0`，违例 typed 拒绝）上的
   time-dependent Dijkstra；封闭窗口按 FIFO-with-waiting；公交 = CSA
   （连接按出发序单遍扫描，leg 分层 `best[k][stop]` 支持换乘上限，出发序
   时刻单调性保证重登乘检查正确）。oracle 用结构独立的逐秒时间展开图对拍。
4. **步行接驳用路网时间**：origin/dest/换乘走步行图 Dijkstra（绑定容差内
   最近节点；超界 typed 拒绝 `*_beyond_walk_radius`），**不用直线距离冒充
   路网时间**。
5. **三指标分离不混用**：服务覆盖（开放且容量>0 且 cutoff 内）、可达机会
   （地理可到设施数，不看开放/容量）、供给压力（被达需求权重/窗口容量，
   informational——不是容量分配结果；真正的容量分配仍是 allocation 域
   MILP）。无数据不出公平性结论（分区差异只输出数字）。
6. **双入口同源**：新增工具 `network_temporal_inspect/route/accessibility`
   经 ToolRegistry（tier=2、domains=["network"]，capability+algorithm 双注册
   进既有域包）；前端面板与 Pi 共用 `executeToolDirect → /chat/tools/execute`
   同一执行入口，不建第二套领域服务或 registry。
7. **时间敏感 cache**：执行键 `temporal_accessibility:{session}:{fp32}`，
   指纹编入网络/时刻表版本、service_date/timezone、窗口（departure/cutoff/
   mode）、需求/供给指纹、约束与算法版本——时间敏感结果**绝不复用静态或
   异时缓存**。批量走 `submit_durable_job`（幂等键防双击；小输入进程内
   直解，budget = demands×facilities×windows ≤ 2000）。
8. **诚实边界**：步行速度当日恒定；无实时交通/晚点模型（计划时刻表，延迟
   须上游重新导入）；GTFS 最小支持子集之外的合法特性（插值时刻等）typed
   拒绝并给 guidance，不插值不猜测；合成数据显式 `source_license="synthetic"`。

## Consequences

- 静态网络分析行为不变（基线 96 passed 复验）；新增能力全部加性。
- 后续方向（真实 GTFS-RT、动态重計划、公平性指数）可在本契约上叠加，
  不需要改动静态层。
- 0306 撞号（moving-object / project-package）遗留（其中 moving-object 在 #2301 改号为 0309，0307 为 pi-v170，0308 为 #2301 占号）；本 ADR 取 0310，
  不回填历史编号。
