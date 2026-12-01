# REVIEW_R2 — 独立交叉复审

候选：`2a6f113b0`（功能代码 `4d06ecae5`）；base `316d8d159`。
R2 采用轮换独立审查（reviewer 复审非本人实现的修复）。

## R2 发现与处置

| # | Severure | 位置 | 问题 | 处置 |
|---|---|---|---|---|
| R2-1 | P1 | schemas/print_layout_schema.py | locks 声明 Dict，service 返回 List，真实 HTTP response validation 500 | 后端修复 + HTTP 契约测试 |
| R2-2 | P1 | routes/print_layout.py | 仅 author-context 校验 session；其余 POST 可用 query A/body B 越权 | 所有 POST 绑定 verified query session |
| R2-3 | P1 | panel overlay props | 页有效纸张未传给 overlay，手势仍按基础纸 clamp | 前端修复 |
| R2-4 | P1 | panel rebase + diffPageOverrides | set_pages 携整份 stale overrides，清掉外部同页修改 | 三方合并 base/local/fresh |
| R2-5 | P1 | panel rebase async | 重提案期间新编辑被 canonical load-ok 覆盖 | draft identity + preserve-draft |
| R2-6 | P1 | service._evaluate | apply 只验证基础组件，不验证页生效 text/font/legend | 逐启用页语义校验 |
| R2-7 | P1 | pages.apply_page_overrides vs TS | 后端替换 typography/text/legend，前端合并，产物不一致 | 后端合并语义对齐 |
| R2-8 | P2 | plan-diff reorder | 不知 workbench 权威锁，reorder 目标含锁组件 | diff 接收锁集合 + 锁 z 保护 |
| R2-9 | P2 | preview stale | 丢弃旧 preview 未释放 busy | preview-stale action |
| R2-10 | P2 | debounced propose | closure 比较恒 false，旧校验覆盖新草稿 | currentDraftRef 比较 |
| R2-11 | P2 | page undo | 属性编辑未入栈，旧帧 undo 删除后续属性修改 | 非帧编辑清空草稿 undo/redo |
| R2-12 | P2 | nudge | 多选逐组件 clamp 改间距 | 共享 delta |
| R2-13 | P2 | PrintLayoutV1 validator | 重复/orphan 页 override 被接受 | 唯一性 + 成员校验 |
| R2-14 | P2 | author_context clear | delayed publish 在 DELETE 后复活现场 | cleared-sequence tombstone + 高水位时间戳 |

## 状态

修复进行中。必须重新运行真实 HTTP 契约、后端全量、前端核心与浏览器旅程，并由未实现该轮修复的 reviewer 再做一次独立复核；在此之前不得标 ready。

## R2 修复验证

- 所有 POST 路由 query/body session 绑定；真实 ASGI HTTP 契约测试覆盖 locks List 与 mismatch 拒绝。
- apply 逐启用页校验有效 text/font/legend/frame；部分页 override 与前端合并语义对齐；重复/orphan override 拒绝。
- author-context clear tombstone；前端高水位时间戳 + abort signal。
- rebase 使用完整支持集三方合并（fresh 为底，仅应用 local-vs-base delta），冲突/结构变化拒绝且保留草稿；迟到 rebase 保留新编辑。
- overlay 页有效纸张、stale preview busy、propose 代次、多选 nudge 共享 clamp、非帧编辑清空草稿 undo、权威锁传入 diff。
- 验证：后端 **98 passed**；前端 **170 passed / 17 files**；j54 **2 passed**；app/test tsc 无本线错误；eslint/ruff 本线文件全绿。

## 最终闭环结论

- 后端独立复核 PASS：partial override 18pt 保真、clear(sequence=6) 延迟发布拒绝、pages binding_changed List[str] ASGI 200。
- 前端独立复核 PASS：无剩余 P0/P1/P2；同毫秒重开 sequence 已由模块级单调分配器修复，panel 14/14。
- 取消边界由独立 reviewer 判定为非阻断：取消保证在持久化提交点前观察则不落盘；已启动 PDF 线程/rsvg 子进程可能完成，但受 timeout/semaphore/序列化约束。
- 最终门禁：backend **106 passed**；frontend **170 passed / 17 files**；j54 **2 passed**；本线 tsc/eslint/ruff 全绿。
