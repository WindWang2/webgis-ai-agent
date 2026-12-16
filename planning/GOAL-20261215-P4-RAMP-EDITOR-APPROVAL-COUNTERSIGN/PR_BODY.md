# PR: feat(p4): 色带与分级编辑器 + 审批会签与委派（ADR-0346）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261215-P4 任务书（九个工作包 WP1–WP9，`/goal-loop` 模式）；12-12 波「自定义色带编辑器」未入选候选的入选实现；12-12 P4 审批 RBAC 明示「不做会签/委派」的后续方向。
- Baseline：`origin/master @ 314a441fa5df9c7fd58332680bd2dfd87d179f2a`（2026-12-15，执行时实测未前移；收尾 rebase 复核）。
- Dedup：open PR 仅 P1 #2456（依赖文件/CHANGELOG——本波零触碰）；迁移号 **0122**（P3 已本地领 0121，本波顺延并记 DEDUP_MATRIX）；P2/P5 占用面零交集；`app/main.py` 仅本波 1 行 include_router（rebase 后与 P3 双方并存）。

## 根因与证据（Problem Evidence）

1. 分级算法有权威实现但无编辑面：`app/lib/cartography/classify.py:151` `classify_values` 已有五类算法（head_tail 在库但编辑器词表外），前端以 ramp/class-break/palette 检索仅命中回归测试与命令面板——作者改分级/色带只能走文本草稿或 Pi 指令。
2. 审批是单审批语义：`app/services/atlas_batch/approvals.py:41-46` 转移表 approve 一步翻 approved，无 N 人会签；`app/services/workflow_runtime/approval_rbac.py` 只有角色闸（ADR-0341），无评审任务转移。
3. `atlas_approval_events.action` CHECK 闭词表（`app/models/atlas_approval.py`）不含委派动作——非加性扩词表风险，委派审计须另落台账（本波以独立行态表承接）。
4. MapSpec `palette`（mapspec_schema.py:1495 StrictStr 名字引用）与 `breaks`（:1496，2–17 条严格递增 + k 配对）约束早已在册，缺的是安全写回他们的编辑入口。

## 改动清单（Architecture & Files）

