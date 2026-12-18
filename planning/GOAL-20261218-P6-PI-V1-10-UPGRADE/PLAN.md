# PLAN

目标：vendor Pi v1.8.0 → v1.10.0 六步正式升级 + 契约面对齐 + 新能力消费评估 + 决策辅助缺省值评估 + WP6 四项残余收口 + 哨兵复跑 + ADR-0353。

升级唯一提交口径：gitlink（`867444aa…` → `23b38e60d…`）与适配改动放同一个提交；任何一步无法在预算内通过 → 撤销该提交保持 v1.8.0，交付评估报告 + WP5/WP6 改进。

## 顺序

1. **R0 环境基线**（本 round）：worktree + submodule v1.8.0 + 缓存 + build EXIT=0 + pi_doctor 基线 + 预算基线 + structural gates 基线 → BASELINE.md。
2. **R1 WP2①+②**：gitlink 切 `23b38e60d3506a7fefc2b31db65e680f4d7a8350`（v1.10.0 tag 提交）；build-vendor-pi（缓存缺失 → 在线 1 次）。
3. **R2 WP2③**：pi_doctor 六域（升级后唯一一次）。
4. **R3 WP2④**：两份契约测试各跑 1 次；golden 变化逐处给原因。
5. **R4 WP2⑤**：PI_JOURNEY_E2E=1 stub 旅程（串行）。
6. **R5 WP2⑥+WP3**：C 项逐条复核（依据 subagent 接口梳理 + 本机 diff 复核）；契约面对齐（能力快照钉版测试、严格清单 CI 双闸、能力版本表）；哨兵文档新节 + 矩阵 pin 表。
7. **R6 WP4**：registerPendingNamespace 受控实验（fixture 扩展 + 开关，双模式预算实测）→ DECISIONS.md。
8. **R7-R9 WP5**：决策辅助离线对照（语料 × stub provider，开关传输各一遍；一致率/回落率/额外耗时）→ 阈值判定 → 缺省值决策 → 契约文档 §15 更新。
9. **R10-R13 WP6**：四项残余各一改动一用例（嵌套字段描述护栏 / --json 单文档 / fork-merge IO 失败原因码 / 决策日志索引 TOCTOU）。
10. **R14 WP7**：哨兵复跑 `--from v1.10.0 --to main` → 哨兵文档新节。
11. **R15 WP8**：ADR-0353 + 矩阵 §5 pin 表 + §4.15 行 + 契约文档。
12. **R16 验收**：ruff、structural gates、预算脚本前后对照、新增子集连跑两遍、diff 边界检查、ADR 状态一致性、独立 review（第 3 个只读 subagent）→ PR_BODY → PR。

## 构建节流纪律

- build-vendor-pi.sh：升级构建仅 1 次（v1.10.0 缓存键缺失 → 在线 1 次）；哨兵的隔离构建属于哨兵工具自身流程。
- pi_doctor：基线 1 次 + 升级后 1 次（各至多 1 次）。
- 两份契约测试：各至多 1 次（升级后）；新增单测可多次定向跑。
- 旅程串行 ≤4 条；并行度 ≤2；单命令 10 分钟超时。

## 回退口径

- 撤销升级提交（gitlink + 适配）→ build --reinstall 回 v1.8.0 → doctor/契约复跑 → 交付评估报告 + WP5/WP6（不依赖升级）。
