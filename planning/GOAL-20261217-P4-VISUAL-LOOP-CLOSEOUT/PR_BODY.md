# PR: feat(p4): 视觉闭环收尾——宿主取景 + 收尾豁免 + 表达约束 + 十大场景夹具（ADR-0349）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261217-P4-VISUAL-LOOP-CLOSEOUT；收尾 PR #2461「已知未达成」1–3。
- Baseline：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-16，执行时实测无前移）。
- Dedup：open #2463（P1：分诊/MASTER_CI_STATUS/CORS/CHANGELOG）与 #2462（qa-openapi）无本目标所有权交集；P2–P6 占用面均避让。ADR-0349。

## 根因与证据（Problem Evidence）

1. `app/services/gis_harness/tool_map_product.py` 原 `subject_viewport_hint` 只给模型建议；#2461 同一提示词 7 轮仅 2 轮照做，`viewport_status: repairable` 也不修。
2. `app/services/chat/pi_turn_closing_window.py` 原软阈值 0.75；Case 10 比例圆两次在剩 70 秒时被拦，Case 9 有一轮连拒 8 次。
3. 完成度校验缺少「声明比例圆但主层落 fill」的结构约束；Case 10 连续做成比值/在校生数填色。

## 改动清单（Architecture & Files）

- **WP1 宿主取景**：产品结果保留 `viewport_hint` 说明，同时下发 `zoom_to_bbox`（WGS84 bbox、padding、`auto_framing` 标记）；复用命令桥、action_id、SSE、fitBounds、ACK。失败/关闭不阻断落层，披露 `auto_framing_disabled` / `auto_framing_error` / `bbox_unavailable`。用户偏好 + kill switch。
- **WP2 收尾窗口**：默认阈值 0.85；`webgis_map_product` 每回合至多 1 次落层豁免；`closing_exempt_used` 记账；阈值/次数可配置并登记 `.env.example`。
- **WP3 表达约束**：供需/数量对比 + 主层数值字段 → 声明比例圆；`expression_proportional_declared_fill` + `restore_proportional_symbol` 一次修复（fill→circle、真实 min/max 半径）；canonical user pin 与显式填色/热力不改写；旧声明不跨目标污染。
- **WP4 十大场景夹具**：10 份固定 JSON + Scripted LLM stub，驱动产品记录、真实 completion 校验/修复与事实投影；只断言结构。
- **WP5 可观测**：`continuation.turn_closing` 加性键：`auto_framing_executed` / `closing_exempt_used` / `expression_repair_triggered`，含 ACK 对账。
- **WP6 旅程**：j84 产品落层→自动取景→ACK→运行时事实；registry 末尾 1 行。
- **文档**：ADR-0349（Status: 已实现）、#2461 三项待决项处置、用户指南、词表。
- **派生物自指修复**：`artifact_graph.find_hand_edits` 排除内嵌 preflight 结果的 RELEASE_READINESS 两产物，staleness 仍检查；附回归测试。

