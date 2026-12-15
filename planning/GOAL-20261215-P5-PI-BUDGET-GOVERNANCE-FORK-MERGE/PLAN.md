# PLAN — GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE

- 基线：origin/master `314a441fa`（2026-12-15）· vendor pin v1.8.0（gitlink `867444aa6`，不变）· floor v1.5.1（不变）
- worktree：`/home/kevin/projects/webgis/wt-20261215-p5`（分支 `zcode/p5-pi-budget-governance-fork-merge-20261215-314a441f`）
- venv：`.venv`（Python 3.12，uv locked 安装）
- ADR：**0347**（0344 之后空闲；P3 占 0345、P4 占 0346）

## 工作包 → 落点

| WP | 内容 | 主要落点 |
|---|---|---|
| WP1 | 两道预算实测（tier-2 18KB / 动态面 32KB）前后对照 | BASELINE.md；预算常量位置以审计为准 |
| WP2 | 工具说明长度护栏（分层上限测试 + 超限可读提示脚本）+ 压缩超限描述 → tier-2 余量 ≥1KB、动态面余量 ≥1KB | tool_catalog.py（描述文本）、tests/quality/ 新测试、scripts/ 脚本 |
| WP3 | pi_doctor surface/budget 域预算字段（上限/占用/余量/被挤出名单，--json 可读）+ 前端 PiObservabilityPanel 预算区 | scripts/pi_doctor.py、session_model_views.py（加性块）、pi-observability-panel.tsx、frontend/messages/*/chat.json（只新增键） |
| WP4 | 按序贪心装入输入顺序确定性（排序键写明 + 测试） | tool_catalog.py（若需显式排序）+ 测试 |
| WP5 | POST /chat/sessions/{id}/fork-merge {source_session_ids}：决策日志追加+来源标注 / 产物血缘重建 / 检查点不合并+revalidate 披露 / 非同族·不存在·非本人 typed 拒绝 / 幂等 | session_fork.py（merge 服务）、session_model_views.py（仅新增端点）、session_context_views_schema.py、测试 ≥10 |
| WP6 | fork-tree-panel「合并回主会话」+ 结果摘要 + i18n 两语种 + vitest ≥3 | fork-tree-panel.tsx、fork-tree-panel.test.tsx、frontend/messages/*/chat.json |
| WP7 | 哨兵复跑 --from v1.8.0 --to main；v1.9.0+ 已发布 → 六步评估（不升 pin、不改 floor） | planning/ 哨兵原文 + docs/PI_UPSTREAM_SENTINEL.md §11 |
| WP8 | 矩阵只改 C20 行与 §4（新 §4.13）；ADR-0347；PI_RUNTIME_CONTRACT §23「预算治理 / 分叉族合并」 | docs/ |

## 纪律

- 不改 `index.mjs`、vendor gitlink、build-vendor-pi.sh、`frontend/lib/i18n/messages.ts`、`CHANGELOG.md`、`.github/workflows/**`、P1–P4 所占文件。
- pi_doctor 与契约测试各至多 1 次（终验）；中间只跑单文件定向命令。
- 不合并 PR、不等线上 CI、不写假值（被挤出工具如实列出）。

## 实测环境事实（Phase 0）

- origin/master = `314a441fa`（未前移，与任务书一致）。
- open PR：#2456（P1）、#2457（P3）——同批并行波；open issue：0。
- pi_doctor 基线（`.venv/bin/python scripts/pi_doctor.py`，2026-12-16）：
  8 域全 PASS；surface `675 tools; native 7/7; exposure direct=7 deferred=668;
  strict_ratio=638/675 (94.5%); strict_upload_eligible=638
  optout_transform_unsafe=0; constrained_sampling_ratio=638/638 (100.0%);
  provider_strict_upload=enabled; strict_fallbacks_observed=0;
  fallback_signal_precision=1.0 (chaos 55/55; sample_source=chaos)`。
  （任务书口径 637/672 为 #2446 时代数字；以代码实测为准。）
- vendor 上游 tag：v1.8.0（pin）之后已有 v1.9.0 / v1.9.1 / v1.10.0；main 领先
  （哨兵复跑执行中，报告落 planning/）。
