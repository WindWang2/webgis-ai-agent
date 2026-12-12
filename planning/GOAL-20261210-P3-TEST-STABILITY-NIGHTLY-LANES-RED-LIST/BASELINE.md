# BASELINE — GOAL-20261210-P3 测试稳定性与 nightly 车道

基线：`origin/master @ ec60e6d24`（2026-12-12 提交前 fetch 实测；执行期间 master 两次前移：任务书快照 `19c9039c5` → 开局 `6c8d87af5`（#2408/#2409）→ 提交前 `ec60e6d24`（#2410–#2413：P1 鉴权/门禁、P4 atlas v5/workflow v5、P5 可观测、本地制图）。首轮验证在 `6c8d87af5` 树上完成；**最终 rebase 到 `ec60e6d24`（零冲突）后按新分片 4 清单（490 模块）重新终验**，文档与证据以 rebase 后为准。
Worktree：`../wt-20261210-p3`，分支 `zcode/p3-test-stability-nightly-lanes-red-list-20261210-19c9039c`。

## 前移核对（任务书已核对事实 vs 新 master）

任务书事实基线为 `19c9039c5`；fetch 后 origin/master = `6c8d87af5`（#2408/#2409 合并点 + ft_us 词表补丁）。增量改动 20 文件，与本目标作业面的交集：

1. `.github/workflows/quality-e2e.yml`（+36）：**journey-real-gate 已上游落地**——docker 探测 + `not_run` 摘要 + gate 输出控制 journey-real 的 if；主 mock 套件加 `--workers=2` 固定并发。WP6 剩余验证 = YAML 可解析 + 契约逐条核对，不重复实现。
2. `frontend/e2e/journeys/j3-template-apply.journey.ts`（+7）：模板旅程定位修复（他线工作，不冲突）。
3. 其余为 app 产品面与 unit 测试（local_yearbook / terrain / intent 等），不在本目标所有权面，已核对不冲突。

其余任务书事实（分片 4 翻转组、flaky 10 例、红灯清单账目）逐条与 `docs/quality/SHARD_RED_LIST.md`、`planning/GOAL-20261209-P2-SHARD-CONVERGENCE-A/PR_BODY.md:70-79` 对齐，无漂移。

## 开局三读（2026-12-12 实测）

1. **最新 master**：`6c8d87af5`（见上）。
2. **open PR / issues**：PR #2410（fix/local-cartography-routing，他线在途）开放；issues 0。
3. **相关文档**：`docs/quality/SHARD_RED_LIST.md` 全文（账目基线 c8b93d7b4）；`GOAL-20261209-P2` 的 PR_BODY（分片 4 两遍翻转证据 :77）与 DECISIONS（D1–D11）；`scripts/backend_test_shards.py`（round-robin 六分片、native discovery）；`pytest.ini`（asyncio function loop scope、timeout=180 thread、markers）；`quality-e2e.yml` 全文；`GOAL-20261207-P3` BASELINE（real 修复单 + 取证纠错 + j30/j7 已根治记录）；`frontend/e2e/README.md`（车道契约、real 模式边界）。

## 环境实测

- **docker：不可用**（`docker info` 失败、无 docker/podman 二进制、socket 不存在）→ WP4 按任务书授权回退：**修复单逐项证据 + mock 同路径通过 + 如实披露 not_run**。
- venv：worktree 内 `uv venv -p 3.12` + `requirements-dev.txt -c requirements.lock`（uv 装机成功）；frontend `pnpm install --frozen-lockfile` 成功。
- 机器：16 核 / 62GB（可用 ~47GB）；并行度按任务书 ≤2（pytest `-n 2`、Playwright `--workers=1`）。
- `/tmp` 为 tmpfs 32G：pytest basetemp 默认落 tmpfs（P2 实测 tmpfs 失败面更小，本地口径已对齐）。
- j30/j7 现状：12-07 P3 的根治提交 `c82396bba`（j30 裸键根治 + j7 两态断言 + j61 worker 隔离）**已在 master**——WP5 主体为 full 车道本地验证 + 缺键核查为 0。

## 改动前读数（验收对照基线）

- 分片 4 基线（当前 master，CI 命令本地 `-n 2` 口径）：pass 1 运行中（结果回填 LEDGER）。
- 分片 4 清单：488 模块（`scripts/backend_test_shards.py --shard 4`）。
- nightly 车道：real gate 上游已有；「Journeys full (mock)」「Journeys real」自 12-05 红/run 48333571386 cancelled。
- WP3 用例清单：pi_issue2210×4、workflow_run_transactions、runtime_chaos_plan_mode、template_versions_v9、georeferencing_render_pub、round2 A4、pi_surface_metrics、test_quality_engine_api SQLite fixture。
- ADR 编号：本目标不新增 ADR（任务书明示；P4 用 0338、P5 用 0339）。
