# REVIEW — 独立对抗审查与清偿（subagent C，只读）

- Reviewer：subagent C（general-purpose，只读约束，独立于实现者；102 次工具调用，
  含真实 planner/QA 复现与 committed-vs-worktree 对拍）。
- 审查对象：`git diff origin/master...HEAD`（审查快照 = sec 加固 commit 之后、
  测试 scoped-root 修复提交之前；下述 P0-2 的「HEAD 必红」以此快照为基准）。
- 结论：**2 P0 / 0 P1 / 6 P2 / 9 P3** → 清偿后 ACCEPT。

## P0 清偿

### P0-1 图集索引页页码 off-by-one（no-cover 配置 QA 门必败）→ 已修复 + 回归测试
- 根因：`plan_publication_pages` 无封面时 `insert(1)` 把索引页插到首个成员
  **之后**（[m0, index, m1…]），且 `index_members` 页码按 `offset+1+mi` 预记录
  —— 与最终页序错位；cover 在场时恰好正确 → 既有测试全绿（fixture 恒
  `include_cover=True`，假绿面）。
- 修复：插入位 = `(1 if cover else 0)`（无封面 → 索引页即首页 [index, m0…]）；
  成员页码按插入后最终位置计算（offset 公式在该插入位下两个配置都成立）。
- 覆盖测试：`test_index_page_without_cover_numbering`（4 成员 no-cover：
  绑定序、索引页=1、成员页码 {2..5}、真实 `verify_index_page` 通过、
  `pages.py page_numbering` 逐成员一致）。
- 复核：reviewer 的两条破坏链 —— ① QA 门：now-cover 配置下真实 planner 输出
  喂真实门 passed=True（测试断言）；② 纯 vector-pdf 链：索引页自身页码
  （`page_number=idx+1` 统一编号）与成员条目页码同源回填，印刷页码正确。

### P0-2 「HEAD 提交态 4 红」→ 快照时序问题，当前 HEAD 已绿
- reviewer 快照含 scoped 校验 commit（44f9cdcfa）但不含测试修复 commit——
  真实时序：scoped 加固与其测试适配在**相邻两个 commit** 内完成，随后子集
  复跑 320 绿。当前 HEAD：`test_publication_hillshade_embed.py` DEM 全部落
  scoped root（owner_root / tmp_path 分工：会话级导出测试用 owner_root，
  编译面/渲染器直连测试用 tmp_path——无冻结面，不受 scoped 约束）。
- 复核证据：修复后 `pytest tests/cartography -k "hillshade or atlas or
  publication"` = 325 passed（含 scoped 加固后两遍）；review-fix commit
  （e58b1aa92）后重跑亦绿。

## P1

无。reviewer 明确核实安全面不成立（scoped 路径校验在 HEAD 在场且生效）。

## P2 清偿

| # | 问题 | 处置 |
|---|---|---|
| 2-1 | 窗口失败/画布退化路径破三码词表承诺 | **已修**：两路径均发 `hillshade_not_vectorizable`（D4 承诺码）+ `hillshade_window_failed:` 机器标记（omission reason 收窄）；测试 `test_window_failure_emits_not_vectorizable_diagnostic`（STALE_BINDING 注入）锁定 |
| 2-2 | verification.py 投影零测试 + 注释失实 | **已修**：`test_verification_hillshade_disclosure_projection`（闭合词表过滤 + 词表外码丢弃 + 缺席无投影）；注释改为「互斥测试锚 render_diagnostics 注册面，本词表为观察回执投影面」语义以测试为准 |
| 2-3 | verify_index_page 非数字页码炸 executor / 重复索引页文案失实 | **已修**：逐项类型化（bool/None/str → 不计入集合，必然 mismatch 违规）；`atlas_index_page_duplicate` 独立违规码（少员/足员两分支都覆盖）；测试 ×2 |
| 2-4 | Horn float64 中间数组内存峰值 | **澄清（不改码）**：reviewer 按 √22M≈4690² 估峰，忽略 `max_side=2048` 硬钳——解码网格 ≤2048²，float64 单数组 ≈33MB，Horn 中间数组峰值数百 MB 内，与 G26 同量级；ADR 已补「双重钳制、峰值有界」披露 |
| 2-5 | Horn 边界 1px 透明环未披露 | **已披露**：ADR Consequences 增补（fail-closed：无有效坡度不伪造灰度） |
| 2-6 | 缓存键漏 decode_budget_px + 无失效助手 | **已修**：键含 budget + `invalidate_publication_hillshade_cache` 助手导出 |

## P3 处置

- 3-1 kind 判据 → **已修**（`terrain_dem` 校验，与 terrain-tiles 路由一致）。
- 3-2 `_paint_float` bool 拒绝 → **已修**。
- 3-8 DECISIONS D1 签名失实 / D7 表述（P0-1 来源）→ **已改**（无 owner_token
  参数；D7 改为「按插入后最终位置」）。
- 3-3 INVALID_CRS 粒度、3-4 空 id 两码不一致（退化场景）、3-5 allow_partial+
  纯 hillshade+DEM 缺席的 EXPORT_UNSUPPORTED、3-6 structural 键恒在场、
  3-7 data_revision 装饰字段、3-9 层级/页级 checkpoint 无直接取消测试 →
  **接受不修**（理由：3-3 词表可接受且 catch-all 502 诚实；3-4/3-5 为边角
  组合场景，诚实披露未破——3-5 的 svg 守卫是既有「纯矢量 MapSpec 走矢量链」
  语义；3-6 已在 ADR 披露为 additive 形状变化；3-7 与 G26 stat_key-only 纪律
  一致；3-9 机制由 CANCELLATION_COVERAGE 认证测试覆盖计数 + 入口测试④）。
- 第二个 docs commit（4ccb8b10e，PARITY 避让 obstaclePolicy 行）→ **目标内**：
  任务书 WP3 明确要求修正 `RENDER_EXPORT_PARITY.md:64` 旧表述。

## 复核验证（清偿后）

- `ruff check app/ tests/ main.py manage.py` → 0（退出码 0）
- `pytest tests/cartography -q --no-cov -k "hillshade or atlas or publication"` →
  **325 passed**
- 回归批（IR golden + atlas_batch 全套 + mixed publication + pipeline +
  dead-code gate + mapspec_to_svg + G34 authoring）→ **381 passed**
- 未清偿项：无 P0/P1 残留；P3 接受项如上（全部有理由与归属）。
