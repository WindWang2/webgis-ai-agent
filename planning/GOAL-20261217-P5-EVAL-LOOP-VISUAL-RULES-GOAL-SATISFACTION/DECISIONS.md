# DECISIONS — P5

## D-001 visual_evaluator package migration（待验证）

任务要求路径 `app/lib/harness/visual_evaluator/rules.py`，但 master 已存在 `app/lib/harness/visual_evaluator.py`。为满足显式路径且保持所有既有 import 不变，计划把该文件迁移为 `app/lib/harness/visual_evaluator/__init__.py`（git rename），公开函数/常量原样 re-export/保留。风险：import 顺序或编辑器工具链差异；用现有 visual tests + compile/import smoke 验证。

## D-002 python_exec DTZ001 基线债

待复测。若 `ruff check app/ tests/ main.py manage.py` 在干净 master 即红且唯一失败仍属 P3 文件，本波不修改该文件；需在 PR 如实披露，除非存在仓库已接受的边界内豁免机制且不会违反 ratchet。

## D-003 L5 verdict 映射（初定）

ADR-0183 五态到 harness L5 三态：
- satisfied → pass
- failed → fail
- partial/blocked → fail（目标未满足；detail 保留原 verdict）
- not_evaluated/缺失 → not_evaluated

`missing_summary` 映射进 L5 `missing`/`detail`，不扩展 L1–L4，也不把 visual/rule 证据当作 fulfilled 背书。

### D-002 复核结果（2026-12-17）

ruff 0.17.6 原样命令 exit 1，唯一失败为上述 python_exec DTZ001。该失败不由本波引入；按边界不修改 P3 文件，也不新增 ratchet 豁免。最终 PR 将披露该 Oracle 缺口，并以本波触达文件的单文件 ruff 结果证明零新增 lint。

## D-004 视觉证据消费优先级

同一 generation 中若模型视觉评审已 evaluated，继续保持模型评审为视觉轴主证据（ADR-0158 零漂移）；若模型缺席/未评估而规则切片 evaluated，则规则证据兜底计入视觉轴。两者都未评估时保留最新 not_evaluated 原因。该优先级只决定反馈轴投影，不改变 ADR-0183 中 visual/assisted 不得单独背书 fulfilled 的等级语义。

## D-005 80% cap 解除口径

`compute_eval_scores` 的 heuristic canvas/layout proxies 不再是 20 分视觉切片的计分权威，只保留 diagnostic。只有五项 rule checks 全部 determinate（pass/fail）时：`visual_slice_evaluated=true`、`normalization_cap_lifted=true`、20 分按通过比例计入；任一证据缺失则总分仍按 80 分上限归一，视觉分为 0 且原因/missing 明确。

## D-006 L5 运行时裁决接入口径

ADR-0183 的 `evaluate_goal_satisfaction` 仍是唯一评估 oracle；本波不重算需求。新增纯投影 `project_goal_satisfaction_l5` 把持久化 report 的 5 态 verdict 映射到 harness L5 三态：satisfied→pass（要求逐需求 evidence_ids 在证且 L4 锚点通过），partial/blocked/failed→fail，not_evaluated/证据不足/来源代次不匹配→not_evaluated，并携带逐需求 facets 与 missing items。`map_product_block` 的 GoalVerification 同步披露该 L5 投影；PiAgentHarness 只通过构造器注入的只读 reader 消费持久化 report，reader 失败或缺席时保留 ADR-0158 visual fallback。

## D-007 评估证据 API 投影边界

两个端点均为 `session:read` 且叠加 `require_owned_session`；`allow_anonymous_owner=True` 只为保留匿名 owner-token 会话模型，所有权仍由后者强制。API 不重算 oracle：`eval-evidence` 只读 SessionPlan steps 的回合执行证据、`_cartographic_review` 的 L2-L4 事实与 `map_product` 的 L5 投影；`visual/{product_ref}` 只读当前指纹匹配产品上的 `rule_visual_judge` 逐项证据。`turn_id` 查询只把 L1 解释为回合级；L2-L5 没有逐回合快照时显式 `not_evaluated`（`turn_scoped_*_evidence`），不把当前产品事实误标为旧回合证据。

## D-008 前端挂载与 i18n 注册口径

评估证据是 session-scoped 只读投影，最小侵入挂载点选在 ChatTab 的会话水合区之后：默认折叠，用户显式打开才请求两个只读端点；展开面独立滚动，不挤占既有 42% 小型水合卡带。`messages.ts` 的静态 catalog 架构使一个新 namespace 在机械上必须有 zh import、en import、AppMessages type entry、zh registration、en registration 五处窄行；本波不做动态 import/catalog 重构，也不把 evalEvidence 混进既有 namespace。「1 行注册」按「只新增一个命名空间、且每处注册行都与该命名空间直接相关」的口径执行，避免为字面行数牺牲类型安全或做大范围 i18n 重构。

## D-009 review 后的跨代新鲜度与阈值 oracle 口径

独立 review 指出的两类 staleness 是真实信任边界缺陷，因此收口为强制证明：读侧重新读取权威当前 MapSpec 并用 `cartographic_fingerprint` 计算当前指纹；`cartography.mapspec_fingerprint` 缺失/不匹配时，L2-L4、product 与 visual endpoint 都降级为 `not_evaluated + current_generation_evidence`。L5 以 `map_product.checked_revision` 对当前 `_cartographic_mutation_revision` 强制证明；revision 缺失、不可 parse 或不匹配时，pass/fail 都不得认证当前代次。`satisfied` 要升为 pass 还必须过 L4 anchor；该约束同时落在 harness derive、GoalVerification reconcile 与 eval-evidence 读侧。

review 的 P2-3（satisfied 不得混有 failed/not_evaluated requirement）经复核**有意拒绝**：ADR-0183 `_aggregate` 支持 `success_threshold < 1.0`，且 failed required row 已使全局 failed；强制“所有行 fulfilled”会重算并改写 oracle 阈值语义，违背 D-006 的纯投影边界。最终只保留信任边界所必需的反伪造检查：satisfied 至少有一个 fulfilled row，且每个 fulfilled row 都带 `evidence_ids`。
