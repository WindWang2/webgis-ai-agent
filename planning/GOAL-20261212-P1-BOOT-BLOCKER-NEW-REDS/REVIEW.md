# REVIEW ｜ GOAL-20261212-P1-BOOT-BLOCKER-NEW-REDS

## 自检（实现者，全部实测）

- 门禁第二遍：ruff 0×2、mypy 0×2（CI 钉版 venv，41 files）、debt_ratchet 0×2、lockfile CI 等价 0×2、`refresh_derived_artifacts.py --check` 全 fresh ×3、迁移测试 32×2、Schemathesis 6×2、修改 benchmark 子集 35 passed（干净单跑）。
- 性能门等价命令（18 文件全量）第一遍 131 passed + `Event loop is closed` 零命中；第二遍 129 passed + 2 个未修改文件（test_perf_harness / test_transport_perf）负载型偶发（与另一 pytest 进程并行时引入），单独复跑 2 passed 判非回归。
- 边界：`git diff --name-only origin/master` 15 个修改文件全部在任务书所有权清单或已披露的最小接触面内；P2/P3/P4/P5 占用面零触碰（`local_yearbook.py` 零改动）。
- `git diff --check origin/master...HEAD` 通过。
- Oracle 机械对账：`range_merges=8 = changelog_entries=8`；`ledger_added=4+1（本波完结行）`；无记录 GOAL 目录 0。

## 独立对抗 review（subagent，只读，86 次工具调用实测）

**结论：无未处理 P0/P1。** 11 项审查点逐一实测验证通过：

1. 迁移 0118：`true` 双方言合法（venv SQLite 3.53.1 实测支持关键字）；docstring 同步；downgrade 不受影响；`version = 1` 落 Integer 列正确；全树唯一布尔 UPDATE 字面量；附带 `tests/unit/test_review_migration_cutover.py` 10 passed（SQLite 链升至 0118 head）。
2. Schemathesis：timeout 透传链在已装 4.35.3 源码逐环确认（`from_asgi(**kwargs)` → `setdefault` 不覆盖显式 60 → `_ASGIAdapter` → `anyio.fail_after(60)`）；FastAPI 0.168.0 `openapi()` 缓存守卫确认（冷 3.75s / 命中 0.29ms；863 paths / 996 schemas 与注释逐字一致）；timeout 只作用 schema 拉取 → 非门禁弱化、非 allowlist 扩张；引用 CI run 经 gh 核实。
3. planner perf：新旧断言逐字比对——天花板 200/400/400 不变、行为断言含报错文案逐字节保留；`build_plan_graph` 不突变输入（幂等）确认；本地 10 passed。
4. NullPool：`async_runner.py:47-77` 纪律属实；同文件另 3 个 sync `create_engine`（无跨 loop 线程）正确地未动——无遗漏；断言均为行为量；本地 10 passed。
5. lock：diff 仅 fastapi 一行；`fastapi>=0.140.0` 容纳 0.168.0；复现 CI freshness 命令实测 diff 为空（真实重编译产物）。
6. debt ratchet：check 0；5 条下调逐一与 measure 对账为真；**dict_str_any 双点探针实证**（git archive 抽 app/ 后 measure）：`8f60eeeae`=9484、`55aff956c`=9530，+46 全部来自已合并历史；12 文件归因算术和恰为 46；D3 先例核实；god_modules 未动（19/19）。
7. CHANGELOG 0.1.12：恰 8 合并 = 8 条目一一对应；PR 标题逐字核对（两处非逐字已在 P3 清偿）。
8. 台账：纯追加 0 删除，+5 行映射全对，无目录缺记录。
9. 派生文件：四门禁本地全绿；RELEASE_READINESS pass→fail 根因逐环核实（脚本全历史 0 提交）且已披露；quality-manifest 新增 test 条目对应已合入的 P2 测试文件，机械补账。
10. 边界：分支 diff 仅 15 个 review 范围文件 + planning 目录；四波占用面零触碰。
11. `git diff --check` exit 0。

**P2/P3 建议（非阻塞）与清偿**：

- P3 CHANGELOG #2411/#2415 条目非标题逐字 → **已清偿**（两条改为标题逐字引用）。
- P3 0118 docstring「无数据回填」低估实际回填面 → **已清偿**（改为如实列举全部回填列）。
- P3 `.venv*` 不被 `.gitignore` 覆盖（`.venv-mypy` 误入风险）→ 本波已物理删除，`.gitignore` 模式建议留后续基础设施波（本波所有权未覆盖 `.gitignore`）。
- P3 median-of-5 样本量小于 median-of-50 范式 → 接受（中位数抗 2 个离群、天花板语义未变；再遇离群可上调样本数）。
- P2 观察：integration_preflight fail（ADR-0339 dangling 引用）→ 已有归属披露（P5 面），修复后需再生成快照翻回。
