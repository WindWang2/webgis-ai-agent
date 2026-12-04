# REVIEW — 评审记录

> **独立评审未满足。** 本任务允许的 3 个 subagent 槽位已在实现/测试阶段用完；为不突破用户上限，没有再派生 reviewer。以下 R1/R2 是主 Agent 自审与复测，**不计入独立评审**，因此 PR 必须保持 draft，不能声称 independent review passed。

## R1 自审（非独立）

- 审查对象：`origin/master...d94f20f13`（代码冻结；本文件随后单独提交）。
- 维度：架构单真相 / 授权 / 数据版本 / 科学可比性 / 主图副作用 / 相机同步 / 资源生命周期 / 导出诚实性 / 测试盲区 / 与 #2314 及五线冲突。
- Findings 与清偿：

| 级别 | Finding | 修复 |
|---|---|---|
| P1 | 当前来源被导出注册表误标 review-only；history_anchor 漏标 | `isReviewOnlySource` 统一四来源判定；current/current 导出回归测试 |
| P1 | 左窗格 current 独立时相仍由主图渲染，覆写主图语义 | `paneNeedsDetachedHost`；独立时相与外部来源一致使用左覆盖 Map |
| P1 | 历史锚点数据 pin 漂移仍显示 verified/ready | 后端 `data_version_unavailable` + 前端 typed 拒绝 + 真实 anchor fixture |
| P1 | 选择身份缺 revision 时仍按 ref 联动；左外部选择关闭对比后可污染主图；id_field 未核对 | 身份要求 ref+revision；跨窗格核对 id_field；主图护栏覆盖左右来源 |
| P1 | 场景同步首次成功后部分本地变更不上送；旧响应可覆盖新变更；CAS base_version 被清零 | 内容签名去重、保留最近服务端版本、在途响应身份守卫、关闭前排空 PUT |
| P1 | render/viewport 观测只有契约没有前端接线 | reconcile/idle/moveend 有界上报；可比性使用真实 viewport extent |
| P1 | 会话切换保留旧 pane/source 身份 | MapPanel 会话变更复位对比态 |
| P1 | 命名现场保存/恢复 TOCTOU；revision 0 漂移漏判 | 锁内收集 pins/重验；revision 0 也参与漂移判定 |
| P2 | 外部 ref >8、候选 source >64 静默截断 | typed `ref_too_large` / `candidate_preview_too_large`；证据截断显式 unknown |
| P2 | 重复现场标签被随机解析 | `ambiguous_reference` + candidates |
| P2 | ready→loading 保留旧候选层 | loading 时空 spec reconcile 摘层 |
| P2 | thin 布局控制条被侧栏拦截 | 控制条按可见地图区偏移并限宽 |

## R2 自审复测（非独立）

- 后端目标：`108 passed`（修复前）→ `110 passed`（revision-zero 回归后）。
- broad backend：`365 passed / 2 failed`；两项均在 clean BASE 同命令失败：
  - `test_compile_is_deterministic_and_single_map_state_read`（BASE/HEAD 均 6 vs 2）。
  - `test_compile_layer_ids_bounded_like_layer_summaries`（BASE/HEAD 均 125 vs 100）。
- 前端目标：`221 passed`；MapPanel 会话/修复竞态：`15 passed`。
- vitest 全量：`6855 passed / 40 failed / 1 expected fail`；2 个 HEAD 新暴露失败已修复并 11 passed，余 38 与 clean BASE 同测试失败。
- Pi 真实 RPC + 受控 provider stub：`1 passed`。
- Playwright J61：`3 passed`；32 cycles，canvas/GL 2→1，attached listeners 687→687，0 lost contexts。
- 改动文件 Ruff / ESLint：通过；TypeScript 仅余 BASE 既有 j28 3 行错误。

## 终审状态

- 代码冻结：`d94f20f13`（最终分支 HEAD 含后续文档提交）。
- 独立 reviewer：**不可用（槽位上限）**。
- 伪造/反例 harness：主 Agent 自审已覆盖 review-only 误判、历史 pin 漂移、revision 0、ref 超限、歧义标签、会话切换、关闭竞态；无独立 reviewer 复跑。
- 结论：**不得标记 formal review passed；创建 draft PR 并显式披露。**
