# PLAN — 2026-12-19 P2 分片残余归零

目标：`docs/quality/SHARD_RED_LIST.md` 12-19 版 16 项有归属残余逐项归零（本波所有权面）；
P1 归属面如实留红归属。工作包顺序执行，每轮单一改动 → 亲自验证 → 记账。

## WP 执行序

- **WP0 环境**：worktree `../wt-20261219-p2` @ `origin/master d8cd41025`；venv（uv, py3.12）
  `pip -r requirements-dev.txt -c requirements.lock`；`frontend && pnpm install --frozen-lockfile`（mapspec jiti）。
- **WP1 基线复核**：16 项按文件去重 12 文件，逐一定向运行，写 BASELINE.md 对账表。
- **WP2 Pi 对话链 7 例**：分诊 → 夹具同步（预期测试过期：D04/D03），断言零改动。
- **WP3 作业丢失清扫**：chaos 注入与生产同 cutoff 口径 + worker-loss 播种真实陈旧心跳 + 新增清扫×心跳竞态用例。
- **WP4 能力误声明棘轮**：核对声明/派生面 → 补算法链（扩既有描述符 tool_candidates，零派生漂移）→ 20→17，上限不动。
- **WP5 工具说明护栏**：角色预算表移出说明、按需发现；契约测试同步；注入态 762→≤640。
- **派生链**：本波漂移（manifest×2 + certifications ×4 账本指纹 + BENCHMARK_MANIFEST + execution-catalog ×3）按 #2477 先例再生（refresh_derived_artifacts.py），账本 --update。
- **WP6 worker 崩溃**：诊断遍（PYTHONMALLOC=debug + faulthandler + core）先行；收尾分片 1 两遍无崩溃为口径；预算内未定 → 如实披露假设排除清单与取证方法。
- **WP7 六分片实测**：`backend_test_shards.py --shard N` + `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE`，分片 1×2 + 分片 2–6 各 1（单分片 60min 帽）；SHARD_RED_LIST.md 重写为当前头部实测版。
- **WP8 回归保护**：本波修改的测试文件各再跑一遍（两遍一致）；debt_ratchet check + 结构性能门；`test_api_auth_required.py` + `test_import_boundaries.py`；ruff check app/ tests/ main.py manage.py。
- **收尾**：独立 review（subagent，只读）→ rebase → push → PR（不合并、不等 CI）。

## 纪律

- 中间过程只跑单文件定向命令（10min 超时）；分片全量只在收尾；不构建前端；`-n 2`；并行度 ≤2。
- 不删除/弱化断言；分诊以契约为准；棘轮与护栏上限不上调；不以重跑掩盖间歇失败。
- 不改 P1 基线文件/requirements.lock/工作流文件/CHANGELOG/.goal-loop-ledger；不改共享 ledger。
- 禁止中途询问人工（全自动）；卡壳升级 3–4 轮换假设、5–7 轮换层级、8+ 质疑前提；迭代上限 45 轮。
