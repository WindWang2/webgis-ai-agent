# PLAN — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> 目标：在基线 `55aff956c`（origin/master，含 #2414/#2415）上对六个后端分片做终验
> （每分片 CI 命令本地两遍 + 逆序一遍），逐例分诊清零残余，重写
> `docs/quality/SHARD_RED_LIST.md` 为「六分片残余 0」，提交 PR 不合并。

## 执行序列

1. **WP1 基线实测**（进行中，后台驱动 `/tmp/p2zero/run-baseline.sh`）：
   - 清单：`python scripts/backend_test_shards.py --shard N --output targets`；
     分片 1 = 491 模块，分片 2–6 = 490 模块（#2415 增测后清单漂移）。
   - 命令：`pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread
     -m "not perf and not cartography and not real_services" -q -rfE --junitxml=… @targets`。
   - 串行 12 趟；junitxml + `-rfE` 逐案比对两遍失败集 → BASELINE.md。
2. **分诊与修复**（WP2–WP7）：以基线表为准，逐例五分类（测试过期 / 产品回归 /
   环境假设 / 基线需重钉 / 派生物 staleness）；派生物按 `scripts/refresh_derived_artifacts.py`
   再生成；harness 泄漏按 P3 D6/D7 机制排查加固。
3. **终验**（每分片两遍正向 + 一遍逆序 + `check_shard_order_independence.py --compare-only`）。
4. **WP8 红灯清单重写** + 验收清单逐条执行 + 独立 review + PR。

## 所有权边界（越界即不合格）

- P1：`migrations/versions/0118_*`、`app/services/local_yearbook.py:887`、
  `frontend/lib/map-kit/renderer.test.ts`、`tests/unit/api_contract/test_schemathesis.py`、
  `tests/benchmarks/test_planner_runtime_perf.py`、`requirements.lock`、Mypy / Debt Ratchet
  棘轮基线、`CHANGELOG.md`、`.goal-loop-ledger.md`。
- P3：年鉴 / 本地制图新功能；P4：atlas / workflow 新功能；P5：Pi 新功能
  （`app/tools/**` lexicon 域仅测试隔离或已协调最小修复）。
- 本波独占：六个分片残余失败测试及其产品修复面、测试 harness 与共享 fixture、
  `docs/quality/SHARD_RED_LIST.md`。不新增 ADR。

## 已知预分诊（待基线实测确认）

- `tests/test_import_boundaries.py::test_real_tree_has_no_boundary_violations`：
  P5 `portable_session.py:417` 函数级惰性 import `app.api.routes.session_model_views`
  触发 ADR-0216 h01 零容忍门（该门契约为「含函数级懒导入」零容忍，与 data_plane
  扫描器口径不同，不可复用 D3 精度收窄论证）。候选处置：门自带 `# h01:allow` 逃生口
  （契约要求 PR 说明 + 同步逃生口计数测试）——单行注释、零行为，PR body 向 P5 点名
  可 revert；不弱化负向 fixture。
