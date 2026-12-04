# REVIEW — P4 Workflow Orchestrator（独立对抗 review）

- Reviewer：独立只读 subagent（general-purpose，与实现者隔离；通读 `git diff origin/master...HEAD` 全部 46 文件 + 关键依赖源码，实跑前端 vitest 6/6，pytest 逐行静态审读）
- 结论：**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×2 / P2 ×9 / P3 ×7）→ 全部 P1 与 9 项 P2 已在本分支清偿（commit `354b94a64` + `7095f4c9e`）。

## P0/P1 清偿表

| 编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| P1-1 | `_read_journal` 未传 `latest_first=True`，>200 事件长会话编译的是**最老**窗口（与「尾部事实读」承诺相反），且无截断 warning | 改为 `latest_first=True` 尾读（ledger 同源语义）+ 打满 200 条发 `journal_truncated` warning；新增 2 个用例断言尾读参数与截断/未截断行为 | `test_read_journal_reads_tail_window_and_warns_on_cap` 等 2 例；25/25 passed |
| P1-2 | 编辑器边↔binding 失一致：新连边只加 dependencies 不加 binding（保存过、运行缺参）；删节点级联删边却残留悬空 binding | `connectSteps` 连边时自动把目标步骤第一个未绑定 arg 接到 `from.output`（edge=数据流在运行时为真）；`removeStep`/`graphOfDocument` 清洗悬空绑定 | vitest ③ 扩展断言删除后 `inputBindings == {}`；6/6 passed |

## P2 清偿表（9/9）

| 编号 | 修复 |
|---|---|
| P2-1 | 命名输入参数键带 `step_id` 前缀（`step_1.note`），跨步骤同名不互相覆盖；+1 用例 |
| P2-2 | 项目不可写/不存在 → `ProjectNotWritableError` → 404（与姊妹路由一致，不泄漏存在性）；+1 路由用例（他人项目 + 我方 session） |
| P2-3 | `turn_ids` 帽：≤200 条 × 单条 ≤128（`TurnId` StringConstraints） |
| P2-4 | 删除焦点节点后 refocus 最近邻节点（键盘 Dead-end 消除） |
| P2-5 | `graphOfDocument(doc, metadata)` 透传 `compilation` 溯源，保存不抹证据；vitest ③ 断言 metadata 原样 |
| P2-6 | Delete 分支同步清 `connectFrom`（悬空边不再产生） |
| P2-7 | 端口改为节点**兄弟**按钮（绝对定位到边缘），`role=button` 内零嵌套交互元素 |
| P2-8 | 固化失败显式 `role="alert"` 提示（`chat.plan.solidifyFailed` zh/en 同键集） |
| P2-9 | 测试缺口补齐：64 步帽截断、ref 自引用落字面、尾窗/截断 warning、turn 零匹配 422、他人项目 404（后端 18→25 用例） |

P3（7 项，接受不改，理由记录）：保存期间键入被完成回调覆盖（无数据损坏）；store 桥请求无过期（一次性消费 + 挂载即清）；kill-switch 关闭仍打包 panel（懒加载属后续优化）；`aria-pressed` 非切换语义；双标签并发保存 last-write-wins（修订不可变兜底）；编辑器加载失败滞留 loading 文案；编辑器内运行未端到端（j62 覆盖打开+保存，run 路径有 vitest ⑥ + 路由测试）。

## Review 过程中的额外发现与修复（非编号项）

1. **apiFetch body 双重编码**（实现期 e2e 抓出的真 bug，先于 review）：transport `body` 契约是「可序列化对象、由它 stringify」；编译器 API 层曾传预序列化字符串 → 真实后端会 422。已改为传对象（LEDGER 第 5 轮）。
2. **i18n 守门 master 既有红一并修复**（`7095f4c9e`）：`task-supply-panel.tsx` 用无参 `useT()`（全键语义）却传裸键（loading/refresh/cancel/status.cancelling）→ 运行时键路径回落 + 守门报 4 缺失。修复为 `useT('common')`（键均在 catalog，两语言齐），2 处 `translateRef` 转发的动态引用按守门明示的「登记」路径入 QUOTA 棘轮（带理由）。**未触碰禁区 taskSupply.json**。

## 边界纪律核查（reviewer 复核）

- 禁区正则全扫 0 命中（workflow_runtime/replay/pi_post_dispatch/model_authoring/model-graph/package.json/lock/eslint.config/playwright.config/taskSupply/modelBuilder/components.table/CHANGELOG/requirements/pyproject/.goal-loop-ledger）；`registry.ts` 恰好末尾追加 1 行；`model-graph.ts` 零修改只读 import。
- 范围外触碰披露：tsconfig.json exclude e2e + 8 个既有 *.test 类型修复 + 本节 i18n 修复——均为 master 既有红门的类型/门禁级修复（stash 对照证明），不在禁区清单，PR body 显式披露。
