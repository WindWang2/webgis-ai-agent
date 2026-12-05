# Acceptance｜GOAL-20261128-02

## 工程验收（来自任务书）

1. 手算 fixture：两源面/三目标面，含洞、重叠、部分域、零分母——逐值对照 oracle。
2. 总量守恒：明确绝对/相对容差；`source = allocated + residual`（源级守恒恒等式）。
3. 确定性：重排列输入（保持 IDs）结果不变；同输入逐位一致。
4. 边界接触不形成面积（退化碎片剔除）；目标覆盖完整时无残差；CRS 单位复核（不允许平方度面积）。
5. 随机 property tests：重排不变、守恒、权重和=源面积（面积权重法）。
6. 点真值聚合（观测）与面积估计（估计）分别验证路径。
7. 拒绝面：rate 无分母无法 commit；重叠 target 严格拒绝；跨日期线/极地披露或拒绝；版本漂移拒绝 commit；未授权辅助数据拒绝。
8. journeys：J1（区划转换+每万人学校数）J2（1km/2km 网格敏感性）J3（部分覆盖余量）J4（非法输入拒绝）J5（UI 改权重重跑、旧产物保留）J6（跨用户权限隔离）。
9. 至少 2 条 Pi/dispatch journey + 1 条 REST/UI 全流程，数值 oracle 一致。
10. PR 只动本线领域；05 分区与 01 Pi pin 不动。

## 数值 oracle（手算 fixture，Phase 1 定稿）

见 tests fixture 注释（S1 正方被两目标切半、S2 带洞、目标 T3 零覆盖→residual、零分母率→no_value）。

## 基线记录

- test_dasymetric_reallocation.py：13 passed @ c8d27ebb2 本地 worktree（107s 含 coverage）。
