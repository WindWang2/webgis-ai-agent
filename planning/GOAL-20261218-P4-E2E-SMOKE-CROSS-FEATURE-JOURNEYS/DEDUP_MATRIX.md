# DEDUP MATRIX — GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS

待开局读取 open PR/issues 后补充。已知并行占用：P1/P2/P3/P5/P6 文件不直接修改；若旅程暴露产品缺陷落在占用面，仅记录现象、复现旅程与归属。

## 实测 open 状态（2026-12-18/19）

- `gh pr list --state open` → 空；`gh issue list --state open` → 空。#2469 已合并进 master，非开放占用。
- 本目标改动计划严格限定 `frontend/e2e/**`、两个 README 旅程车道节与 planning 档案；j72 修为旅程过期断言，不触碰产品代码。
- 若后续产品缺陷落入 P1/P2/P3/P5/P6 占用面，只记录 PR body，不直接修。
