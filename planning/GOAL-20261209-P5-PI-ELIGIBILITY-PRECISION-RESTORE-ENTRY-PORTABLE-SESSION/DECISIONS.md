# DECISIONS — GOAL-20261209-P5（ADR-0337）

D1 **52 工具逐桶分诊（subagent A 活体审计）→ 全部可安全化，17 处编辑全翻**：

| 桶 | 工具数 | 裸节点 | 编辑处 | 源 |
|---|---|---|---|---|
| B1 `DictArg` 别名 | 39（44 节点；含 linked_exploration 3 个 ref_cursor 变体） | `<root>.properties.*` wire `{"title","type":"object"}` | **1**（`strict_schema_types.py` L136 别名行） | WithJsonSchema 整字段替换 |
| B2 coordop 内联 + ref_cursor | 3（3 节点） | 同上 + `ref_cursor:true` | **3**（coordinate_operations_tools.py L72/L144/L187） | 逐处内联 |
| B3 手写 `parameters` 字面量 | 9（12 节点；project_tools 4〔含 save_plan_as_workflow 深层 `steps.items.properties.args_template`〕+ semantic_tools 8） | 无 title 纯 `{"type":"object"}` | **12** | 逐字面量 |
| B4 `PlanStep.args` | 1（propose_plan 深层 `steps.items.properties.args`） | `plan_mode.py` L170 | **1**（`_plan_step_projection` import 时现算 → 自动传播零手抄） | 内联 WithJsonSchema |

合计 52 工具 / 60 裸节点全翻；模拟验证（全节点投影后重跑双谓词）：新增
`strict_reject_nodes` 违规 **0**、残留 transform-unsafe **0**；活体复核
eligible 585→**637/672**、optout=0、strict_ratio 94.8% 不降。**无「必须保
留 optout」桶**（52 之外另有 36 个裸节点工具属谓词违规类 typed_non_strict/
keyword，本就不达资格线，无一使用 DictArg，别名翻转不波及）。运行时校验
面零变化：WithJsonSchema 只重排生成 schema；ref_cursor 解引用读 pydantic
字段 json_schema_extra（registry.py L818-833），不读 wire type。

D2 **所有权行路径勘误**：任务书写 `app/services/chat/session_model_views.py`
——该路径不存在；`/chat/sessions/{id}/runtime` 唯一定义点在
`app/api/routes/session_model_views.py`（chat.router 挂载，前缀 `/chat`）。
按意图持有后者。

D3 **restore 的 source 归属校验分两层**：registry 剥离名单是**字面量
`session_id` 单键**（registry.py L1505-1511）→ `source_session_id` 是调用
方字段；工具层无 user 上下文 → 以 target 的已证归属为身份复用生产授权谓词
`_authorize`（`AsyncHistoryService.get_session_meta`，S31/S32/SEC-08 单一
来源）；HTTP 层用 `verify_session_owner` 同源 404。两型拒绝同方向（不区分
「不存在/越权」，杜绝存在性泄露）。source==target 自恢复放行（同一会话天
然同 owner；语义 = 只读 revalidate 披露）。

D4 **恢复入口的 wired 披露单一事实源**：`HOST_FORK_ENTRIES`（三入口清单）
+ `continuation_restore_residuals()` 与 `restore_continuation` 返回块共用
——doctor / 工具 / HTTP 三面不各说各话；`HOST_FORK_UNWIRED` 常量保留为历史
对照（生产面不再产出）。vendor tree 能力仍由 `--no-session` 探针判定（不
因接线而伪造 vendor 侧恢复）。

D5 **portable 包的 checkpoint「原样携带」而非重建**：checkpoint 是多权威
的投影（ADR-0308），`session_id/checkpoint_id/fingerprint` 均与源会话绑定
——import 不改写 identity（改写即破坏指纹与「as-of-export」诚实性），由
目标会话 revalidate 按其世界状态裁决（refs 缺席 → `requires_replan` 逐项
verdict）。rename 立即落 caller 的 Conversation 行（resume_anchor 同款，
杜绝「首个发言者认领」所有权窗口；匿名 caller 落 owner_token 行，不造
legacy NULL/NULL）。

D6 **脱敏与指纹的稳定性耦合**：净化必须确定性幂等（身份键剔除 / 秘密键
`[REDACTED]` / 内网 `<intranet>` / 路径 `<path>`），不用
`redact_provenance_args` 整树有界（4KB 截断会破坏指纹往返）；bundle 指纹 =
checkpoint payload 去挥发键的 `content_fingerprint`（单一来源）→ 往返逐
字节一致。决策摘要只取结构化字段（自由文本零携带）——user_message 不出包。

D7 **precision 的样本源纪律**：`sample_source` ∈ {live, chaos} 显式披露，
不混装；live 优先（进程台账非空时），doctor 独立进程恒空 → chaos 实测
（15/15）。nightly real-provider 未 armed（`gh secret list` 空，2026-12-10
实测）→ 无线上样本可读，不产假线上值。

D8 **totalFromProvider 显式 false ≠ None**：vendor 合流取 AND（false 会把
combined 置 false，缺席语义 false）；宿主两通道 `isinstance(bool)` 严判 →
显式 False 保留 False（vendor 明示目录价），缺席/畸形 → None（标志未知）；
台账桶只认 `is True` → 两类都落 estimated（词表 provider/estimated/mixed/
unknown 不变）。

D9 **锚点测试改合成直钉**：`test_strict_upload_gate_excludes_bare_object_
clean_tools` 的「活体面含根位裸节点」自证前提被本波合法清零推翻（12-07 D10
同款）——守卫意图（门逻辑活性）改合成裸 schema 直接钉：裸节点进 optout、
投影节点恢复资格 + 活体面 gated 必须为空。

D10 **master 既有红披露（不碰）**：`test_tool_registry_rationalization.py::
test_every_tool_is_classified` 在基线 `b89447ec8` 即红（40 个工具未在
`categories.py` 登记——P2 波占用面，实测复现于 pristine worktree
wt-20261209-p3）。本波零触碰。
