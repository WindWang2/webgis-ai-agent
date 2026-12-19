# PR: feat(p7): 工作流通知的出站渠道——订阅规则 + 带签名的 Webhook 出站 + 投递记录与重试 + 通知面板的订阅管理（ADR-0356）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261219-P7-WORKFLOW-NOTIFICATION-OUTBOUND 任务书（goal-loop 全自动执行）；前置依赖 ADR-0341 通知事件总线已合并（应用内清单，本 PR 补出站腿）
- Baseline：`origin/master @ d8cd41025`（2026-12-19，执行时实测；与任务书快照一致无漂移）
- Dedup：open PR/issues 开局核查均为 0；**0115 `webhooks.py` 为入站触发钩**（HMAC 入站），本 PR 为出站镜像不重复造轮；P4 出站策略文件只读消费零修改；兄弟目标边界——P1 派生文件 / P2 六分片 / P3 制图闭环 / P4 出站防护 / P5 python 工作台 / P6 model_runtime 零触碰（diff 26 文件全在自有面）

## 根因与证据（Problem Evidence）

1. 通知只落库不外发：`app/services/workflow_runtime/notifications.py` 的 `record_notification` 是唯一写入点，读取面仅 `GET …/workflow-notifications` 列表与已读标记——运维/集成场景无法主动送达（ADR-0341 自己把「外部告警渠道集成」列在 Out of Scope）
2. SSRF 红线：12-18 #2470/#2471 修复过调用方可控地址直接抓取——Webhook 目标地址正是调用方可控地址，必须先过出站策略（`app/core/egress.py` + `data_fabric/security.py`）
3. 仓库无邮件发送基建：`rg -i "smtp|send_mail|sendmail" app/` 仅命中安全词表——email_digest 渠道只能如实登记未实现

## 改动清单（Architecture & Files）

- **订阅规则**（迁移 0124，两新表 additive）：项目级 workflow/事件类型/严重程度/渠道矩阵过滤（空集=全部），上限 20 条/项目，密钥 SHA-256 digest 落库明文仅创建/轮换回吐一次
- **握手门控**：创建/url 变更/密钥轮换/未验证启用请求 → POST 挑战 `{"type":"workflow_notification_handshake","challenge":"<hex>"}`——**2xx 且回显 challenge** 才 verified，未过硬禁启用（spec 硬约束）
- **签名出站**：`HMAC-SHA256(key=sha256(secret).digest(), ts.body)` 头 `X-WebGIS-Signature: t=<epoch>,v1=<hex>` + Event-Id/Delivery-Id 事件标识头（镜像 0115 入站配方，接收方可独立校验，±300s 时间戳容差参考实现在案）
- **出站策略**：形状检查（绝对 http/https）**恒执行不经注入点**；网络策略走生产链 `assert_egress_allowed` + `validate_url(allow_private=False)`——私网/环回/元数据/IPv6 ULA 全拒；`make_safe_session` 每跳 redirect 重过闸；连接 5s/读取 10s/响应体 64KB 上限
- **投递账本**：`(subscription_id, notification_id)` 唯一索引即幂等锚；fanout 乘 `record_notification` SAVEPOINT 旁路同事务落账（失败绝不炸主路径）；celery countdown 链式退避 30s×4^(n-1) 上限 5 次（仓内无 beat——链式即调度，不新建调度器）
- **原子认领**（review 清偿）：`deliver_one` 入口 `UPDATE … WHERE status IN ('pending','retrying')` 状态门——并发/分叉/broker 重投的第二执行者 skipped，任一时刻每条行至多一个在途发送
- **手动重投**：写面守卫+状态归 pending 新链语义+入队严格 commit 后
- **面板**：通知面板新增「出站订阅」区（创建/启停/删除/轮换/投递历史/重投，键盘可达，email_digest 未实现如实说明，明文密钥一次显示警示）
- 新增：`app/services/workflow_runtime/notification_delivery.py`、`app/models/workflow_notification_outbound.py`、`app/api/routes/notification_subscriptions.py`、`migrations/versions/0124_*.py`、`SubscriptionPanel.tsx(.test.tsx)`、`j92-*.journey.ts`、两测试文件、ADR-0356、用户指南
- 修改：`notifications.py`（fanout 接线 8 行旁路）、`task_queue.py`（include +1 字符串）、`main.py`（+2 行路由注册）、`MetricsPanel.tsx`（+2 行挂载）、`registry.ts`（末尾恰 +1 行）、两个 workflowSchedule.json（只增键）、UBIQUITOUS_LANGUAGE.md、CONTEXT.md、v6 指南交叉指针

