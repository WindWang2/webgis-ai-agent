# PR: feat(p5): 评估闭环——规则型视觉评审切片 + L5 目标满足度接入运行时裁决 + 评估证据看板（ADR-0350）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P5 goal 任务书「评估闭环——规则型视觉评审切片落地、L5 目标满足度接入运行时裁决、评估证据看板」。
- Baseline：`origin/master @ b828b3f904d042294cdb510bf13ff3ad5c567433`（2026-12-16，执行时实测；2026-12-18 收尾重新 fetch 仍未前移）。
- Dedup：open PR 核查为 #2465（P4 视觉闭环）、#2464（P6 Pi 预算）、#2463（P1 CI/CHANGELOG）、#2462（qa-openapi）。
  - 与 #2464 文件重叠 0。
  - 与 #2465 重叠 11 个文件，主要是 `app/services/gis_harness/completion/pipeline.py`、词表、journey registry 与派生质量/lock 文件；`pipeline.py` 本 PR 只加 goal-verification revision/L4 anchor provenance，未触碰 P4 的 closing/visual-tool 面。
  - 与 #2463 重叠 6 个文件，主要是派生质量文件、`requirements.lock` 与 `app/main.py`；本 PR 对 `app/main.py` 只追加 eval-evidence router import/include，不触碰 CORS 段。
  - 与 #2462 重叠 5 个文件，主要是 `app/lib/cartography/verdict_summary.py` 与派生质量文件；本 PR 对该文件只投影/disclose `rule_visual_judge` 来源。
  - 派生文件（OpenAPI snapshot、quality、release readiness、frontend-behavior、requirements.lock）按仓库 refresh 流程生成，预期与并行波次存在 merge-time 再生成冲突。

## 根因与证据（Problem Evidence）

1. **视觉评审长期只有模型 source 一条路径**：`app/lib/harness/cartography_feedback.py` 只消费 `source="visual_judge"`；默认未配置模型时 `no_visual_judgement`/`visual_judge_disabled` 永远 fail-closed，评估套件的 20 分视觉切片无法由可复现证据解除 80% 上限。
2. **heuristic proxies 与视觉评审口径混杂**：`app/services/runtime_validator.py` 原先把 canvas luminance/layout/collision heuristic 当作 20 分视觉段计入 `total_score_100_max`，既不是模型评审也不是确定性视觉规则。
3. **ADR-0183 目标满足度 oracle 已存在但未接入运行时 L5**：`app/services/gis_harness/goal_satisfaction/` 能产出五态报告，`app/lib/harness/goal_verification/reconcile.py` 与 harness `success_levels` 却只能保持 L5 `not_evaluated`。
4. **用户看不到评估证据**：SessionPlan steps、`_cartographic_review`、goal report 与 visual rule checks 分散在内部状态，缺少 owner-scoped 只读 API 与看板；无法分辨 pass/fail/not_evaluated 及缺失原因。

## 评估数据流图摘要

```text
runtime validate report（仅当前 fingerprint）
  → PiAgentHarness 反向收集当前代次 report/eval_scores
  → rule_visual_judge 五项确定性检查
  → cartography.visual_evidence + runtime_eval_scores
  → visual feedback axis / 80→100 normalization cap state
  → GET …/eval-evidence[/visual/current] → EvalEvidencePanel

completion pipeline
  → evaluate_goal_satisfaction（ADR-0183，唯一 goal oracle）
  → map_product.goal_satisfaction + checked_revision
  → project_goal_satisfaction_l5（revision + fulfilled evidence + L4 anchor）
  → harness L5 / goal_verification.l5_goal_satisfaction
  → GET …/eval-evidence → EvalEvidencePanel
```

跨代证据不认证当前代次：runtime/cartography 指纹不匹配时 L2-L4/product/visual 全部为 `not_evaluated`；goal report revision 缺失或不匹配时 L5 为 `not_evaluated`。

## 改动清单（Architecture & Files）

