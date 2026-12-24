# DEDUP_MATRIX — 本波触碰面 vs 同波占用面（2026-12-22/23）

本波实际触碰文件（git status 实测）：

| 文件 | 归属判定 | 与 P1/P3/P4/P5 无交叠依据 |
|---|---|---|
| `frontend/components/shared/confirm-action.tsx` | 本波（WP7 产品非行为性 DOM 信号） | P3=storymap 面、P4=notification 面、P5=pi 面；shared primitive 无主 |
| `frontend/e2e/journeys/j24-g44-field-contracts.journey.ts` | 本波（旅程清偿） | 非 j96、非 registry |
| `frontend/e2e/journeys/j61-map-comparison.journey.ts` | 本波 | 同上 |
| `frontend/e2e/journeys/j70-workflow-resume-calendar-export.journey.ts` | 本波 | 同上 |
| `frontend/test/quality/no-fixed-sleep-budget.json` | 本波（棘轮基线降 0） | 无主 |
| `frontend/test/quality/no-fixed-sleep-budget.test.ts` | 本波（扩展单测棘轮） | 无主 |
| `frontend/test/quality/unit-fixed-delay-budget.json` | 本波新增（单测基线） | 无主 |
| `tests/benchmarks/test_lakehouse_v6.py` | 本波（过期断言修复） | pytest 测试文件，非各波产品面 |
| `tests/data/test_lifecycle_policy_v9.py` | 本波（隔离缺陷修复） | 同上 |
| `tests/perf/test_harness_v6_perf_contracts.py` | 本波（过期断言修复） | 同上 |
| `docs/quality/README.md`「旅程车道」节（L191-201 小节） | 本波唯一所有者 | 只动「当前已知未运行项与边界」；「CI 队列分诊」之前各节未触碰 |
| `planning/GOAL-20261222-P2-*/**` | 本波 planning 面 | 专属目录 |
| docs/assets/adr-*.png（运行副作用） | **提交前恢复**，不入 diff | j62 设计性重截图，字节噪声 |

**不触碰红线核对**：
- `frontend/package.json` / `pnpm-lock.yaml` / `eslint.config.mjs` / `playwright.config.ts`：未改（依赖零新增）。
- `scripts/quality_runner.py`：未改（backend 条目与运行器核心零触碰；其他车道条目本波也无需求改动）。
- `frontend/e2e/helpers/registry.ts` / j96：未改。
- P3 storymap 面、P4 notification 面（含迁移 0129）、P5 pi/model_runtime 面：未改。
- `.github/workflows/**`、`requirements.txt`、`requirements.lock`、`CHANGELOG.md`、共享 `.goal-loop-ledger.md`：未改。
- 性能预算线/超时阈值/golden 判定口径/retries=0：未改。

**同波合并模拟**：收尾时对恰两个已开放同波分支执行 `simulate_merge.py --branches 本分支,origin/<B>`；判定 BLOCKED 则换插入位置/文件名消除。
