# DEDUP_MATRIX — P5

| 面 | 已存在 | 复用/不重造 | 本波新增 |
|---|---|---|---|
| 视觉模型评审 | `app/lib/harness/visual_evaluator.py` + `visual_judge/` v2 | 保留 source=`visual_judge`、record-only、fail-closed | `rule_visual_judge`，不冒充模型 |
| 统一制图反馈 | `cartography_feedback.py` | 复用 visual/template/gis 三轴与有界投影 | widening 到 rule evidence + normalization disclosure |
| L1–L5 | `PiAgentHarness._success_levels` | L1–L4 不变 | L5 接入 ADR-0183 report 映射 |
| ADR-0183 目标满足度 | `services/gis_harness/goal_satisfaction/**` | 直接消费持久化 report；不重写 evaluator | 只加必要投影/测试辅助 |
| goal verification | `goal_verification/reconcile.py` | 只读既有报告，不改 L1–L4 | evidence API 消费其槽位 |
| endpoint scope/auth | `require_owned_session` + `require_scope(session:read)` + matrix generator | 复用 | 新只读端点零 allowlist 新增 |
| frontend i18n | messages namespace pattern | 复用静态 catalog | evalEvidence namespace |
| e2e journey registry | registry append pattern | 复用 | j85 append 1 line |

## ADR 编号

当前已核对最大 ADR 0347；P3=0348、P4=0349、P5 使用 **0350**、P6=0351。无冲突。

## 并行占用避让

不改：`frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts`、`app/lib/cartography/quality_loop.py`、`app/lib/runtime/next_action.py`、P1/P2/P3/P4/P6 占用文件。`tests/unit/python_exec/test_runs_orchestration.py` 属 P3，不因 ruff 基线债而修改。
