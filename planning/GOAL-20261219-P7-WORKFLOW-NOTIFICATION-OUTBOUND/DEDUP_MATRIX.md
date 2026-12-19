# P7 DEDUP_MATRIX — 既有面核查与去重结论

| 候选复用面 | 实测结论 | 决策 |
|-----------|---------|------|
| 0115 `webhooks.py` + `workflow_webhook_hooks/deliveries` | **入站触发钩**（外部→本仓），HMAC 验签方向相反；表语义/守卫/生命周期不同 | 不复用表；**镜像签名配方**（t=,v1= 头/sha256(secret) 键/ts.body 消息）保生态一致 |
| 入站签名函数 `verify_hook_signature` | 入站语义绑定 hook 记录查询 | 出站自写 `sign_outbound_payload` 镜像配方，测试含跨向互验（同配方产生同签名） |
| `bounded_get`（出站防护） | 只覆盖 GET | 不复用；POST 流式限额自建（make_safe_session 每跳过闸照用） |
| `make_safe_session` / `assert_egress_allowed` / `DataFabricSecurity.validate_url` | 生产链齐备，私网/元数据/环回拒绝含 DNS | **只读消费零修改**（P4 面）；`validate_target_url` 薄封装组合三层 |
| celery beat 周期扫描 | **仓内无 beat**——schedule tick 靠外部触发 | 不依赖扫描；链式 countdown 自举（DECISIONS D2） |
| 持久作业机制 `jobs/store.py` | P2 占用面；且其语义为长任务非投递链 | 只读参考不消费 |
| 邮件发送实现 | `rg -i "smtp\|send_mail\|sendmail" app/` 仅命中安全词表；smtplib 在禁用 import 黑名单 | **无基建实锤**——email_digest 登记 CHANNEL_NOT_IMPLEMENTED，不引入依赖 |
| `schedule_tasks` celery 任务范式 | SessionLocal/commit/异常纪律成熟 | 范式镜像（范式复用≠代码复用） |
| `workflow_schedules.py` 路由范式 | typed error→404/422、读写守卫分离成熟 | 范式镜像到新路由文件 |
| `NotificationList.tsx` 面板范式 | 静态键映射（ADR-0330 禁拼接）、aria-live | 范式镜像到 SubscriptionPanel |
| `template_subscriptions`（模板版本通知产生点） | 名字近似但语义为「模板订阅触发通知事件」非「通知出站订阅」 | 只读消费其事件流，零修改；词表已区分（UBIQUITOUS_LANGUAGE 补条） |

## 占用面冲突核查（P1-P6）
- diff 29 文件逐项比对 P1（派生文件/requirements.lock/工作流文件/基线文件/CHANGELOG）P2（jobs/store.py 等）
  P3（map-action-handler 等）P4（network.py/security.py）P5（python-workbench）P6（model_runtime）占用清单——**零交集**
- 派生文件漂移（openapi/scope-matrix/api-docs 等 8 项）归属 P1 记录不刷新
- `frontend/package.json`/`pnpm-lock.yaml`/`eslint.config.mjs`/`playwright.config.ts`/`messages.ts` 零触碰机检通过
