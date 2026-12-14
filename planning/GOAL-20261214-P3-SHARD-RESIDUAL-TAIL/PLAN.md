# PLAN — GOAL-20261214-P3-SHARD-RESIDUAL-TAIL

方向：把六分片残余红灯按域清零。七个工作包顺序执行；每包「定位 → 单一改动 → 单文件定向验证 → 记账」。

## WP1 已修项定向复核
后台顺序跑 10 个测试文件（CI marker 口径，单文件一次），结果记 LEDGER；仍红的转 WP2–WP6。

## WP2 制图字形（不改断言）
- test_t33：缺失字形的 advance 宽度改为借用回退字体的真实 advance，不用 0.6em 估值。
- test_t08：字重不可用时显式上报（'normal' ≠ 'bold'，缺显式回退声明）。
- 验证：`pytest tests/cartography/test_g34_apply_chain.py tests/cartography/test_g34_print_layout_authoring.py -q` ×2。

## WP3 temporal_media 与几何性能
- codec probe：补 `deployment_enabled` 键或修读取方（以断言口径为准）。
- ring self-intersection 批处理性能：定位 12-12 波后的退化；若为负载噪声 → 断言改比值并附 3 次实测（任务书明示许可）；否则修实现。
- 验证：两个测试文件单文件 ×2。

## WP4 文档与质量
- PR_BODY.md:69 的 file 协议三斜杠绝对链接字面 → 仓库相对路径/转述（行内不复写该字面，避免触发本门禁）。
- 悬空引用第 6 条定位并修正；preflight 待 P1 合入复核，未合入则如实记录。

## WP5 年鉴债务（运行时行为不变）
- 8 函数补注解；batch.py:156 静默 except → 记日志后重抛或显式返回；
- 48 处 dict[str, Any] → 类型化结构（TypedDict/dataclass，按既有风格选）。
- 验证：`python scripts/debt_ratchet.py check` 三文件条目消失；`pytest tests/unit/local_cartography tests/unit/test_local_stats_data.py -q`。

## WP6 桥接内存测试（只动测试文件）
夹具 / GC 触发时机 / 阈值口径；阈值改动附 3 次实测；不碰 app/agent_pi_bridge.py、app/services/chat/session_cancellation.py。
验证：`pytest tests/unit/test_pi_bridge_leak.py -q` ×3。

## WP7 红灯清单重写
取最近完整 pipeline run 的六分片 FAILED 行 + 本目标定向运行结果，逐项标注归属；无归属失败项 = 0。

## 纪律
- 不新增 ADR/迁移/端点；不碰 P1/P2/P4/P5 占用文件；棘轮只降；阈值改动附实测。
- 完整构建 0 次、全量测试 0 次、不在本地跑六分片；单命令 ≤10min；同一代码状态不重复同一条命令。
- 每包完成即 LEDGER 记账；全部完成后独立 review（只读 subagent）→ 修 P0/P1 → rebase → push → PR（不合并）。
