# DEDUP MATRIX — P3（2026-12-19）

与并行波次的所有权边界逐格核对（越界即不合格）。本波实际改动 4 个代码文件，全部在本波独占面内。

| 文件 / 面 | P1 | P2 | P3(本波) | P4 | P5 | P6 | P7 | 判定 |
|---|---|---|---|---|---|---|---|---|
| `app/services/atlas_batch/page_compiler.py` | — | — | **改**（页号字体族） | — | — | — | — | 图集页号实现文件 = 本波唯一所有者 ✓ |
| `app/lib/json_size.py` | — | — | **改**（估计器内联 + 除零防护） | — | — | — | — | 分发路径耗时实现文件 = 本波唯一所有者 ✓ |
| `tests/cartography/atlas_batch/test_page_compiler_and_qa.py` | — | — | **改**（+1 回归用例） | — | — | — | — | 同上 ✓ |
| `frontend/components/map/map-action-handler.test.tsx` | — | — | **改**（2 用例按 D02 契约） | — | — | — | — | `map-action-handler*` = 本波唯一所有者 ✓ |
| 工作流文件 `.github/workflows/*` | 占 | — | 只读（跑法核对） | — | — | — | 占（通知出站） | 未改 ✓（WP6 建议写入 DECISIONS，不落工作流） |
| 派生文件（manifest.generated 等） | 占 | — | — | — | — | — | — | 未改 ✓ |
| `requirements.lock` / 基线文件 / `CHANGELOG.md` | 占 | — | — | — | — | — | — | 未改 ✓ |
| 六分片红灯残余用例（Pi 对话链/作业清扫/能力误声明/工具说明护栏） | — | 占 | 只读（对账跑过） | — | — | — | — | 未改 ✓（WP5 四用例均不在其残余清单，HEAD 已绿） |
| `ci-queue-triage.yml` / 出站策略 / 安全测试 | — | — | — | 占 | — | — | — | 未改 ✓ |
| `python_exec` / 工作台前端 | — | — | — | — | 占 | — | — | 未改 ✓ |
| `model_runtime/**` / `pi_decision_*` / `session_fork.py` / `scripts/pi_*` | — | — | — | — | — | 占 | — | 未改 ✓（WP3-B 泄漏定位只读探针，建议入 DECISIONS） |
| 工作流通知出站文件 | — | — | — | — | — | — | 占 | 未改 ✓ |
| `tests/benchmarks/**` | — | — | 唯一所有者（perf 定向运行） | — | — | — | — | ✓ |
| `tests/unit/gis*/`（WP5 四用例） | — | 部分重叠面 | 只读复核，零改动 | — | — | — | — | 零触碰 ✓ |

**交叉风险点核对**：
- WP3-B 事件循环泄漏的产品面候选（`app/core/database.py`、`app/core/async_runner.py`、pi 存储）均属他人所有权 → 本波只做只读取证与建议（DECISIONS D3），不改代码。
- WP2 的 `publication_export.py`（HTML 组合共享面）为避免越界未触碰，修复收敛在页号注入函数内。