## 验证命令与输出摘要（Test Evidence）

- `.venv/bin/pytest tests/unit/workflow_runtime/test_v6_notification_outbound.py tests/unit/workflow_runtime/test_v6_notification_subscription_routes.py -q --no-cov` → **98 passed**（67+19+匿名矩阵5+完整性8；新增用例分布：订阅规则与守卫 20+/签名与握手 15/投递与重试与幂等 22/出站策略校验 8/渠道边界 9/路由矩阵 19——累计 ≥44 远超）
- `.venv/bin/pytest tests/unit/workflow_runtime/test_v6_notifications.py -q --no-cov` → 9 passed（既有面零回归）
- `.venv/bin/pytest tests/test_api_auth_required.py -q` → **42 passed，PUBLIC_MUTATING_ALLOWLIST 零新增**
- 关键 Oracle 连续两遍一致：联合回归 137/137 后再单跑 86/86；匿名 401 矩阵 5/5（真实 get_current_user 依赖行使）
- 迁移实证：`alembic heads` 恰 1=0124；`alloc_migration.py --check` 115 迁移 OK；SQLite 在线 `alembic upgrade head` 0001→0124 全链有序 exit 0，模型↔迁移零漂移抽查通过，Boolean 源 `sa.true()`（**如实披露：本机无 docker/PostGIS server，PostGIS 实证依赖 CI 迁移门 release-blocking lane**；离线 `--sql` 对仓内幂等式迁移无效——0115 模板同样空输出，工具局限非迁移缺陷）
- `ruff check app/ tests/ main.py manage.py` → All checks passed
- 前端：`pnpm run typecheck` exit 0；`pnpm run lint` exit 0（--max-warnings 0）；`pnpm run test:ci --maxWorkers=2` → **7680 passed / 2 failed**——两失败均基线既有非本波：①`ztmp-cap.journey.ts` 未注册=本会话临时截图探针残留（已删除，非提交内容）②`map-action-handler.test.tsx` export_map ack 形状——P3 占用面，本波 diff 与其依赖链零关联（`git diff --name-only` 零触碰+import 图零引用实证）
- `pnpm run build` → **exit 0**（一次性额度实测）
- Playwright j92 → **1 passed**（连续两遍，3.5s/3.3s）；registry.ts numstat 恰 1/0
- zh-CN/en-US workflowSchedule 键集一致 180/180；`rg -n ": any"` 对本波新增前端文件 0 命中
- `git diff --name-only origin/master...HEAD` 不含 `frontend/package.json`/`pnpm-lock.yaml`/`app/core/network.py`/`app/services/data_fabric/security.py`/P1-P6 占用文件（逐项机检）；`git diff --check` 干净

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 subagent（只读，非实现者）；结论：ACCEPT-AFTER-FIXES
- 计数：P0 ×0 / P1 ×4 / P2 ×1
- 逐条清偿：
  - `P1-1 deliver_one 无并发守卫（delivering/retrying 可双发）` → 原子认领 UPDATE 状态门；红测试 `test_review_p11_delivering_row_not_redelivered`（红：重复发送 success；绿：skipped 零 HTTP）
  - `P1-2 redeliver commit 前入队→快 worker 永久空转` → 入队严格 commit 后+id commit 前捕获（expired 访问陷阱机制级定位）；`test_review_p12_redeliver_enqueues_after_commit`
  - `P1-3 fanout 冲突滞留污染产生方 commit` → **本版 SQLAlchemy 实证为理论误报**（最小实验：冲突对象不在 _new，commit 干净）；仍加 expunge 硬防钉死版本敏感行为；确定性竞态施工测试 `test_review_p13_fanout_conflict_race_keeps_producer_commit_clean`（注入 enqueue 循环中途核心插入竞态行，racer 在账断言证明冲突真触发）
  - `P1-4 链式分叉重复投递` → 同 P1-1 原子认领一统清偿；`test_review_p11_retrying_row_delivers_exactly_once_under_double_fire`
  - `P2 redeliver 不校验订阅存在` → FK CASCADE 下不可达，reviewer 自注非缺陷，不处理
