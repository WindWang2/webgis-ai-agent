# DECISIONS — P5

| # | 决策 | 理由 | 备选与否决 |
|---|---|---|---|
| D1 | 租约复用 `updated_at`，不加 lease 列 | 认领即刷新 updated_at（deliver_one:686）；delivering 行在途期间无其他写手；redeliver 已用同字段超龄判定（:839,:859-869）——单一事实源 | 独立 `lease_expires_at` 列：需迁移且与 updated_at 冗余 |
| D2 | 清扫动作 = 条件转移 delivering→retrying + 原因 `lease_expired`，再 enqueue(0)，同 row id 重投 | 「接收方以投递标识去重，重复投递安全」要求投递标识跨崩溃恢复不变——新链行会换 id（违反目标语义）；既有链（认领门 + MAX_ATTEMPTS）天然实现「按既有重试策略再投一次」 | append-only 新链行（手动重投语义——那里换 id 是点击者可理解的；崩溃恢复不是） |
| D3 | deliver_one 回写改条件 UPDATE（WHERE id ∧ status='delivering'） | 竞态不变量「写手只在在途时落结果」：清扫转移在前→迟到回写不落（行由重投链给出真实结果）；回写在前→清扫 WHERE 不命中零覆盖；清扫任务迟到→认领门 skipped | 保持 ORM 无条件写：清扫任务与慢回写交错时 failed 可覆盖 success（违反目标） |
| D4 | 自愈计数落列 `self_heal_count`（迁移 0127） | 「次数有上限」需持久计数；入队失败场景下任务侧计数不可得（任务根本没起来） | 用 attempt_count 兼职：它是认领凭证，语义污染 |
| D5 | 自愈只针对首发（pending ∧ attempt_count=0） | 目标原文「超过首发等待时间仍无尝试记录」；重试链入队失败行有 next_attempt_at 账面，手动重投兜底不变 | 连 retrying 一起扫：语义扩张，出界 |
| D6 | 预算 payload 批量回查 WorkflowBudget；模板在 fire_version_available 内按 domain 推导 | 事件行无 workflow_id；模板行即 Workflow 行（domain=workflow 时 source_template_id 即工作流 id）；atlas 域无工作流归属——None + 类型化 `workflow_id_reason` | 每事件单查（N+1）；改 WorkflowBudgetEvent 模型（迁移膨胀、改语义出界） |
| D7 | 健康端点落 notification_subscriptions.py（前缀 /projects/{id} 同文件） | ADR-0356 投递面的自然家；目标文件清单写 workflow_notifications.py 系上一波文件名记忆（该文件是 ADR-0341 应用内清单面），「对应的 schema 模型」意图即本波通知路由段 | 塞进 workflow_notifications.py：语义错位（应用内通知 ≠ 出站投递） |
| D8 | 清扫/自愈的生产接线：celery 任务 + main.py lifespan 周期（env 间隔，镜像 _periodic_stale_job_sweep） | 仓内无 beat；recovery.py:529/774 与 main.py:736-770 是既有先例；不接线则 WP1/WP3 只是死代码 | 只留 celery 任务等外部 cron：与 recovery 先例不一致，诚实性差 |
| D9 | 上轮决策写入 ADR-0359：预算事件匹配由「不匹配」变「按工作流匹配」是纠错 | _matches 语义从未变（键缺失→None≠值）；变的是数据完整性（键补齐），订阅作者意图本就按工作流过滤 | 视为新行为做兼容开关：过度设计 |
