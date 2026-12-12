# DEDUP_MATRIX — GOAL-20261210-P5

| 候选重复项 | 既有实现 | 判定 |
|---|---|---|
| pi-observability 聚合端点 | GET .../runtime（session_model_views） | 不重复：runtime 无 provider_switch/cache_hit_rate/strict 回落块；本端点五块中健康表与 runtime 同源同字段（单一事实源，非第二投影） |
| provider_switched 事件 | strict_compat._record_fallback_event（strict 回落） | 复用其 record 形态惯例（ToolDecisionRecord additive 字段 + tool_args 负载），语义独立（strict 回落 ≠ 跨模型切换）；chat 路由域无同名事件（chinese_maps/geocode 的 provider_switched 属地理数据源域，不冲突） |
| cache_hit_rate | USAGE_TOTAL_FIELDS 已采集 cache_read/write | 不重复：字段在、比率不在；纯函数 cache_hit_rate_view 为唯一计算点，session/project/doctor 三面消费同一函数 |
| 工具描述瘦身 | compress_schema（ADR-0237，V2/V3 显式投影路径） | 不重复：本波动默认 tier 投影出口（title/default 剥离）+ 面级（tier/预算）；compress_schema 热路径 compress="none" 未动 |
| 决策摘要全量 | portable_session 尾窗（16 条） | 直接取代（同函数内改造），recent 保留兼容 |
| 模型目录漂移检查 | build-vendor-pi.sh 缓存键机制 | 复用其键定义（聚合器 sha256-16）作漂移信号源；检查脚本只读比较，不复制构建逻辑 |
| 哨兵复跑 | PI_UPSTREAM_SENTINEL.md §5/§6（12-07/12-09） | 本波 §7 为新触发条件的首次执行（v1.9.0/v1.9.1 已发布），流程复用同一脚本 |
| ADR 编号 | 0339（当前最大 0337，P4 占 0338） | 0339 空闲，占用无冲突 |
