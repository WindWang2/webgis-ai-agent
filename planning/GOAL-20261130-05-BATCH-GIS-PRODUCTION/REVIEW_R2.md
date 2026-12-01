# REVIEW_R2 — 独立终审记录（R2）

- 冻结候选：`3f96b490`（R1 修复后）；R2 reviewer 未参与实现/R1，独立重读终态 diff 并实际执行代码与测试。
- 结论：**R2: PASS**（无未解决 P0/P1/P2；4 个 P3 非阻断，其中 3 个已随手修复）。

## R1 修复逐项复核（reviewer 实测）

| 修复面 | 结论 |
|---|---|
| axes manifest 展开（P0） | PRESENT/CORRECT：build_manifest 经 expand_children 物化；shared input_bindings 继承；axes e2e 回归通过 |
| axes key 碰撞 typed 拒（P1） | PRESENT/CORRECT：展开后 DUPLICATE_CHILD_KEY；reviewer 探针确认 "a 1"/"a_1" 被拒 |
| Pi 四工具属主校验（P1） | PRESENT/CORRECT：SimpleNamespace 快照在 session 内存活期读取；status/cancel/retry/results 全部门；攻击者 origin 回归通过 |
| 度量不回退（P1） | PRESENT/CORRECT：仅 output_refs（声明 node_id → 同名 field），否则 output_ref_missing；J1 admin_stats 真实路径仍通过 |
| child_retry 并发修复（P2） | PRESENT/CORRECT：FOR UPDATE 合并；child_ordinal 会话名；succeeded 守卫；summary_stale；attempt 进幂等键 |
| reconcile 三源（P2） | PRESENT/CORRECT：async session 读取；保留 summary_ref + prior failed receipts；gather(return_exceptions=True) 证据化 |
| 分页/409（P2） | PRESENT/CORRECT：store cap 512；total 真值；CHILD_ALREADY_SUCCEEDED→409 |
| driver 跨会话物化 | UNCHANGED/FINAL；跨会话回归通过 |

## R2 主动反例探测（reviewer 自跑）

- plan-time vs manifest-time expand_children 往返（cartesian/zip/explicit × 2 dump 模式）：byte-identical children，fingerprint 一致。
- runner 异常 mid-flight：CHILD_DRIVER_ERROR receipt 落地，兄弟 child 不受影响。
- reconcile：仅失败/未跑 child 重执行；verified-succeeded 保留原 instance_id 并正确播种 attempt。
- session 生命周期与 detach 风险：_load_row_summary/_load_prior_receipts/execute_child_retry/_owned_job_or_none 均在 session 内读属性。

## R2 自跑测试（精确计数）

| 套件 | 结果 | exit |
|---|---|---|
| batch + journey + workflow_runtime + jobs | **745 passed**（119s） | 0 |
| ADR/api-docs/scope/OpenAPI 合同 | **29 passed**（11s） | 0 |
| 前端 batch + i18n | **63 passed**（11 files） | 0 |
| ruff（本线文件） | All checks passed | 0 |
| mypy gate | 与 master 基线一致（app/core/tenancy.py 既有 1 error） | 基线相同 |

## 新发现（均 P3，非阻断）

1. 大写轴值 token 的原始 pydantic 错路径（planner 已 typed 映射；build_manifest 潜在）→ **已修**：build_manifest 展开包裹同款 typed 映射。
2. Pi 工具缺 shared input_bindings 参数 → **已修**：plan/submit 工具补 input_bindings_json 并透传。
3. retry route 向 retry_single_child 传死 owner_scope 参数 → **已修**：移除死参数。
4. mypy batch 文件不在仓库白名单（typing hygiene debt）→ 记录，无门禁回归。

## 跨线冲突核查（reviewer 逐文件结论）

- app/main.py / app/tools/__init__.py / task_queue.py：纯 additive include/注册，SAFE。
- jobs/lifecycle.py：新增 JobKind，SAFE。
- jobs/views.py：可选 child_status + kind 门控投影，SAFE。
- db_model.py：两可空指针列 + 索引，additive；0111 单头，SAFE（仅文本上下文冲突风险）。
- scope-matrix generator：纯 dict 条目追加 + CSV 再生，SAFE。

## 最终验证补录

- 真实 Playwright Chromium 旅程 `frontend/e2e/journeys/j51-batch-run.journey.ts`：**1 passed**（6.5s）——真实浏览器验证 analyze 模式切换、rail batch 入口、模型/项目/显式清单录入、零写计划预览（counts/需求态/警告/child 预览）。浏览器旅程边界如实限定为 plan；submit/监控由 REST 端到端套件覆盖。
- 前端 typecheck：仅 master 既有 3 个 j28 错误（无新增）。
- 迁移 SQLite：upgrade→列/索引断言→downgrade→re-upgrade 全链 exit 0。
