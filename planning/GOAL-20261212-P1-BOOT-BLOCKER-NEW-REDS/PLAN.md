# PLAN ｜ GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS

九个工作包顺序执行，goal-loop 纪律（每轮：账本 → 差距 → 单一改动 → 亲自验证 → 记账）。

| WP | 内容 | 实际执行 | 状态 |
|---|---|---|---|
| WP1 | P0 迁移修复：0118 `is_latest = 1` → `true`；12 月迁移 Boolean 整数字面量全量审计（subagent A）；SQLite 全链 upgrade/downgrade/upgrade + heads==1 + 迁移测试 | 修复 + 审计（唯一 bug + 1 处低风险隐患记录不动）；SQLite 三步全过；32 tests passed | ✅（PostGIS 实测 not_run 如实披露） |
| WP2 | Ruff F601 重复键 | 基线内已被 `fa0a010c4` 预修；`ruff check` 退出码 0；yearbook 9 passed | ✅ 验证口径 |
| WP3 | 前端 TS2339 | 基线内已被 `3dd71c98d` 预修；typecheck/lint/vitest（45 tests）全 0 | ✅ 验证口径 |
| WP4 | Schemathesis fuzz 分片 | 根因＝schemathesis 4.35.3 ASGI transport 硬编码 10s 读超时 vs `/openapi.json` 冷生成（863 paths）跨线；修测试面（预热 `app.openapi()` + `timeout=60`），allowlist 未动；本地 6 passed | ✅ |
| WP5 | 性能回归 60 节点 + Event loop | 根因＝单发冷计时在共享 runner 的离群尖峰（被测路径绿→红零改动，本地暖态 1–2ms）；三个 60 节点测试改预热+GC+median-of-5（天花板不变）；aiosqlite 夹具加 NullPool 消除跨 loop 线程泄漏；性能门全量 131 passed | ✅ |
| WP6 | Lockfile 新鲜度根因 | 根因＝上游 PyPI 发版时间耦合（lock 定格后 fastapi 0.168.0 上线，重编译解析漂移 1 行）；`--lock` 刷新 + CI 等价复核 0；diff 仅 fastapi 一行 | ✅ |
| WP7 | 派生文件 --check | quality manifest / RELEASE_READINESS 级联按工具设计收敛到不动点；`--check` 全 fresh 退出码 0 | ✅ |
| WP8 | Mypy / Debt 棘轮 | mypy（CI 钉版 venv）0 / 41 files；debt ratchet：5 条逐文件下调 + pct 下调 + dict_str_any 按 D3 先例披露式唯一上调 9484→9530 | ✅ |
| WP9 | CHANGELOG 0.1.12 + 台账 | 8 条（=范围命令输出 8，#2408/#2409 重复收录披露）；台账 +4 行（12-10 P2–P5 无记录目录） | ✅ |

收尾：第二遍验证（性能门全量/迁移测试/Schemathesis）→ 边界审计 → 独立 review → rebase → push → PR（不合并）。
