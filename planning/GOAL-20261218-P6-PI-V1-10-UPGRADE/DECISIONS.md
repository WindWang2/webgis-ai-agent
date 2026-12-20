# DECISIONS — GOAL-20261218-P6-PI-V1-10-UPGRADE

## WP1 升级评估：v1.8.0 → v1.9.0 → v1.9.1 → v1.10.0 接口面（2026-12-19）

只读 subagent 梳理 + 主 agent 本机 diff 复核（双向一致）。区间：v1.8.0→v1.9.0=1539、v1.9.0→v1.9.1=131、v1.9.1→v1.10.0=209、v1.10.0→main=2831 commits。

### 零漂移面（本机 `git diff --shortstat` 空输出自证）

| 面 | 区间 | 证据 |
|---|---|---|
| 协议四文档 json/rpc/rpc-commands/rpc-extension-ui.md | 867444aa..v1.9.0..v1.9.1..v1.10.0..main | 逐字节零 diff（四区间全空） |
| RPC 源码 src/modes/rpc/ | 全区间 | 零 diff（wire 协议无风险） |
| constrained-sampling.ts（严格谓词） | 全区间 | 零 diff → strict manifest 预期零漂移（实测：重生成对账一致，CI 双闸绿） |
| `pi.appendUsage`（types.ts:1830 @ v1.10.0） | 全区间 | 签名与 UsageRecord 零变化 → 用量记录器免适配 |
| fork/get_tree/clone/new_session/switch_session 命令面 | 全区间 | rpc-commands.md 零 diff 覆盖 |
| 扩展事件词表（Event/Handler） | 867444aa..main | 无增删 |
| engines.node | 全区间 | `>=22.19.0` 不变 |

### 逐版本接口变化（全部纯新增，无删除/改签名）

| 版本 | 变化 | 宿主裁决 |
|---|---|---|
| v1.9.0（2026-12-09） | `ToolInfo` 增 `outputSchema`（getAllTools 回报）；Provider*ModelConfig 类型迁 provider-composer.ts（re-export，修导出缺字段 bug）；codemode prompt 结构变化（`api()` 查询、描述缩短、`codemode.inlineBudget` 3000→0） | **outputSchema：no-consumer**（dump 面由 index.mjs 产出，宿主不读 getAllTools）；类型迁移是修复不触及；codemode prompt 变化在 vendor 内部，宿主消费面（tool_search 发现、codemode 嵌套调用）由契约测/旅程绿自证不变 |
| v1.9.1（2026-12-10） | `SystemPromptModel` 加 re-export（类型已在档）；Radius 默认模型/系统提示 model 区段；MCP stdio 修复 | **no-consumer**（宿主不用 SystemPromptModel；catalog 是 fallback，models.json 显式 pin） |
| v1.10.0（2026-12-11） | **`registerPendingNamespace(namespace, ready)` / `getPendingNamespaces()` / `PendingNamespace`**（types.ts:1854-1866，loader.ts:455-469）；内置 MCP 连接期以 pending 声明；**Breaking：codemode `reachesTools` 返回空**（晚期注册扩展需改用 pending namespace） | **Breaking 不触及宿主**：`rg reachesTools app/extensions/` 零命中——宿主扩展 load() 一次性注册全部 683 工具，非晚期注册；tool_search/发现面由契约测+旅程绿自证不变。pending namespace 见 WP4。新契约面编号 **C36**（registerPendingNamespace/getPendingNamespaces/PendingNamespace，v1.10.0） |
| main（未发布） | `ToolDefinition.directCallError`（types.ts:686 附近）；loader Unicode 空格归一化回退；docs 补充 | **禁止消费**（未发布 rev 纪律）；TS 7.1.1-rc 仅 main 构建输入漂移，v1.10.0 恒 7.0.2 |

### 能力快照裁决

不新增 `PiCapability` 位：outputSchema / SystemPromptModel / directCallError 均无生产消费（先例：v1.7.0 C27–C32 记账不进快照）；pending namespace 本波只做实验不进生产（见 WP4）。17 项既有能力在 v1.10.0 下 17/17（doctor vendor 域实测）。

