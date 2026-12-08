# PLAN — GOAL-20261207-P5：Pi strict 回落信号精化 + 127 个 items 投影 + fork/tree Checkpoint 接缝 + 覆盖/预算收尾 + 精确成本预备 + 哨兵复跑（ADR-0335）

基线：origin/master `4a73b6787`（2026-12-07 实测无前移）；vendor pin v1.8.0（867444aa6）。
worktree：`../wt-20261207-p5`；venv：`.venv`（uv lock 安装）。

## 基线实测（BASELINE.md 同步）
pi_doctor 六域 PASS：`672 tools; strict_ratio=637/672 (94.8%); strict_upload_eligible=458
optout_transform_unsafe=179; constrained_sampling_ratio=458/458 (100.0%);
provider_strict_upload=enabled; strict_fallbacks_observed=0`。

## 开局三读结论
- master：`4a73b6787`（与任务书快照一致）。
- open PR：#2379（P1，对 `usage_ledger.py` 只注解、nightly 接线指向
  `tests/integration/test_continuation_real_provider.py` 但不改测试文件）、#2380（P3）。
  与本波无文件冲突；合并顺序 P1 在前（本波 rebase 消化其注解）。
- vendor v1.8.0 关键源码事实（实现前核实）：
  1. `makeStrictJsonSchema`：裸 `{"type":"object"}`（无 properties）闭合为
     `required=[] + additionalProperties:false`；`items:{}` 抛
     "schemas without a type are unsupported"（**任务书示例「补充 items:{}」不可行**，
     DECISIONS D-记）；items 缺席数组透传安全；`type` 数组单节点安全。
  2. `after_provider_response` 事件只有 `{status, headers}`（无 body）——
     400 文本分类的数据源问题 → vendor 错误面审计（subagent B）定方案。
  3. `Usage.cost.totalFromProvider?: boolean`（types.ts:513）为真实序列化字段；
     宿主 mapper（两路）/台账 provider 桶/`cost_source` 合流在基线已接通
     （12-06 波已建）——WP5 缺口收窄为 fixture 闸端到端断言。

## WP 顺序与落点
- WP1 回落信号精化：`app/extensions/webgis-tools/index.mjs`（分类闸 + 按工具粒度）
  + `pi_rpc_client.py`（stderr 行扩展 reason_code）+ `strict_compat.py`（落账签名）
  + `provider.py`（分类词表复用）；测试 `tests/unit/chat/test_pi_vendor_strict_fallback.py` 扩 ≥6。
- WP2 127 工具投影：app/tools/** schema 声明面（subagent A 分桶）；manifest 重生成
  `python -m app.services.chat.pi_strict_hygiene --dump-manifest`。
- WP3 fork/tree 接缝：`session_model_views.py` / `continuation_checkpoint.py`（审计后定层）。
- WP4 覆盖/预算/上限：`usage_ledger.py` coverage 词（legacy 引擎入账）；
  cutoff 归一 naive-UTC（migrations 禁改 → 列语义对齐）；stderr 正则上限可配置。
- WP5：fixture 闸 F4（entry_appended 携带/未携带 totalFromProvider）。
- WP6：旅程 3 断言面（skip 语义保持）。
- WP7：pi_doctor surface 域两指标 + 矩阵 C20/§4 + ADR-0335 + 契约 §16/§17 补充。
- WP8：哨兵已后台复跑（见 SENTINEL_REPORT.md）。

## 验证矩阵（每 WP 亲自跑）
见任务书验收清单；关键子集连续两遍。
