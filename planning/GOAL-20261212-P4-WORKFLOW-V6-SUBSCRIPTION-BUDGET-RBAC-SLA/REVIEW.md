# REVIEW — P4 工作流运行时 v6

独立对抗 review 由第 3 个只读 subagent 执行（实现完成后、提交前）；全部 P0/P1 已处理，处置记录如下。

## 裁定历程

- 初审裁定：**需修**——0 个未处理 P0，4 个 P1，3 个 P2，9 个 P3。
- 处置后复验：受影响测试 + 全目录 pytest + test:ci 全绿（见 LEDGER 第 6 轮）。

## P0（4 项全部「已核对无发现」）

- P0-1 授权旁路：审批四端点 / 模板发布闸 / owner 超集判定均无旁路（授权行写入守卫不可绕过；creator_id 服务端落库不可伪造）
- P0-2 预算口径：SQL 全参数化；合成触发键与 uuid4 run_id 无碰撞面
- P0-3 迁移 0119：Boolean 全布尔字面量；两方言等价；downgrade 对称
- P0-4 事务：SAVEPOINT 旁路无半残落库；三挂点均「先 commit 后旁路」

## P1（4/4 已修）

| # | 发现 | 处置 |
|---|---|---|
| P1-1 | 模板 publish/deprecate 角色闸放行后服务层 404 死路 | **工作流域**：`template_sharing._publish_ownership` 接受 publisher 授权行为第三归属证明（授权成员真实可发布）；**图集域**：`_owned_row` 服务非本波所有权——授权行有角色者不再放行进服务死路，gate 直接按 v5 不泄露面 404（ADR-0341 已披露：图集模板行授权发布不在本波） |
| P1-2 | owner_token 归属 job 的审批 403 回归（creator_id 为 NULL 时 is_owner 误判） | `_approval_target` 归属证明成功路径 `is_owner=True`（creator ∨ token 任一命中 = v5 owner 语义，_ownership_predicate 同源） |
| P1-3 | SLA 窗口成功率跨域复用（workflow 域比率被 project 域 SLA 消费 → 误报违约） | `rate_cache` 键改为 `(scope, workflow_id)` 域隔离 |
| P1-4 | `scheduling_paused_*` 无 usage_scope 过滤——纯 chat 预算越阈暂停调度 | 两函数 join 条件加 `usage_scope ∈ (workflow_runs, all)`（与模块头声明一致；ADR 已披露） |

## P2（3/3 已修）

| # | 发现 | 处置 |
|---|---|---|
| P2-5 | evaluate_for_run 对 chat/all 口径每 run 物化叠加事件+通知 | run 物化链只评估 `usage_scope='workflow_runs'`；chat/all 专属读路径评估（每日合成键幂等）；相关 4 个测试更新为新语义 |
| P2-6 | metrics O(R) 逐 run 评估 / compliance O(R×S) 重放 | 幂等位保证正确性；查询开销接受（窗口 ≤366 run、SLA 行数少）——性能调优不在本波，REVIEW 留档 |
| P2-7 | 图集 create_template_version 挂点对 draft/deprecated 版本也发通知 | 挂点加 `status == "published"` 守卫（last_seen_version 只在真实可得版本上推进） |

## P3（已修 5 项，留档 6 项）

- 已修：P3-8（chat 聚合改 join 子查询，免 in_(ids) 方言变量上限）、P3-10（达成率分母限 SLA 覆盖域）、P3-12（CostPanel chat 口径禁用暂停位 + 文案披露）、P3-15（迁移死代码 `_index_exists` 移除）、i18n 静态键映射（key-completeness 棘轮红→绿）。
- 留档接受：P3-9（读路径评估授权取舍——ADR 披露）、P3-11（两域订阅端点参数不对称——无旁路）、P3-13（登记失败静默降级——诚实面）、P3-14（REASON_KEYS 兜底——词表闭合）、P3-16（auto_upgrade 隐含 latest——文档化）。

## 自查清单（提交前）

- [x] 迁移 0119：heads 恰 1、幂等、Boolean 布尔字面量、wiring/fk-noop/cutover 通过
- [x] 新 mutating 端点全带 `get_current_user`；auth 测试通过；allowlist 零新增
- [x] `requirements.lock`（refresh 工具环境性重建 → 已回退）；`CHANGELOG.md` / `frontend/package.json` / `pnpm-lock.yaml` / `messages.ts` / `eslint.config.mjs` / `playwright.config.ts` / `workflow_engine.py` 零改动
- [x] registry.ts 恰 +2 行；`: any` 零命中；i18n zh/en 同键集
- [x] `git diff --check` 零空白错误
- [x] vitest pass2 全绿（7343/0）+ 两例与本波无关的负载 flake（grid-editor 焦点 / data-plane perf 预算）隔离复跑 16/16 过
