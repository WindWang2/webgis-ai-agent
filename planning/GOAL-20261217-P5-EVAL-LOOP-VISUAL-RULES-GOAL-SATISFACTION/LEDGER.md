# LEDGER — P5

- 2026-12-17 setup：创建 worktree/branch；pnpm install exit 0；pip install exit 0；两段只读审计完成；WP1 数据流图落盘。
- 2026-12-17 WP1：`ruff check app/ tests/ main.py manage.py` 在当前基线复测 exit 1，唯一失败仍为 `tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001；确认是 P3 占用面既有债，不修改该文件。
- 2026-12-17 WP2：先把 `visual_evaluator.py` 迁移为 package 外壳（公开 import 不变），新增 `rules.py` 五项确定性检查；21 个三态/投影单测通过，既有 `test_visual_judge_selfheal.py` 33 个回归通过，定向 ruff 0。
- 2026-12-17 WP3：`rule_visual_judge` 接入反馈轴与 verdict 投影（模型评审优先、规则兜底、来源显式）；runtime scoring 改为规则切片 evaluated 才解除 80% cap，heuristic proxies 仅诊断。新增 11 个投影/归一/接线测试通过；runtime_validator 15 通过、feedback 16 通过、fail-closed 6 通过、visual selfheal 33 通过；定向 ruff 0。
- 2026-12-17 WP4：新增 L5 纯投影与运行时 reader seam；GoalVerification 落 `l5_goal_satisfaction`（facets/missing 有界），PiAgentHarness 可按持久化 ADR-0183 report 判 L5，stale/证据不足 fail-closed。新增 22 个 L5/对账测试通过；finalizer wiring 18 个、goal reconcile 25 个、视觉/L5 回归 117 个、cartographic quality 75 个通过；定向 ruff 0。
- 2026-12-17 WP5：新增 `GET /api/v1/sessions/{id}/eval-evidence` 与 `/visual/{product_ref}`，response_model + `session:read` scope + owner guard；L1 取 SessionPlan step evidence，L2-L4 取持久化 cartographic review，L5 取 goal_verification/ADR-0183 投影，产品行披露 rule visual 与 80% cap 状态。补 `runtime_eval_scores` 证据转录；11 个 API/守卫/注册测试通过，`tests/test_api_auth_required.py` 与视觉投影回归合并 55 个通过，定向 ruff 0。
- 2026-12-18 WP6/WP7 前端：实现 `EvalEvidencePanel`、typed eval-evidence client、zh/en catalog 与 ChatTab 最小挂载；看板默认折叠、打开后才发起两个只读请求，session switch 清空旧证据，SVG 五项规则检查键盘可聚焦且不冒充模型评审。定向 eslint 0；组件 vitest 11 个通过、i18n key-completeness 12 个通过、ChatTab 定向回归 12 个通过；j85 Playwright mock 旅程通过并刷新 `docs/assets/adr-0350-eval-evidence-board.png`。
- 2026-12-18 WP8：新增 ADR-0350、`docs/evaluation-evidence-contract.md` 与 zh/en 用户指南；CONTEXT.md 两处挂账表述改为「revision 匹配的持久化目标报告可裁决 L5 / 规则视觉切片 evaluated 后才解除 80% cap」；UBIQUITOUS_LANGUAGE 增补规则型视觉评审、证据阶梯、评估证据投影，并保留 L5 不继承 L4/success_levels 非生产 review 的约束；`docs/cartographic-closed-loop.md` 同步 heuristic proxies 与 L5 口径。