## WP4 registerPendingNamespace 受控实验（2026-12-19）

### 实验设计

- 测试：`tests/integration/test_pi_pending_namespace_budget_probe.py`（fixture 扩展 budgetlab，3 个 `budgetlab__probe_*` deferred 探针工具；eager=load() 注册 vs pending=`registerPendingNamespace` + session_start(new_session 触发)+50ms 后注册）
- 预算口径边界：宿主预算字段从**宿主 ToolCatalog 投影**计算，与 vendor 注册时机解耦；fixture 不在生产 dump 面

### 实测数据（v1.10.0 活体，2026-12-19）

| 事实 | eager | pending |
|---|---|---|
| 生命周期 | load 即 registered(reg_count=3) | pending_declared(reg_count=0) → session_start → registered(reg_count=3)，顺序断言钉死 |
| `<ns>__<tool>` 命名契约 | 注册成功自证 | 同左 |
| 首轮模型声明面 | 与 pending 逐名一致 | 与 eager 逐名一致（探针 deferred 不进声明面——注册时机与模型首轮投影解耦的活体证据） |
| spawn→settled | 1413 ms | 1508 ms（+50ms 人为 ready 延迟 + new_session 往返，量级=进程启动抖动） |
| 生产预算字段（升级前→后） | tier2 16910/18432 (headroom=1522) → 同值；surface 31396/32768 (headroom=1372) → 同值；budget CLI 三 case 同值 | 不适用（时机无关） |

### 结论（按任务书判据）

判据要求「余量增加且不破坏严格清单与工具名完整性测试」→ **余量增加 = 0**（宿主预算由 ToolCatalog 投影治理，vendor 注册时机不影响 pi_doctor/budget-CLI 任何预算字段；声明面活体对照逐名一致）。严格清单（CI 双闸绿）与工具名完整性（契约测 23 passed + 声明面一致）均不破坏，但前半判据不成立。

**裁决：不保留生产开关，只保留评估结论**（任务书「否则只保留评估结论」分支）。pending namespace 是 v1.10.0 为「晚期注册工具的扩展」准备的通道（MCP 内置扩展同款）；宿主扩展一次性注册、第二层可见性由宿主 tier 预算/激活编排治理，该通道对本仓首轮投影预算无收益。若未来引入真正的运行时晚期注册（如按需 MCP server），消费入口在扩展侧（index.mjs），届时单独成 PR 并按本实验的时序契约用例（本测试）作验收锚点。

实验副产物（保留为回归资产）：rpc 模式下扩展 `session_start` 由 `new_session` 触发、启动会话不触发（C18 补充事实）；`pi.on()` 才是生命周期订阅口（`pi.events` 是自定义 EventBus，`getAllTools` 在 runner 初始化前不可用）。

## WP5 决策辅助缺省值评估（2026-12-19）

评估设计见 `tests/unit/chat/test_pi_decision_assist_default_eval.py` 模块
docstring；数据快照 `decision_assist_eval.json`；阈值、数据与结论已写入
`docs/PI_RUNTIME_CONTRACT.md` §15.2.1。要点复述：

- **预设阈值**：一致率不低于关闭传输（操作化 = 规则回归 0 + 朴素一致率
  如实报告）；回落率 ≤ 0.20；额外耗时 p95 ≤ 200 ms。
- **实测**：回归 0；朴素一致率 1.0；健康回落 0.0（0/4 出题）；失败注入
  回落 1.0（4/4，诚实通道验证）；额外耗时 p95 = 30.91 ms / max 30.91 ms（提交快照值）。
- **真实语料探针（评估前置事实）**：15 条查询中仅 4 条出题（≥2 候选且
  出题worthy）；真实查询零全平级 → 闸按设计拒绝/同任务恒等 → 零采纳
  翻转。合成全平级桶采纳 1/1（平级采纳）、越集拒绝 1/1、低置信回落
  1/1 —— 闸语义在唯一可改变决策的场景全部按契约工作。
