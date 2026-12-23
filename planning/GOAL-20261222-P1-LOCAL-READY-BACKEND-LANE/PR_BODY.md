# PR: feat(GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE): 主干首次本地发布就绪度判定——backend 车道分片模式 + 六分片全量实测与失败归因清偿 + runner 报告本地判定 + 红灯清单重写

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE`（12-22 波 P1：主干首次本地发布就绪度判定）；无 issue 依赖。
- Baseline：`origin/master @ 5b4e8b45b6aa0af691489960a773ca5c00026180`（执行开始时实测一致、无漂移；收尾已执行 `git fetch origin && git rebase origin/master`）。
- Dedup：同 baseline 开放 PR 为 P2 #2502 / P3 #2501 / P4 #2504 / P5 #2503，另有 7 个 dependabot 依赖更新（#2492–#2498，本 PR 零依赖文件改动）；与 GOAL-20261219-P2 六分片实测（旧基线 `d8cd41025`）复用方法而非结果；GOAL-20261220-P2 的 `--runner-report` 判定入口在本 PR 首次供真实本地证据。同波 P2–P5 占用面只标注归属、零改动（见「Out of Scope」）。
- **未使用 CI，验收全部来自本地命令**（本波硬规则：不读 CI 结果、不查 PR checks/statusCheckRollup、不做队列分诊、不等远端检查、不修改 `.github/workflows/**`、不合并 PR）。

## 根因与证据（Problem Evidence）

1. 主干 #2499/#2500 合并后从未在本地跑过全量后端套件；发布就绪度所有车道 `not-run`，入库快照按设计恒 `NOT-READY`（`scripts/gen_release_readiness.py` L52-54 要求 `quick` 与 `backend` 均有 `pass` 证据）。
2. `scripts/quality_runner.py` backend 车道原为串行 pytest（无 xdist）+ `--timeout=120`，与仓库分片口径（`pytest -n 2 --dist loadfile --timeout=180`）不一致；头注把报告目录写成 `quality-v1` 而代码写 `quality-v2`；`docs/quality/README.md` L25 同样残留 `quality-v1`。
3. `docs/quality/SHARD_RED_LIST.md` 仍以 12-19 波基线 `d8cd41025` 为准，对当前 `5b4e8b45b` 已过期。
4. `combine_backend_coverage.py` 的 `record`/`combine` 只有 CI 消费路径；`validate_shards` 要求 artifacts 目录恰含 `backend-coverage-<N>` 集合（多一个清单文件就判 `unexpected`），本地 runner 无封装。

## 改动清单（Architecture & Files）

- **`scripts/quality_runner.py`**（核心行为面）：
  - backend 车道新增 opt-in 六分片模式：`--backend-sharded`（⇄ `QUALITY_BACKEND_SHARDED=1`），默认关闭、原串行车道行为不变；每片严格按 `pytest -n 2 --dist loadfile --cov=app --cov-report=xml --junitxml=<每片> --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services"` 执行，单片帽 90 分钟；清单放 `REPORT_DIR` 根目录（不污染 combine 严格集合），`COVERAGE_FILE` 逐片归位，每片 `record`，六片全绿才 `combine --fail-under 75`。
  - 纯函数 `aggregate_backend_shards` + `parse_junit_summary`：缺片、重复片、单片失败/超时、JUnit 缺失、输入指纹漂移/缺失、覆盖率门未运行或不达标，任一命中即 `ok=False`（fail-closed）。`--render` Markdown 对未运行覆盖率显示「未运行」而非 `None%`。
  - 断点恢复 `--backend-resume` / `--backend-rerun-shards`：复用前重新生成清单并核验 `manifest_sha256`、`coverage` data_sha256、JUnit 计数、commit/run_id/test_outcome 与保守全局输入指纹（遍历仓库相关文件内容+模式、git index、Python/依赖版本、非易失/测试相关环境变量）；本轮启动、每片启动、每片结束指纹必须一致。分片子进程在未显式指定数值 seed 时固定 `PYTHONHASHSEED=0`。子进程超时、Ctrl-C 与 SIGTERM 均 kill 整个子进程组，不留孤儿 worker。
  - backend 串行单测超时 `120 → 180`（pytest.ini 全局本就是 180）；头注与 README 的 `quality-v1` 更正为 `quality-v2`。
- **`tests/unit/test_quality_runner_backend_shards.py`**（新增 **35 例**）：聚合纯函数 fail-closed 各分支、JUnit 解析、开关分发与默认串行口径守护、报告渲染、恢复工件/digest/JUnit/manifest/全局输入指纹核验、git index/环境/hash seed 身份、身份采集异常 fail-closed、分片间漂移拒跑、进程组超时与 Ctrl-C 中断清理。
- **`tests/unit/test_quality_runner_lane_mapping.py`**：**零修改**（`git diff --exit-code origin/master -- ...` = 0），原样通过（参数化展开 15 例）。
- **WP4 未占用债务清偿**（`app/services/python_exec/{replay,run_compare,to_workflow}.py`、`tests/unit/python_exec/test_runs_queued_lease_renewer.py`）：补 7 个 `PythonExecRun` 参数注解（`TYPE_CHECKING` 导入）、3 个精确 FlowGraph `TypedDict`（消除 `dict_str_any` +3）、2 个续租测试显式断言。P4 `notification_delivery.py` 1 项只标注不改。
- **WP5 顺序污染根治**（`tests/data/test_project_data_refresh_review_fixes.py`，未占用）：`db` fixture 的 `yield` 包入 `try/finally`（rollback → 先删 `ProjectDataset` 后删 `Project` → commit），消除其遗留 `Project(name="r1")` 污染同 worker 后续 `project_exchange` 测试的顺序缺陷；不改产品代码、不删改断言。
- **文档与共享台账**：
  - `docs/quality/SHARD_RED_LIST.md` 按当前头部实测重写（旧版完整保留为历史存档）。
  - `docs/quality/README.md` 在「CI 队列分诊」之前新增「CI 不可用时的本地完整验证流程」，本地 runner 表行目录 v1→v2 更正。
  - `CHANGELOG.md` Unreleased 新增本目标条目（不预设 READY 结论）。
  - `.goal-loop-ledger.md` 仅追加 12-20 波五个目录的 **5 行完结记录**（+ 按总账既有格式 1 行补账核验），`git diff --numstat` = `19  0`。
- **`planning/GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE/`**：`BASELINE.md`（口径表、模块+用例双口径穷尽核对、六分片表、五类归因表、WP5 对照结论、WP6 verdict/SHA-256、WP7 门禁实录）、`PLAN.md`、`DECISIONS.md`、`DEDUP_MATRIX.md`、`LEDGER.md`、`REVIEW.md`、`PR_BODY.md` 与 `evidence/`（含 `SHA256SUMS` 全量校验清单）。

## 验证命令与输出摘要（Test Evidence）

> 所有命令均在本地 Python 3.12.15 venv 执行；不使用 CI，验收全部来自本地命令。

| 验收命令 | 实际结果 |
|---|---|
| 分片穷尽核对（模块 / 用例 collect-only） | 六清单模块数 `516/516/516/516/515/515`：和 = 并集 = 文件系统独立计数 = **3094**（diff 空）；全量 collect `42881`，六片 collect `7284/6642/7240/8572/6407/6790` 合计 `42935`，并集 ⊇ 全量（`only-in-full=0`，+54 全为 cube_window 在 zarr 缺席时的 ignore/skip 不对称） |
| WP3 唯一一次六片全量 `quality_runner.py backend --backend-sharded`（中断后经 `--backend-resume` 核验恢复 3–6 片） | 六片全部完成，单片帽 90 分钟未触发超时。合计 **`39199 passed / 4 failed / 18 errors / 211 skipped`**，总耗时 **18612.9s（5:10:13）**；分片 1–6 通过率/失败/错误/跳过/用时/单片覆盖率逐片见 `BASELINE.md` §三。因存在失败分片，combine 未运行，backend `ok=false`（fail-closed） |
| WP2 + 既有测试：`pytest tests/unit/test_quality_runner_backend_shards.py tests/unit/test_quality_runner_lane_mapping.py --no-cov -q`（连跑两遍以上） | **50 passed**（35 新 + 15 既有；既有文件 `git diff` 为空） |
| WP4 定向复跑 ×3 + clean `5b4e8b45b` 对照 | ingest 100k、data_fusion 20k、project_exchange 在当前头各 3 次全过、clean baseline 全过；debt 修前 3 次红、修后 3 次仍红但**只剩 P4 `notification_delivery.py` 1 项**；python_exec 修改面定向 **52 passed** |
| WP5 正反模块顺序对照（`check_shard_order_independence` 反向 `run_order` + `compare`） | 分片 4 `compare_rc=0`（正反失败集一致，反向仅剩 P4 debt 1 项）；分片 2 反向 `6103 passed / 39 skipped / 0 failed`（exit=0，`rc=2` 因计数保护，差值为 crash 重试重复记录+中止未跑）；分片 5 反向 `0 failed`（exit=0，`rc=2` 因本分支 WP3 后新增 11 例单测）；分片 6 反向 `data_fusion 20k` 通过、`project_exchange` 与正向同红。定位 `proj-r1` fixture 泄漏并修复：最小对在当前头与基线修前均 `1 failed`，修后 ×3 全过、两文件正/反序各 **30 passed**。官方 `rc=2` 如实披露，未冒充 `OK`（详见 `BASELINE.md` §五） |
| `python scripts/quality_runner.py quick` | **退出码 0，`quick=pass`**（9 个步骤全部退出码 0，`total_s=282.0s`） |
| `python scripts/quality_runner.py backend`（分片报告合成 `runner-report.json` 中 backend 项） | **`backend=fail`**（如实保留 WP3 结果，不跑第二遍后端全量，不加 waiver） |
| `python scripts/gen_release_readiness.py --runner-report .agent-work/quality-v2/runner-report.json` | **退出码 1，verdict=`NOT-READY`**；车道状态 `quick=pass`、`backend=fail`（其余 8 车道 `not-run`），唯一 violation：`lane backend 状态 fail（需 pass 证据或显式 waiver）`。`runner-report.json` SHA-256 `ade279d311afaddce82416bb6892d8ab7f8f4a9cffe3476303e7f8ac233aab81`；`RELEASE_READINESS.json` SHA-256 `de82092231b728b618c84dbe7a9fd5cdf72044704826248f7c5ecaea544519e5`（MD `9ef282e3c100713d42fe0ecb9ded8474241cb7f520d1ae9f4c16335f55c30766`）。副本已入 `evidence/wp6/`，入库 `RELEASE_READINESS.{json,md}` 已 `git checkout` 还原，相对 `origin/master` **零 diff** |
| `python scripts/refresh_derived_artifacts.py`（无参再生成） | 全部步骤 PASS，RC=0；`requirements.lock` 被重编译后已按规则 `git checkout` 还原 |
| `python scripts/refresh_derived_artifacts.py --check` | **仅 `lockfile-freshness` 1 项失败**（18 PASS / 1 FAIL，PyPI 时间耦合选版漂移），`requirements.lock` 与 `origin/master` 零差异 |
| `python scripts/check_generated_staleness.py` | **退出码 0** |
| `python scripts/check_integration_preflight.py` | **退出码 0** |
| 全仓 Ruff（`ruff check --output-format=github app/ tests/ scripts/ main.py manage.py` 及 `ruff check app/ tests/`） | **均退出码 0**（All checks passed） |
| `bash scripts/ci-local.sh --fast` | **退出码 1**：停在 `debt ratchet` 步，仅报 P4 占用面 `app/services/workflow_runtime/notification_delivery.py` L664 `unannotated_defs` 1>0（纯净 `5b4e8b45b` 对照 debt 同样 RC=1）。按禁触边界不改 P4、不改 `ci-local.sh`、不调基线、不加豁免。逐条补跑脚本后续原命令全部 RC=0：dependency bounds、`eslint --max-warnings 0`、`typecheck`、vitest（`Test Files 836 passed`，`Tests 7803 passed, 1 expected fail`）、契约层 8 文件 `101 passed`、import boundaries、skills lock、source registry |
| `python scripts/simulate_merge.py --branches <本分支>,origin/<B> --stdout`（对每个已开放同波分支） | rebase 后对全部 **5 个同基线非依赖开放分支**（P2 #2502、P3 #2501、P4 #2504、P5 #2503 及同基线 #2505 `r4-review-fixes`）逐对执行，`ok=true`、13 轴全 clear、unknown=0；另对 **7 个 dependabot 开放分支**一并模拟亦全部 `ok=true`（共 12 个开放分支全 OK，JSON 与 sha256 见 `evidence/merge-sim-*.json`） |
| `git diff --check origin/master...HEAD` | **退出码 0**（提交后实测） |
| 独立只读 review（runner 主体 + WP5 fixture 改动分别复核） | **No P0/P1 found**（详见 `REVIEW.md`） |

### 六分片实测速览（WP3）

| 分片 | Passed | Failed | Errors | Skipped | 用时 | 单片覆盖率 | 结果 |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | 6050 | 0 | 0 | 54 | 31:24 | 51.85% | exit=0 |
| 2 | 6099 | 0 | 9 | 40 | 86:03 | 5.90% | exit=1（ingest 100k crash，P2 占用面） |
| 3 | 6767 | 0 | 0 | 24 | 34:35 | 53.43% | exit=0 |
| 4 | 8153 | 1 | 0 | 25 | 39:38 | 54.18% | exit=1（debt；本分支已清，P4 1 项留红） |
| 5 | 5980 | 2 | 0 | 33 | 35:26 | 53.64% | exit=1（2 例偶发，反向全片 0 failed） |
| 6 | 6150 | 1 | 9 | 35 | 83:03 | 5.90% | exit=1（1 例顺序污染已修 + 20k crash 环境相关） |

### 失败五类归因（去重并集 6 项，无归属 = 0）

- 产品回归 1：debt_ratchet（本分支部分已清偿；仅剩 P4 `notification_delivery.py` 占用面 1 项）。
- 过期断言 0。
- 环境相关 2：ingest 100k worker crash（P2 `tests/perf` 占用面）、data_fusion 20k worker crash（全片负载下崩溃，反向全片与隔离均过）。
- 顺序相关 1：`project_exchange` `test_dataset_payload_hash_enforced`（受 `tests/data/test_project_data_refresh_review_fixes.py` fixture 泄漏 `proj-r1` 污染；**本分支已修复并验证**）。
- 偶发 2：coordinator standby 与 feature_edit 性能曲线（3 次隔离 + clean baseline + 分片 5 反向全片均通过）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立于实现者的只读 subagent（runner 主体评审 + WP5 fixture teardown 补充评审，不跑 CI）；结论：**ACCEPT（No P0/P1 found in the current changes）**。
- 计数：最终未清偿 **P0 ×0 / P1 ×0**（评审过程中发现的 P1 已全部清偿并复审通过；P2/P3 未单独计数）。
- 逐条清偿要点：中断进程组孤儿 → `BaseException` 兜底 kill 进程组 + SIGTERM 映射；resume 复用编辑前旧片 → `manifest_sha256` + 保守全局输入指纹 + 本轮/片首/片尾一致性 + 聚合 fail-closed；测试跨模块 import、动态扫描、git index 模式、`PYTEST_ADDOPTS`/`DATA_DIR`/parity 环境变量、hash seed 与身份采集异常 → 全纳入身份或 fail-closed 并配回归测试；runner 控制变量与会话 ID 误伤 resume → 显式排除；未运行覆盖率渲染 `None%` → 改显式文案并加测试。
- 未清偿项：无本 PR 代码层面的 P0/P1。外部 P4 占用面 `notification_delivery.py` 的 1 项债务（及 P2 ingest 规模测试全片负载崩溃）按禁触边界留红归属对应兄弟目标，已在 `BASELINE.md` / `SHARD_RED_LIST.md` / 本 body 如实披露。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：分片模式纯 opt-in（不传 `--backend-sharded` 时 backend 走原串行命令，仅单测超时 120→180 与全局 `pytest.ini` 对齐）；报告顶层 schema（`lanes` 列表含 `lane/ok/steps` 等）向后兼容，分片模式只增 `mode/shards/coverage/aggregate` 等键。WP4/WP5 的 Python 改动为纯类型注解与测试 fixture 清理，无产品行为变更。
- 回滚开关：不传 `--backend-sharded`（或 `QUALITY_BACKEND_SHARDED` 非 `1`）即回串行车道；revert 本 PR 提交即整体回滚。
- 残余风险：全片 `-n2+cov` 负载下两个规模测试存在环境性 worker 崩溃（隔离与反向 `--no-cov` 全片均过），且 P4 债务残余会阻断本 PR 单跑的 `ci-local.sh --fast` debt 步——均需对应占用面目标跟进；本地 `gen_release_readiness` 实测 `NOT-READY`，不宣称主干已 READY。环境侧发现（CPython 3.14 coverage XML 段错误、PyPI cp312 torch wheel loader 断言）均只在 venv 侧规避（Python 3.12 + `torch==2.16.0+cu132`），仓库依赖清单零改动。

## Out of Scope

- P2–P5 占用面（P2 `tests/quality`、`tests/benchmarks`、`tests/cartography`、`tests/perf`、`frontend/**`、runner backend 之外六个车道条目、README「旅程车道」节；P3 storymap 面；P4 `app/services/workflow_runtime/notification*.py` 等通知面；P5 Pi / model_runtime / `app/extensions/webgis-tools/**` 等）——只在红灯清单与 PR body 标注归属，文件零改动（`app/extensions/webgis-tools/strict-tool-manifest.json` 在 refresh 中因账本全 fresh 未触发再生，亦无 diff）。
- 不修改 `.github/workflows/**`、`scripts/ci-local.sh`、`requirements.txt`、`requirements.lock`、`frontend/package.json`、`pnpm-lock.yaml`；不调低覆盖率 75% 下限；不加 waiver/豁免；不删除或跳过测试；不手工把入库快照改成 READY；不合并 PR；不使用 CI。

## 字段核对清单（自校验）

- [x] 标题含 `feat(GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE)`（无 ADR，任务书未要求新 ADR）
- [x] 来源：任务书可追溯，baseline 完整 sha + 无漂移比对结论，Dedup 结论
- [x] 根因与证据：`file:line` 级证据
- [x] 改动清单：新增/修改文件齐全，关键契约与 fail-closed invariant 成文
- [x] 验证命令：可原样复制复跑，含输出摘要与关键验证两遍一致说明
- [x] Review 意见与清偿：P0/P1 全清偿（外部占用面已明确归属与理由）
- [x] 风险与回滚：兼容性结论 + 回滚开关/方式
- [x] Out of Scope：边界与禁触项成文
