# DECISIONS — GOAL-20261210-P5（ADR-0339）

D1 | **provider_switched 挂点 = resolve_config 而非 observe()**：observe 是失败路径
   汇聚点（无切换事实）；resolve_config 是「有效模型 ≠ 主模型」成立的唯一时刻。
   fallback 只在健康驱动理由码（health_skip/capability_skip/health_deprioritize/
   primary_cooldown/fallback_first_capable）在场时记——operator prefer_model 的
   常规换型不算故障切换。failback 的 from_model = 上次切换落点（非当前主模型）。

D2 | **cache_hit_rate 分母 0 = unknown（rate=None + state 词表）**：goal 边界
   「不写假值」直译；nested 视图块（rate/state/cache_read/input）而非裸 float，
   与 out_of_band/pi_side 块先例同构。

D3 | **doctor 的 cache_hit_rate 读 DB 而非进程台账**：doctor 是独立进程，进程内
   LRU 台账恒空（读它=假 0）；DB 是持久事实源。连接失败如实 unavailable。
   provider_switch_count 用 decision_log JSONL 防御性扫描（持久面），
   行级子串预筛 + JSON 确认双闸。

D4 | **WP4 降档不含 propose_plan 与 query_local_poi 的域篡改**：propose_plan 无
   域关键词可激活、_PHASE_PREFERRED 不含它 → 降档即砍计划入口（「不删能力」
   红线），保留 tier1 改走 L2 描述压缩路径（本波最终以 L1/L3/L4 余量达标，
   L2 仅做 L6 枚举去重）。query_local_poi 降档配 poi 紧词表（不含「医院/学校」
   等常见分析主语，避免把统计轮拉进 POI 面）。

D5 | **spatial_ops 新域而非复用 analysis 域**：analysis 强词表纪律（WP6 去裸词
   「分析」）不可倒退——buffer/overlay/clip 若挂 analysis，需加「缓冲区/裁剪/
   叠加」等常用词 → 会把 23KB analysis face 拉进普通轮。独立紧词表域 = 激活
   通道不变量（test_audit4 tier2 domains ⊆ DOMAIN_KEYWORDS）满足且零倒退。

D6 | **预算测试显式钉 24KB**：test_budget_keeps_explicit_crs_identifiers 的合成
   schema_size=20000B 按旧 22KB 标定；18KB 下零装入 → 空选集。测试意图是排序
   语义，与默认值解耦（monkeypatch 钉值），默认值由结构门 + #715 断言钉。

D7 | **决策摘要分页 256×16=4096 上界**：2 MiB import 闸下，全量携带超长日志会
   让导出包不可回导；truncated=true 如实披露 + total_decisions 恒全量一致，
   recent（≤16）保留为 bundle v1 兼容面。

D8 | **哨兵 v1.9.0 构建失败如实记录为环境超时**：UND_ERR_CONNECT_TIMEOUT
   （models.dev 在线生成），非上游代码失败——不能据此断言 v1.9.0 不可构建；
   v1.9.1（同聚合器键）全绿构成 v1.9.x 线的构建/契约证据。不升 pin 不动 floor。

D9 | **重复 tier= kwarg 回归的教训**：批量插入前应全 decorator 扫描既有 kwargs
   （local_osm/semantic_tools/visual_context_tools 各有一处既有 tier=，插入致
   「keyword argument repeated」整模块加载失败丢 8 件）。已修复并以
   685/672 工具数 + strict 637/672 恢复基线验证。

D10 | **前越权失败（非本波引入）**：test_statistics_domain_activates_count_phrasings
   在 pristine 6c8d87af5 即失败（webgis_map_product 经 harness deferred 注册，
   #715 断言在 deferred 迁移后失效；与 L1/L3/L4/预算全部无关——双重复现 +
   全预算档扫描均为 False）。不修（跨波次所有权），LEDGER/PR body 披露。
