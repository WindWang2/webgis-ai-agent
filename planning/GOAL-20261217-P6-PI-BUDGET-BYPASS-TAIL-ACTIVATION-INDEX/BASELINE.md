# BASELINE

- 日期：2026-12-17
- origin/master：b828b3f90（与用户基线一致）
- worktree：/home/kevin/projects/webgis/wt-20261217-p6
- 分支：zcode/p6-pi-budget-bypass-tail-activation-index-20261217-b828b3f9
- vendor/pi pin：v1.8.0（867444aa64f64a5dd69efe74a620530fa5fd37ea）
- 上游最新 tags 观察：v1.10.0、v1.9.1、v1.9.0、v1.8.0、v1.7.0
- open issues：0
- open PR：#2462 feat/qa-open-api-scenes（需记录文件重叠风险）

## 待补
- build-vendor-pi 结果
- pi_doctor 基线输出
- 参数说明/参数描述预算基线
- structural perf gates 基线

## 实测基线（2026-12-17）
- build-vendor-pi：PASS（model-data cache hit；bundle/dist 均生成；manifest pin 867444aa6）
- pi_doctor：8 域全 PASS；surface 域 `tier2_budget=16970/18432 (headroom=1462, evicted=9)`，`surface_budget=31336/32768 (headroom=1432, dropped=9)`
- 预算脚本：`description guardrail OK`；tier2 network headroom=1462，multi headroom=1038；dynamic no_domain headroom=1041，network headroom=1432，multi headroom=1063
- structural perf gates：7 passed, 1 skipped（本波不修改其基线值）
- 原始输出：`pi_doctor.baseline.txt`、`budget.baseline.txt`、`structural_perf_gates.baseline.txt`