- Review 干净面：签名 crypto/SSRF 每跳/七端点守卫/fanout 事务纪律/attempt 计数/迁移模型对齐/词表一致/前端键盘可达——逐项确认无失真
- 未清偿项：无 P0/P1 残留

## 数据完整性复审（用户驱动第二轮，PR 期内清偿）

独立 review 之后的第二轮深扫（动机：append-only 审计与状态机完整性）——四项 P1 级缺陷全部严格 TDD 清偿（红先行 8 红→8 绿，三笔原子提交）：

| 缺陷 | 机制 | 清偿 |
|------|------|------|
| F1 审计抹除+spec 违反 | 初版 redeliver 原地重置：唯一索引 `(sub,notification)` 使「记录新增一条」永不可能，且 attempt/reason/error 清零毁证；j92 mock 假绿掩盖真实后端违反 | **append-only 账本**：`chain_seq` 列+复合锚 `(sub,notification,chain_seq)`+`superseded` 终态；fanout 恒 chain 0（幂等锚不受损），重投加行前行历史原样保留 |
| F2 链干扰 | 初版「旧链败者 skipped」分析证伪：失败路径行归 retrying 而认领门恰含 retrying——旧链 countdown 任务照样认领，两链交错发货退避全毁 | 链即行、行终态即链死——supersede 后旧链迟到任务结构性 skipped（测试钉扎零发送） |
| F3 在途双发窗+卡死无恢复 | 初版 redeliver 无条件重置连 delivering 在途行都覆盖→countdown 0 并行双发；崩溃卡死行永困 | 新鲜在途 typed `DELIVERY_IN_FLIGHT` 拒投；超龄 120s（staleness 进 WHERE 竞态安全）视为崩溃卡死——重投成唯一恢复路径 |
| F4 SQLite FK 沉睡 | 无 pragma 的 SQLite 静默不强制外键——CASCADE 从未真测（实验：残留 1 vs pragma ON 残留 0） | pragma 引擎级联实证测试在案；附带显形仓内沉睡约束：pragma 一开全表 FK 皆醒，测试数据 organizations 行须先行 |

- 迁移 0124 未合并故原地修正（未部署无下游）：复合锚拒同 chain 收异 chain、CHECK 收 superseded 拒 bogus、全链升级 exit 0 实证
- 验证增量：后端 **98/98**（含 8 个完整性新例）连续两遍；路由/auth 矩阵 42/42；面板 14/14（含 append-only 与按钮可见性两新例）；typecheck/eslint/ruff 全净；j92 复跑通过（9.1s）
- ADR-0356 条目 11 重写+条目 13 证伪修正+完整性补记章；用户指南/词表对齐

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive——两新表+新端点+面板新区；既有通知读写面零语义变化（9/9 既有测试原样绿）；`record_notification` 签名不变，fanout 为内嵌旁路
- 回滚方式：revert 本 PR 六个提交即完全退出（出站面消失，应用内通知如故）；迁移可 downgrade（0124 两表 drop，数据无迁移依赖）
- 残余风险（如实披露）：
  1. worker crash 于在途发送后行滞留 delivering——手动重投可复活（at-least-once 诚实上限；接收方以 X-WebGIS-Delivery-Id 去重）
  2. workflow 维度过滤依赖载荷 `workflow_id` 键——SLA 载荷有、预算/模板载荷无：workflow 维度订阅对无键事件不匹配（spec 语义，已文档化）
  3. 入队失败残余=行在账无任务（手动重投兜底，账实一致）
