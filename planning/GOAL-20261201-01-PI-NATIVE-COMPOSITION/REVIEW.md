# REVIEW — GOAL-20261201-01-PI-NATIVE-COMPOSITION

## R1（独立 reviewer，待执行）

范围：`git diff origin/master...HEAD` 全量 + 用户旅程（J1-J6）+ 安全/并发/兼容/测试盲区。
重点文件：`app/services/chat/pi_composition/*`、`app/agent_pi_bridge.py` diff、
`pi_event_mapper.py` diff、前端 reducer/card diff、新测试文件。

Reviewer 必须核验：
1. 组合准入是否可被绕过（伪造/竞态/跨会话/未验证 turn）；
2. 预算是否只能收紧（env 夹回；顶层不受组合历史拒绝）；
3. nested mutating 拒绝是否覆盖所有 mutating 类（含 unclassified 保守）；
4. resultAbi/task_complete/journal 三面投影是否有界、加性、失败不阻断；
5. 既有 Pi 路径（无嵌套）逐字节兼容（composition 键缺席）；
6. 测试是否真断言（去掉接线应红）；
7. 前端 a11y/i18n/无样式漂移。

## R1 findings

（待填）

## R2（复核 R1 修复 + 新增 diff）

（待填）

## Final independent review（冻结 HEAD）

（待填）

## 自审预记（待 R1 对账）

- [P2 candidate] `_MAX_NODES=512` 达上限时顶层调用也会被 `REJECT_NODE_CAP` 拒绝
  （极端长 turn >512 工具调用）。候选修复：达上限时优先逐出最老终态节点，无可逐出
  才拒绝（顶层 fail-closed 但避免误伤）。
- [P3] en-US 徽标 "1 nested calls" 无 ICU 复数（与既有徽标风格一致）。
- [P3] provisional 父的 `classify_tool(registry, "")` 复用 UNKNOWN_TOOL 分类（占位
  不参与执行；仅语义洁癖）。

## 终验清单（R2 后执行）

- [ ] R1 findings 全部修复并复测（P0/P1/P2；P3 记录理由）
- [ ] R2 复核修复 + 新增 diff 后冻结 HEAD 再最终 review
- [ ] `scripts/ci-local.sh --fast`（预期既有失败：ruff 25 测试文件/mypy tenancy/debt/deps/j28 typecheck —— 均已 clean-base 复现）
- [ ] 本线关键：composition 单测/集成/对抗/续作 + journeys + 前端 39 vitest
- [ ] 邻接：`tests/unit -k pi_`（既有 4 失败已复现）；`test_pi_stub_llm_journeys`（串行独跑）
- [ ] `git diff --check` / `git status` / `git fetch origin --prune` 排重
- [ ] PR：body 填最终 SHA/测试数字，`gh pr create --base master`