- **分级计算（WP1）**：`app/services/cartography_ramp_editor/classify.py`——五法闭词表；自动四法直接复用 `classify_values`（零算法重写）；`manual` 服务端校验（有限值/严格递增/恰 k+1）；输出各级计数 + 空级/越界/去重披露；确定性红线（同输入两次输出逐项相等）；k∈[2,16]。
- **色带校验（WP2）**：`…/ramps.py`——目录 = `COLOR_PALETTES`+`PALETTE_KINDS` 只读投影；自定义 `#rrggbb` 校验（带索引定位）+ 颜色数 == 分级数硬校验；ΔE00 可辨性告警**不阻断**（与 symbology 裁决引擎同源）。
- **编辑接口（WP3）**：`app/api/routes/ramp_editor.py` + `app/schemas/ramp_editor_schema.py`——classify/validate/catalog/preview/templates×2 六端点；全部 `Depends(get_current_user)`；preview **零突变**（候选 MapSpec 只进 `compile_mapspec_to_svg_detailed` 既有编译链，产物写 exports，不触会话存储）；模板归属守卫（同 owner_token / 本人创建）+ 写前同源校验。
- **编辑器前端（WP4/WP5）**：`frontend/components/cartography/ramp-editor/**`（原生 SVG 色带条零依赖；断点 ↑↓ 键盘步进不越邻位；实时预览；校验告警逐条 testid 定位；保存/复用模板）+ `frontend/lib/api/ramp-editor.ts` + i18n `rampEditor`（zh/en 同键集）；写回契约 `breaks_adjusted`——微调过的断点以 `graduated_manual` 保留（auto 重算会静默丢弃微调），纯方法选择走 `graduated_auto`；`thematic-authoring-panel.tsx` 仅 +入口按钮 +写回 handler（MapSpec 落库仍走面板既有 preview→commit 单笔链）。
- **会签与委派（WP6/WP7）**：`app/services/workflow_runtime/approvals_countersign.py`（跨域引擎：atlas/workflow）；会签 = active 配置唯一事实源（`(domain,target_id)` **部分唯一索引 WHERE status='active'**，cancelled 行留账不占位），approve 记账式（每评审者一行，`(config_id,reviewer)` 唯一），达 N 同事务翻转 approved；人数不足 publish typed 409（进度 n/N）；委派 = 批准权转移（理由必填、活跃唯一、被委派方至多承接一条、原评审者自批 409、delegated_by 入账、撤回行态翻转**不删行**）；图集接线 `approvals.py`（submit `countersign_required` + approve/publish/reject 会签分支 + 转移先行防脏状态）+ `atlas_jobs_v5.py` 3 端点；工作流域 `workflow_templates.py` 5 端点 + publish 门禁钩子（≤5 行）+ `recreate` 显式旗标；RBAC（ADR-0341）零变化复用。
- **迁移**：`migrations/versions/0122_ramp_editor_approval_countersign.py`（已领号）——4 新表 + `atlas_approvals` 加列（可空 = 存量不变）；`_MANAGED_WATERMARK` 0119→0122；`docs/integration/ownership.json.migration_watermark` 120→122；纯加性幂等 DDL（`_table_exists`/`_column_exists` 守卫，两方言等价，零 Boolean 列）。
- **审批面板前端**：`atlas-approval-panel.tsx` +会签进度段（n/N + 批准明细含委派链 + 台账）+ 委派/撤回表单 + 会签人数输入；`atlasGrid.json`/`hud.json` 仅新增键。
- **旅程（WP8）**：`j80-ramp-editor.journey.ts`（打开编辑器→分位数 5 级→微调→预览→写回草稿→提交→保存模板）、`j81-approval-countersign.journey.ts`（会签提交→1/2→门禁禁用态→委派→被委派者批准 2/2→发布→终态禁用）；`registry.ts` 末尾 +2 行。
- **文档（WP9）**：`docs/adr/0346-ramp-editor-approval-countersign.md`（Status: 已实现）、`docs/user-guide/ramp-editor.md` + `.en.md`、UBIQUITOUS_LANGUAGE.md（审批流条目修订 + 四新条目）、CONTEXT.md。
- 新增：上列新文件；修改：`app/main.py`（+1 行）、`messages.ts`（+5 行 = 1 命名空间注册）、`scripts/generate_endpoint_scope_matrix.py`（cartography 域规则 + 只读 POST 覆写）、`app/models/__init__.py`（注册 import）、`app/core/sqlite_schema.py`（水位）、`tests/unit/test_review_migration_cutover.py`（水位断言 2 处）、`tests/quality/snapshots/*`（派生刷新）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/cartography_ramp_editor tests/unit/atlas_batch/test_atlas_approval_countersign.py tests/unit/workflow_runtime/test_countersign_workflow_routes.py -q --no-cov` → **80 passed**（分级 19｜色带 19｜接口与守卫 19｜会签+委派+路由 23）；连续两遍一致（修复后复跑同数通过）。
- 五方法确定性：`test_auto_method_deterministic_and_shape`（参数化四法）+ `test_classify_deterministic_over_api`；非法颜色/颜色数不符：`test_invalid_hex_rejected_with_index` / `test_color_count_mismatch_rejected`；重复批准/人数不足：`test_duplicate_approver_typed_rejected` / `test_publish_before_threshold_typed_rejected`（typed 409 断言）；委派审计与撤回：`test_withdraw_restores_vote_and_row_kept` 等。
- `pytest tests/test_api_auth_required.py -q` → **42 passed**；PUBLIC_MUTATING_ALLOWLIST 零新增。
- `alembic upgrade head`（SQLite 全链）成功；`alembic heads` 恰 1（0122）；幂等重跑干净。
- 前端 vitest 定向集 **92 passed**（新组件 24 + 审批面板 5 + i18n 63）；`rg -n ": any" frontend/components/cartography/ramp-editor frontend/lib/api/ramp-editor.ts` → **0 命中**。
- Playwright：**j80 passed (4.6s)** / **j81 passed (4.5s)**（mock 档；registry 仅 +2 行）。
- `python scripts/refresh_derived_artifacts.py --check` → 退出码 0（漂移按其命令刷新；OpenAPI 显式闸已刷新，BREAKING=0；requirements.lock 从 HEAD 恢复——红线不改依赖文件）。
- `ruff@0.16.8`（uvx 钉版）涉改 Python 全绿；`pnpm run lint` / `typecheck` / `build` 退出码 0（终验各 1 次）；`pnpm run test:ci --maxWorkers=2` 全量绿——**812 测试文件 / 7519 用例 / 0 失败 / 0 错误**（vitest junit 报告 `frontend/test-results.junit.xml` 汇总）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（与实现者不同上下文）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×2 / P2 ×3 / P3 ×1
- 逐条清偿（详见 planning/REVIEW.md）：
  - `P1-1 非法 submit 泄漏会签脏状态` → 转移先行（transition 成功后才建配置）+ 回归测试
  - `P1-2 双重委派同一被委派方 → approve 500` → 被委派方至多一条活跃委派 typed 409 + `.first()` 兜底 + 回归测试
  - `P2-1 not_found 404→422 映射回归` → 补回 404 集 + 路由级回归断言
  - `P2-2 countersign-config 盲重建清零批准` → `recreate` 降为显式请求旗标（缺省幂等）
  - `P2-3 ownership watermark 未推进 + 生成物绕管线` → watermark 120→122 + 生成物走规范管线再生
- 未清偿项：P3（路由测试高负载偶发竞争，4 跑 1 失败带 coverage 复验通过——非确定性缺陷；CI 复现时保留现场再查，不阻塞合入）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全 additive——4 新表 + 2 可空列；无 active 会签配置时审批四动作与 ADR-0338 逐行为一致（存量数据零迁移语义变化）；编辑端点全为新路由（OpenAPI additive，BREAKING=0）；迁移幂等可重放。
- 回滚开关：无 env 开关——回滚方式 = revert 单 commit（迁移 downgrade 已实现：先撤列再撤表，顺序保守）。
- 残余风险：preview 落盘的 SVG 产物随 exports 目录 GC（无独立清理面）；路由级会签测试在高负载 CI 分片下的偶发竞争（P3，见上）。

## Out of Scope

- 协作实时编辑（单作者草稿面）；服务端 headless MapLibre 预览（预览走既有 SVG 编译链）；跨组织评审（资格锚定同 project 域）——ADR-0346 边界成文。
- `mapspec_schema.py` 字段定义零改动（只写回既有 palette/breaks 语义）；不新增前端依赖（SVG 色带条原生实现）；CHANGELOG 归 P1 波次。

## 截图 / 旅程痕迹

- `frontend/test-results/`（trace retain-on-failure）；编辑器与会签面板 UI 由 testid 断言覆盖（`ramp-editor-dialog`、`atlas-countersign-progress`、`atlas-delegation-withdraw-*` 等）。

## CHANGELOG 条目（草稿，归 P1 波次账）

```
### Added
- 制图：色带与分级编辑器——五法分级计算（确定性）、色带目录/自定义校验（ΔE00 告警不阻断）、
  零突变预览、制图样式模板（ADR-0346）。
- 审批：会签模式（N 个不同评审者批准方可 approved/发布；重复批准与人数不足即发布 typed 409）
  与评审委派（理由必填/审计留账/可撤回/被委派者批准计入会签）——图集与工作流模板双域（ADR-0346）。
```