- 派生文件漂移归属 P1：`refresh_derived_artifacts.py --check` 8 项（api-docs/RELEASE_READINESS/endpoint-scope-matrix/field-contract-snapshot/generated-artifacts/lockfile-freshness/openapi-snapshot 等）——**派生文件为 P1 占用面，按协议只记录不刷新**；其中 openapi/scope-matrix/api-docs 漂移部分由本波 7 个新端点机械引起，P1 合并时刷新即可闭合

## Out of Scope

- 跨组织订阅 / 短信与即时通讯专用适配 / 邮件渠道实现（如实登记未实现，不引入新依赖）
- 出站策略文件修改（P4 面）；受信私网配置出口（P4 落地前内网接收方不可用，用户指南已如实说明）
- WebSocket/SSE 实时推送面；投递载荷跨版本 schema 治理（消费方生态成熟后另案）

## 接口清单

| 端点 | 方法 | 说明 |
|------|------|------|
| `/projects/{p}/notification-subscriptions` | POST | 创建（201；明文密钥仅此响应回吐；握手未过创建即禁用） |
| `/projects/{p}/notification-subscriptions` | GET | 清单（created_at 正序） |
| `/projects/{p}/notification-subscriptions/{id}` | GET | 单条（跨项目 404） |
| `/projects/{p}/notification-subscriptions/{id}` | PUT | 部分更新（target_url/event_types/severities/enabled/rotate_secret；url/密钥变更强制重握手） |
| `/projects/{p}/notification-subscriptions/{id}` | DELETE | 删除（投递行 CASCADE 随灭） |
| `/projects/{p}/notification-subscriptions/{id}/deliveries` | GET | 投递历史（倒序 ≤100） |
| `/projects/{p}/notification-deliveries/{id}/redeliver` | POST | 手动重投（写面守卫） |

## 签名校验说明（接收方）

1. 取头 `X-WebGIS-Signature: t=<ts>,v1=<hex>`；2. 拼 `str(ts).encode()+b"."+<原始请求体>`；3. 键=`sha256(明文密钥)` 原始字节做 HMAC-SHA256；4. `hmac.compare_digest` 比对；5. 拒绝时间戳偏差 >±300s。握手：对 `{"type":"workflow_notification_handshake","challenge":"<hex>"}` 以 2xx 回显 `{"challenge":"<同值>"}`。

## 截图

- `planning/GOAL-20261219-P7-WORKFLOW-NOTIFICATION-OUTBOUND/p7-panel-zoom.png`（订阅面板：已验证/已启用行+投递历史 success/pending 两行+创建表单+email 未实现说明）
- `planning/GOAL-20261219-P7-WORKFLOW-NOTIFICATION-OUTBOUND/p7-panel-full.png`（指标 tab 全景）

## CHANGELOG 条目草稿（不改 CHANGELOG.md——P1 占用面）

```
### Added
- 工作流通知出站渠道（ADR-0356）：项目级订阅规则（workflow/事件类型/严重
  程度矩阵，上限 20 条/项目）+ HMAC-SHA256 签名 Webhook 投递 + 挑战握手
  门控 + 投递账本（唯一索引幂等）+ 指数退避重试（30s×4^(n-1) 上限 5 次）
  + 手动重投 + 通知面板订阅管理区；email_digest 渠道登记未实现。迁移 0124。
```

## 字段核对清单

- [x] 标题含 type/goal-id 与 ADR 编号
- [x] 来源可追溯+baseline sha+dedup 结论
- [x] 根因 ≥1 条 file 级证据
- [x] 改动清单齐全+关键契约成文
- [x] 验证命令可复制+两遍一致结论
- [x] Review P0/P1 全清偿逐条可追溯
- [x] 兼容性结论+回滚方式+残余风险
- [x] Out of Scope 成文+归属
