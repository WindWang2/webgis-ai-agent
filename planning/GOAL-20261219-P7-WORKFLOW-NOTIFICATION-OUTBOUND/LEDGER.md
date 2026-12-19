# P7 LEDGER

| 轮 | 改动 | 验证 | 结论 |
|---|------|------|------|
| R0 | worktree+侦察+领号 0124+段位登记 | heads 单头 0123；alloc OK | 基线确立 |
| R1 | 模型两表+迁移 0124+WP1 服务层（CRUD/守卫/上限/词表/握手门控） | slice A 16/16 绿（红先行确认；形状/策略校验分层——测试暴露注入旁路已修） | WP1 服务层成 |

## 轮次记账（续——主会话恢复后）

### R10 celery 任务体+fanout 接线（2026-12-19 深夜）
- workflow_notification_deliver 任务体：行缺席有界自愈（5s×12=60s 预算）
  + deliver_one 委托 + SessionLocal/commit 纪律（schedule_tasks 范式）
- fanout 接线进 record_notification SAVEPOINT 旁路（双保险 try——
  扇出失败绝不炸通知主路径）；task_queue.py include 追加一字符串
  （最小触碰，非禁改面已核）
- 接线引发测试语义升级：内部扇出先行，autouse fixture 替换入队面为
  记录器（端到端语义更诚实）——56/56 绿（含既有 9 例零回归）

### R11 rotate 明文回吐缺陷根治（红先行）
- 自查发现设计缺陷：rotate_secret 生成明文即弃——接收方永远无法校验
  （轮换即死密钥）。红测试 2 例先挂，改元组返回 (row, plaintext|None)
  后 49/49 绿

### R12 路由层+auth 矩阵（19 例红先行全绿）
- notification_subscriptions.py 七端点：CRUD+deliveries+redeliver；
  视图投影绝不泄 digest；NOT_FOUND 族→404 其余→422
- commit 纪律分层定案：路由直面服务尾 commit（schedules 同款）；
  fanout 乘产生方事务；deliver_one flush-only 由任务体 commit
- test_api_auth_required 42/42（allowlist 零新增）

### R13 切片 D+E（出站策略 8+渠道边界 9）
- 出站策略实证（生产链 validate_target_url）：loopback/RFC1918/元数据/
  IPv6 环回/链路本地全 typed 拒收+allowlist 模式公网未登记拒收+
  unrestricted 公网字面 IP 过——全字面 IP 零 DNS 零外网
- 渠道边界：空串/大写/空白/None/email_digest 全 typed；_matches channel
  闸纵深防御实证。实现双码设计（INVALID vs NOT_IMPLEMENTED）比测试
  预期更精确——修测试对齐。91/91 绿（82 新增+9 既有）

### R14 迁移实证
- alembic heads 恰 1=0124；alloc check 115 迁移 OK
- SQLite 在线实证：0001→0124 全链有序执行 exit 0；两表 schema 正确
  （CHECK/FK CASCADE/唯一索引 uq_wfnotifdel_sub_notification 在案）；
  模型↔迁移零漂移抽查通过；Boolean 源用 sa.true()（SQLite 渲染 1 为
  方言产物非整数字面量违规）
- 如实披露：本机无 docker 无 PostGIS server——PostGIS 实证依赖 CI
  迁移门（release-blocking lane 在案）；离线 --sql 对仓内幂等式迁移
  无效（0115 模板同样空输出——工具局限非迁移缺陷）

### R15 WP4 邮件终核
- rg -i "smtp|send_mail|sendmail" app/ 仅命中安全词表——无邮件基建实锤；
  email_digest typed CHANNEL_NOT_IMPLEMENTED 拒收+界面/文档如实说明

### R16 WP5 前端面板（12 例红先行全绿）
- governance.ts 出站订阅七函数（面板段客户层——governance.ts 非他波
  占用面已核）；SubscriptionPanel 创建/启停/删除/轮换/投递历史/重投
  +密钥一次显示+aria-live+键盘可达+email 如实说明
- 挂 MetricsPanel 通知段；zh/en 键集一致 180/180；: any 零命中；
  工作流组件回归 78/78 绿

### R17 WP6 j92 旅程
- j92 mock 档 smoke：新建订阅握手通过→密钥一次显示→事件投递 success→
  手动重投新增 pending 记录——**一次通过**（18.3s 含 dev server）；
  registry.ts 恰 +1 行（numstat 1/0 实证）

### R18 WP8 文档
- ADR-0356 已写 Status: 已实现（订阅模型/签名握手/投递重试/出站关系/
  邮件取舍/边界全覆盖）；用户指南新文件+v6 指南交叉指针；
  UBIQUITOUS_LANGUAGE 三词条（订阅规则/投递记录/握手验证）；
  CONTEXT.md 通知段补出站句

### R19 独立对抗 review 清偿（4 例红先行，67/67+回归绿）
- P1-1/P1-4（deliver_one 无并发守卫/链式分叉双发）实锤——原子认领
  UPDATE 状态门清偿：第二执行者 rowcount=0→skipped 零 HTTP（红：
  delivering 行被重复发送 success；绿：skipped）
- P1-2（redeliver commit 前入队→快 worker 永久空转）实锤——入队后移
  commit 之后+id commit 前捕获（commit 后 expired 访问 row.id 触发
  refresh 重启事务——测试一度仍红，机制级定位后根治）
- P1-3（fanout 冲突滞留污染产生方 commit）**本版 SQLAlchemy 实证为
  理论误报**（最小实验：冲突对象不在 _new，commit 干净）——仍加
  expunge 一行硬防钉死版本敏感行为，竞态施工确定性测试（注入 enqueue
  回调循环中途核心插入竞态行）在案证明冲突真触发
- review 干净面确认：签名 crypto/SSRF/守卫/commit 分层/迁移模型对齐/
  词表/前端——无一失真
- workflow_id 过滤的载荷依赖（仅 sla 载荷带 workflow_id——预算/模板
  载荷无此键）登记为文档级披露，workflow 维度订阅对无键事件不匹配
  属 spec 语义


## 完结行（closeout）

- build exit 0；lint/typecheck exit 0；test:ci 7680/2（两失败均基线既有归属：ztmp 临时探针已删+P3 面 map-action-handler 零关联实证）
- 后端新增用例终态：91（outbound 67 + routes 19 + 匿名 401 矩阵 5）；联合回归连续两遍；j92 连续两遍（3.5s/6.8s）；ruff 零命中
- 独立 review P1×4 全清偿（原子认领/入队序/硬防），P0×0 残留零
- merge-base==origin/master（d8cd41025 未前移，无需 rebase）；9 提交线性
- PR：https://github.com/WindWang2/webgis-ai-agent/pull/2482（未合并，未等 CI）——目标完结
