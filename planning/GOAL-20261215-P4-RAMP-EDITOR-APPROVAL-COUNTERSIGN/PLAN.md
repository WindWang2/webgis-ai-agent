# PLAN — GOAL-20261215-P4

九个工作包 → 依赖排序的执行波（goal-loop：每轮单一改动 → 亲自验证 → LEDGER 记账）。

## WP1 分级计算服务
- 新建 `app/services/cartography_ramp_editor/classify.py`：
  - `compute_classification(values, method, k, manual_breaks=None) -> ClassificationResult`。
  - 五方法：`quantiles` / `equal_interval` / `natural_breaks` / `std_dev` 复用 `app/lib/cartography/classify.py::classify_values`（零重造）；`manual` = 校验调用方 breaks（有限值、≥2、严格递增、len=k+1）。
  - 输出 breaks + 各级计数 + 空级披露（`empty_classes`）；确定性（同输入逐字节同输出）。
  - k ∈ [2,16]（breaks ≤ 17 对齐 MapSpec 容器上限；写回 SharedExpressionConfig 时由校验面按 k≤9 另行裁决）。
- 测试 `tests/unit/cartography_ramp_editor/test_classify_service.py` ≥12（五方法各确定性测试）。

## WP2 色带校验服务
- 新建 `app/services/cartography_ramp_editor/ramps.py`：
  - 目录 = `COLOR_PALETTES` + `PALETTE_KINDS`（只读引用，不复制）；分族披露。
  - 自定义色带：`#RRGGBB` 列表（非法格式 typed 拒绝）、颜色数 == 分级数、连续语义插值预览、可辨性告警（相邻色亮度/色差过近 → warning 不阻断）。
- 测试 `tests/unit/cartography_ramp_editor/test_ramps_service.py` ≥8。

## 迁移（先领号）
- 领号 **0122**：`python scripts/alloc_migration.py --alloc 0122 --branch zcode/p4-ramp-editor-approval-countersign-20261215-314a441f --revision 0122_ramp_editor_approval_countersign --down 0120_yearbook_local_cartography`。
- 表（纯加性）：`cartography_ramp_templates`（palette+breaks+method 模板，归属三元组）；`approval_countersign_configs`（domain ∈ atlas/workflow，target_id 唯一，required_approvals）；`approval_countersign_approvals`（(config,reviewer) 唯一，delegated_by 可空）；`approval_delegations`（active/withdrawn，reason ≤2000，审计列齐全）。
- `atlas_approvals` 加列：`approval_mode`（'single'|'countersign'，可空=存量 single）、`required_approvals`（可空）。
- 模型注册 `app/models/__init__.py`；新模型文件 `app/models/ramp_editor.py`、`app/models/approval_countersign.py`。
- `_MANAGED_WATERMARK` 0119→0122 + `tests/unit/test_review_migration_cutover.py` 两处断言同步（atlas_approvals 加列必须走迁移才达 fresh 形态）。

## WP3 编辑接口
- 新建 `app/schemas/ramp_editor_schema.py` + `app/api/routes/ramp_editor.py`：
  - POST `/api/v1/cartography/ramp-editor/classify`（值+方法+k → breaks+计数+空级披露）
  - POST `…/validate`（palette+breaks → 校验+告警）
  - POST `…/preview`（layer ref+palette+breaks → 预览产物引用；`compile_mapspec_to_svg_detailed` 零突变）
  - GET/POST `…/templates`（归属守卫）
- 全端点 `Depends(get_current_user)` + response_model；scope 矩阵再生成（新端点走 DOMAIN_RULES/OVERRIDES，fail-loud 必须清零）。
- `app/main.py` 仅 +1 行 include_router。

## WP6+WP7 会签与委派
- 新建 `app/services/atlas_batch/approvals_countersign.py`（图集域）与 `app/services/workflow_runtime/approvals_countersign.py`（工作流模板域；共享模型 `app/models/approval_countersign.py`）。
- 会签语义：submit 时 `countersign_required≥2` → 建 config + `approval_mode='countersign'`；approve（reviewer RBAC 同现有 `_ensure_approval_rbac`）记一行 countersign approval——同评审者重复 → typed 409 `approval_countersign_duplicate`；达到 required → 同事务翻 approved；不足时 publish → typed 409 `atlas_approval_countersign_insufficient`（工作流域 `workflow_template_countersign_insufficient`）。
- 委派：reviewer 委派同项目另一 reviewer-角色成员（含 owner），reason 必填 ≤2000；重复活跃委派 typed 409；撤回 = active→withdrawn（行留账 = 审计）；被委派者批准计入会签（delegated_by 入账）。
- 工作流模板 publish 路由挂 countersign gate（route 内 3–5 行调用本波服务）。
- 测试：图集会签 ≥8 + 委派 ≥6（`tests/unit/atlas_batch/test_atlas_approval_countersign.py`，basename 唯一）+ 工作流域测试。

## WP4 编辑器前端
- `frontend/components/cartography/ramp-editor/**`：色带选择（目录分族）+ 自定义色带、方法与分级数、breaks 手动微调（步进按钮 + 键盘可达）、原生 SVG 色带条、实时预览、校验告警展示、保存为模板。
- `frontend/lib/api/ramp-editor.ts`；`frontend/messages/{zh-CN,en-US}/rampEditor.json` 同键集；messages.ts 注册 1 命名空间（5 处物理行）。
- vitest ≥18。

## WP5 接入制图面板
- `thematic-authoring-panel` 增「色带编辑器」入口（打开编辑器组件）；应用时先 validate 再写回面板草稿（palette/breaks），由面板既有单笔提交链落 MapSpec（复用，不改 mapspec_schema.py）。

## 审批面板前端
- `atlas-approval-panel` 增会签进度段（n/N + 各评审者状态）与委派段（发起/撤回）；workflow 侧同段。仅新增键（atlasGrid.json / workflow*.json）。

## WP8 旅程
- `frontend/e2e/journeys/j80-ramp-editor.journey.ts`、`j81-approval-countersign.journey.ts`；registry.ts 末尾 2 行。

## WP9 文档
- `docs/adr/0346-ramp-editor-approval-countersign.md`（Status: 已实现 收尾时改）；`docs/user-guide/ramp-editor.md` + `.en.md`；UBIQUITOUS_LANGUAGE.md 补「分级方法/色带模板/会签/委派」并修订审批流条目；CONTEXT.md 条目；planning 六件套。

## 收尾（构建节流）
- 全量 lint/typecheck/test:ci 各 1 次、build 1 次；auth 闸；derived --check（漂移按命令刷新，API_SNAPSHOT_UPDATE=1 刷 OpenAPI；requirements.lock 若被刷新步骤触碰 → 从 HEAD 恢复）；ruff（uvx 钉版）；新 pytest 子集连跑两遍；独立对抗 review；rebase + PR。
