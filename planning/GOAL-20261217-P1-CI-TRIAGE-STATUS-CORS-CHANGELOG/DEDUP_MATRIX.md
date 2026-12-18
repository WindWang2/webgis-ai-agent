# DEDUP MATRIX — GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG

并行波次占用面（P2–P6）vs 本波改动文件逐项比对（`git status` 实测）：

| 本波文件 | 性质 | 并行占用方 | 冲突 | 说明 |
|---|---|---|---|---|
| `scripts/ci_queue_triage.py` | 新增 | 无 | 无 | 分诊以脚本形式交付（边界：不新增 workflow 文件，工作流治理契约不触） |
| `tests/test_ci_queue_triage.py` | 新增 | 无 | 无 | |
| `docs/quality/MASTER_CI_STATUS.md` | 新增 | 无 | 无 | 任务书指定新文件 |
| `docs/quality/README.md` | 追加「CI 队列分诊」节 | P2 占 `SHARD_RED_LIST.md` 与 harness/六分片测试，**不含本文件** | 无 | 纯追加节，不改既有行 |
| `app/main.py` | 仅 CORS 配置段（L1258 expose_headers 一处 + 注释） | P3 python_exec / P4 地图桥接 / P5 评估 / P6 Pi 均不占 main.py CORS 段 | 无 | 中间件注册顺序、`_CORS_ALLOW_CREDENTIALS`、威胁模型注释零改动 |
| `tests/test_main.py` | `TestMiddleware` 追加 1 测试 | 无 | 无 | |
| `CHANGELOG.md` | 顶部插入 0.1.16 节 | 无 | 无 | 0.1.15 及更早节零改动 |
| `.goal-loop-ledger.md` | 文末追加补账节 | 无（本波是共享总账唯一所有者） | 无 | diff 纯追加 |
| `requirements.lock` | `--lock` 重编译（派生文件） | 无 | 无 | 累计 19 项 patch/minor 版本前移 + 2 处 via 重挂；requirements.txt/requirements-dev.txt 零改动 |
| `docs/integration/frontend-behavior.json`、`RELEASE_READINESS.json/.md`、`docs/quality/generated-artifacts.json` | 派生文件按工具命令刷新 | 无 | 无 | refresh 工具面，非手改 |
| `planning/GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG/*` | 新增明细目录 | 无 | 无 | |

P2–P6 占用面核对：P2（六分片残余测试、harness、`SHARD_RED_LIST.md`）、P3（python_exec 接口与前端）、P4（`pi_turn_closing*`、`pi_post_dispatch`、`gis_harness/tool_map_product.py`、地图桥接与前端地图组件）、P5（`app/evaluation/**`、评估面板）、P6（`model_runtime/tool_catalog.py`、`session_fork.py`、`scripts/pi_doctor.py`）——与本波文件集零交集；唯一的域交叉是 master 基线 ruff 红灯所在文件属 P3 占用域，本波按边界让步不碰（DEC-7）。

本波**不新增** ADR、不新增 workflow 文件、不改 P2–P6 任何占用文件（验收项 `git diff --name-only origin/master...HEAD` 核对）。
