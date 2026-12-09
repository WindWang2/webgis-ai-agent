# REVIEW — GOAL-20261209-P4（独立对抗 review）

- **Reviewer**：只读对抗 review subagent（独立上下文，与实现者不同会话；reviewed at 0c4ea2271 之前的 5 提交面）
- **结论**：**ACCEPT-AFTER-FIXES**（原判「需修后合并」；P0×0 / P1×4 / P2×8 / P3×4，P1 全部清偿后可合入）

## P1 清偿（全处理，commit 0c4ea2271）

| # | 问题（review 原文摘要） | 清偿 | 覆盖测试 |
|---|---|---|---|
| P1-1 | portable 导入可把调度挂到模板工作流（绕过 template 守卫；schedule fire 每 tick 对模板行发起 run） | 调度段与钩子段对目标行做哨兵检查（`created_from_session == WORKFLOW_TEMPLATE_SENTINEL` 集合预查）→ `template_requires_instantiation` 披露跳过，与直连 `create_schedule` 守卫同口径 | `test_import_schedule_to_template_row_disclosed`、`test_import_hook_on_template_row_disclosed` |
| P1-2 | import 事务性：create_hook 中途 commit + 失败 rollback 使回执与库态背离（created 已报、凭证已发、行却回滚） | 钩子段改为 **no-commit 内联创建**（`generate_hook_credentials` + `sha256_hex` helper 单源复用），全程与工作流/调度段共用一次 commit；docstring 承诺同步修正 | `test_roundtrip_webhook_credentials_reissued`（重建路径）+ 既有单事务面回归 |
| P1-3 | substitute_params 内嵌标记缺值静默留 `{{param}}` 入 spec（违背自身红线与词表承诺） | `_sub` 缺值路径 `missing.append` → 既有 typed `atlas_template_marker_unresolved` 抛错路径 | `test_substitute_embedded_marker_unresolved_typed`（直驱 + 断言码） |
| P1-4 | 面板参数全按字符串发送 → integer/boolean 必 422（后端 === 语义） | `coerceParamValues` 按 schema type 收口（number/integer → `Number`，boolean → 三态 select，空串=缺省）；非法数值原样交服务端 typed 422 | `atlas-template-panel.test.tsx` apply 用例断言 `param_values: { title, budget: 12, enabled: true }` |

## P2 处置（低代价即修；其余披露归属）

- **P2-2 已修**：`preview_next` 与导入首算对永不匹配表达式（`0 9 31 2 *`）捕 `ValueError` → typed 422（`test_preview_next_never_matching_cron_typed`、`test_import_never_matching_cron_disclosed_not_500`）。
- **P2-3 已修**：`WorkflowScheduleRun` docstring 漂移（词表预留 → 已实装）。
- **P2-4 已修**：ScheduleCalendar 以 `effectiveId` 发起首选拉取（j70 不再依赖显式重选）。
- **P2-5 已修**：bundle 校验 `is_template` 必须 bool + schedules/webhooks 基数上界 256（`test_import_is_template_must_be_bool`）。
- **P2-6 已修（文档化）**：plan_diff identical 判定口径注释（指纹不回灌；位级等价用 `plan_fingerprint_same`）。
- **P2-7 已修**：export 显式 `ids` 解析后为空 → 422（路由测试追加）。
- **P2-1 未改码（披露）**：overwrite 复导入会复制调度/钩子——被 `test_conflict_policy_overwrite` 钉为有意语义；运营面去重归属后续（ADR-0336 Consequences 已注）。
- **P2-8 无需修**：(group)/page.ts 变体已覆盖；@slot 并行目录与 .jsx 当前不存在，守卫 fail-loud 方向正确。

## P3 处置

- project-tab 缩进：实检两处均 24 空格对齐（review 所指为渲染差异，未复现——不修）。
- `_report_html` 元素类型守卫：已修（violations/checks/pages 非 dict 过滤）。
- create 匿名 401 对齐：已修（`atlas_owner_required` 401，与 apply 同语义）。
- QA 门口径注：已修（plan_diff `QA_GATE_FIELDS` 7 字段 vs 文案 8 门 = 报告体现算页数一致门）。

## Review 明确认可面（未发现问题）

迁移 0117（幂等/downgrade/双方言/单头）· tick skip 落账（不被 worker 误收尾/slot 冲突安全/rewind 幂等）· qa_report HTML 转义（逐槽位 escape/无路径注入/fail-closed 下载）· templates 归属谓词（无越权/404 不泄露）· portable secret 红线（摘要不出包/凭证重建一次性）· 既有消费者零变化（可选 prop 缺省不渲染）· key-completeness own 断言真实 · j69/j70 mock 与契约逐字段对齐 · 所有权边界（63+ 文件全部授权清单内，reuse/fingerprints 未动，零新依赖）。

## 缺口闭合确认

review 指出 P1-1 / P1-3 无测试覆盖 → 本轮各补直驱测试（见上表），与修复同 commit。
