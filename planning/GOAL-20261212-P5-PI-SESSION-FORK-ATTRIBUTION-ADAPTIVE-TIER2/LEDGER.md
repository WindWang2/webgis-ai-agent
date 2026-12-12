# LEDGER — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

> goal-loop 纪律：每轮单一改动 → 亲自验证 → 记账；不改共享 `.goal-loop-ledger.md`。

| 轮 | 改动 | 验证结果 | 判定 | 下一步 |
|---|---|---|---|---|
| R0 | worktree（基线 55aff956c 无漂移）+ venv（uv lock 环境）+ build-vendor-pi（缓存命中）+ pi_doctor 基线 + 开局三读（open PR 2416/2417/2418，无 tool_catalog/agent_pi_bridge 冲突）+ 2 只读审计 subagent | pi_doctor 六域 PASS（chaos 15/15; fork_seam 尚无; attributed_ratio 尚无）；pin=v1.8.0-0-g867444aa6 | 通过 | WP1 |
| R1 | WP1 归属链（routing._resolve_switch_session + 三桶计数 + attributed_ratio）+ pi-observability 端点加性键 | 新测试 5/5（流式/非流式/归属链优先级/无法归属+failback 分母/kill-switch 空态）；chaos+observability 既有套件通过 | 通过 | WP2 |
| R2 | WP2 分页全量（pages 游标链 + validate_bundle 游标校验 + truncated 仅显式限制）| 重写测试 12/12（完整/超长零截断/显式限制/空日志/坏行/导入 5 型拒绝/合法/旧包兼容）；portable 既有套件通过 | 通过 | WP3 |
| R3 | WP3/WP4 session_fork.py（fork_session_from_turn + compare_fork_sessions + typed 拒绝）+ checkpoint 接缝扩展（load_continuation_checkpoint_at_turn/_fork_inherited_payload/HOST_FORK_ENTRIES 第 4 入口/inspect turn_id 加性）+ 双端点 + schema | 测试 13/13（fork 9 + compare 4）；restore/entry-point 既有套件 18/18（3→4 入口钉子更新）；修复 _store_put ref 吞没真 bug（Redis 降级哨兵识别） | 通过 | WP5 |
| R4 | WP5 tier2 自适应预算（_tier2_schema_budget_bytes(n_relevant)；env 双回退）| 新测试 6/6；结构门 + audit4 + tool_catalog 41 passed；multi_domain 结构基线显式重锚 36210→39459（其余 case 基线不动） | 通过 | WP6 |
| R5 | WP6 chaos ×3→×11（55 条，分类器词表对齐改写）+ armed 落盘用例（test_continuation_real_provider.py）| precision=1.0 (55/55)；精度测试 10/10（逐类 ≥10 钉）；armed 门 offline 诚实 skip（3 skipped） | 通过 | WP7 |
| R6 | WP7 哨兵复跑 --from v1.8.0 --to main + --to v1.10.0；WP8 doctor（fork_seam + attributed_ratio）+ 文档（矩阵 C20+§4.11 / ADR-0342 / 契约 §21 / 哨兵 §9）| 哨兵 main：四文档零 diff、隔离构建 PASS、契约 23 passed、六步报告落盘；pi_doctor 六域 PASS 显示 fork_seam=supported + provider_switch_attributed_ratio | 通过 | 前端 |
| R7 | 前端：continuation-panel fork 动作 + pi-observability 归属率行 + i18n 两语种 8 键 + vitest 5 新增 | （验证进行中） | 待验 | 全量验收 |
| R8 | 全量验收：auth 42/42；契约+golden 23 passed；lint+typecheck exit 0；ruff All checks passed（修一处 F401）；新增子集两遍 64/64×2；前端全量 vitest 793 文件 7331 绿（含新增 5）；边界 diff 33 文件零越界（index.mjs/workflows/CHANGELOG/lock/yearbook/messages.ts/e2e 均不在列） | 全部通过 | 通过 | 派生文件刷新 |
| R9 | 派生文件刷新（api-docs/scope-matrix/openapi 快照显式闸/field-contract/quality 链/strict manifest/账本 --update/RELEASE_READINESS）→ refresh --check 从 9 项漂移收敛到 1 项 | openapi 第二遍 15 passed（BREAKING=0）；refresh --check 剩 lockfile-freshness（master 既有、P1 PR #2416 根因修复对象；本波 diff 未触 requirements.txt/pyproject/lock —— 不越界代修） | 通过（唯一残余为 P1 占用项） | 独立 review |
| R10 | 独立对抗 review（第 3 只读 subagent）：无 P0、P1×2、P2×12 | P1-1（fork resumed 证据门槛：核验改跑 source 世界状态 + verdict 从 map_verdict 派生）与 P1-2（other 越权真实数据用例）已清偿；P2 随修 3（scan 分型/节序/env 脆性）、follow-up 披露 9；fork 套件 14/14；ruff 复绿 | 通过 | 收尾 |
| R11 | review 修正后复验：新增子集两遍 77/77×2（+portable 套件）；契约/派生面不变 | 两遍全绿；ruff All checks passed | 通过 | rebase + PR |
| R12 | 完结：rebase（origin/master 无前移，up to date）→ auth 42/42 + 关键子集 31/31 复跑 → push → PR #2420 创建（未合并、未等 CI）；最终 pi_doctor 六域 PASS（fork_seam=supported + attributed_ratio 在列） | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2420 | 完成 |
