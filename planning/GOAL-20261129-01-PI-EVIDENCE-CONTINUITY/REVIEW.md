# REVIEW — GOAL-20261129-01（R1→fix→R2→fix→R3）

> 独立性声明：R1/R2/R3 由未参与实现的 Agent C 执行（只读审查 + 自行实跑验证）；
> 主 Agent 负责修复与复测。P0/P1/P2 必须关闭并复测；P3 修复或说明接受理由。

## R1（2026-11-30，独立 Agent C，needs-fixes）

- 范围：`git diff 5c3d95a4f..HEAD` 全量 + 关键上下游实读 + 自行实跑验证
  （评审者实跑：本线单元 36 passed、ruff BASE 26 对照、ADR contract 3 passed、
  邻接回归 86 passed、perf 3 passed、vitest 3 passed、指纹截断缺陷实机复现）
- 发现：**无 P0；P1×3、P2×3、P3×7**：
  - P1-1 ref 指纹 32/64 截断不匹配 → 生产路径系统性假 rebind_required
    （评审实机复现；测试曾用 64-hex 自造形状未抓住）
  - P1-2 stream drain compaction 挂点引用交互服务门内条件赋值的 _evt_type
    （门降级时 NameError → 全部流式 turn 失败）
  - P1-3 _journal_facts 账本头读 + turn_id 随机串字典序排序 → 长会话
    receipts 冻结最老历史
  - P2-1 inspect 浅路径可报假 unchanged；P2-2 KB 断言锚定错误（近恒真）；
    P2-3 deterministic/cacheable_read 与活状态语义不符
  - P3-1~P3-7：重复常量 / mapper 兜底词 / OWNERSHIP 登记缺口 / LEDGER 计数
    / 测试镜像 / settled_receipt_present 建议语义 / 压缩事实替换边界
- 评审明示查过无发现：C23 wire 契约逐字段一致、状态权威（无第二事实源）、
  settle seam exactly-once（相位门闩之后）、压缩向前携带有界、权限面
  （owner 门/server-owned session_id/404 fail-closed/UI 无泄漏）、并行
  ownership 合规、capability 修复最小合规、ADR 重编号合规、vendor 窗口
  投影 schema 真实、旅程真实性、perf 如实。
- 处置：**全部关闭**（commit b9e819c8c）——P1×3 修复 + P2×3 修复 +
  P3 全部 actionable 项修复（P3-4 LEDGER 计数以本文件勘误为准：
  numbering contract 实为 3 个测试 3 passed；commit 区间以 git log 实数）。
  复测：本线 12 文件 **157 passed**；ruff **26 errors = BASE 原数**。

## R2（2026-11-30，同一独立 Agent C 带上下文复审，进行中）

- 结果：（待审）
