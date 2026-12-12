# REVIEW — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

独立对抗 review（只读 subagent，对 staged diff vs origin/master `55aff956c`）结论：**无 P0；P1×2（已全部清偿）；P2×12（3 项随修，9 项 follow-up 披露）**。总结论：可创建 PR。

## P1 清偿记录

| # | 问题（review 原文要点） | 清偿 | 复验 |
|---|---|---|---|
| P1-1 | fork `resumed/unchanged` 在证据缺席时系统性高估：revalidate 跑在 fork target（全新会话，mapspec/refs 恒缺席）→ `map_verdict=unknown` 仍被映射成 `unchanged` | `_restore_block` 核验改跑 **source** 世界状态（`session_fork.py:_restore_block(source_session_id=...)`）；`verdict` 从 map_verdict 派生 —— `unchanged` 仅在证据在场且相等时成立，证据缺席 → `unknown` 如实（计划 resumable 时 restore 仍 resumed，但不冒充 unchanged），漂移 → `rebind_required`；契约 §21.3 / ADR-0342 同步改写 | `test_fork_inherits_checkpoint_unchanged_resumed`（证据锚定：source revision==checkpoint revision → resumed/unchanged）+ 新增 `test_fork_verdict_unknown_disclosed_honestly`（无证据 → verdict=unknown）14/14 |
| P1-2 | compare 的 other 越权测试未真正打到「存在但非本人」分支（dependency_overrides 拦不住端点函数体内的直接 import，stub 是死代码） | 用例改为**真实数据 + 真实生产谓词**：seed 他人 Conversation 行，`verify_session_owner` 真实实现打真实 DB → 404（`test_session_fork.py::test_compare_other_not_owned_404`） | fork 套件 14/14 |

## P2 处置

**随修（3）**：
- P2-5 `_scan_session_decisions` OSError 与零决策同形 → 返回 `(matched, scan_ok)`，compare 侧加 `decision_log_scan.available` 分型；
- P2-10 哨兵节序错位（§9 先于 §8）+ armed 用例注释引用 §8 → 节序重排 + 注释改 §9；
- P2-11 WP5 测试对 CI 预置 `TOOL_SCHEMA_TIER2_BUDGET_KB` 的 env 脆性 → 用例显式 `monkeypatch.setattr(_TIER2_BUDGET_ENV_EXPLICIT, False)`（4 处）。

**follow-up 披露（9，均非阻断）**：
- P2-1 export 无上界 vs import 2 MiB 闸不对称：ADR-0342 Consequences 已显式接受（超限是显式 operator 动作，413）；
- P2-2 fork 幂等读改写竞态：低频 mutating 面，可接受；
- P2-3 fork index ≤16：有界纪律已披露，逐出后重分叉产生新分叉（如实，非错误状态）；
- P2-4 fork 主流程 commit 后 meta/index 失败的孤儿行：best-effort 增值面，失败仅日志（save/alias 从不抛）；
- P2-6 fork-of-fork 隔代对比恒 422：族 root = 直接 source 的设计口径（DECISIONS D6），隔代场景待后续按 stored family_root 上溯；
- P2-7 fork 按钮 UI 生产挂载点（chat-tab）未接线：`chat-tab.tsx` 不在本波文件所有权清单（并行波次占用）——面板能力 + API + 契约测试齐备，产品入口当前为 API 面；
- P2-8 匿名 401 静默降级：面板 catch 保留既有视图（面板诚实纪律：不弹错误阻断聊天面；依赖层 401 本身是 typed 拒绝）；
- P2-9 ratio 空态文案「无事件样本」在「全 failback」时段不精确（实际是无归属分母样本）：文案级 follow-up；
- P2-12 坏 ts 行按分叉前丢弃：与 docstring「保守视为分叉前」一致（与 P2-5 分型同修后可观测性已够）。

## 明确通过的面（review 原文）

- 越权面：fork 端点 `require_owned_session` + `get_current_user` 双守卫；compare 双侧归属 + 伪造 meta 攻击不成立（meta 无 HTTP 写面）；匿名+owner_token 在 fork 面不可达（依赖层 401）；
- chaos 回归：`record_provider_switch` 归属链改动对 failback 语义逐字节等价；
- 有界性：compare ≤64 / index ≤16 / deque ≤64 全部成立；
- WP2：游标校验严格 + 旧包兼容 + truncated 无生产消费方；
- WP5 边界纪律：tool_catalog 仅预算逻辑（投影/strip 未触碰）；单相关域逐字节零漂移；multi_domain 重锚显式；
- WP6：语料 55 条逐类 ≥11、precision=1.0、armed 落盘有界；
- 文档边界：矩阵仅 C20 + §4.11；契约仅 §21；staged 文件清单与所有权一致；vendor pin 不动；
- 测试质量：全部验收口径有真实断言，无空转用例。
