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

## R1 findings（独立 reviewer，2026-12-02，冻结于 272ebba56 + planning）

- P0：无。P1：无。
- P2-1 事件泵代理身份 race（webgis_execute → 误判 mutating）→ **已修**（9f25a0f98）：
  按 event.args.toolName 解析真实身份；不可解析跳过，HTTP 权威裁决。
- P2-2 journal 重建误报 incomplete（vendor 内置父无 journal 行）→ **已修**：
  turn_ended 判定 settled，占位不闭合不计 incomplete；新增 settled 字段。
- P2-3 顶层叶子也挂 composition:{depth:0}（违反逐字节兼容）→ **已修**：仅嵌套/
  有子节点的父行产生组合键。
- P2-4 契约/DECISIONS 与 provisional 实现矛盾 → **已修**（文档以实现为准）。
- P3-1 composition_detail 死代码 → **已删**（D7 修订为既有事件重建）。
- P3-2 receipts docstring 收缩序 → **已修**。
- P3-3 节点帽误拒顶层 → **已修**：逐出最老终态；顶层永不因节点帽被拒。
- P3-4 截断 key 不一致 → **已修**：全量 id 统一 key（截断键会父子前缀碰撞）。
- P3-5 blocked 误报 mutating → **已修**：NESTED_TOOL_BLOCKED + typed reasons。
- P3-6 输入闸早退不记账 → **已修**：gate 拒绝即 complete(failed)。

## R2（复核 R1 修复 + 新增 diff）

（待执行：reviewer 复核 9f25a0f98）

## R2 findings（复核 9f25a0f98）

R1 十项：全部 FIXED（P3-1 死代码删除后引出 R2 新问题，见下）。新增：
- P2-1 bench 仍 import 已删除的 composition_detail（ImportError）+ 证据引用
  旧数字 → **已修**：bench 改为 summary JSON 体积上界（375B），TESTS/PR 证据同步。
- P3-1 删除后残留空测试 → **已删**。
- P3-2 事件泵别名未归一（get_state 等 legacy alias 与 HTTP 归一口径不一致）→
  **已修**：`_resolve_event_tool_name` 应用 `normalize_tool_name`；新增测试。
- P3-3 节点帽逐出早于其余预算闸（无谓 churn）→ **已修**：移到最后。

## 最终独立 review（冻结 HEAD）

（待执行：reviewer 确认 R2 修复 + 冻结 commit）

## 最终独立 review 记录（FINAL CONFIRMATION）

- Reviewer：R1/R2 同一独立 reviewer（未实现任何代码；只读审查）。
- 冻结代码 commit：`d7dcd6fb1`（此后仅 planning/docs 提交，代码零变化）。
- 结论：**FINAL CONFIRMATION — 无未决 P0/P1/P2**。R1 的 4×P2 + 6×P3 全关，
  R2 的 4 项新发现全关；复跑短批 86 passed、组合旅程 1 passed（40.8s）、
  bench ceilings_ok=true / summary_max_bytes=375。
- 唯一非阻塞 P3（contract §14.3 节点帽措辞）已修正（`3a4faa71e`）。
- PR：https://github.com/WindWang2/webgis-ai-agent/pull/2319（实际 URL 见下）
