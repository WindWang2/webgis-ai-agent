# Review｜GOAL-20261128-02（独立审查 C 记录）

（Phase 4 填写：R1/R2 发现与修复证据）

## R1（C 对领域层 commit 90ca489c3，2026-11-29）

报告：review_C_R1_domain.md。结论：**须修后放行**。oracle 独立复算全对、内核扎实。

- P1×2：F1 eligibility._precheck_target_overlap 绕过 5M sindex 候选上限（plan 阶段 OOM 风险，n=3500 实测 796MB）；F2 内核 typed 拒绝码（degenerate_source 等）越过服务层 REFUSAL_CODES/异常合同。
- P2×4：F3 positional-id 层「携值被丢」计数误报 0；F4 compare 把诚实残差误标 conservation_error（14.3% 误导）；F5 覆盖源全 missing 的目标呈现 0.0+area_weighted（未知暗推为 0，红线）；F6 stable_id_property 静默不生效。
- P3×9（F7-F9）：docstring 措辞、bbox 四角采样存疑、inspect 字段数 64/16 不一致崩溃、死词目 unknown_semantics、零面积目标静默、bool 值两套政策、compare time_basis None 放行、率分子缺失目标级无标注、防御性 None 分支。
- 处置：待 B 落地后统一修复（A 修 F1-F6+P3，避免 B 测试期间接口漂移），C 二轮复审全量 diff。
