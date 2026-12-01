# REVIEW_R1 — 独立审查与修复记录

候选：`455afb3680b94fcac3c743c3eeceeac343beb32f`；base `316d8d159`。
三名独立 reviewer（correctness/architecture、security/concurrency、UI/journeys/performance）已完成 R1。

## 结论

R1 发现的问题均为主 Agent 实现缺陷，不是基线问题。P0：无。P1/P2 项按文件唯一写者拆分修复；修复后必须由未实现该改动的 reviewer 做 R2。

## Correctness / Architecture（reviewer A）

| # | Severity | 位置 | 问题 | 复核 / 修复 |
|---|---|---|---|---|
| A1 | P1 | routes/print_layout.py | author-context 用 body.session_id 写未验证会话 | confirmed；后端 agent 修复 |
| A2 | P1 | plan-diff.ts | atlas 任意差异 fallback，页 override diff 被绕过 | confirmed；diff agent 修复 |
| A3 | P1 | plan-diff.ts | map_slot.fit 未 diff，dirty 但空 ops | confirmed；diff agent 修复 |
| A4 | P1 | panel | inspector 在页作用域写基础组件 | confirmed；主 Agent + reducer page patch |
| A5 | P1 | panel | 页纸张 profile 未用于画布/手势边界 | confirmed；主 Agent 修复 |
| A6 | P1 | print_layout_schema.py | 页级生效几何未按页纸张校验 | confirmed；后端 agent 修复 |
| A7 | P1 | panel rebase | fresh→draft 反向 diff 覆盖外部修改 | confirmed；主 Agent 改 old committed→draft delta |
| A8 | P1 | panel rebase | 失败 load-ok(fresh) 销毁草稿 | confirmed；主 Agent 保留草稿 |
| A9 | P1 | panel async | preview/apply 无 draft epoch，迟到回包覆盖新编辑 | confirmed；主 Agent identity/epoch guard + preserve-draft action |
| A10 | P1 | panel export | dirty 时预览草稿却导出 committed | confirmed；dirty 禁用导出 |
| A11 | P1 | panel locks | 忽略 inspect.locks，仅看 component.locked | confirmed；主 Agent 消费权威锁 + family matcher |
| A12 | P1 | author_context.py | 忽略 page_id，投影基础框 | confirmed；后端 agent 修复 |
| A13 | P2 | contracts undo | 页 undo 留下冗余 override，draft 不 clean | confirmed；diff agent 记录 prior override 结构 |
| A14 | P2 | panel op budget | base+page 合并可超 32 op | confirmed；主 Agent 合并后 cap |
| A15 | P2 | panel reorder | 锁组件 z 被归一化 | confirmed；主 Agent 保留锁 z + 按钮禁用 |
| A16 | P2 | overlay group drag | 逐组件 clamp 改变相对间距 | confirmed；overlay agent 共享 delta |
| A17 | P2 | overlay pointerup | 提交 last ghost 非终局指针 | confirmed；overlay agent 同步重算 |
| A18 | P2 | author_context lock | 精确匹配漏 __ 族锁 | confirmed；后端 agent 复用 matcher |
| A19 | P2 | host cleanup | 关闭不清理作者现场 | confirmed；overlay/host agent DELETE |
| A20 | P3 | overlay marquee | reducer gestureActive 未关闭 | confirmed；overlay agent 修复 |

## Security / Concurrency（reviewer B）

