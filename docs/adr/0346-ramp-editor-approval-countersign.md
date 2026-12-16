# ADR-0346：色带与分级编辑器（可视化编辑 palette/breaks + 实时预览 + 校验与模板）与审批会签/委派（图集与工作流模板的多人评审）

**Date:** 2026-12-16（基线 2026-12-15）
**Status:** 已实现
**Branch:** `zcode/p4-ramp-editor-approval-countersign-20261215-314a441f`
**Baselines:** ADR-0338（审批状态机）· ADR-0341（审批 RBAC）· ADR-0340（年鉴工作台先例）· origin/master `314a441fa` · 迁移 0122（已领号）

## Context

两块能力缺口（12-12 波「自定义色带编辑器」候选未入选，12-12 P4 明示「不做审批流的会签/委派」）：

1. **制图表达**：MapSpec 已有 `palette`（名字引用）与 `breaks`（2–17 条严格递增）字段，分级算法权威实现已在 `app/lib/cartography/classify.py`（quantiles/equal_interval/natural_breaks/std_dev/head_tail），但没有可视化编辑面——作者改分级/色带只能走文本草稿或 Pi 指令；
2. **审批协作**：图集审批（ADR-0338 四动作）是**单审批语义**——任意一个 reviewer 批准即进 approved；工作流模板发布（ADR-0341）只有 RBAC 角色闸。多人评审（N 个不同评审者会签）与评审任务转移（委派）无产品语义。

## Decision

### WP1 分级计算服务（`app/services/cartography_ramp_editor/classify.py`）

- **算法零重写**：quantiles/equal_interval/natural_breaks/std_dev 直接调用 `classify_values`（单一事实源）；`manual` = 服务层校验调用方断点（有限值 / ≥2 条 / 严格递增 / 恰 k+1 条）后原样采纳（`build_graduated_spec_from_breaks` 的 `method="manual"` 口径）。
- **k 域 [2,16]**：breaks = k+1 ≤ 17 = MapSpec breaks 容器上限；写回 SharedExpressionConfig 的 k≤9 由 MapSpec 解析器另行裁决（编辑器 API 不复制该约束，validate 面按需披露）。
- **输出**：breaks + 各级计数（`b_i ≤ v < b_{i+1}`，末级闭区间）+ 空级/越界/去重披露（`empty_classes` / `values_out_of_range` / `breaks_deduplicated`）。
- **确定性红线**：同输入两次输出逐项相等（np 分位数与 Fisher-Jenks 均确定性；测试断言 `r1 == r2`）。

### WP2 色带校验服务（`…/ramps.py`）

- 目录 = `COLOR_PALETTES` + `PALETTE_KINDS` **只读投影**（18 条具名 × 四族 + 色盲安全旗标），不复制清单；
- 自定义色带：`#rrggbb` 逐个格式校验（`ramp_color_invalid` 带索引）、颜色数 == 分级数（`ramp_color_count_mismatch`）、palette/custom 恰给其一（结构性 422）；
- **可辨性告警不阻断**：相邻类最小 ΔE00（`palettes.min_adjacent_delta_e`，与符号裁决引擎同源）< 10 → `ramp_low_adjacent_distinguishability` warning——发布级裁决仍在 symbology 面；
- 校验失败是 200 响应体的一等 `errors` 列表（`valid=false`），不抛 HTTP 错——前端逐条定位。

### WP3 编辑接口（`app/api/routes/ramp_editor.py`）

- `POST /api/v1/cartography/ramp-editor/classify`（值+方法+k → breaks+计数+披露）；`POST …/validate`；`POST …/preview`；`GET/POST …/templates`；另 `GET …/catalog`（目录面）。
- 全端点 `Depends(get_current_user)` 强制认证；**PUBLIC_MUTATING_ALLOWLIST 零新增**。
- **预览零突变**（D10）：候选 MapSpec 文档只进 `parse_mapspec` + `compile_mapspec_to_svg_detailed` 既有编译链，产物写 exports 目录（与导出面同一持久化纪律），**不触会话存储**；候选文档缺席/编译器不可用 → `disclosures` 诚实降级（不伪造预览）。
- 模板归属守卫：同 `owner_token` 域或本人创建可见；写前经 WP2 同源校验 + 图例投影可构建性裁决（不落半非法模板）。

### WP4/WP5 编辑器前端与面板接入

