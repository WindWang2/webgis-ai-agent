# REVIEW R1 — 独立终审（角色 C，未参与实现）

- 审查对象：`zcode/goal-temporal-network-accessibility-20261129-20261129T140122Z` @ 454f8ccb7（全套交付）
- 裁决：**blocked**（1×P0 + 3×P1 + 4×P2 + 9×P3）
- C 的验证：120 后端测试复跑全绿、ruff 全绿、手算锚点逐项重算吻合、4 个实证探针（dispatch 拒参 / 跨路网键相等 / FIFO 跳变下跳 / 中途登乘虚增）

## 发现与处置（全部闭环）

| 级别 | 发现 | 修复 | 钉子测试 |
|---|---|---|---|
| P0 | 三工具 args_model 只有 3 字段 → registry.dispatch 全参拒收（/chat/tools/execute 与 Pi 全不可用；测试直调 handler 绕过了校验） | 每工具完整 args_model（_InspectArgs/_RouteArgs/_AccessibilityArgs） | TestDispatchEntry×4（经 dispatch 全参调用） |
| P1 | durable 执行键不含网络输入 → 跨路网幂等复用旧结果 | 双保险：工具 defer 分支计算并传入 network/timetable 指纹；batch API 未提供时自行计算（防御纵深） | test_different_network_different_cache_fingerprint（同 session 异路网 → 异键，DB 实证） |
| P1 | "分段常速窗口构造期天然 FIFO"不成立（增速跳变处到达函数下跳，实证 32400→32450 / 32401→32450 反例） | 到达函数改为**入口等待包络** exit(t)=min_{t'≥t}(t'+L/v(t'))（每候选非递减 → min 非递减，可证明）；τ 曲线补绕回检查 τ(86400)≤τ(0)；docstring/ADR 同步改写 | test_envelope_monotone_at_speedup_boundary（探针场景单调 32450==32450）+ test_curve_wrap_violation_rejected |
| P1 | i18n 命名空间错位（useT() 无 ns + 'temporal.' 前缀键 → 44 键全缺、面板渲染原始键） | useT('temporalNetwork') + 键名去前缀 + 补 badCoords | test/i18n/key-completeness：本线文件 0 缺失 |
| P2 | CSA 中途登乘 leg 虚增（enter=首站发车/travel+wait 失真） | enter=登乘连接 dep、wait=dep−到站 | test_mid_trip_boarding_leg_semantics（8:10/300s/600s 手算） |
| P2 | frequencies.txt 等语义表被静默忽略 | frequencies/transfers/pathways/levels typed 拒绝（纯元数据表容忍，注释说明） | gtfs_import 测试族 |
| P2 | 设施开放/容量按出发时刻评估 | 按**到达时刻**（跨午夜星期推进）；压力分母=出发容量，双口径在 metric_definitions 声明 | accessibility 手算族仍全绿 |
| P2 | UI route 无 GTFS 必失败 | walk-only 回退（路网时间+typed 快照拒绝）；面板补 GTFS 路径/时区输入（双语） | test_walk_only_route_via_dispatch_no_gtfs |
| P3×9 | 相邻零窗/defer 预检与建图顺序/容量线性扫/timezone 硬编码/JSON 尾行/J1 数值锚/OWNERSHIP j20 状态等 | 全部修复 | test_adjacent_zero_windows_advance 等 |

## R1 修复后状态（commit 4a3d3710b）

- 后端全量：**129 passed**（含 9 条 R1 钉子），ruff clean，mypy clean
- 前端：组合 vitest 34 passed；key-completeness 本线 0 缺失；j20 mock 浏览器旅程 passed（真实 Next+Chromium）
- 残余（基线，非本线）：capabilities 覆盖闸 / map-panel 族 / publication.author.copy 缺键 / SSE 词表红 / meta-contract 2 项 / debt_ratchet+dependency-bounds —— 均在主 worktree 逐一复现