| # | Severity | 位置 | 问题 | 复核 / 修复 |
|---|---|---|---|---|
| B1 | P1 | panel session | cursor 切会话但草稿/revision 仍旧，可泄漏草稿到 B | confirmed；主 Agent session binding + host close |
| B2 | P1 | panel rebase | 同 A7（反向 diff） | confirmed；主 Agent 修复 |
| B3 | P1 | panel late apply | 同 A9（丢新编辑） | confirmed；主 Agent 修复 |
| B4 | P1 | service PNG | 50MB 检查在栅格分配后，600DPI 可 3.2GB | confirmed；后端 agent preflight + 并发/读取预算 |
| B5 | P2 | author_context stale | revision_seen 过期仍标 current | confirmed；后端 agent stale + 主 Agent situation |
| B6 | P2 | author_context ordering | 发布无序列，迟到旧选择可覆盖；关闭不清除 | confirmed；host DELETE + 后端/前端序列化（见修复说明） |
| B7 | P2 | preview stale | 同 A9 preview 部分 | confirmed；主 Agent draft identity guard |
| B8 | P2 | overlay Escape | resize/marquee 焦点不在 root，Esc 不取消 | confirmed；overlay agent 文档级监听 |
| B9 | P2 | role button | Enter/Space 不选择 | confirmed；overlay agent 修复 |
| B10 | P2 | export cancel | 客户端 abort 不停服务端渲染/持久化 | confirmed；后端 agent cancel_event 接线（范围见最终报告） |

明确未发现：preview(plan_override) 校验/零持久化缺陷；click bridge 无限循环；正常终态原生监听泄漏。

## UI / Journeys / Performance（reviewer C）

| # | Severure | 位置 | 问题 | 复核 / 修复 |
|---|---|---|---|---|
| C1 | P1 | host focus | 无 focus trap/Escape/焦点恢复 | confirmed；host useDialogFocus |
| C2 | P1 | panel late apply | 同 A9/B3 | confirmed；主 Agent 修复 |
| C3 | P1 | inspector page | 同 A4 | confirmed；主 Agent + reducer |
| C4 | P1 | initial page | pageId='' 隐式写基础版式 | confirmed；load-ok 默认首个真实页 |
| C5 | P1 | host session | 全局 open 状态跨会话/路由 | confirmed；host session close + panel guard |
| C6 | P2 | locks | 同 A11 | confirmed；主 Agent 修复 |
| C7 | P2 | pointerup | 同 A17 | confirmed；overlay agent |
| C8 | P2 | perf test | guides 预计算在计时外，未覆盖真实 move 工作集 | confirmed；主 Agent 将 collectGuides 纳入计时并收窄声明 |
| C9 | P2 | role button | 同 B9 | confirmed；overlay agent |

## 修复验证

待三线修复完成后追加：命令、退出码、计数、回归与 R2 结论。

## R1 修复结果

- 后端：作者上下文 session 绑定、单调 sequence、页生效框、__ 族锁、revision stale；逐页纸张/安全区校验；PNG 32M 像素/8MiB SVG/32MiB 输出预检与 rsvg 并发 2；HTTP disconnect → cancel_event，持久化前再次取消检查。
- 前端纯函数/reducer：override-only atlas 不再误 fallback；map_slot diff；合并 op 32 预算；锁 z 保护替换计划；页 undo 恢复完整 prior overrides；新增 preserve-draft/page-patch/load generation 动作。
- overlay/host：文档级 Escape、终局指针同步重算、多选共享 clamp、marquee 事务关闭、Enter/Space、useDialogFocus、会话切换关闭、作者现场 DELETE。
- panel：绑定 load 时 session；draft identity + request epoch；较新草稿保留；rebase 改为 old committed→draft delta 且失败不丢草稿；dirty 禁导出；消费 inspect.locks；默认首个真实页；页作用域 inspector；页纸张 profile；op 合并预算。
- situation：author context 过期标 stale 并在文本投影披露。
- 性能测试：collectGuides 纳入真实 move 工作集计时。

验证：后端 G34 全量 **80 passed**；前端 **139 passed (17 files)**；tsc 干净（j28 基线除外）；eslint/ruff 本线文件全绿；j54 **2 passed**。

残余说明：HTTP 取消已保证取消后不持久化；PDF 的 WeasyPrint 线程与已启动 rsvg 子进程不能被强制终止（Python 线程限制），因此取消延迟到当前渲染步骤结束。R2 需判断该资源边界是否阻断 ready。
