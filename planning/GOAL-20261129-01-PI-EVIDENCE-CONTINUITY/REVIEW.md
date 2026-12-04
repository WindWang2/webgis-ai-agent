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

## R2（2026-11-30，同一独立 Agent C 带上下文复审）— **mergeable**

- 范围：`git diff 908d29efb..b9e819c8c`（R1 close-out 单 commit，10 文件）
- 逐项复核：R1 的 3×P1/3×P2/7×P3 **全部确认修复**（含评审实机复跑全部
  6 指纹形状 + 漂移场景；`_evt_type` 残余引用 grep 清零；浅版函数全仓无
  残留）；指定新问题检查：前缀比对碰撞界可接受（2^-128/2^-64）、
  receipts/unsettled 按 turn 终局性互斥不重复；新测试实跑 PASSED
- 评审实跑：37 passed（5 文件套件）/ 34 passed（contract+mapper+runtime
  view）/ 邻接 86 passed / perf 3 passed / vitest 3 passed / ruff 26=BASE
- 残余（不阻塞）：P2-a drifted 规则含 unknown（mapspec 链恒 requires_replan
  ——文档化保守设计，需产品裁决）；P2-b 大载荷同步哈希（性能卫生）；
  P3-a 跨哈希形状陷阱 / P3-b repr 兜底跨进程（信息项）/ P3-c LEDGER 滞后

## R3（2026-11-30，同一独立 Agent C 终审）— **PASS（可创建 ready PR）**

- 范围：`git diff b9e819c8c..HEAD`（R2 残余处理 28c491f2f + planning）+
  `5c3d95a4f..HEAD` 全量扫视（33 文件，无新增未审改动面）
- 复核：P2-b to_thread 后 verdict/异常矩阵逐项一致（6 场景实跑）；
  P3-a 注释钉住；P3-c 整理；P2-a 产品裁决记录确认（行为零改动）
- 评审实跑：37 passed / 点名测试 PASSED / 本线 17 文件 ruff clean /
  py_compile OK
- R3 要求的 PR 创建前动作：REVIEW.md 回填（本节）✅、PR_BODY 残留风险补
  P2-a ✅、LEDGER 勾选 ✅
- 三轮闭环：R1 needs-fixes → R2 mergeable → R3 **PASS**，无 P0/P1 残留
