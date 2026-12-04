# REVIEW R2 — 独立复审（角色 C）

- 审查对象：@ 4a3d3710b（R1 修复后）
- 裁决：**mergeable-after-fixes**
- 四个 R1 实证探针复核：dispatch 全参 ✓ 翻转（schema 11/10 props，全参 dispatch 成功）；跨路网执行键 ✓ 翻转（False + DB 实证）；FIFO 跳变部分翻转（场景 B 双显式窗 0 违例 ✓；**场景 A 慢窗→更快 fallback 未翻转** → 残余 P1）；CSA 中途登乘 ✓ 翻转（enter 8:10/wait 600 ✓ + J1 840s 锚 ✓）
- C 复跑：后端 129 passed、ruff clean、vitest 9 passed、key-completeness 本线 0 缺、j20 mock passed、静态网络回归 23 passed
- 残余：P1 包络候选集漏"等到当前正速窗结束"（精确修复方案由 C 给出）；P3×5（ADR 0307 措辞、metric_definitions 双口径、目录源语义表、walk-only leg 信封、展示 timezone 回退）
- 全部在 R2 close-out（commit 1ed33bb68）修复
