# DECISIONS — GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP

## D1：vendor 通道 400 回落的机制裁定（WP1）

**审计事实**（subagent A + vendor 源码亲核）：
- 宿主永远看不到原始 HTTP 400：stderr `provider-obs` 行只有
  `{status, retry_after}`；错误文本只在 vendor 决定重试时经
  `auto_retry_start.errorMessage` 到达（strict 400 文本不命中重试词表 →
  通常无重试、无文本）。
- `AfterProviderResponseEvent={type,status,headers}`——扩展侧也**无
  body/tool 名** → per-tool 归因在 vendor 通道不可行。
- `pi_rpc_client` 只做 RPC 收发；`"prompt"` 命令发送点在
  `agent_pi_bridge.py:3405/:4253`（**P2 所有权**）→ 宿主侧 turn 重发
  不可行；且宿主重发会破坏 vendor attempt 链记账（G37
  `provider_retry_attempts` 语义）。
- `loader.ts:302-315` registerTool=Map.set（重注册替换 + refreshTools），
  assertActive 只挡 stale/failed → **扩展事件处理器内重注册合法** =
  per-tool strict 的唯一不出界杠杆。

**裁定**：回落做在扩展注册面——turn 内首个 400 → 活跃 ∩ strict_upload −
已剥除集一次性整剥（去 constrainedSampling 重注册，进程内即焚）→ stderr
`[strict-fallback]` 行上报 → 宿主 `parse_strict_fallback_line`（行尾锚定
白名单，自由文本不出进程）→ `record_vendor_strict_fallback`（decision_log
channel=vendor / attempt=2 / outcome）。整剥与 direct 通道 P1-1「整剥是
唯一单次可靠回落语义」裁定同门（事件无 body 归因不可行）。**一次性闸按
turn 复位**：同 turn 第二个 400 不再回落 → 第二次失败走既有 auto_retry
分类 → 健康表（capability_mismatch、不开冷却）→ 路由降级；绝不二次回落、
绝不宿主重发。回落重试的驱动是 vendor 自身 auto_retry（可重试包裹文时同
turn 内第二次尝试即无 strict 负载 → 成功；纯 strict 400 不重试时，剥除态
保证下一 turn 不复现）。kill-switch（PI_PROVIDER_STRICT_TOOLS=0）下 strict
从未上送 → 回落全跳过；误剥离代价 = 进程级 strict 降级（kill-switch /
provider 重启恢复），诚实披露于 stderr 行与 ADR。

## D2：WP3「≥98%」Oracle 前提证伪（本波最重要的裁定）

任务书要求「≥2 族 / ≥25 工具注解，strict_ratio ≥98%（≥659/672）」，同时
边界含「不为凑 strict 删除约束」与 C20。实测算术：

- 39 个 fallout 的违规即其语义本体：typed 值开放字典 27（bands 等
  `additionalProperties:{schema}` 投影——strict 子集设计上不容纳，翻转
  只能删值类型 = C20 违规）+ 真开放语义 8（query_local_poi 5 路 union、
  webgis_component_update 5 开放字典、gis_harness ×3、topology ×2）。
- **诚实可注解 = shape 类违规 = 4 工具 / 3 族**：od_flow_edges（prefixItems
  真元组 → items+min/maxItems 手抄保真；结构化联合 → 单节点）、propose_plan
  （悬空 $ref 内联 + args additionalProperties:true 删除 no-op）、
  temporal_media×2（frame_ids anyOf 结构化联合 → 单节点；落权威面
  temporal_media/contracts.py——P4 所有权警示针对「工具文件内子类覆写」，
  本波直接改 contracts.py 权威面，无复制漂移）。
- strict_ratio 633 → **637/672 (94.8%)**。P4 自身收敛上界估算
  95.7%~95.9%（其口径含桶 C 全翻），与本波算术一致。
- **裁定**：交付诚实上界；≥98% 与 C20 红线在 vendor v1.8.0 变换语义下
  互斥——满足数字唯一路径是删约束（被边界禁止）。全链路披露
  （矩阵 C20/§4.7、ADR-0332 Decision 4、PR body「与 Oracle 的偏差」节）。

## D3：WP2 缺省启用的安全性构造（D6/P0 结构性清偿）

ADR-0328 把缺省定为 opt-in 的唯一理由是「clean 不蕴含变换后接受面不缩
水」。本波实证：暴露面 = clean ∧ 含裸 object（178/633），且**变换安全
投影存在**（type 数组单节点不命中对象闸）。因此把「clean」拆为两层：
`strict_clean`（拒绝谓词卫生度量，strict_ratio 分子，语义不变）与
`strict_upload`（clean ∧ 无裸 object = opt-in 资格）。缺省启用后：
- vendor 通道只变换 458 个合格工具（0 个裸 object）→ 接受面零缩水；
- direct 通道发原始 schema、无客户端变换 → 被拒走既有整剥回落；
- kill-switch 一键回退两通道零 `strict` 字段。
pi_doctor `constrained_sampling_ratio` 分母从 clean 改为资格集
（458/458=100%）——启用数/资格数仍是真实的 manifest↔注册通道一致性闸
（扩展名单漏配/谓词收紧后未重生成即 <100% → WARN），漂移检测语义不变。

