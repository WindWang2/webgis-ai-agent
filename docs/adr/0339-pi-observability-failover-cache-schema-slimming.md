# ADR-0339：Pi 可观测面板（provider 健康表/strict 回落/切换披露/cache 命中率/检查点四态聚合端点）、provider 故障切换 chaos 演练、context schema 瘦身（-41%~-52%）、决策摘要分页全量、模型目录刷新工作流、哨兵复跑与 v1.9.x 六步评估

**Date:** 2026-12-12（基线 2026-12-12）
**Status:** 已实现
**Branch:** `zcode/p5-pi-observability-cache-schema-slimming-20261210-19c9039c`
**Baselines:** ADR-0337（资格/精度/恢复入口/会话包）· ADR-0332/0328（strict 回落与健康表）· ADR-0329（用量台账）· ADR-0318（决策日志）· origin/master `6c8d87af5` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

ADR-0337 收尾后，Pi 宿主的运行时状态仍缺一个「看得见、测得准、省得下」
的统一可观测与成本面（#2405 PR_BODY 残余清单）：

1. **可观测无统一面**：provider 健康表（ADR-0328/0332）、strict 回落台账、
   用量台账（ADR-0329）、续作检查点（ADR-0308）各有读取面，但没有一个
   owner-scoped 的聚合端点与前端面板；
2. **provider 切换无披露**：路由降级链（ADR-0102 §20）切换模型时只有
   trace `EVENT_FALLBACK`（失败路径、进程内），没有跨进程持久的事件面
   ——「不得静默降级」在切换时刻缺少结构化落账；
3. **cache 字段已采集但无比率**：`USAGE_TOTAL_FIELDS` 已含
   cache_read/cache_write，无命中率指标（分母 0 的语义也未定义）；
4. **context schema 回涨风险**：12-05 基线（57625/76）后 WP6 已收敛一轮
   （54d2995e4：37057/49、57223/69、61616/72），但 12-10 制图波次又动了
   `app/tools/local_stats.py`/`terrain_measurements.py`，且粘性域裁剪
   `list(decayed)[-4:]` 存在 PYTHONHASHSEED 非确定性（multi case count
   63~71 波动）——基线记录的可能是哈希幸运值；
5. **导出决策摘要只有尾窗**：portable session 的 decision_log_summary
   只带最后 16 条，导出包摘要与决策日志不一致；
6. **模型目录无漂移监视**：上游 models.dev 目录漂移（v1.9.x 聚合器
   digest `3f775249b6724b8b` → `843110b7616ae3bb`）无人值守发现；
7. **哨兵评估义务触发**：§6（12-09）记录的触发条件「上游发布正式
   release tag」已满足（v1.9.0/v1.9.1 已发布）。

## Decision

1. **Pi 运行时可观测面板（WP1）**：新端点
   `GET /chat/sessions/{id}/pi-observability`（`require_owned_session`
   同源守卫、越权 404；只读零写入），五块全部为既有权威的有界投影：
   provider 健康表白名单（与 runtime 端点同一字段集）、strict 回落计数
   （strict_compat 进程台账）、provider_switched 披露（会话过滤 + 全局
   计数）、用量与 cache 命中率（session_usage_summary 加性视图）、检查点
   四态（inspect_continuation）。任何块不可用 → `available=false + reason`
   typed 降级，不伪造空值。前端 `PiObservabilityPanel`：原生 SVG（状态
   徽标 + 命中率条形，unknown 不画填充条）、真实 `<button>` 键盘可达
   （aria-expanded/controls、aria-label）、i18n 键进既有 `chat.json`
   两语种（`frontend/lib/i18n/messages.ts` 零改动）；拉取失败/无会话整卡
   隐藏（ContinuationPanel 同款降级约定）。