新增：`expression_constraint.py`、`tests/integration/visual_scenarios/**`、`test_expression_constraint.py`、`test_pi_turn_closing_facts.py`、`auto-framing.ts(.test.ts)`、j84、ADR/指南/planning。
修改：产品组装、收口窗口/事实、completion contracts/inputs/pipeline/repairs、runtime view、map-action-handler、registry（1 行）、派生物与 requirements.lock（按仓库命令刷新）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/test_pi_turn_closing_window.py --no-cov -q` → **28 passed**。
- `pytest tests/unit/gis_harness/test_map_product_viewport_hint.py --no-cov -q` → **20 passed**（宿主取景新增 10）。
- `pytest tests/unit/test_expression_constraint.py tests/unit/test_pi_turn_closing_facts.py --no-cov -q` → 初轮 17 passed；最终表达 12 + 事实 9。
- `pytest tests/integration/visual_scenarios/test_visual_scenarios.py --no-cov -q` → **11 passed**。
- 新增子集连续两遍（window/facts/viewport/expression/visual/quality）→ **116 passed / 116 passed**。
- 相邻 `test_map_completion.py test_observation_completion_v4.py` → **81 passed**。
- `pytest tests/test_api_auth_required.py tests/integration/test_pi_vendor_contract.py tests/integration/test_quality_v3_coordination.py --no-cov -q` → **78 passed, 21 skipped**。
- `python scripts/pi_doctor.py` → vendor/build/extension/surface/rpc/env/continuation **六域 PASS**。
- `python scripts/refresh_derived_artifacts.py --check` → **全部 fresh，退出码 0**（OpenAPI/字节闸 PASS；无新增端点，PUBLIC_MUTATING_ALLOWLIST 零新增）。
- 前端 `pnpm run lint`、`pnpm run typecheck` → **退出码 0**。
- `vitest run lib/map-commands/auto-framing.test.ts` → **6 passed**。
- `playwright test e2e/journeys/j84-auto-framing-receipt.journey.ts --project=journeys --workers=1` → **1 passed**。
- `ruff check app/ tests/ main.py manage.py` → 仅 1 条基线既有 `tests/unit/python_exec/test_runs_orchestration.py:314 DTZ001`；在干净 master worktree 同口径复现相同 1 条。该文件属禁区，未修改/未压制规则。
- 纪律：本地定向串行；未等待线上 CI；未运行 Pi 子进程旅程（十大场景为离线 stub）。

### 十大场景夹具结果

| 场景 | 结果 | 关键结构 |
|---|---|---|
| 1 热力 | PASS | heatmap / ref:heat |
| 2 分层设色 | PASS | administrative_choropleth / ref:districts |
| 3 多轮 | PASS | administrative_choropleth / ref:districts |
| 4 缓冲 | PASS | proximity_overlay / ref:buffer |
| 5 导出 | PASS | administrative_choropleth / ref:districts |
| 6 聚合 | PASS | proportional_symbol / ref:aggregates |
| 7 内涝 | PASS | categorical_thematic / ref:risk, ref:shelters |
| 8 无障碍 | PASS | administrative_choropleth / ref:access |
| 9 OD 流向 | PASS | od_flow / ref:flows；自动取景 ACK succeeded |
| 10 供需 | PASS | proportional_symbol / ref:supply；fill→circle 修复一次 |

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 general-purpose subagent；第一轮 P0×0/P1×3，最终复核 **ACCEPT，P0/P1 清零**。
- P1-1 旧声明污染 → 当前意图/显式表达优先、绑定 query、清旧声明 + 回归。
- P1-2 忽略 canonical pin → 同源 `pinned_representation` 硬 opt-out + 回归。
- P1-3 字段来自参照层 → primary 层/source 限定 + 修复前校验 + 回归。
- P1-4（复核）descriptor-only 误挡 → 异步同源取证 `profile.fields`/`field_schema`/descriptor + 回归。
- 未清偿项：无 P0/P1。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无新 HTTP 端点/DB/schema 破坏；收口事实走 `continuation` Dict 加性键；命令为已注册 `zoom_to_bbox`。
- 回滚开关：`PI_MAP_AUTO_FRAMING=0` 关自动取景；`PI_TURN_CLOSING_WINDOW=0` 关窗口；`PI_TURN_CLOSING_WINDOW_EXEMPT_MAX=0` 关豁免；整体可 revert 本 PR。
- 残余风险：离线 stub 不替代真机视觉模型/像素验收；ruff 基线 DTZ001 归属 python_exec 后续目标。

## Out of Scope

- 不做像素级断言、不取消人工取景、不改写用户明确表达。
- 不改 `index.mjs`、`model_runtime/tool_catalog.py`、`session_fork.py`、`scripts/pi_doctor.py`、python_exec、评估文件、CHANGELOG、P1/P2 占用文件。
- 不合并 PR，不等待线上 CI。

## 字段核对清单

- [x] 标题含 type/goal/ADR
- [x] 来源/baseline/dedup
- [x] 根因 file:line
- [x] 改动清单
- [x] 验证命令与两遍一致
- [x] Review 清偿
- [x] 风险与回滚
- [x] Out of Scope
