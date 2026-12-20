# PLAN — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

- **基线**：`origin/master @ fe917e044`（2026-12-19 实测，merge of #2471；任务书写作时为 e0d31b89，已前移 1 个合并——#2470/#2471 World Bank SSRF 修复落库，其文件面 `python_exec/runner.py`、`workflow_runtime/{driver,store}.py`、`jobs/store.py` 等仍按 P3 占用面不碰）。
- **环境**：独立 worktree `../wt-20261218-p2`；venv = `python3.12`（3.12.x，与上波同口径）+ `pip install -r requirements-dev.txt -c requirements.lock`；frontend `pnpm install --frozen-lockfile`（mapspec CLI 的 jiti 运行时需要）。
- **开局三读**：master log 头 = fe917e044（较任务书基线前移，红灯清单成员按 WP1 逐项对账）；`gh pr list --state open` = 0（#2469/#2470 均已合并）；`gh issue list --state open` = 0。
- **命令口径**：单文件定向 `pytest <file> -q --no-cov -p no:cacheprovider`（10 分钟帽）；`-n 2` 追加 `--dist loadfile`；分片 = `python scripts/backend_test_shards.py --shard N` 清单 + `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE "@targets"`，`PYTHONFAULTHANDLER=1`，单分片 60 分钟帽。

## 工作包

### WP1 基线复核
红灯清单 18 项（10 基线同红 + 2 分片时派生物 + 6 分片级未复现）+ 1 次 worker 崩溃，逐项在**当前头部**做单文件定向运行；结果写 BASELINE.md 对账表（仍红 / 已绿 / 用例已改名或删除）。重点：12-17 波六条 + #2462 合并后，P6 PR body 已声明 subagent role budget 用例与 session fork merge 文件定向复绿。

### WP2 十个基线同红测试逐项清偿
对仍红的项：先分诊（测试过期 / 产品回归 / 派生物过期 / 基线需重钉）写 DECISIONS.md，再按契约真相修正。golden 重钉写明契约依据；`migrations/env.py` 按 `app/models/__init__.py` 既有登记方式补齐；术语表 ADR section 矩阵同步。不弱化断言。

### WP3 worker 崩溃根因
现场已取（12-17 shard-1-rerun60.log 89–101 行 + 本波基线轮第二遍）：两度均为 `Current thread: Garbage-collecting`，后者中断帧纯 pytest、落点漂移 → 进程级 GC pass 段错误，注册期只是巧合落点。手段：faulthandler（分片跑均带）+ 分层插桩已排除「析构回调触发注册」；缓解为 opt-in `PYTEST_GC_FREEZE=1`（默认关闭，仅已知崩溃分片验收轮启用）。修复口径 = 分片 1 连续两遍无 worker 崩溃；无法定位则如实披露已排除假设与取证方法。

### WP4 负载与顺序相关 6 项
检索重排 ×3（test_tool_retrieval_v4.py）、地理计算 ×2（test_geocompute_v8_fabric / test_geocompute_v6_chaos）、capability oracle ×1（与 WP3 崩溃同文件）。按泄漏机制清单（dependency_overrides 撤销时序、模块级缓存、环境变量残留、临时目录复用、xdist worker 内存残留）逐组排查加固 fixture，只改测试与夹具；`-n 2` 连续两遍通过。

### WP5 六分片收尾
六个分片各跑一遍（60 分钟帽），记录失败集（junitxml + `-rfE`）。

### WP6 红灯清单重写
`docs/quality/SHARD_RED_LIST.md` 重写为当前头部实测版：每分片失败数与失败集、逐项归属（本波修复 / 环境型 skip / 其他 prompt 所有权），无归属失败项 = 0；未跑完分片如实标注。

### WP7 回归保护
本波修改的测试文件各再跑一遍，两遍一致。

### WP8 棘轮复核
`python scripts/debt_ratchet.py check` 与 `pytest tests/quality/test_structural_perf_gates.py -q` 各一次；基线只减不增，能收敛就地收敛。

## 纪律
- 构建节流：中间过程只跑单文件定向；分片全量只在收尾各 1 遍；不构建前端；并行度 ≤2；同一代码状态不重复跑同一命令。
- goal-loop：每轮单一改动 → 亲自验证 → LEDGER.md 记账；不改共享 `.goal-loop-ledger.md`；关键验证跑两遍。
- 卡壳升级：3–4 轮换假设、5–7 轮换层级、8+ 轮质疑前提；上限 45 轮。
