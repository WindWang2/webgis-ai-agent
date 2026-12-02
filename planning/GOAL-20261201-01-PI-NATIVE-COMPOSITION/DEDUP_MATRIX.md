# DEDUP_MATRIX — GOAL-20261201-01-PI-NATIVE-COMPOSITION

排重基准：origin/master `bdda4a03c`（2026-12-01）+ open PR #2314（属性表，全文件回避）。

| WP | 既有能力（证据） | 判定 | 本线动作 |
|---|---|---|---|
| WP01 审计 | #2298 v1.7.0 pin；#2313 capability epoch；pi_doctor | already delivered | 复核（releases/doctor 实测），无升级 |
| WP02 资格 | `pi_native_surface._native_annotations`（提示）；`registered_surface_names`（tier/model_visible 过滤）；`bridge._SIDE_EFFECT_MUTATION/_READ` 结构集 | missing（无组合资格视图） | 新增 `pi_composition.eligibility`（descriptor 视图，非注册表） |
| WP03 子调用 | mapper 既有 `parent_tool_call_id` 投影（ADR-0288 W06）；gate 注释承认 codemode 嵌套合法（C13） | partially delivered（仅投影，无记账/无父子树） | deepen：tracker（vendor id 约定+父已注册）、depth、completion、边界路径 |
| WP04 预算 | vendor codemode 硬帽（timeout/memory/workers/output）；宿主 turn 预算 300s/120s；governor 每调用 | missing（无聚合组合预算） | 新增收紧层（env 夹回硬上限；只拒新调用） |
| WP05 授权 | G29 HMAC 封套（webgis_user_decision）；tier/confirm；feature proposal/CAS；mutation_id 幂等 | already delivered（顶层） | deepen：nested mutating typed 拒绝（组合内不得自动写入）；顶层零变化 |
| WP06 证据 | resultAbi v1（4KB）；审计 #820 step 计数；kernel tool_* 事件 | partially（无父子聚合） | deepen：resultAbi.composition / composition_summary / journal_projection 三面加性 |
| WP07 复用 | ref lifecycle/CAS；analysis reuse gate；失败释放 dedup 占位（tool_dispatch_service:395-427） | already delivered（机制在） | 验证 + 旅程：失败子步骤同参重试用例；跨 turn ref 复用（J6） |
| WP08 UI | `use-sse-stream` 子行挂父（ADR-0288）；chain 卡失败计数徽标 | partially | deepen：depth 透传 + 父行子调用计数徽标 + i18n + vitest（subagent B） |
| WP09 旅程 | 43 个 Pi integration 测试（g29 驱动模式） | missing（无组合旅程） | 新增 `test_pi_composition_journeys.py`（真实 vendor+stub LLM；subagent A） |
| WP10 安全/性能 | 既有取消/权限/scope 回归 | partially | 新增对抗测试 + 宿主开销基准（微秒级实测） |
| WP11 文档 | PI_RUNTIME_CONTRACT §1-13；COMPAT §1-8 | partially | §14 + §9 追加 |
| WP12 review | — | — | R1/R2 独立 review + PR |

## 与 open PR #2314（属性表）关系

- 零文件交集：本线新增 `app/services/chat/pi_composition/*`、`tests/*composition*`、
  planning 目录；共享文件仅 `agent_pi_bridge.py`、`pi_event_mapper.py`、
  `pi_surface_metrics.py`、`docs/PI_RUNTIME_CONTRACT.md`、
  `docs/PI_UPSTREAM_COMPAT_MATRIX.md`、前端 chat 组件/i18n —— #2314 的 55 个文件
  （attribute-table/*、table-panel、delivery-dialog、upload.py、geojson_guard、
  j53 journey、dataDelivery/table i18n）**全部不在本线改动集**。
- 若同文件并发修改：本线改动为末尾 append / 局部接线，冲突按最小上下文解决。

## 与已合并 Pi 线关系（#2313/#2301/#2298/#2290）

- #2313（epoch）：本线不触碰 generation/recycle；nested 调用的 fingerprint echo
  走既有 gate（gate 注释明确 codemode/deferred 合法）。
- #2301（continuity）：本线不触碰 checkpoint/compaction；journal 重建是只读投影。
- #2298（v1.7.0）：pin 不变；嵌套事件语义按该 pin 源码核实。
- #2290（provider QoS）：不触碰路由/预算账本。
