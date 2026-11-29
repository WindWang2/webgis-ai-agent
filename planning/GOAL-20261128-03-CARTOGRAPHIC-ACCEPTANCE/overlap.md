# Ownership 与冲突矩阵

## 本线独占
- 作者端验收投影与 report（acceptance_projection / cartography_acceptance）
- render/export 验收适配（export_acceptance + 产物实测器）
- 验收 UI（acceptance 面板，挂 sidebar/project）
- webgis_map_acceptance_inspect Pi 工具

## 本线消费（不改动权威）
- MapSpec store / render_work / render_apply_ack / render_observation /
  visual_context / mixed_map_export / mapspec_to_svg / publication_export /
  goal_satisfaction / visual_repairs / workbench locks

## 他线占用（禁入）
- Pi pin / 算法库 / 数据供给 / 系列引擎 / #2294 reader-publication 工作台 /
  04 线历史视图（本线只消费当前 revision）

## 已知并行线（同机 19 worktree）
- full-code-review-fixes（审查修复线）——若其改动触及本线消费面，rebase 时以 master 为准
