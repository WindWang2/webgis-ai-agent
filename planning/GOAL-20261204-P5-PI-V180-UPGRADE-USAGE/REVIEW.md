# REVIEW — GOAL-20261204-P5-PI-V180-UPGRADE-USAGE

- Reviewer：独立只读 subagent（Explore，独立上下文，与实现者隔离；1.51M tokens / 45 tool calls）
- 范围：`git diff origin/master...HEAD`（2 commits / 27 files / +1945−28，含 gitlink）全量 + 新增文件；对抗面：用量记账正确性 / 并发一致性 / 构建脚本 set -e 语义 / 哨兵播种 / 扩展接线 / 测试质量 / 文档-实现一致性 / 文件所有权边界
- **结论：ACCEPT-AFTER-FIXES**（边界核查 PASS：P0×0，禁改文件零命中；index.mjs +4 ≤5 行 ✓；gitlink mode 160000 ✓）
- 计数：P0 ×0 / P1 ×1 / P2 ×3 / P3 ×9

## 逐条清偿

| # | 发现（一句话） | 处置 | 验证 |
|---|---|---|---|
| P1-1 | 非流式 drain 不经 `map_event_to_sse` → mapper 观测面的台账入账在非流式 turn 永不发生；DECISIONS D5 断言为假 | **已修**：台账入账收口到 `continuation_checkpoint.observe_usage_event` 单缝（bridge streaming/非流式两挂点共用）；mapper handler 保留 SSE 抑制 + 有界日志/诊断；D5/ADR-0326/§16/bridge 注释同步改写 | 新增断言：`observe_usage_event` 后 `ledger.snapshot().available=True`；ledger+checkpoint+mapper 套件 **63 passed ×2 遍** |
| P2-2 | 检查点 usage 消费无 entry-id 幂等 —— evidence ring 重放会漂移 sequence/checkpoint_id/fingerprint | **已修**：`observe_usage_event` 刷新前比对档内 `usage.entry_id`，同 id 跳过刷新 | 新增断言：同 id 重放后 sequence 仅 settle 时 +1；套件同上 |
| P2-3 | 「断网+缓存命中 = 零联网」表述过强：lockfile 过期守卫的 `npm ci` 在 cache-hit 路径仍可能联网 | **已修（表述精确化）**：脚本日志改 `model-data segment offline — npm ci may still have fetched if the install tree was stale`；ADR-0326 §2 / SENTINEL §4.1 / PR_BODY 同步限定「零联网指 model-data 段」 | 文档核对（行为不变） |
| P2-4 | `_seed_model_data_cache` 的 `copytree` 无包护，异常会炸哨兵 run | **已修**：try/except → 返回 `cache seed failed (<Exc>); fallback to online path` note（诚实降级） | ruff；哨兵下次运行走该路径验证（本轮 seed 成功路径已实证） |
| P3-5 | cost_total float 精度 / token 字段接受数值字符串的不对称 | 接受（vendor 侧 cost 为小数、id 为字符串；>2^53 token 计数非现实输入；后续如需统一再收口） | — |
| P3-6 | ledger `_seen` 环淘汰后重放同 id 会重复累计 totals | 接受（有界环固有代价；重放窗口需 >512 条带外条目；checkpoint 为持久权威）；docstring 已载明环形 ≤512 | — |
| P3-7 | last_usage 实际出口 5 种 vs §16「三态」 | **已修**：§16 改「出口共五种（诚实枚举）」并列全 | 文档核对 |
| P3-8 | mapper handler 与 observe_usage_event 双解析同一事件 | 接受（纯函数解析，成本可忽略；P1-1 重构后仅 streaming 路径余一次冗余） | — |
| P3-9 | vendor 瞬态拒绝被 usageKey 记忆为终态 | **已修（注释）**：usage_recorder.mjs 注明有意取舍（防重放双计优先于同 key 重试，重试应换新 usageKey） | node 直驱测试仍 6/6 内通过 |
| P3-10 | `stat -c %Y` GNU 专属（BSD 回退 0 → 守卫静默失效）；联网刷新路径无行为测试 | 接受（CI/target 均为 Linux；联网路径已由真实构建三情形中的「联网」情形覆盖），macOS 兼容记 follow-up | — |
| P3-11 | 测试注释「真能力探测路径」不实 | **已修**：注释改为「事实来自检查点 usage 块，与能力态补丁无关」 | — |
| P3-12 | planning 文件未提交 | **已修**：本 final commit 一并提交 | git status |
| P3-13 | 空会话键共享桶 | 接受（现网 turn_sid 恒非空；防御性 nit，记 follow-up） | — |

## Not covered（review 自述）

- 哨兵/doctor/旅程的运行时复跑由实现者完成并留档（23 passed ×3、旅程 ×2、doctor 17/17 —— review 核对了落盘报告与 collect-only 一致性）；上游 2314 文件的 C33–C35 逐项独立复核依赖哨兵报告（review 抽样验证 appendUsage/types.ts/session-manager 关键事实属实，含 v1.7.0 cache_warm 活数据断言）；`PI_VENDOR_DIR` 真实 override 环境实跑留待哨兵常规车道。
