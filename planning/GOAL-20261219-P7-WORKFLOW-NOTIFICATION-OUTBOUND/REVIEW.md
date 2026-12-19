# P7 REVIEW — 独立对抗 review 报告与清偿记录

- Reviewer：独立只读 subagent（非实现者，无写权限），任务书第三个 subagent 额度
- 范围：diff 全量（服务层/投递引擎/路由/迁移/前端/旅程/文档）
- 结论：**ACCEPT-AFTER-FIXES**；计数 P0×0 / P1×4 / P2×1

## P1-1 deliver_one 无并发守卫——delivering/retrying 行可被重复投递
- 发现：`deliver_one` 对行状态无原子检查，分叉链/broker 重投/手动+自动并发场景下同一投递行可被两个执行者同时发送——at-most-once-per-attempt 语义破裂，接收方收到重复 webhook
- 实证推演：任务 A 发送中行停留 delivering；任务 B（分叉链或重投）进入不检查状态直接再发
- 清偿：原子认领 UPDATE（DECISIONS D8）；红测试 `test_review_p11_delivering_row_not_redelivered`
  红期实挂（重复发送 success）、绿期 skipped 零 HTTP；`test_review_p11_retrying_row_delivers_exactly_once_under_double_fire` 双触发恰好一次发送
- 状态：**已清偿**（commit 384f952e0）

## P1-2 redeliver_delivery 在 commit 前入队——快 worker 永久空转
- 发现：入队 countdown=0 发生在 db.commit() 之前；快 worker 可能在 commit 前读到行的旧终态
  （failed/exhausted）→ deliver_one 终态守卫 skipped——行归 pending 的事实永不被任何任务消费，手动重投静默失效
- 附加机制定位：expired 对象访问陷阱——commit 后访问 row.id 触发 refresh 查询，须在 commit 前捕获
- 清偿：入队严格移至 commit 后+id 预捕获；红测试 `test_review_p12_redeliver_enqueues_after_commit`（断言入队时刻行已 committed）
- 状态：**已清偿**（commit 384f952e0）

## P1-3 fanout SAVEPOINT 冲突后行滞留 db._new——产生方 commit 再插入炸 IntegrityError
- 发现：冲突路径若冲突对象滞留 session._new，产生方 commit 时 autoflush 再插入同一行→
  IntegrityError 炸掉**通知主路径**（违背 fanout 永不炸主路径的硬约束）
- 实证过程：最小实验证明本版 SQLAlchemy 冲突对象实际**不在** _new（理论误报）；但行为版本敏感
- 清偿：expunge 硬防钉死语义+确定性竞态施工测试 `test_review_p13_fanout_conflict_race_keeps_producer_commit_clean`（enqueue 循环中途核心插入竞态行，racer 在账断言证明冲突真触发——非空转巧合）；防御纵深宁可硬防不留版本敏感面
- 状态：**已清偿（硬防）**（commit 384f952e0）

## P1-4 链式退避分叉——retrying 行被多条链各自重投
- 发现：deliver_one 失败后自举下一链节时若原任务因 broker 重投/visibility timeout 复活，两条链各自继续 countdown——投递次数与退避节律全部失真且重复发送
- 清偿：同 P1-1 原子认领一统——第二执行者认领 0 行即 skipped，分叉链无害化
- 状态：**已清偿**（commit 384f952e0，与 P1-1 同测试组覆盖）

## P2 redeliver_delivery 不校验订阅存在性
- reviewer 自注：FK CASCADE 下订阅删除则投递行随灭，该路径不可达——非缺陷
- 处置：**不处理**（reviewer 与实现者一致同意）

## Review 干净面（逐项核查无失真确认）
- 签名 crypto：HMAC 键/消息构造/时间戳窗正确，digest-only 落库无明文泄露面
- SSRF/egress：形状检查无条件+网络策略注入点不可旁路；make_safe_session 每跳 redirect 重过闸
- 七端点 auth 全覆盖（写面 write guard/读面 read guard 分离正确，跨项目 id 一律 404 无存在性泄露）
- fanout 事务纪律（SAVEPOINT+双保险 try）
- attempt 计数上界恰 5 次（数学推演+测试双向）
- 迁移 0124 与模型零漂移；前端键盘可达/aria-live/键集一致
- 已记录并文档化的非阻塞观察：workflow 维度过滤依赖 payload.workflow_id（仅 sla 载荷有键）——spec 语义非缺陷
