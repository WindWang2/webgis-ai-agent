# REVIEW — GOAL-20261217-P4-VISUAL-LOOP-CLOSEOUT

- Reviewer：独立 general-purpose subagent（只读，区别于实现者）；未等待线上 CI。
- 第一轮：P0 ×0 / P1 ×3 / P2 ×3 / P3 ×0。
- 复核：P0 ×0 / P1 ×0，结论 **ACCEPT**。

## P1 清偿

1. **旧表达声明跨回合污染** → 当前意图/显式填色/typed 热力信号先于 existing；声明绑定 query，None 时清旧声明。回归：`test_stale_declaration_does_not_override_new_explicit_fill`。
2. **忽略 canonical user representation pin** → `declare_quantity_expression` 与产品组装同源读取 `pinned_representation`；非比例圆 pin 硬 opt-out。回归：`test_canonical_user_pin_is_hard_opt_out`。
3. **数值字段可能来自参照层** → 仅从 chapter primary 层及其 source 取证；repair 前 `field_exists_on_layer` 校验。回归：`test_numeric_field_comes_from_primary_layer_not_reference`。
4. **复核残余：descriptor-only 字段被误挡** → 校验改异步，同源覆盖 `profile.fields`、`field_schema` 与目标 ref descriptor。回归：`test_repair_field_check_accepts_descriptor_only_numeric_evidence`。

## P2 处置

- 表达修复「触发」现先记 `applied=False`，成功后更新 True。
- 离线夹具明确边界：验证产品结果记录、真实 completion 校验/修复/事实接缝；不声称覆盖像素或真机模型。宿主取景另由产品工具 20 例与 j84 覆盖。
- ACK→收口事实由 `test_pi_turn_closing_facts.py` 后端结构测试覆盖；j84 的 mock 运行时只验证前端消费形状。

## 未清偿 P0/P1

无。
