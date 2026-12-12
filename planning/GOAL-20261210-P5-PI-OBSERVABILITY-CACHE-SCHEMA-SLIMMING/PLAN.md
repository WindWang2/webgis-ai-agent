# PLAN — GOAL-20261210-P5（ADR-0339）

基线 origin/master `6c8d87af5`（目标文档写 19c9039c5，master 已前移，按协议重核事实：
本地制图波触及 app/tools/local_stats.py / terrain_measurements.py → schema 基线重测）。

## 顺序
1. W0 worktree + vendor v1.8.0 构建 + pi_doctor 六域基线 ✓
2. 开局三读 + 2 只读审计 subagent（schema 组成 / 可观测数据源与故障切换语义）✓
3. WP3 cache 命中率（后端 + doctor）→ WP1 端点 → WP2 chaos → WP1 前端 → WP5 全量扫描 ✓
4. WP6 workflow（报告式漂移检查）✓ → WP7 哨兵三跑 + 文档 ✓
5. WP4 瘦身（R8 确定性修复 → R9 L1 → R10 L4 → R11 L3 → R12 L6 + 重锚）✓
6. WP8 文档（C20 行 + §4.10 + ADR-0339 + CONTRACT §20）✓
7. 收尾：契约刷新 / lint / typecheck / 两遍子集 / 对抗 review / PR

## Oracle 证据索引（详见 PR_BODY.md）
- pi_doctor 六域 PASS + cache_hit_rate + provider_switch_count：LEDGER R4/R14
- schema 前后对比：LEDGER R8-R12（17988/32, 33548/48, 34003/50）