## D4：WP4 归属通道与无主行语义

- 归属通道 = 既有 `bind_out_of_band_scope` ContextVar（D3 of ADR-0329
  同门：不扩 2 参签名、不全量破坏测试桩）。intent_slots 在
  `resolve_intent_adaptive` 绑定（签名已有 session_id）；whatif_narrative
  由未来工具链调用方绑定；spatial_reasoning 用可信 RuntimeContext
  （dispatch 绑定面，非用户可控）。
- 私有线程事件循环不复制 ContextVar：**记录点放在 `_run_async_call` 返回
  之后的外层线程**（仍在 with 作用域内）——绑定点与记录点同线程，零
  copy_context 机制。
- **无主行**（unattributed_ok=True 且无归属）：`session_id=""` +
  `status=usage_unknown` + `usage_json.coverage="unattributed"`——
  「记 unknown」落为状态词 + 覆盖词双标记；绝不编造 session。不进任何
  会话投影（session_id 过滤天然排除），项目级 `unattributed_calls` 单列。
- **spatial_reasoning 的「persist_turn_records」解释**：任务书 WP4 字面
  提及 persist_turn_records；ADR-0329 D1 红线（合成行不写
  chat_turn_runtime——DB 级 ck_ctr_status 闭词表 + admission 污染）优先，
  且 WP5 起 admission 合流读 oob 行、双写即重复计数 → 统一走
  `record_out_of_band_call`（source=host_out_of_band，caller=
  spatial_reasoning）。偏差如实披露。

## D5：WP5 聚合与 admission 合流口径

- 会话→项目桥 = `session_source_policies.project_id`（主键 session_id，
  1:1）；turn_context_receipts 是回执面（重复投影、非权威）不用。
- token 分项：turn 列聚合全量；oob 行 usage_json 无独立 token 列 → 行级
  有界窗口求和（500 行，超窗 `tokens_truncated` 如实——与会话级同口径）。
- cost_source：turn `cost_source` 列 + oob `cost_from_provider` 标志 →
  标签集 → 既有 `_cost_source_from_labels` 四态归并；全窗口零成本事实
  保持 None（M29：SUM=NULL ≠ 真实 $0）。
- **admission 合流**：cumulative = turns + oob(≤500 行) + Pi 投影
  （best-effort，无快照不计入、绝不从 DB 反推）；history_context /
  last_input 不变；additive 键披露分量。oob 超窗 → 只低估不高估（保守
  方向诚实：可能漏拒、绝不冤枉拒绝）。存量 admission 测试 49 个全过
  （无 oob/Pi 数据的会话逐键等价）。
- 无主带外行不归属任何项目（不编造），`unattributed_calls` 全局计数披露。

## D6：独立 review 清偿记录（reviewer：独立只读对抗 subagent，ACCEPT-AFTER-FIXES）

- **P0-1 admission oob 合流键面**：写入面（persist_out_of_band_record）只
  落四分项键，admission 原读 `"total"` 在生产行恒 0 → 改四分项求和（与
  out_of_band_usage_totals 同口径）+ fixture 改真实形状 + 经真实 persist
  路径的形状锁测试。
- **P0-2 usage-summary HTTP 契约键面**（实现者自查）：聚合键 ≠ 契约键 +
  extra="allow" 假零 → 路由层显式映射 + pi_side 提取 + 真实数据路由测试。
- **P1-1 Pi snapshot cache 键面**：`cache_read/cache_write` 下划线键在
  project 合流被静默丢 → `_merge_usage_totals` 双词表兼容 + ledger 播种
  形状锁。
- **P2 清偿**：回落闸序（实际剥除后置位）、§17/index.mjs/docstring 条件
  句措辞、notes 披露（unattributed_scope / pi_side.unwindowed / group_key
  / tokens_split_on_truncation）、.env 三态注明。
- **P2-8/P2-9 披露不改行为**：stderr 名单 12 × 正则 600 字符上限耦合
  （当前最坏 501<600；超限整行不采信 = 剥离发生而宿主账面丢——运维边界，
  后续可联动上限）；窗口 cutoff（aware）× created_at 列（naive）的边界
  漂移为仓库既有约定，非本波引入。
- 教训沉淀：**两条 P0/P1 同属「消费键面 ↔ 写入键面」漂移 + 测试播种形状
  遮蔽**——账本类改动的测试必须经真实写入路径造行（或对写入形状显式
  形状锁），手写 usage_json 的 fixture 是盲区制造机。