- **裁决**：阈值全达标 → **缺省改为启用**（`PI_DECISION_ASSIST` 未设 =
  启用；`=0/false/off` 强制关闭保留；未识别取值保守关闭；`=none` 传输
  kill-switch 不变）。已知事实随数据入档：缺省启用的真实决策收益待规则
  表出现全平级才兑现；代价 = 出题查询一次有界 classify（10s 硬截止、
  单次无重试、失败即回落并披露）；classifier 未配置 = no_provider 不触网。
- 用例：门控新缺省钉（`test_enabled_by_default_with_force_off_switch`）、
  工厂缺省装配 + classifier 未配置 no_provider 钉
  （`test_default_on_wires_transport_and_no_provider_without_classifier`）、
  强制关闭零行为差（既有测试改 `=0` 语义保留）。

## WP6 预算护栏四项残余收口（2026-12-19）

上波 PR_BODY 披露的四项残余全部清偿（各一改动一用例，提交 4ade46cfe）：

1. **嵌套字段护栏**：`param_description_inventory` 递归
   properties / additionalProperties / items（`param.inner`、
   `param[].inner`、`param.<additional>` 路径；深度上限 6；内层沿用工具
   的参数个数分级上限，`param_count=0` 表示沿用工具级）。生产面勘察：
   嵌套描述仅 8 条、全部 ≤200 字符 → 扩展后零违例、无需压缩。实现迭代
   记录：初版在无自身描述的分支参数上 `continue` 跳过递归（steps/tags
   类分支丢失）、additionalProperties 处理误嵌在 properties 分支内 ——
   均由用例钉住修正（`test_nested_inner_field_descriptions_are_inventoried`
   全路径集合断言）。
2. **`--json` 单文档**：`--json` 未显式给 `--report`（默认双模式）时合并
   为 `{ok, violations, param_violations, report}` 单 JSON 文档；三种
   flag 组合各有单文档断言（`json.loads` 全量 stdout 自证）。
3. **fork-merge IO 失败分型**：新封闭原因码 `artifact_merge_io_failure`
   + 阶段（`source_load`/`target_load`/`target_save`/`merge`）逐项披露；
   成功读到的空账本（事实 0）仍为干净空报告（`test_absent_source_ledger_
   stays_honest_empty_report` 钉区分）。测试钩点记录：账本缺席时
   `_load_records` 在 `get` 之前经 `resolve_alias` 早退 → 读失败用例钩
   `resolve_alias`；新账本走 `store`、既有账本走 `overwrite` → 写失败
   双钩。
4. **索引 TOCTOU**：命中路径查询完成后用同一 meta 快照复核
   `(size, mtime_ns)`；查询期间追加 → 失配落重建（`rebuilt=True`、新条目
   在场）；无追加保持命中（`rebuilt=False`）。用例以 monkeypatch 查询
   函数注入「返回前一瞬追加」确定性模拟窗口。

验证：三测试文件 41 passed；预算余量 1522/1372/1038/1119 与升级前基线
逐字节一致；structural gates 9 passed 1 skipped。

## WP7 哨兵复跑（2026-12-19）

`python scripts/pi_upstream_sentinel.py --from v1.10.0 --to main`（隔离
克隆串行；报告原文 `sentinel-v1.10.0-to-main-20261219.md`，结论写入
SENTINEL §13.2）：main = `1d5e811fe`（v1.10.0-2829，无正式 release tag
→ 禁止升 pin，本波不再继续升）；协议四文档零 diff；隔离构建 PASS（缓存
键 `843110b7616ae3bb` 播种——升级构建收割的缓存被复用）+ doctor 全 PASS
+ 契约 23 passed（137.58s）。`coding_agent_core_ext` 30 文件变更（含
agent-session/session-manager/extensions types 等关键路径）待正式
release notes 甄别 —— 挂下一波。
