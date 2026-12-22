# REVIEW — P5 独立对抗 review 记录

## Review 结论（独立对抗 reviewer，只读审计 27 文件 diff）

**P0：无。P1：1 条（已清偿）。P2：6 条（5 条已处置，1 条记入 ADR 诚实边界）。**

| 级 | 发现 | 处置 |
|---|---|---|
| P1-1 | 清扫器在生产拓扑下死代码：`deliver_one` 认领+发送+回写同一事务、任务体尾部 commit → worker 崩溃即回滚，`delivering` 永不可持久，租约是幻影；ADR/指南承诺不成立 | **已清偿**：`deliver_one` 认领 UPDATE 后立即 commit（租约落盘），回写后再次 commit（入队严格在 commit 后——P1-2 纪律）。新增真·两连接可见性钉扎 `test_claim_is_durably_visible_mid_send_to_second_connection`（发送途中第二连接可见 `("delivering",1)`）；行锁语义使清扫接管必然等待在途回写事务。ADR WP1 条目 2 重写为「认领即提交」 |
| P2-1 | sweep 入队失败注释「下轮清扫/手动重投」失实（行已 retrying，清扫不二投） | 已修：注释改为「行账在 retrying；清扫不二投，真实兜底=手动重投」 |
| P2-2 | 清扫任务体 `SessionLocal()`/`commit` 不在 fail-open try 内（DB 断连破坏永不 raise） | 已修：连接级失败同入 try/except，返回空结果 |
| P2-3 | broker 长 outage 下自愈预算 ~3 分钟烧尽（60s×3），恢复后永久转手动 | 记入 ADR 诚实边界（有界性的对价；冷却窗留待另案） |
| P2-4 | disabled/row_missing 早退 return 缺 `result_landed` | 已修：两早退补 `"result_landed": True` |
| P2-5 | 竞态用例是 SQLite 顺序模拟，未实证 PG 并发锁 | 记入 ADR 诚实边界（条件 UPDATE WHERE 复核 + 行锁给出生产语义；新增的两连接可见性钉扎补了一部分真实隔离面） |
| P2-6 | 迁移 `server_default=sa.text("0")` 与模型 `"0"` 字面不等 | 已修：迁移统一 `server_default="0"` |

Reviewer 逐维度确认无问题的：`_writeback` 语义（SQLA 2.0.59 synchronize_session="fetch" 无回归）；双副本 rowcount 门生产语义成立；预算先扣与声明自洽；celery `Task.run` 接线与 shutdown 正确；预算载荷回查无误标、模板域 fail-closed；路由无遮蔽冲突；迁移链接正确单一 head；测试无 tautology/顺序依赖（除 P1-1 的状态不可达，已清偿）；前端 i18n 零拼接、键盘可达成立、既有 testid 不动；边界干净（无禁改文件）。

## 对照实验（test:ci 抖动归属）

- 本波 worktree 全量 `test:ci --maxWorkers=2` 三次（高负载窗口：残留
  playwright dev server/chromium、load≈5）：各挂 1 个**不同**的与本波
  diff 零共享模块的文件（import-workbench / grid-editor /
  batch-run-panel——均与 master 字节相同、隔离运行两环境全过）。
- **金标准对照**：纯净 master（345d3c4aa）同命令同机器：**833 文件 /
  7755 tests 全绿**（1 expected-fail 为 `test.fails` 标记）。
- 处置：机器安静后（无任何后台进程）在本波分支跑决定性全量——结果
  见 LEDGER R7/R8；若绿则判定前三次为负载抖动（记录在案），若再现
  失败则继续归因。

## 红检记录（诚实披露）

`test_claim_is_durably_visible_mid_send_to_second_connection` 对修复前
代码的红检未能到达断言——共享缓存内存库在旧代码（认领不提交）下因
表锁语义抛环境性异常（UNIQUE/锁定路径），非断言红。钉扎依据 =
新代码两连接可见性绿 + 认领即提交的代码事实（review P1-1 的机理一致）。
