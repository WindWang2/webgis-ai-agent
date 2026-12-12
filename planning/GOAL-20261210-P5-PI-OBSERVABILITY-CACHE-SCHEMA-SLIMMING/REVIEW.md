# REVIEW — GOAL-20261210-P5（独立对抗 review 清偿记录）

- Reviewer：独立对抗 review subagent（只读，审计 8a0f492d1 全 diff 53 文件）
- 结论：**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×5 / P2 ×9；P1 全部清偿，P2 按
  性价比清偿 5 项 + 如实披露其余）

## P1 逐条清偿

| # | 发现 | 清偿 | 验证 |
|---|---|---|---|
| P1-1 | failback 三重误报：(a) 恢复事件归属观察会话；(b) from_model 取全局 deque 尾（跨角色串扰）；(c) no_capable_fallback 回落主模型被当恢复 | 披露状态机重构：failback 强制 `attribute_session=False`（session_id=""，进程级恢复事实不背书）；新增 `_last_fallback_model_by_role` 按角色记 fallback 落点（from_model 单一来源）；failback 三闸——prev=fallback ∧ 本次理由码无 `primary_cooldown:*`/`no_capable_fallback` 才记 | 新增用例 `test_no_capable_fallback_does_not_record_failback` / `test_failback_from_model_is_role_scoped_and_prefer_not_disclosed` / `test_failback_is_unattributed_to_observing_session` |
| P1-2 | 端点把 session_id="" 事件泄给任意会话（过滤条件 `not session_id or …`） | `session_events` 严格 `session_id == session_id` 过滤；`session_count = len(events)`（口径一致）；无归属事件只进全局 `total` | 端点测试补无归属事件断言（session_count=1 / total=3 / events 全属本会话） |
| P1-3 | turn_strategy.py:115 直调 route() 完全绕过披露 | 披露点下沉 `ModelRouter.route()`（变更检测）——resolve_config 与 turn_strategy 等一切直调方同面覆盖；resolve_config 旧挂钩移除 | 新增 `test_turn_strategy_inherit_path_discloses_via_route`；既有 chaos 6 用例在新挂点下全绿 |
| P1-4 | 摘要截断保最旧弃最新 → recent 兼容面在 >4096 条时失真 | 保尾截断：`matched[-max_entries:]`——decisions 恒携带**最新**段，recent 恒为日志真实最后 ≤16 条 | over_cap 用例补三断言（decisions[0]=最旧保留条 / recent[-1]=日志最后条 / recent 长度=16） |
| P1-5 | webgis_user_decision / webgis_visual_evidence_read 降档伤交互通道恒在性（用户发截图/泛化轮核对不命中域词表，list_available_tools 只能发现不能挂载）；且 H18「11 件跨 poi/spatial_ops」措辞与实际 6 域不符 | 两件**回退 tier1**（交互恒在性优先于瘦身余量；对齐 propose_plan 的 D4 同款纪律）；文档措辞改「9 件 tier1→2 + 回退记录」 | 结构门重测重锚 20195/34、35755/50、36210/52（vs 提交前基线 chars -37.5%~-45.5%、count -27.5%~-30.6%，双指标仍全部 ≥20%）；门测两遍 7 passed |

## P2 处置

| # | 发现 | 处置 |
|---|---|---|
| P2-1 | fallback 持续期每次调用刷事件 | **已修**：变更检测去重（同一 fallback 态重复 resolve_config 零新事件，用例 6） |
| P2-2 | 台账计数无锁 | **已修**：`_switch_lock` 包裹计数/deque/状态机变更 |
| P2-3 | decision_log 后台队列有界丢弃 → JSONL 面 best-effort | **披露**：record_provider_switch docstring 明示（台账面不受影响；doctor 计数=JSONL 面如实口径） |
| P2-4 | cache_hit_rate 分母口径（Anthropic 词汇 input 不含 cached）| **披露**：与仓库 provider 主词表一致（USAGE_TOTAL_FIELDS 既有口径）；前端 CacheBar 加 rate>1 视觉上限（<RENDER_CLAMP>） |
| P2-5 | 剥 default 后 wire 不再展示默认值 | **既有裁决**：ADR-0237 minimal 档同口径（展示形态不影响行为判定，服务端 pydantic 默认仍在）；PR body 风险节披露 |
| P2-6 | doctor 耦合 decision_log 私有 `_LOG_PATH`；sys.path 副作用 | **接受**：与测试同款用法；sys.path.insert 为 doctor 独立进程既有模式 |
| P2-7 | workflow label 不存在即红 + 无 issue 去重；drift 脚本畸形 manifest 裸 traceback | **已修**：`gh label create … || true` 兜底 + 同题开放 issue 去重；脚本畸形 JSON → typed exit 3（负路径实测） |
| P2-8 | SessionUsageResponse 透传 cache_hit_rate 未声明字段 | **接受+披露**：extra="allow" 惯例（与 runtime continuation.usage_summary 加性同款）；PR body 兼容性节披露 |
| P2-9 | 弱断言 + 缺 P1 场景覆盖 | **已修**：弱断言改精确（reason_codes == (primary_configured,)）；新增 P1 场景用例 4 个（见上） |

## 「未发现」清单（reviewer 明确核查通过）

红线 diff / prefer_model 误报 / doctor asyncio 安全 / 预算 18KB preferred 豁免 /
sorted(fresh) 语义 / 端点归属门 / 指纹与 2MiB 闸 / TypedDict-OpenAPI / 测试污染 /
decision_log 双计数 —— 全部干净。
