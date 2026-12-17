# LEDGER

| 轮次 | 改动 | 验证 | 结果 |
|---|---|---|---|
| 0 | 建立 worktree、初始化 vendor pin v1.8.0、规划落盘 | origin/master=b828b3f90；vendor describe=v1.8.0 | 通过 |
| 1 | build-vendor-pi（缓存播种后唯一一次）、pi_doctor/预算/结构门基线 | 8 域 PASS；预算脚本 OK；结构门 7 passed 1 skipped | 通过 |
| 2 | 开局三读与两个只读审计 | 决策日志/合并/探测路径与参数超限清单明确；路径校正入账 | 通过 |
| 3 | WP1 参数护栏+压缩 | 9 个护栏用例绿；生产超限 22→0；network tier2 余量 1462→1522，multi 1189→1038（adaptive budget 同步扩大）；两道均 ≥1KB | 通过 |
| 4 | WP2 按需激活初版后修正强信号口径 | 裸 fresh 会吃光保留带且 structural 2 case 红；改为 declared/explicit 强信号后 11 个用例绿、structural 7p1s、预算报告余量不降 | 通过 |
