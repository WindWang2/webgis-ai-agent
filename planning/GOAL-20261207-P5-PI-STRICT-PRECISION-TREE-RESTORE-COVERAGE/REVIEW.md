# REVIEW — GOAL-20261207-P5（独立对抗 review，subagent C，独立于实现者）

- **Reviewer**：subagent C（general-purpose，只读对抗审查；实证维度含 vendor
  事件序源码核验、manifest 活体一致性复扫、探针单一事实源比对、词表洗白
  路径排查、reset 完整性、测试真实性）。
- **结论**：**ACCEPT-AFTER-FIXES** —— 无 P0；P1 ×1（已修）；P2 ×12（10 修
  + 2 披露）。整波可合并。
- **计数**：P0 ×0 / P1 ×1 / P2 ×12 / P3 ×0。
- **复核通过项**（对抗实证）：vendor 事件序（after_provider_response 先于
  message_end、400 恰触发一次 onResponseError、竞态不存在）；manifest 活体
  585/52 与 diff 恰 127 条 false→true；投影无谓词洗白路径（bare/keyword 判
  据均不受 string→array 改写影响）；topology_ruleset_configure 警示对象不
  在本波恢复集合；探针与 spawn argv 逐字一致；窗口 cutoff 全仓无第二处漂
  移绑定；非流式截断轮入账在 raise 前；checkpoint 三态映射与 inspect 同
  构；harness 为真 node 子进程且事件序与 vendor 一致。

## 逐条处置

- **P1-1（已修）** doctor `strict_upload_eligible_ratio` 在 eligible_count
  为 None 时被 `(x or 0)` 强转成 0.000（诊断回归伪装成零资格）→ 条件加
  `eligible_count is not None`，None/异常路径 `setdefault("unavailable")`
  （scripts/pi_doctor.py ratio 块）。验证：doctor 输出 0.871 不变。
- **P2-1（已披露，契约 §18）** 流式截断/异常轮 usage 不入账（provider 流
  在 done 帧前终止；master 既有丢失面）→ §18「入账边界披露」句：非流式
  截断轮已入账（判定前）、流式不入账、coverage 表述限于正常完成轮。
- **P2-2（已披露，契约 §18 + index.mjs 注释）** 分类词表为「对齐」而非字
  节级同源（缺 invalid tools / 裸 strict 换限定形 / 顺序相反）→ 注释与契
  约Dual披露，方向保守（未命中只观测不回落）。
- **P2-3（已披露，index.mjs 注释）** buildFallbackLine 三处理论边界（上限
  只数名单段 / 首名不截断 / 12 名 slice 硬编码）→ 注释如实；生产面不可达
  （工具名 ≤40 字符、活体名单 ≪600）。
- **P2-4（已修，index.mjs 注释）** 「index 型经 getActiveTools 顺序映射」
  注释失真 → 改为「三条文本正则；纯 index 无名文本走整剥回退」。
- **P2-5（已修，index.mjs）** lastProvider400 复位不对称（2xx 不复位）→
  复位前置到有限值判之前无条件执行（`Number.isFinite(status) && ===400`）；
  node --check + 11 用例复跑过。
- **P2-6（已修，ADR/DECISIONS D2/index.mjs 注释）** 「收敛 ≤2 turn」不一
  般成立 → 改「一般上界 ≤ 活跃 strict 工具数 turn、单调无环；升级捷径生
  产近不可达（已剥除工具不再上送 strict）、纯防御」。
- **P2-7（已披露，strict_compat docstring + 契约 §18）** precision 分子跨
  direct+vendor、分母 vendor-only 的构造性不对称 → docstring + 契约双披露。
- **P2-8（已修，ADR）** 「51 个根位/参数级裸 dict」计数差一 → 50 property
  级 + 2 深层 items = 52（活体扫描口径，与矩阵 H5 一致）。
- **P2-9（披露，不修）** 扩展侧截断无 node-harness 用例（合成 3 工具名单
  无法触达 600 上限；两侧同键同界现为代码读证 + 宿主正则用例）——诚实披
  露于 PR body 残余风险。
- **P2-10（已修，测试）** TZ setenv 空转桩 → 删除误导性 setenv，docstring
  改「naive 算术不触进程时区」（5 用例复跑过）。
- **P2-11（已披露，usage_ledger docstring）** 写侧 UTC 墙钟等价仅在 PG 会
  话 TZ=UTC 部署假设下成立（migrations 禁改 = 既有前提）→ docstring 披露。
- **P2-12（已修，BASELINE.md）** 证据链错位（旧文件为依赖缺失期 SKIP 态）
  → 重写：开局六域 PASS 458/179 基线 + 本波收尾态 585/52 双块。

## 未清偿项

- P2-9（扩展侧截断用例）与 P2-3（buildFallbackLine 三处理论边界）保持披
  露不修：生产面不可达 + 修法超出本波最小接触面；已分别写入注释与 PR body。