- **WP2 规则型视觉评审**：新增 `app/lib/harness/visual_evaluator/rules.py`（原单文件 `visual_evaluator.py` 迁移为 package 外壳，公开 import 不变）。五项检查：legend presence、scale/north presence、labels within frame、text contrast、layer/reference coverage；来源固定 `rule_visual_judge`，不冒充模型评审；任一检查缺证据则整片 `not_evaluated`。
- **WP3 投影与归一**：模型视觉评审 evaluated 时仍优先；规则切片是同代 deterministic fallback。`compute_eval_scores` 的 canvas/layout heuristics 降级为 diagnostic proxies；只有规则切片 evaluated 才 `visual_slice_evaluated=true`、`normalization_cap_lifted=true`、`total_score_max=100`。runtime validate 反向扫描跳过 stale fingerprint，不再过早停止。
- **WP4 L5 目标满足度**：新增 `project_goal_satisfaction_l5` 纯投影；ADR-0183 仍是唯一 goal oracle。revision 证明强制、fulfilled rows 必须带 evidence ids、`satisfied→pass` 还必须过 L4 anchor；partial/blocked/failed → fail，证据不足/跨代/不可证明 → not_evaluated。completion pipeline、GoalVerification、cartography runtime reader 与 PiAgentHarness 接入同一 provenance 口径；eval-evidence 只以原始 `map_product.goal_satisfaction` 为权威，`goal_verification.l5_goal_satisfaction` 只是下游披露投影，不能替代原始报告证明 pass；L1-L4 语义不变。
- **WP5 只读 API**：新增 `app/api/routes/eval_evidence.py` 与 `app/schemas/eval_evidence_schema.py`：
  - `GET /api/v1/sessions/{session_id}/eval-evidence`
  - `GET /api/v1/sessions/{session_id}/eval-evidence/visual/{product_ref}`
  两端点均有 auth-enforcing Depends、`session:read` scope、owner guard 与 response_model；只读投影，不重算 oracle。读侧重算当前 MapSpec fingerprint，防止跨代证据假绿。
- **WP6 看板**：新增 `frontend/components/eval/eval-evidence-panel.tsx` 与 typed client；ChatTab 最小挂载，默认折叠、打开后才请求；L1-L5 阶梯、缺失原因、cap/score、原生 SVG 五项 rule checks（键盘可达）。proxy contrast pass 明确披露 proxy 口径；无当前代次总分证据时 cap 显示 unknown，不冒充 cap held。zh/en `evalEvidence` 键集一致。
- **WP7 journey/tests**：新增 `j85-eval-evidence-board` mock journey；`registry.ts` 末尾只追加 1 行。后端新增 84 个用例，前端 panel 新增 13 个 vitest 用例。
- **WP8 文档**：新增 ADR-0350（Status: 已实现）、`docs/evaluation-evidence-contract.md`、zh/en 用户指南；同步 `CONTEXT.md`、`UBIQUITOUS_LANGUAGE.md`、`docs/cartographic-closed-loop.md`；三份旧 ADR（0158/0185/0186）中指向单文件 `visual_evaluator.py` 的链接随 package 迁移更新为 package 路径。
- **派生文件**：OpenAPI/field contract 快照 additive 增加两个 eval-evidence GET endpoint；api-docs、scope matrix、frontend-behavior、quality artifacts、RELEASE_READINESS 与 `requirements.lock` 按 `refresh_derived_artifacts` 流程再生成。`requirements.lock` 的版本 diff 是仓库 lockfile-freshness 用 `uv pip compile requirements.txt` 对当前索引重编译的派生结果，本 PR 未手工新增运行时依赖。
- 新增：上述 rules/API/schema/frontend/journey/test/文档文件与 P5 planning 目录。
- 修改：`app/lib/harness/cartography_feedback.py`、`app/lib/harness/pi_agent_harness.py`、`app/lib/harness/goal_verification/{l5,reconcile}.py`、`app/services/runtime_validator.py`、`app/services/cartography_runtime.py`、`app/services/gis_harness/completion/pipeline.py`、`app/main.py`（router 注册两行）、`frontend/components/sidebar/chat-tab.tsx`、`frontend/lib/i18n/messages.ts`（单一新 namespace 的机械注册行）、`frontend/e2e/helpers/registry.ts`（末尾 1 行）。

## 验证命令与输出摘要（Test Evidence）

以下均在本地 worktree 执行；pytest 使用 `--no-cov`；前端全量命令终验各 1 次；未等待线上 CI。