- `frontend/components/cartography/ramp-editor/**`：原生 SVG 色带条（零依赖）、目录/自定义双源、方法与分级数、断点微调（步进按钮 + ↑↓ 键盘步进，禁越邻位）、实时预览（swatch + 编译产物链接）、服务端校验告警逐条展示（稳定 `data-testid="ramp-issue-<code>"`）、保存为模板/模板复用；
- **写回边界**：编辑器「应用写回」只写回制图面板（thematic-authoring-panel）**草稿态**（palette/breaks/colorsDraft/mode），MapSpec 落库仍走面板既有单笔提交链（preview → commit、CAS + undo）——编辑器自身零直接提交；i18n 命名空间 `rampEditor`（zh-CN/en-US 同键集，key-completeness 闸）。
- **写回模式契约**：`RampEditorApplyResult.breaks_adjusted`（断点被手动微调/直输过）→ 面板切换 `graduated_manual` 原样保留微调结果；纯方法+分级数选择（未触碰断点）→ `graduated_auto`（服务端按当前数据重算，k/方法一致语义）。否则 auto 重算会**静默丢弃微调**——旅程 j80 以 commit plan 断言此契约。

### WP6 会签（`app/services/workflow_runtime/approvals_countersign.py` + 图集接线）

- **会签配置是唯一事实源**：`approval_countersign_configs`（`(domain, target_id)` **部分唯一索引 `WHERE status='active'`**——cancelled 行留账不占位，驳回/重提周期可重建）；`required_approvals ≥ 2`；
- 图集：`submit(countersign_required=N≥2)` 建 active 配置（recreate——新周期零陈旧批准）+ 审批行 `approval_mode='countersign'` 投影列；review 态 approve = **记账式**（每评审者一行 `approval_countersign_approvals`，`(config_id, reviewer)` 唯一），**达到 N 才翻转 approved**（同事务条件 UPDATE + approve 事件恰记一次）；阈值前不写 approve 状态事件（审计事实在批准行）；重复批准 typed 409 `approval_countersign_duplicate`；
- 人数不足发布：`publish` 前置门禁 typed 409 `atlas_approval_countersign_insufficient`（detail 带进度 n/N）；工作流模板发布同面 `workflow_template_countersign_insufficient`（publish 路由 ≤5 行钩子）；
- **单审批语义零变化**：无 active 配置时四动作与 ADR-0338 逐行为一致（存量数据 `approval_mode` NULL）；
- 进度可查询：`GET …/approvals/countersign`（批准明细 + 委派台账 + 缺口）；工作流域 `GET/POST …/workflow-templates/{id}/countersign`。
- RBAC 零变化：approve/reject 仍走 `_ensure_approval_role(action)`（owner 超集 / reviewer 授权行）。

### WP7 委派

- reviewer 把本评审周期的批准权**转移**给同项目另一位 reviewer 授权成员（或项目 owner）：理由必填（≤2000）、活跃委派唯一（`approval_delegation_active_exists`）、自委派 422、被委派方资格 422 `approval_delegatee_not_reviewer`（granted_roles / owner 同源判定）；
- **活跃委派期间原评审者自批 409** `approval_delegation_transferred`（批准权已转移——先撤回再自批）；被委派者批准计入会签（`delegated_by` 委派链入账）；
- 撤回 = active→withdrawn **行态翻转，行不删**（委派/撤回审计只增不减；不扩 `atlas_approval_events` 闭词表 CHECK——非加性迁移风险，DECISIONS D5）；重复撤回 409；无权/不存在 404 不泄露。

### 迁移 0122（已领号）

纯加性 + 幂等守卫（`_table_exists`/`_column_exists`，两方言等价）：4 新表 + `atlas_approvals` 加列（`approval_mode`/`required_approvals`，可空 = 存量不变）；`_MANAGED_WATERMARK` 0119→0122（加列必须走迁移才达 fresh 形态）+ cutover 断言同步。Boolean 列：本迁移零 Boolean 列（词表用 String + CHECK）。

## 边界（不做）

- **不做协作实时编辑**（编辑器是单作者草稿面，无多人并发编辑语义）；
- **不做服务端 headless MapLibre 预览**（预览走既有 SVG 编译链；数值栅格层无绑定 → 诚实披露 `layer_ref_unavailable`/`preview_unavailable`）；
- **不做跨组织评审**（委派/会签资格全部锚定同 project 域）；
- 不改 `mapspec_schema.py` 字段定义（只写回既有 palette/breaks 语义）；不新增前端依赖（SVG 色带条原生实现）。

## 验证

- 后端 71 用例：分级 19（五方法各确定性测试）+ 色带 19 + 接口/模板/守卫 17 + 会签 10 + 委派 7（tests/unit/cartography_ramp_editor + tests/unit/atlas_batch/test_atlas_approval_countersign.py）；
- 前端 vitest 24 用例（色带条 4 + 对话框 10 + client 10）；Playwright j80/j81；
- `alembic heads` 恰 1；auth 闸通过；scope 矩阵再生成（`cartography/ramp-editor` 域规则）；ADR/用户指南/词表/CONTEXT 同步。
