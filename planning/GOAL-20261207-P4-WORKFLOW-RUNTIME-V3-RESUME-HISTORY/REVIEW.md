# REVIEW — GOAL-20261207-P4-WORKFLOW-RUNTIME-V3-RESUME-HISTORY

## Round 1 — 独立对抗 review（只读 subagent，非实现者）

**结论：不可径直合并 → 修复后 ACCEPT-AFTER-FIXES（P0=0；P1×3 全清偿；P2×13 择取 8 项当轮清偿，其余如实披露）。**

### P1 清偿（逐条）

| # | 发现 | 修复 | 回归证据 |
|---|---|---|---|
| P1-1 | fire 任务完全信任 Celery 消息 kwargs（投递伪造面：任意可认领 job 行可被用来执行任意 workflow） | `workflow_schedule_fire` 入口 `_verify_message_against_job`：读 job 行断言 `task_type==workflow_schedule_fire` 且 `parameters` 逐键相等；不一致 → AlreadyFinished（消息不作数，job 保持可重派） | `test_fire_task_refuses_forged_message`（伪造 slot → 拒绝 + 零执行） |
| P1-2 | durable_job↔finish_job 之间崩溃 → start_retry 重投重复执行整个 workflow、覆盖台账 run_id | fire 入口 `_ledger_run_if_already_triggered`：台账已 triggered 且有 run_id → 跳过执行，直接以既有 run `finish_job`（重复投递语义同步升级为幂等返回既有 run） | `test_fire_task_retry_after_crash_skips_execution` + 既有 `test_fire_task_duplicate_delivery_creates_one_run` 更新为幂等返回断言 |
| P1-3 | `find_idempotent_resume_child` check-then-act 并发窗口（无唯一约束 → 并发双击产生两个非 failed 子 run） | 部分唯一索引 `uq_workflow_run_resume_child (parent_run_id, resume_from_node) WHERE resume_from_node IS NOT NULL AND status NOT IN ('failed','cancelled')`（模型 + 迁移 0116，PG/SQLite 双方言谓词）；failed/cancelled 子 run 不占键位 | `test_resume_child_unique_index_blocks_duplicate_non_failed`；drift 测试 `test_migrated_schema_matches_models` 通过 |

### P2 当轮清偿（8 项）

1. 幂等键宽钳制：长 schedule_id → sha256[:24]（≤128 列宽）— `test_slot_key_clamped_for_long_schedule_id`
2. rerun-diff 与 resume 幂等键空间隔离：arg_overrides 路径 `resume_from_node` 加 `diff:` 前缀 — `test_rerun_diff_child_keyspace_disjoint_from_resume`
3. run_now 并发同秒台账唯一冲突 → 捕获 SQLAlchemyError 回滚继续（不再 500）
4. tick 认领事务内台账插入 → `begin_nested()` savepoint（残余竞态不毒化整批认领）
5. metrics series 路径补 `failure_reasons`（与无 bucket 路径同口径）
6. metrics 端点 `bucket: str = "none"` 哨兵 → `Optional[str] = None`（魔法值不进 OpenAPI）
7. 前后端参数校验口径对齐：后端空串跳过类型判定（同前端）；enum 成员判定加 bool/int 类型感知（Python `in` 的 `True in [1]` 陷阱）
8. hour 桶上界 docstring 修正（721 而非 720/8760）

### P2/P3 披露未清偿（归属/后续）

- **queued-无-celery_id 卡死清扫**（dispatch 提交后、send 前崩溃 → job 永久 queued）：需要扩展 stale 清扫词表，属 durable 设施（jobs/ 域）公共改动，不当轮做；台账 pending 行有 DISPATCH/RUN failed 两条人工可见路径。
- **resume 幂等竞态下的第二个调用方**会收到引擎插入 IntegrityError（500）而非幂等命中——索引保证不变量（无重复子 run），错误形态优化（catch→重查）留后续。
- **引擎层 arg_overrides 未断言 ⊆ 失效集**：路由面已保证（selected ⊆ 失效闭包）；直接调引擎的编程面留后续断言。
- **多根 resume_from_node 静默截断 128**：血缘披露完整性留后续（trace 有完整 roots）。
- **rerun-diff 即使 peer args 与原值相同也落 throwaway revision**：行为诚实（快照=实际执行图），优化留后续。
- **j68 未覆盖 typed 422 的 UI 呈现**：与既有 journey 同口径，留后续。
- **j66/j67 空号**：P3 并行波占用（任务书明示），本波 j68 编号为任务书指定。
- **scope 矩阵/api-docs 混入 2 行 atlas 端点**：master 既有代码的派生基线漂移（重生成即出现），非本波引入；与 P1 的派生文件清零目标重叠，rebase 时并集。
- BreakerPanel 快照 ×3：master 基线红（干净 master stash 复现），lucide 依赖漂移，锁文件禁区不修。

### 红线复核（reviewer 确认）

禁区零触碰（package.json / pnpm-lock / CHANGELOG / workflows / messages.ts / tests/quality 仅快照重生成）；`rg ": any" frontend/components/workflow frontend/lib/workflow` = 0；全文件 def 去重扫描无重定义残留；新端点 response_model 齐全；OpenAPI 快照 additive 无 BREAKING。