### 后端与契约

- `pytest tests/unit/test_visual_rule_evaluator.py tests/unit/test_visual_rule_projection.py tests/unit/test_goal_satisfaction_l5.py tests/unit/test_goal_verification_l5_projection.py tests/unit/test_eval_evidence_api.py -q --no-cov` → **连续两遍均 84 passed**（round1 7.77s，round2 8.01s）。
- 同上加 `tests/unit/lib/test_goal_verification_reconcile.py` 的合并回归 → **连续两遍均 109 passed**。
- `pytest tests/cartography/test_visual_judge_selfheal.py tests/cartography/test_cartographic_quality_review.py tests/unit/test_cartography_feedback_eval.py tests/unit/test_runtime_validator.py tests/unit/test_review_carto_runtime_validator_gate.py -q --no-cov` → **144 passed, 9 skipped**。
- `pytest tests/test_api_auth_required.py -q --no-cov` → **42 passed**；`tests/test_api_auth_required.py` diff 为空，PUBLIC_MUTATING_ALLOWLIST 零新增（本波只新增只读 GET）。
- `python scripts/refresh_derived_artifacts.py --check` → exit 0：`全部派生文件 fresh ✓（--check：零写入）`；RELEASE_READINESS 保持诚实 `verdict=NOT-READY`（quick/backend lane not-run），未伪造 runner evidence。
- OpenAPI 复核脚本输出：`OPENAPI_BREAKING=0`、`OPENAPI_SNAPSHOT_IDENTICAL=True`。
- 规则视觉三态覆盖：五项检查均有 pass/fail/not_evaluated 用例；`text_contrast` 显式 WCAG samples 与 disclosed canvas proxy 两路径分开测试。

### 归一解除样例

- 五项规则证据 determinate 但 legend 缺失：`visual_slice_evaluated=true`、`normalization_cap_lifted=true`、`cartographic_quality_score=16.0`、`total_score=96.0`、`total_score_max=100.0`、`failed_checks=["legend_presence"]`。
- label/control 证据缺席：`visual_slice_evaluated=false`、`normalization_cap_lifted=false`、`cartographic_quality_status="not_evaluated"`、`total_score_max=80.0`；heuristic canvas 指标即使很强也不能解除 cap。

### 前端与旅程

- `pnpm exec vitest run components/eval/eval-evidence-panel.test.tsx test/i18n/key-completeness.test.ts --maxWorkers=2` → **2 files / 25 tests passed**（panel 13 个新增用例 + i18n key completeness）。
- `pnpm run lint` → exit 0。
- `pnpm run typecheck` → exit 0。
- `pnpm run test:ci --maxWorkers=2` → exit 0；**820 test files passed，7634 tests passed + 1 expected fail**。
- `pnpm run build` → exit 0（Next.js 16.1 webpack production build）。
- `pnpm exec playwright test e2e/journeys/j85-eval-evidence-board.journey.ts --project=journeys --workers=1` → **1 passed**；看板截图：`docs/assets/adr-0350-eval-evidence-board.png`。
- `rg -n ": any" frontend/components/eval frontend/lib/api/eval-evidence.ts` → 0 命中。
- `frontend/e2e/helpers/registry.ts` diff 为末尾 1 行；`frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts` 零 diff。`messages.ts` 为单一新 namespace 的 5 个机械注册行（zh import、en import、type entry、zh registration、en registration），决策见 D-008。
- `git diff --check origin/master...HEAD` → exit 0。

### ruff Oracle（如实披露的唯一未过项）