2. **provider 故障切换披露（WP2）**：`routing.record_provider_switch`
   单一披露入口——`direction`（fallback/failback）与 `trigger`
   （cooldown/capability/rate_limit/recovery/health）闭合词表；挂点在 route() 的
   变更检测处（覆盖 resolve_config 与 turn_strategy Pi inherit 等一切
   直调路径——review P1-3；比较基准 = prefer 调整后的 primary；健康驱动
   理由码在场才记，operator `prefer_model` 常规换型不算故障切换；持续
   故障期间重复选择不刷屏；failback 三闸：from_model = 该角色自己的
   fallback 落点、本次理由码无主模型降级痕迹、不归属观察会话——review
   P1-1）。进程台账（面板/端点读）+ decision_log
   结构化事件（`recovery_action=provider_switched`，
   `tool_args.provider_switch` 负载；pi_doctor 跨进程 JSONL 扫描计数）。
   chaos ≥4 用例钉住语义：切换 + 三面披露同源、恢复回切、kill-switch
   （MODEL_ROUTER_ENABLED=0）下零切换零披露、capability_mismatch 不开
   冷却不切换（ADR-0328 语义复核）、session 归属经 runtime context 绑定。
   不静默红线：任何切换事件必带非空 reason_codes。
3. **cache 命中率指标（WP3）**：`cache_hit_rate_view` 纯函数（双键面
   兼容 cacheRead/cache_read）——`rate = cache_read/(input + cache_read)`；
   **分母 0 → `rate=None + state=unknown`（不写假值红线）**。进
   `session_usage_summary` 与 `project_usage_summary`（顶层 + 每组）的
   加性视图（TypedDict 只增不改，extra="allow" 契约零漂移）；pi_doctor
   surface 域显示 `cache_hit_rate`（读用量台账 DB 全量，连接失败如实
   unavailable）与 `provider_switch_count`（decision_log JSONL 防御性
   扫描）。
4. **context schema 瘦身（WP4，不删能力）**：四层组合——
   ① **非确定性修复**：`_activate_domains` 的 set 迭代序
   （PYTHONHASHSEED）经 pop+reinsert 传染粘性域裁剪 → `sorted(fresh)`
   tie-break（同 turn recency 等价，字典序确定性）；修复后三种子实测
   完全一致（34800/43、56884/62、57318/64 = 清洁前基线）。
   ② **L1 投影层剥注解键**：`select_schemas` 出口递归剥 `title`/`default`
   （JSON Schema annotation 非 assertion；pydantic 服务端校验不受 wire
   展示形态影响——ADR-0237 minimal 档纪律延伸到默认 tier 投影；
   strict_clean/eligible 谓词只读约束键，不受影响；pi_native_surface
   指纹面走 `get_schemas_subset` 独立管线，不受影响）。
   ③ **L4 默认面裁剪（既有口径 = WP6 的 tier1→2+domains）**：9 件低频
   / 重体积 tier1 降档（query_local_poi 2251、create_thematic_map 1645、
   spatial_aggregate 1517、inspect_dataset_readiness 1402、
   query_local_osm 1311、spatial_join 1081、buffer_analysis 956、
   overlay_analysis 680、spatial_stats 548），新增 `poi`/`spatial_ops`
   两个**紧词表**激活域（与分析域强词表分离，避免复现「裸词分析拉
   23KB 面」的 WP6 问题）；propose_plan **保持 tier1**（无域关键词可
   激活、phase 前门不含它——降档即砍计划入口）；webgis_user_decision
   与 webgis_visual_evidence_read 实现中曾一并降档，对抗 review P1-5
   指出二者是交互通道（用户核对/视觉证据读取需恒在可达，域词表覆盖
   不了泛化轮）→ **回退 tier1**（交互恒在性优先于瘦身余量）；
   `list_available_tools` 自救通道不变。
   ④ **L3 预算下调 22→18KB**：L1 让 tier2 单件更小，同预算会多收件
   （count 回涨吃掉瘦身）；下调让瘦身真实落到饱和轮 count。
   结果（vs 提交前基线 37057/49、57223/69、61616/72）：no_domain →
   **20195/34**（chars -45.5% / count -30.6%）、network → **35755/50**
   （-37.5% / -27.5%）、multi → **36210/52**（-41.2% / -27.8%）——双指标
   全部 ≥20%；vs 12-05 实测基线（57625/76）更达 -65%~-73%。相对本波
   清洁前实测（34800/43、56884/62、57318/64）：chars -42.0%/-37.1%/-36.8%
   （count -20.9%/-19.4%/-18.8%，network/multi 的 count 让位于 P1-5 交互
   恒在性回退——如实披露）。基线重锚**只降不升**（vs 提交前值）；预算
   排序测试显式钉 24KB（合成 20000B 假尺寸按旧 22KB 默认标定——排序
   语义与默认值解耦）。已知前越权损坏（与本波无关，pristine 基线双重复现）：
   `test_statistics_domain_activates_count_phrasings` 在 6c8d87af5 即
   失败（webgis_map_product 为 harness deferred 注册面，#715 断言在
   deferred 迁移后失效）。
