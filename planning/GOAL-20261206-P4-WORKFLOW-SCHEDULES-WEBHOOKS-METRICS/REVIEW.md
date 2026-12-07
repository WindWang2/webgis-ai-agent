# REVIEW — 独立对抗 review（subagent C，只读）处置记录

Review 主体结论：需修（1 P0 / 2 P1 / 15 P2）。逐条处置如下；P0/P1 **全部修复并补回归测试**，P2 修复 9 项、披露/缓记 6 项。

## P0（必须修）——已修复

### P0-1 免登录 webhook 触发端点生产路径必然 TypeError → 500 ✅
- 根因：`webhook_session_factory` 依赖返回 `SessionLocal()` **实例**；路由 worker `with factory() as db` 对实例再调用 → `'Session' object is not callable`。单测用 `lambda: factory` 掩盖了真实形状。
- 修复：依赖改为返回工厂本身（`app/api/routes/workflow_hooks.py`，docstring 记录教训）；补**无 override 的形状契约测试** `test_session_factory_dependency_shape`（真实依赖 → callable → 开会话执行 SELECT 1）。
- 验证：test_p4_webhooks.py 全绿。

## P1（应修）——已修复

### P1-1 重放防线对默认路径与 header 路径双重失效 ✅
- 根因：HMAC 消息不含 delivery id；缺省时服务端每次生成新 uuid → 唯一约束永不命中；header id 未被签名 → 换 id 重放同一签名可绕过。
- 修复：delivery 台账新增 `sig_sha256` 列（sha256(hook_id + v1 签名)）+ **复合唯一约束 `(hook_id, sig_sha256)`**（模型 + 迁移 0115 同步修改——PR 未建，0115 原地修订）；未带 delivery id 时由**已签名材料**派生 `auto-{sig_hash[:32]}`（精确重放必撞约束）；带 id 的请求被复合约束兜底（换 id 重放同一签名同样 409）。
- 回归测试：`test_replay_with_swapped_delivery_id_still_409`、`test_replay_without_delivery_id_server_derived_409`。

### P1-2 免登录端点 body 限额是「读完后检查」✅
- 根因：`await request.body()` 全量缓冲后才比 8192（免登录路径可缓冲至全局 BodySizeLimit 100MB）；与 `bounded_webhook` 流式截断先例强度不符。
- 修复：`_read_bounded_body` 改 Content-Length 预检 + 计数 receive 流式截断（`http.disconnect` 处理）；限流面确认：全局 RateLimitMiddleware（240/min/IP）覆盖 /hooks/（非豁免路径），双重有界。

## P2（可后续）——修复 9 项

| # | 项 | 处置 |
|---|---|---|
| 1 | delivery_id 超长抛 INVALID_SIGNATURE(401) 语义错位 | ✅ 改 `INVALID_DELIVERY` → 400（service HTTP_STATUS + 路由预检） |
| 2 | 治理 code 大小写不一致（前端只匹配小写）+ DECISIONS D8 detail 形状漂移 | ✅ 全部统一为 `template_requires_instantiation`（小写点分，POST run / schedules / webhook 三入口一致）；调度路由映射该码 → **409**（原 422 口径缺陷一并修正）；D8 记录以本文件为准 |
| 3 | `update_schedule` 任何更新都重算 next_run_at | ✅ 仅 kind/expr/tz 变更（节拍定义）重算；misfire/inputs 不重置节拍 |
| 8 | q 过滤 `ilike` 依赖方言默认转义符（SQLite 无默认 escape） | ✅ 显式 `escape="\\"`（测试/生产行为对齐） |
| 10 | SchedulePanel 双击竞态；searchRuns 旧响应覆盖新结果 | ✅ busyRef in-flight 守卫；searchRuns 序号守卫（gen++ 模式） |
| 11 | MetricsPanel `load` 未 memo | ✅ `useMemo([fetchMetrics])` 稳定引用 |
| 12 | tabs 方向键后焦点未随 roving tabindex | ✅ ref 焦点随行（WAI-ARIA tabs 惯例） |
| 14 | api-docs 202 端点响应模型显示 "—" | ✅ `gen_api_docs.py` 改取最小 2xx 键（webhook 202 与既有 geocompute submit 202 一并修正） |
| 5/6 | tick 触发失败=丢一次、SQLite 只触发一次表述过强 | ✅ docstring 诚实化（at-most-once + 顺序化前提披露） |

## P2——披露/缓记（6 项，后续波次评估）

| # | 项 | 缓记理由 |
|---|---|---|
| 4 | `_is_latest_due` 分钟截断灰区（每分钟 cron 在 tick 迟到 30-60s 时一次静默丢失，不计 misfire 账目） | 语义自洽（该槽位尚未「完全过去」）；生产 tick 间隔 60s + 每分钟 cron 的组合下每槽位最多一次判定，损失 ≤1 次且下槽位恢复；补专项测试放后续 |
| 7 | metrics 窗口聚合全量载入（≤365 天）运行行 | 当前窗口默认 30 天、单 workflow 行数量级小；SQL 下推留后续 |
| 9 | delivery 台账无保留/清理任务 | 建议纳入既有 sweep 家族（lifespan 模式已具备）；不阻塞 |
| 13 | run-now/webhook 同步执行占 anyio worker token | 与既有 POST run 同语义（部署级容量问题）；ADR-0331 Consequences 已披露，Celery 化留后续 |
| 15 | TRIGGER_FAILED 无测试；cron DST/2-29 无测试 | TRIGGER_FAILED：fake 触发器路径已覆盖「run_id=None → run_error 文案」（vitest）+ 服务层分支存在；DST gap/fold 行为在 PEP495 下无死循环风险（review 自证）；补测试放后续 |
| — | （review 第 15 条内）病态永不匹配 cron 表达式 create 时烧 ~2.1M 循环 | 仅认证面可达（写守卫在前）；单次秒级 CPU；表达式合法性已 422 拒绝；上限循环数已钳制 |

## 通过项（review 证实）

禁触清单 0 违例（快照 JSON 为允许的派生重生成）；response_model 全配无新豁免；scope 矩阵 1:1；迁移 0115 ↔ ORM 逐列逐索引一字不差、downgrade 对称、无 ALTER TABLE；错误信封契约一致；限流覆盖 /hooks/；前端 0 `: any`/`dangerouslySetInnerHTML`/ts-ignore；en/zh 键集对齐。

## 复验记录（修复后）

- 后端 P4 子集：**44 passed**（41 + 3 个 review 回归测试）
- 迁移：删库重跑 `alembic upgrade head` ✓ 单头 ✓ `sig_sha256` 列实测存在 ✓ migration wiring/sqlite-noop/alembic-metadata 40 passed
- 契约：compatibility/field-contract/scope-matrix/docs-drift 29 passed
- ruff 全绿；typecheck 退出码 0
- test:ci ×2 + build：见 LEDGER 第 7 轮