- `ruff check app/ tests/ main.py manage.py` → **exit 1**，唯一失败为干净 master 同样存在的 `tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001 naive datetime。
- 该文件属于 P3 `python_exec` 禁改面；`pyproject.toml` 的 DTZ ratchet 又明确要求新增 naive datetime 失败且基线条目只减不增。因此本 PR 不越界修该文件，也不新增豁免来粉饰 Oracle。全量 ruff 输出中本 PR 触达文件零新增 lint；定向 ruff 对 P5 触达代码/测试文件通过。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 adversarial review subagent `bf3868e0`；复审同一 reviewer。结论：**FIX-FIRST → 清偿后 ACCEPT；无未处理 P0/P1**。
- 计数：初审 P0 ×0 / P1 ×2 / P2 ×3 / P3 多项。
- 逐条清偿：
  - P1-1 eval-evidence L5 不做 revision staleness → 强制 `checked_revision` 对当前 mutation revision；stale/unproven 均 `not_evaluated`。复审 FIXED。
  - P1-2 L2-L4/product/visual 不校验当前 fingerprint → 读侧重读当前 MapSpec 并用生产同源 `cartographic_fingerprint` 证明代次；跨代证据 fail-closed。复审 FIXED。
  - P2-1 proxy contrast pass 未披露 → 看板/文案/用户指南明确 proxy 非逐文本 WCAG。复审 FIXED。
  - P2-2 source/current revision 双侧 None 放行 → revision proof 改为强制前提；旧代次 pass/fail 都不认证当前代次。复审 FIXED。
  - P2-3 「satisfied 必须所有需求行 fulfilled」→ **有意拒绝**：ADR-0183 支持 `success_threshold < 1.0`，强制全 fulfilled 会重算 oracle；仅保留 fulfilled rows 非空且有 evidence ids 的反伪造检查。复审确认 rejected-justified。
- 额外硬化：L4 anchor 在 harness/reconcile/API 三处一致；runtime validate 扫描跳过 stale latest；malformed layer/label/text evidence fail-closed；control overflow proxy 必须存在 overflow 序列；eval-evidence 不用二手 stored L5 projection 替代原始 report；无总分证据时前端 cap 为 unknown。
- 低严重度残余详见 `planning/GOAL-20261217-P5-EVAL-LOOP-VISUAL-RULES-GOAL-SATISFACTION/REVIEW.md`；无未处理 P0/P1。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：API 只新增两个 GET endpoint，OpenAPI BREAKING=0；`runtime_eval_scores`、goal-verification L5、visual evidence rows 均为 additive/只读投影；L1-L4 语义不变；无 DB migration、无新 runtime flag、无前端依赖。
- 回滚开关：无新增开关。回滚方式为 revert 本 PR：视觉 cap 回到旧 heuristic 口径、L5 回到持久未评估、两个只读端点与看板移除。
- 残余风险：
  1. 规则切片不是审美/语义评审，只检查五类确定性事实；模型视觉评审仍有独立价值。
  2. reference layer 识别与 enabled 判断仍有启发式边界；低严重度残余见 REVIEW。
  3. 派生质量文件与 lockfile 和并行 PR 有预期 merge-time 冲突，需要按 refresh 命令重生成而非手改。
  4. 全量 ruff 的唯一红灯是 master 既有 python_exec DTZ001；本 PR 按边界未修复。

## CHANGELOG 条目草稿（P1 拥有 CHANGELOG，本 PR 不写入）

```markdown
### Added
- Added a deterministic rule-based cartographic visual-review slice, generation-scoped evaluation evidence APIs, L5 goal-satisfaction runtime projection, and a bilingual evaluation evidence board with the j85 smoke journey (ADR-0350).
```

## Out of Scope

- 不新增前端依赖；不改 `frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts`。
- 不改 `app/lib/cartography/quality_loop.py`、`app/lib/runtime/next_action.py`、`gis_harness/tool_map_product.py`、`pi_turn_closing*`、`pi_post_dispatch.py`、`prompt.py`、`context_assembly/**`、`python_exec` 文件、`CHANGELOG.md`。
- 不把规则视觉评审冒充模型评审；不在证据缺失时默认通过；不改变 L1-L4 语义；不把 heuristic canvas proxies 当作生产质量门。
- 不合并 PR，不等待线上 CI。

## 字段核对清单

- [x] 标题含 `<type>(<goal-id>)` 与 ADR 编号
- [x] 来源：任务书可追溯，baseline sha + 比对结论，Dedup 结论
- [x] 根因与证据：含文件级证据
- [x] 改动清单：新增/修改文件与关键契约成文
- [x] 验证命令：可原样复制复跑，含输出摘要与两遍一致结论
- [x] Review 意见与清偿：P0/P1 全清偿，逐条可追溯
- [x] 风险与回滚：兼容性结论 + 回滚方式
- [x] Out of Scope：边界成文