5. **决策摘要分页全量（WP5）**：`_decision_summary_projection` 改流式
   逐行全量扫描——`total_decisions` 恒与日志一致；内容分页携带
   （`DECISION_SUMMARY_PAGE_SIZE=256` × `MAX_PAGES=16` 上界，超出
   `truncated=true` 如实披露）；`recent`（最后 ≤16）保留为 bundle v1
   兼容面。空日志诚实空、坏行跳过不致命（既有纪律保留）。
6. **模型目录刷新工作流（WP6）**：`model-catalog-refresh.yml`（周一
   03:17 UTC 与既有夜间错峰 + workflow_dispatch）：隔离 checkout（pin
   gitlink 永不改动）→ `bash scripts/build-vendor-pi.sh --refresh-models`
   → `scripts/model_catalog_drift_check.py`（只报告：manifest
   `model_data_cache_key` ≠ pin 提交聚合器 digest → 开 issue，绝不升
   pin/commit/push）。本地等价命令可运行（实测 NO DRIFT + 负路径
   exit 2）。
7. **哨兵复跑 + v1.9.x 六步评估（WP7）**：三跑（main / v1.9.0 /
   v1.9.1）全落盘。协议四文档逐字节零 diff（`modes/rpc` 零变更）；
   v1.9.0 隔离构建 FAIL 为评估环境 models.dev 拉取超时
   （`UND_ERR_CONNECT_TIMEOUT`，非上游代码），v1.9.1 全绿（build +
   doctor 六域 + 契约 23 passed / 137s）。**不升 pin（`867444aa6`）、
   不动 floor（`v1.5.1`）**；升 pin 前义务（journey E2E、C 项逐条
   甄别、`843110b7616ae3bb` 缓存播种后复跑）如实记录（SENTINEL §7）。
8. **文档（WP8）**：矩阵 C20 行补 ADR-0339 第七波记录 + 新增 §4.10
   （H15–H21）；本文档；`PI_RUNTIME_CONTRACT.md` 补可观测面板 / cache
   指标 / 故障切换披露 / 模型目录刷新四节。

## Consequences

- 正向：Pi 运行时状态首次有了 owner-scoped 聚合观测面；provider 切换
  从「trace 进程内事件」升级为「跨进程持久结构化披露」；cache 命中率
  进入会话/项目/doctor 三面；context schema 获得约 -40%~-50% 的真实
  收缩与确定性基线棘轮；上游目录漂移有了无人值守监视。
- 张力：tier2 预算 18KB 意味着饱和轮默认少 2-3 件 tier2（自救通道与
  阶段 preferred 豁免不变）；`title/default` 剥离使模型不再看到参数
  默认值字面（ADR-0237 既有裁决：展示形态不影响行为判定；校验仍在
  服务端 pydantic）；这两点若线上路由质量回退，恢复路径 = env
  `TOOL_SCHEMA_TIER2_BUDGET_KB` / 还原投影层剥离（均为单点改动）。
- 风险边界：`record_provider_switch` 只在 resolve_config 组装路径生效
  （legacy 路径 decision=None 无披露——与「无 decision 无观测」的既有
  契约一致，kill-switch 语义即零切换零披露）；决策摘要分页上界 4096
  条，超界截断如实披露而非静默丢弃。

## 验证

- `bash scripts/build-vendor-pi.sh` EXIT=0；`python scripts/pi_doctor.py`
  六域 PASS 且 surface 域含 `cache_hit_rate` 与 `provider_switch_count`。
- 可观测端点测试 7 个（字段齐全 / 越权 404 / 空会话零值 / cache 指标 /
  strict 回落计数 / 切换披露会话过滤 / owner 依赖正路径）；
  面板 vitest 6 个；key-completeness 12 passed。
- 故障切换 chaos 6 个；cache 指标 6 个；决策摘要全量扫描 4 个。
- 结构门两遍 7 passed（重锚后基线 20195/34、35755/50、36210/52）。
- workflow YAML 可解析；漂移检查本地正路径 exit 0 / 负路径 exit 2。
- 哨兵三报告落盘；pin/floor 未变（`git -C vendor/pi describe --tags`
  = `v1.8.0`）。
