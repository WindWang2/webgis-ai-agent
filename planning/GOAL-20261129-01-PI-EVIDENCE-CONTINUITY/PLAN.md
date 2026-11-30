# PLAN — GOAL-20261129-01

> 执行顺序 discover → failing/acceptance tests → vertical slice → implement →
> targeted tests → commit → review → next WP。每 WP 至少：一条真实用户行为、
> 一条失败/权限路径、一个可重复测试。

## WP1｜真实 Pi 能力矩阵与宿主差分（依赖：worktree 基线）
- 交叉实证最新 stable（`gh api releases/latest` + `git ls-remote --tags`）；tag→SHA 对账
- 若新 stable 存在：按 runbook §1 评估；无收益或证据不全 → **pin 保持 v1.7.0**，独立记录裁决
- v1.7.0 缓存改动：只在真实 provider 有 usage 字段证据时消费；无字段 → unknown
- 验收：真实 vendor doctor + `test_pi_vendor_contract.py` + schema golden 在本 worktree 复跑绿；能力矩阵裁决入 DECISIONS.md
- 预算：约 3000 万（含基线/设计）

## WP2｜可验证的续作检查点（依赖：Agent A 现状清单）
- 在 turn journal / durable context / mission 权威之上建**版本化续作投影**（continuation checkpoint）：
  settled turn 目标、未完步骤+原因、最近成功 MapSpec revision、关键数据 ref/版本/hash、
  工具结果 receipt、用户锁/决定、job id、预算范围
- 不持久化完整 prompt/思维文本/凭据；确定性排序、大小上限、内容指纹、版本兼容、合法 lease
- 验收：failing-test 先行（checkpoint schema/版本/fingerprint/上限）；"继续刚才的分析"可 inspect 任务位置与候选下一步；歧义 → 有限选项或 typed blocked；不自动执行副作用操作

## WP3｜压缩前后证据保持与 token 可见性（依赖：WP2 投影 + vendor compaction 事件实证）
- 语义分层 projection：不变规则/授权、目标约束、用户 pin、已提交结果、失效项、下一步候选
- vendor compaction hook（真实事件面）与 host context assembly 结合；紧窗保关键小摘要；长数据用 ref
- 预算报告：provider 窗口、工具激活 schema、output reserve、CJK 估算 vs 实际 usage 分列
- 验收：多轮任务在不同窗口/压缩/模型切换下证据不丢；截断给 missing/truncated receipt；同任务跨窗口对照测试

## WP4｜安全续作与地理世界状态再验证（依赖：WP2）
- 续作前再校验：组织/会话/项目、ref 版本、map revision、job 终态、许可、能力版本、用户 pin
- 词表：unchanged / rebind_required / stale / revoked / unknown；CAS/权限 gate 在执行前
- 崩溃后续作 = 新 turn 语义续作，不声称恢复在飞 turn；流重放只读；延迟回调不越权
- 验收：每类失效状态一条测试；写操作 CAS gate；用户改图层/模型后不重复已完成写操作

## WP5｜可操作的续作界面与 native tools（依赖：WP2-WP4 投影）
- 经现有 runtime/turn receipt + 聊天状态 UI 呈现：已完成／待执行／需重新验证／无法恢复 + 来源/检查点
- inspect/continue/revalidate 能力：优先扩展已有工具；新建则最小 additive descriptor（native/deferred 声明）
- UI 与 Pi 同服务；取消/重试/重规划/切 session 不自动提交地图；可访问性 + 双语 i18n；开发者诊断不暴露原始 stderr/prompt/租户数据
- 验收：UI 旅程测试（真实后端）；权限路径测试；i18n 键双语齐全

## WP6｜真实长任务、对抗与性能（依赖：WP2-WP5）
- 旅程 A（全真链路）：成都小学分布 → 区县统计 → 用户锁图例 → 加人口分母 → context 压力/重启 →
  "继续刚才的密度图" → 未失效结果只读复用、失效项重新验证、完成制图显示图层与图例
- 旅程 B：deferred 工具经 discovery 激活执行；中途换模型/worker；断 SSE 后 replay 不重复写
- 旅程 C（对抗）：跨租户同名 ref、过期 token、锁丢失、数据删除、compaction 故障、模型认证失败 → fail closed
- 基准：≥3 种 context 规模；组装 token/时间、首事件延迟、恢复耗时、RSS、重复写/丢失约束计数；先测后设阈值
- 验收：脚本化对话 + 实际 tool receipts 断言；模型文字不通过测试

## Review（依赖：全部 WP）
- C 独立终审（不参与实现）：R1→fix→R2→fix→R3；P0/P1/P2 必须关闭复测；P3 修复或说明接受理由
- PR：`feat(pi-gis): Pi 原生 GIS 长任务上下文连续性与可验证续作 Harness (GOAL-20261129-01)`
