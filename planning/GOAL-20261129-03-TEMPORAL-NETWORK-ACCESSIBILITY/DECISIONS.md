# DECISIONS — GOAL-20261129-03

## 现状裁决（启动审计，逐条证据）

| 能力 | 判定 | 证据 |
|---|---|---|
| 时变网络分析（道路） | **absent** | `app/services/network/` 全目录 0 处 temporal 引用（grep 实查）；TravelProfile 无时间字段（models.py:46-82）；travel_time_s 为静态边属性（graph_builder.py:296,305-327） |
| 时刻表公交（GTFS） | **absent** | `gtfs|timetable|departure_time` 全仓 0 命中（Explore 实查；唯一 transit 是静态速度标签 models.py:20 与高德透传 chinese_maps/__init__.py:787-822） |
| 工具面 transit 档位 | **absent** | `TravelProfileName = Literal["walking","driving","cycling","custom"]`（network_tools.py:268），不含 transit |
| turn restrictions | **absent**（声明未消费） | 仅方位角转向惩罚 routing.py:39,530-599；`Junction.signal_delay_s`（models.py:96-99）声明后无消费者 |
| 时变可达性/公平 | **absent** | accessibility.py E2SFCA 分带静态（:44-70）；od_matrix 单一静态 cost 轴（od_matrix.py:26-71） |
| 既有静态网络分析 | **implemented** | engine.py 十大门面 + solve_* 异步缝（:117-342,553-978）；96 passed 基线实测 |
| durable jobs | **implemented，network 未接入** | submit.py:61-252、build_execution_key :33-58；network_tools.py 无 submit 引用（先例 nature_resources.py:79） |
| #2298 披露 strict 启动阻断 | **已在当前 HEAD 解决** | `import app.main` 默认 strict=1 实测 `STRICT-STARTUP-OK` exit 0 |
| #2298 披露 SSE 词表红 | **仍在（共享）** | 实测 1 failed @ BASE_SHA；属 Pi host 线 |
| test_network_temporal_harness.py | **非重复** | 其 "temporal" 指 app/services/temporal/（要素时态过滤/趋势/时空热点），与网络时变无关 |

## 架构裁决

- **D1 落点**：新建 `app/services/network/temporal/` 子包，不改动既有静态模块内部。静态图构建（graph_builder/snapping）只读复用；时变层以"departure time → 边代价"接缝包在外层。
- **D2 工具面**：新建 `app/tools/temporal_network_tools.py`；`app/tools/__init__.py` 加性注册。工具 tier=2/3、domains=["network"]、execution_policy=ASYNC，descriptor 字段与既有 network 工具同构（tier 白名单见 registry.py:556-568）。
- **D3 道路时变求解**：piecewise linear FIFO travel-time 边函数 + time-dependent Dijkstra（arrival = max(t, 边窗口起点) + τ(t)，FIFO 保证早出发不晚到），departure time 进闭包；不改静态图缓存键，避免缓存爆炸；non-FIFO 输入在资格校验层 typed 拒绝。
- **D4 公交求解**：**CSA（Connection Scan Algorithm）**——时刻表展开为按出发时间排序的 connection 数组，单遍扫描得 earliest arrival，天然支持换乘上限（trip-reachability 标签逐轮松弛）。选 CSA 而非 RAPTOR：GTFS stop_times 直接映射 connection、实现可证明、无需多轮 round 语义；不重复既有通用 Dijkstra。
- **D5 多模式连接**：步行段用静态步行图（既有 graph_builder walking profile），公交站/停靠点经 snapping 接入；换乘上限、最大步行接驳、首末班窗口为资格参数。
- **D6 分时可达性**：复用 accessibility/allocation 的数学框架与 scale guard，把"OD 时间矩阵来源"替换为按 departure window 批量的时变矩阵；可达机会指标（可到设施数/机会数）与容量分配（MILP）输出分离，不混用。
- **D7 批量与持久化**：大范围分时可达性/OD 走 `submit_durable_job`（幂等键 = build_execution_key 惯例 + timetable/network 版本 + departure/timezone + 算法版本）；小查询走同步 solve 缝。
- **D8 时间口径**：全程显式 timezone + naive 本地时间语义（GTFS 25:xx = 服务日次日 HH:MM）；跨午夜 trip 按 service_id+calendar_dates 展开服务日；DST 由显式 tz + zoneinfo 处理，歧义/跳变时刻 typed 标注。
- **D9 ADR**：0310（合并 #2301 后 0307 为 pi-v170、0308/0309 由 #2301 占号，本 ADR 顺延为 0310）。
- **D10 fixture**：全部合成数据，文件头注明"synthetic, no real-world license restrictions"；成都场景仅借用行政区划概念与坐标范围，不使用真实时刻表。
