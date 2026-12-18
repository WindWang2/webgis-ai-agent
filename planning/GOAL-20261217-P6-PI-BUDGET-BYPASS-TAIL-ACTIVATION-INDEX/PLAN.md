# GOAL-20261217-P6 计划

## 目标
收口 12-15 Pi 预算治理波披露的 P3-17/P3-18/P3-20 与密集面尾部残余：参数描述护栏、尾部工具按需激活、决策日志索引化、分叉合并产物失败分型、探测流量指标隔离、上游哨兵复跑与文档，新增测试子集并创建未合并 PR。

## 阶段
1. 基线与开局三读（in_progress）
2. WP1 参数描述护栏
3. WP2 密集面尾部工具按需激活
4. WP3 决策日志索引化
5. WP4 分叉合并产物失败分型
6. WP5 探测流量与生产指标隔离
7. WP6 哨兵复跑与文档（含 v1.9.x 六步评估）
8. WP7 测试与验收
9. 独立 review、rebase、push、PR

## 硬边界
- 不改 `index.mjs`、`pi_turn_closing*`、`pi_post_dispatch.py`、`prompt.py`、`context_assembly/**`、`python_exec` 文件、评估文件、`CHANGELOG.md`。
- 不改 `vendor/pi` gitlink、`scripts/build-vendor-pi.sh`；不升 pin、不改 floor。
- 决策日志写入格式不变；索引只读且可重建。
- 预算不得被按需激活突破；装不下必须如实披露。
- 不等待线上 CI，不合并 PR。

## 验证原则
每轮单一改动、定向验证、LEDGER 记账；关键验证两遍；ruff 退出码 0；新增 pytest 子集连续两遍通过。
