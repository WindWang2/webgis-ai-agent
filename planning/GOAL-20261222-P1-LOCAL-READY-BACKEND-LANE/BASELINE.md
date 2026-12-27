# BASELINE — GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE

基线：origin/master `5b4e8b45b`（2026-12-22 17:39，Merge PR #2500；worktree 实测头部一致，无漂移）。
时间口径：本文件所有测量均在 `zcode/p1-local-ready-backend-lane-20261222-5b4e8b45` worktree 完成。

## 一、口径表（WP1 取证）

| # | 口径项 | 值 | 证据（file:line） |
|---|---|---|---|
| 1 | 发布政策必验车道 | `quick` 与 `backend` 两条须有通过证据 | scripts/gen_release_readiness.py L52-54（`REQUIRED_LANES = {"quick","backend"}`） |
| 2 | 本地就绪度判定入口 | `python scripts/gen_release_readiness.py --runner-report <path>`（非 check 模式会直接改写 `docs/integration/RELEASE_READINESS.{json,md}`；取证后需 `git checkout` 还原入库快照） | scripts/gen_release_readiness.py L10-11、L239、L283-285 |
| 3 | runner-report 接受格式 | 顶层 JSON 对象，`lanes` 必须为 dict 列表；每条按 `lane` 名匹配、`ok` 真值判定 pass/fail；缺条目 → not-run；文件缺失/不可解析 → 全部 not-run | scripts/gen_release_readiness.py L91-119 |
| 4 | backend 车道原状（改造前） | 串行 pytest（无 xdist）+ `--cov=app --cov-report=term-missing --cov-fail-under=75 --timeout=120` + marker 过滤 | scripts/quality_runner.py L90-97（改造前快照） |
| 5 | 仓库分片执行口径 | `pytest -n 2 --dist loadfile --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services"`（红灯清单取数说明与 production.yml 分片一致；WP2 落地后本车道单测超时由 120 改为 180 与之对齐） | docs/quality/SHARD_RED_LIST.md 取数说明；scripts/check_shard_order_independence.py L38-43（PYTEST_CALIBER） |
| 6 | 分片清单来源 | `scripts/backend_test_shards.py --shard N`（1-based，SHARD_COUNT=6；pytest.Config 动态发现 + addopts ignore；round-robin 均衡） | scripts/backend_test_shards.py L19、L23-69、L72-86 |
| 7 | 覆盖率合并 | `scripts/combine_backend_coverage.py record`（读 cwd 下 `.coverage`，写 coverage-manifest.json 含 data_sha256）→ `combine --artifacts-dir … --shards 1..6 --fail-under 75`（真 coverage.py 数据合并；artifacts 目录必须恰含 `backend-coverage-<N>` 集合；`test_outcome` 必须 `success`；fail-closed） | scripts/combine_backend_coverage.py L19、L27-38、L41-85、L88-111、L117-128 |
| 8 | 覆盖率数据契约 | `.coveragerc`：`source=app`、`relative_files=true`、`concurrency=greenlet,thread`、namespace 目录入分母 | .coveragerc（822 字节） |
| 9 | runner 判定语义 | 串行车道纯退出码：`ok = all(step.exit == 0)`；分片车道另需 fail-closed 核验六片退出码/超时、JUnit 工件、覆盖率门与全局输入指纹；超时 → exit 124 | scripts/quality_runner.py `_run_lane`/`aggregate_backend_shards` |
| 10 | runner 报告目录 | `.agent-work/quality-v2/`（REPORT_DIR）；头注 L26-27 曾误写 quality-v1，WP2 已更正；runner-report.* 在 .gitignore（不入库） | scripts/quality_runner.py L40；.gitignore L166-168 |
| 11 | pytest 全局配置 | `timeout=180`、`timeout_method=thread`、`addopts = --cov=app --cov-report=term-missing`、markers: perf/cartography/real_services/heavy | pytest.ini L6-26 |
| 12 | 十条已知车道 | quick, backend, frontend, science, cartography, data, security, quality, perf, real（KNOWN_LANES） | scripts/gen_release_readiness.py L52 |
| 13 | 分片单片帽 | 90 分钟（BACKEND_SHARD_TIMEOUT_S = 5400s；超时记 timeout 并归因） | scripts/quality_runner.py 分片常量 |
| 14 | 记录字段（每片） | shard/exit/timeout/junit_summary(tests/passed/failures/errors/skipped)/outcome/record_exit/modules/elapsed_s/manifest_sha256/input_fingerprint/pre_run_input_fingerprint；总覆盖率来自 combine stdout `Combined backend coverage: X.XX%` | scripts/quality_runner.py `_run_backend_sharded` |

## 二、分片穷尽核对（WP1）

**核对时点**：WP2 分片模式代码与其单测（tests/unit/test_quality_runner_backend_shards.py）落地之后、WP3 实测之前——保证核对数字与 WP3 实际运行面一致。

**模块数（两组独立计数对上）**：

| 项 | 值 |
|---|---|
| 六清单模块数（分片 1→6） | 516 / 516 / 516 / 516 / 515 / 515 |
| 六清单之和 | 3094 |
| 六清单并集（sort -u） | 3094（无重复） |
| 文件系统独立计数（`find tests -name "test_*.py" -o -name "*_test.py"`，排除 ini ignore 两文件） | 3094 |
| 并集 vs 独立计数 diff | 空（EXHAUSTIVE_MATCH） |

**用例数（collect-only 对账，3.12 venv 权威口径；3.14 交叉复测同值）**：

| 项 | 值 |
|---|---|
| 全量收集（`pytest --collect-only -q`，testpaths=tests） | 42881 items（0 collection error） |
| 逐片收集（分片 1→6） | 7284 / 6642 / 7240 / 8572 / 6407 / 6790 |
| 六片之和（= 并集行数，无跨片重复） | 42935 |
| 差值解释 | +54 例全部来自 `tests/unit/cube_window/`：该目录 conftest 在 zarr 缺席（不在 requirements.lock）时以 `collect_ignore_glob = ["test_*.py"]` 把整目录从**环境式收集**（testpaths）中忽略；显式文件参数（分片清单 @argfile）下 collect_ignore_glob 不生效 → 该 54 例在分片中**被收集且运行时标记 skip**（conftest `pytest_collection_modifyitems` 补 skip 标记） |
| 集合关系 | 六片并集 ⊇ 全量收集（`comm` 实测 only-in-full = 0）——分片执行面是全量的严格超集，无遗漏、无重复 |

**穷尽核对结论**：模块级 3094=3094=3094（清单和=并集=文件系统独立计数）；用例级并集严格覆盖全量收集面（差值 54 例为 cube_window 设计性 ignore/skip 不对称，非缺口）。分片穷尽性成立。

## 三、六分片全量实测结果（WP3）

> 唯一一次后端全量运行：`python scripts/quality_runner.py backend --backend-sharded`（2026-12-23 启动，Python 3.12.15 venv；逐片执行，单片帽 90 分钟；不重复启动第二份）。每片命令为 `pytest -n 2 --dist loadfile --cov=app --cov-report=xml --junitxml=<每片> --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services"`。覆盖率列为该片 XML 的 `line-rate`（单片覆盖率不是发布门，发布门以六片 combine 的总覆盖率为准）。
>
> **中断恢复**：首次运行在分片 2 结束后因用户中断导致后台任务消失（日志无 rc/traceback）。为遵守「不重复启动第二份」，分片模式新增 `--backend-resume`：从分片 1/2 的真实 manifest/coverage/junit 工件重建状态并核验 digest 与计数后，恢复运行只执行分片 3–6；分片 1/2 读数与首次运行完全一致。独立 review 后进一步补强：复用前重新生成清单并核验 `manifest_sha256`、coverage digest、JUnit 计数与保守全局输入指纹（遍历当前仓库全部相关文件，仅排除缓存/依赖安装/构建产物/非输入型证据工件）；任一输入新增/删除/编辑使所有旧片失效，本轮启动/每片启动/每片结束指纹必须一致；超时/Ctrl-C/SIGTERM 均清理整个子进程组。

| 分片 | 通过 | 失败 | 错误 | 跳过 | 用时 | 单片覆盖率 | 结果 / 归属 |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | 6050 | 0 | 0 | 54 | 1884.6s（31:24） | 51.85% | exit=0；54 skip 为 cube_window 的 zarr 条件跳过 |
| 2 | 6099 | 0 | 9 | 40 | 5163.9s（86:03） | 5.90% | exit=1；同一 `tests/perf/test_g03_ingest_bounded.py::TestIngestBoundedTiers::test_tier_100k_scaling_bounded` 令 9 个 xdist worker 崩溃；P2 占用面，只标注不改 |
| 3 | 6767 | 0 | 0 | 24 | 2075.4s（34:35） | 53.43% | exit=0 |
| 4 | 8153 | 1 | 0 | 25 | 2378.8s（39:38） | 54.18% | exit=1；`test_debt_ratchet::test_checked_in_baseline_passes`（本面 runner 静默 except +1 已清偿；剩余 1 项 P4 占用面只标注，7 个 python_exec 注解缺口 + 3 个宽泛类型 + 2 个无断言测试由本分支清偿） |
| 5 | 5980 | 2 | 0 | 33 | 2126.9s（35:26） | 53.64% | exit=1；coordinator standby 与 feature_edit 10000 地块性能曲线各 1 例（各 3 次定向复跑均通过，clean baseline 同过；负载/顺序敏感候选） |
| 6 | 6150 | 1 | 9 | 35 | 4983.3s（83:03） | 5.90% | exit=1；project_exchange 路径包含断言 1 例 + data_fusion_authoring 20k 规模测试令 9 个 xdist worker 崩溃 |
| **合计** | **39199** | **4** | **18** | **211** | **18612.9s（5:10:13）** | — | **6 片均完成；失败并集 6 项（4 断言失败 + 2 组 worker 崩溃）** |

> 分片 6 运行期间完成了 WP4 的 python_exec 类型/断言清偿与 runner 独立 review 加固（不改变既有产品语义）。为遵守「后端全量只跑 WP3 这一遍」，WP6 不重复启动六片全量；runner-report 中的 backend 证据原样采用 WP3 这次真实全量结果（含 `ok=false` 与各失败项归属），quick 证据由 WP6 当场实跑产生。
>
> 证据归档：`evidence/wp3/`（六片 JUnit `.xml.gz`、coverage-manifest、state、runner-report、coverage XML 计数/sha256 摘要）；原始 `.coverage` 与未压缩 XML 保留在 gitignored 的 `.agent-work/quality-v2/`，`.coverage` 的 sha256 由 `coverage-manifest.json` 锚定。

## 四、失败归因表（WP4）

> 五类标签口径：`产品回归` / `过期断言` / `环境相关` / `顺序相关` / `偶发`（flaky）。六分片去重失败并集共 **6 项**：产品回归 1、过期断言 0、环境相关 2、顺序相关 1、偶发 2。**无归属失败 = 0。**

| # | 分片 | 失败项 | 五类归因 | 归属 | 证据与处置（单文件/单例定向复跑 3 次 + clean `5b4e8b45b` 对照 + WP5 正反序） |
|---|---|---|---|---|---|
| 1 | 2 | `tests/perf/test_g03_ingest_bounded.py::TestIngestBoundedTiers::test_tier_100k_scaling_bounded`（9 个 worker crash） | **环境相关** | **P2 占用面**（`tests/perf/**`） | 当前头 3 次隔离均 1 passed（79.34/78.81/78.70s）；clean `5b4e8b45b` 1 passed（80.17s）。全片 `-n2+cov` 负载下反复 worker 崩溃（coverage XML 仅 5.90%），隔离不复现。按禁触边界只标注归属，不改 P2 文件。 |
| 2 | 4 | `tests/unit/test_debt_ratchet.py::TestCheckGate::test_checked_in_baseline_passes` | **产品回归**（债务棘轮红线） | 混合：本分支 runner + 未占用 python_exec **已修**；P4 `notification_delivery.py` **留红归属 P4** | 修前 3 次同红；本分支修后 3 次仍红但只剩 `notification_delivery.py:664` `unannotated_defs` per-file +1 与总量 1867>1866（clean baseline 同项同红）。本分支已清偿 runner 静默 except、7 个参数注解、3 个精确类型、2 个显式断言（python_exec 定向 52 passed）。WP5 分片 4 反向全片 `compare_rc=0`（正反失败测试集均为该 debt 用例），反向失败输出仅剩 P4 这 1 项，实证本分支残余 = 0。 |
| 3 | 5 | `tests/unit/test_geocompute_v6_scheduler.py::TestDurableScheduling::test_standby_coordinator_never_double_executes` | **偶发**（flaky，负载敏感） | 未占用文件；本分支对该产品/测试面零 diff（基线既有负载敏感） | 当前头 3 次隔离通过（11.4–11.8s）；clean baseline 通过；**WP5 分片 5 反向全片 `0 failed`（6026 全过，exit=0）**，正向的失败在反向全片不复现。无产品回归证据，不改测试断言/阈值。 |
| 4 | 5 | `tests/unit/feature_edit/test_shared_edit_quality.py::TestPerfCurve::test_index_and_preview_scaling[100-60.0]` | **偶发**（flaky，性能曲线负载敏感） | 未占用文件；本分支对该产品/测试面零 diff | 当前头 3 次隔离通过（19.7–20.0s）；clean baseline 通过；**WP5 分片 5 反向全片 `0 failed`（exit=0）**，正向失败不复现。不调性能阈值、不改断言。 |
| 5 | 6 | `tests/unit/project_exchange/test_r1_fixes.py::TestP0PathContainment::test_dataset_payload_hash_enforced` | **顺序相关**（跨模块共享 DB 行污染） | 污染源 `tests/data/test_project_data_refresh_review_fixes.py`（未占用，基线既有）→ **本分支已修复** | 单测/单文件均过，但**正、反全片均失败**（同 worker 库均残留 `Project(name="r1")`）。最小复现对 `test_project_data_refresh_review_fixes.py + test_r1_fixes.py`（`-n1`）在当前头与 clean baseline **均稳定复现（1 failed, 1 passed）**。根因：前者的 `db` fixture 提交 `Project(id="proj-r1", name="r1")` 后无 teardown 清理，受害者断言按 `name=="r1"` 全库计数。**修复**：给该 `db` fixture 补 `finally` 清理（rollback 后先删 `ProjectDataset` 再删 `Project` 并 commit）。修后最小对 ×3 全过、两文件正序/反序全量各 **30 passed**。 |
| 6 | 6 | `tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time`（9 个 worker crash） | **环境相关** | 未占用文件；本分支对该产品/测试面零 diff（全片资源负载） | 当前头 3 次隔离均 1 passed（149.57/149.98/149.92s，接近 180s 超时预算）；clean baseline 1 passed（150.96s）。正向全片 `-n2+cov` 反复 worker 崩溃并导致 `test_scale.py` 其余 3 例未跑；**WP5 分片 6 反向全片中该例通过**（`failed_reverse` 无此项，反向仅有 #5）。判为全片资源负载相关的环境性崩溃，不改阈值/测试。 |

**归因与清偿结论**：
- 本分支引入或承担的失败（runner 静默 `except`、未占用 python_exec 债务、未占用 `tests/data` 跨模块 fixture 顺序污染）**已全部修复并定向验证通过**。
- 仍留红的占用面失败：P2 `tests/perf` ingest 100k 崩溃（#1）与 P4 `notification_delivery.py` 1 项债务（#2 的剩余部分）；P4 占用面同时导致 `debt_ratchet.py check` 与 `ci-local.sh --fast` 的 debt 步骤在外部修复合入前保持红色（如实披露，不越界改 P4、不放宽基线、不加豁免）。
- 基线既有的负载敏感偶发（#3、#4）与全片环境负载崩溃（#6）均经 3 次定向复跑 + 纯净基线 + 全片反向多重证据确认，非本分支引入。

## 五、顺序独立性对照结论（WP5）

**方法与口径**：对 WP3 失败或含 flaky 项的 **4 个分片（2、4、5、6）** 做正反向模块顺序对照（分片 1、3 在 WP3 为 `exit=0` 全绿，无失败/flaky 项）。为遵守「后端全量只跑 WP3 这一遍」，正向直接复用 WP3 落盘的 `junit-shard-<N>.xml`，不重跑正向全量；反向调用 `scripts/check_shard_order_independence.py` 的 `run_order(list(reversed(modules)), ...)`（其官方口径 `PYTEST_CALIBER` = `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -q -rfE`）与 `compare(xml_a, xml_b, exit_a=1, exit_b=..., expected_modules=...)` 逐片裁决。原始反向日志/JUnit 在 `/tmp/p1-wp5/`；归档在 `evidence/wp5/`（每片 summary JSON、官方 compare stdout 日志、`adjudication-summary.json` 多重集差值、污染修复验证日志）。

| 分片 | 正向（WP3 实测） | 反向（WP5 实测） | 官方 `compare` 返回码 | 用例计数差值精确解释 | 结论 |
|---|---|---|---|---|---|
| 2 | `6099 passed / 0 failed / 9 errors / 40 skipped`（exit=1；9 个 error 均为 `test_tier_100k` worker crash） | `6103 passed / 0 failed / 0 errors / 39 skipped`（exit=0，40:50） | **2**（计数保护：6148 vs 6142） | 正向 `<testcase>` 元素 6148 个但唯一用例 6140 个：`test_tier_100k` 因 9 次 worker 崩溃重试产生 **8 条重复记录**；同文件 `test_tier_1m_heavy...`、`test_geojson_url_cache...` 2 例在正向因模块多次崩溃中止未生成 `<testcase>`，反向已执行且通过（多集 `only_fwd` 8 条全是重复 crash 记录，`only_rev` 2 例）。 | **顺序差异不成立（失败集非顺序稳定）**：唯一失败 `test_tier_100k` 在反向全片通过、`failed_reverse` 为空。结合 3 次隔离 + clean baseline 通过，定类 **环境相关**（前向全片负载下 worker 崩溃）。 |
| 4 | `8153 passed / 1 failed / 0 errors / 25 skipped`（exit=1） | `8153 passed / 1 failed / 0 errors / 25 skipped`（exit=1，34:47） | **0**（`ORDER-INDEPENDENCE OK: failure sets identical`） | 正反向均为 8179 个 testcase、零重复、差集为空。 | **顺序独立**（正反失败集完全一致，均为 debt_ratchet 用例）。反向失败输出仅剩 P4 `notification_delivery.py` 1 项注解缺口，实证本分支债务残余在整片层面已清零。 |
| 5 | `5980 passed / 2 failed / 0 errors / 33 skipped`（exit=1） | `5993 passed / 0 failed / 0 errors / 28 skipped / 5 xfailed`（exit=0，25:50） | **2**（计数保护：6015 vs 6026） | 正反向均无重复记录、正向独有 0 条；反向多出的 **11 例全部来自本分支在 WP3 之后新增的 `tests/unit/test_quality_runner_backend_shards.py` 测试**（已逐一核对全在该文件，反向 11 例全过）。 | 正向 2 个失败（coordinator standby、feature_edit 曲线）在反向全片 **0 failed** 中双双通过，失败集不同（`only_fwd` 即这 2 例）；结合 3 次隔离与 clean baseline 均过，定类 **偶发（flaky，负载敏感）**，非确定性模块顺序污染。 |
| 6 | `6150 passed / 1 failed / 9 errors / 35 skipped`（exit=1） | `6154 passed / 1 failed / 0 errors / 35 skipped`（exit=1，34:08） | **2**（计数保护：6195 vs 6190） | 正向 `<testcase>` 6195 个 / 唯一 6187 个：`test_scale_20k` 因 9 次 worker 崩溃重试产生 **8 条重复记录**；同文件其余 3 例（dense_cluster、empty_and_single、partition_halo）在正向因模块崩溃中止未生成 `<testcase>`，反向已执行且全过（多集 `only_fwd` 8 条全为 crash 重复记录，`only_rev` 3 例）。 | ① `test_scale_20k` 在反向全片通过、未崩溃（反向唯一失败不是它）→ 结合 3 次隔离 + clean baseline 通过，定类 **环境相关**（负载/资源崩溃）。② `project_exchange` 在正、反全片**均失败**（同断言 `Project.name == "r1"` count=1）→ **真实跨模块顺序污染**，本分支已定位并修复（见下）。 |

**诚实披露 `compare_rc=2`**：官方裁决器为防止「崩溃截断导致两个空失败集被误判顺序独立」，规定 testcase 元素总数不等或外部中断（exit 非 0/1）即返回 2（`ORDER-INDEPENDENCE FAILED: evidence invalid`）。分片 2/5/6 均如实记录该返回码，**不宣称这三片脚本裁决为 `OK`**；上表给出了逐条多重集级差值审计（`evidence/wp5/adjudication-summary.json`），证明计数差异来自 worker 崩溃重试的重复 JUnit 记录、崩溃模块未跑完用例以及本分支在 WP3 后新增的 11 个单测，且失败集差集本身已完整列出。分片 2 前两次反向尝试分别在 39%（用户中断）和 30%（外部 `SIGTERM`，pytest returncode `-15`）处被终止、无 JUnit 产出，已排除出有效证据，第 3 次尝试完整跑完（exit=0）。

**定位并修复的顺序污染（WP5 唯一确定性顺序缺陷）**：

- **污染源**：`tests/data/test_project_data_refresh_review_fixes.py`（在分片 6，未被 P2–P5 占用）的 `db` fixture 向当前 xdist worker 的共享 SQLite 库提交 `Project(id="proj-r1", name="r1")` 与 `ProjectDataset(id="ds-r1")` 后，无 teardown 清理即结束。
- **受害者**：同 worker 稍后执行的 `tests/unit/project_exchange/test_r1_fixes.py::TestP0PathContainment::test_dataset_payload_hash_enforced`。它按 `db.query(Project).filter(Project.name == "r1").count() == 0` 做全库计数断言，把污染源遗留的行算进去（自身新建的项目已被 `_compensate_project` 删除）。
- **因果实证**：最小两例顺序对 `test_r1_p1_3_single_unit_change_blocks_adoption` → `test_dataset_payload_hash_enforced`（`-n 1`）在当前头与 clean `5b4e8b45b` **均稳定复现 `1 failed, 1 passed`**；修复后最小对连续 3 次 `2 passed`，两个完整文件在 `-n 2 --dist loadfile` 正序与反序下各 **30 passed**（日志在 `evidence/wp5/`）。
- **修复内容**：仅给 `tests/data/test_project_data_refresh_review_fixes.py` 的 `db` fixture 增加 `try: yield s` + `finally`（`s.rollback()` 清理悬挂事务 → 先删 `ProjectDataset` 后删 `Project` → `s.commit()`）。不改产品代码、不删改任何测试断言。只读独立 reviewer 复核结论：**No P0/P1 found**。

**WP5 总结论**：4 个失败分片全部完成有效正反向对照；唯一确定性顺序污染（基线既有、跨 `tests/data` → `tests/unit/project_exchange`）已在本分支根治并经正反序定向验证；其余失败分别为 P4/P2 占用面残余、基线既有负载敏感偶发与全片负载相关 worker 崩溃，均非本分支引入的顺序依赖。

## 六、runner 报告与本地发布就绪度判定（WP6）

- **quick 车道**：当场实跑 `python scripts/quality_runner.py quick`，**退出码 0，`ok=true`**（`tests/quality/` 251.2s 通过；trace/resource/determinism/quality-report `--check`、generated staleness、integration preflight、frontend-behavior `--check`、release-readiness `--check` 全部退出码 0，runner `total_s=282.0s`）。
- **backend 车道**：为遵守硬规则「后端全量只跑 WP3 这一遍」，不启动第二遍六片全量，也不伪造后端重跑或添加 waiver。`runner-report.json` 由真实 `quick` 车道报告与 WP3 单次全量的真实 `backend` 车道报告（恢复调用读数：`lane_elapsed_s=11568.8s` 为分片 3–6 实跑，分片 1/2 为首次运行已核验复用读数；六片实跑耗时合计 18612.9s）合成（同一 `lanes` 列表，schema 与 `quality_runner.py` 输出一致；`evidence_provenance` 字段写明来源）。backend `ok=false`，原因如实为：`分片 2 失败（exit=1）`、`分片 4 失败（exit=1）`、`分片 5 失败（exit=1）`、`分片 6 失败（exit=1）`、`覆盖率门未运行（存在失败/缺片分片，combine 未执行）——fail-closed`。各失败项逐项归属见 §四。
- **判定命令与结论**：`python scripts/gen_release_readiness.py --runner-report .agent-work/quality-v2/runner-report.json` → 退出码 **1**（脚本对非 READY 返回 1），stdout `wrote RELEASE_READINESS verdict=NOT-READY`，唯一 policy gap：`lane backend 状态 fail（需 pass 证据或显式 waiver）`。**未使用 `--waiver` 豁免，未手改快照。**
- **车道状态**：`quick=pass`、`backend=fail`；其余 8 条车道（cartography/data/frontend/perf/quality/real/science/security）为 `not-run`（不在本目标 WP6 要求的两车道内）。

| 证据文件（副本在 `evidence/wp6/`） | SHA-256 |
|---|---|
| `runner-report.json` | `ade279d311afaddce82416bb6892d8ab7f8f4a9cffe3476303e7f8ac233aab81` |
| `RELEASE_READINESS.json`（判定现场副本） | `de82092231b728b618c84dbe7a9fd5cdf72044704826248f7c5ecaea544519e5` |
| `RELEASE_READINESS.md`（判定现场副本） | `9ef282e3c100713d42fe0ecb9ded8474241cb7f520d1ae9f4c16335f55c30766` |

- **入库快照还原**：取证后已执行 `git checkout -- docs/integration/RELEASE_READINESS.json docs/integration/RELEASE_READINESS.md`，`git diff --exit-code origin/master -- docs/integration/RELEASE_READINESS.json docs/integration/RELEASE_READINESS.md` 为 0（入库快照保持 `NOT-READY` 原状）。

## 七、WP7 收尾记录

- `docs/quality/SHARD_RED_LIST.md`：已按基线 `5b4e8b45b` + 本波 diff 重写，旧版降级为历史存档。
- `docs/quality/README.md`：已在「CI 队列分诊」之前补本地完整验证流程，并修正 quality-v1→quality-v2。
- `CHANGELOG.md`：Unreleased 已追加本目标条目。
- `.goal-loop-ledger.md`：已追加 12-20 波五个目录的 5 行完结记录 + 1 行补账核验；`git diff --numstat` 为 `19  0`（纯追加），其中 `| 完结 | GOAL-20261220-P...` 恰 **5 行**。

### 派生文件与生成物门禁

- 先运行 `python scripts/refresh_derived_artifacts.py`（无参再生成）：**全部步骤 PASS，退出码 0**（`账本全部 fresh：跳过 DECLARED 生成物`）；无参刷新顺带重编译了 `requirements.lock`，已按任务书要求立即 `git checkout -- requirements.lock` 还原，与 `origin/master` 零差异。
- `python scripts/refresh_derived_artifacts.py --check`：**仅 `lockfile-freshness` 1 项失败**（PyPI 时间耦合选版漂移；其余 **18 项 PASS** —— OpenAPI、字段契约、realtime 契约、api-docs、endpoint-scope-matrix、execution-catalog、mypy allowlist、全部 DECLARED 产物 `--check`、staleness、RELEASE_READINESS `--check`）。`--check` 不修改 `requirements.lock`（复核与 `origin/master` 零差异）。满足「至多 lockfile-freshness 一项失败」验收。
- `python scripts/check_generated_staleness.py`：**退出码 0**（`generated artifacts up to date`）。
- `python scripts/check_integration_preflight.py`：**退出码 0**（6 项子检查全 ok）。
- `docs/integration/RELEASE_READINESS.{json,md}` 相对 `origin/master`：**零 diff**（`git diff --exit-code origin/master -- ...` 退出码 0）。

### Ruff 与 `ci-local.sh --fast`

- 全仓 Ruff：`ruff check --output-format=github app/ tests/ scripts/ main.py manage.py` **退出码 0**；`ruff check app/ tests/` 也 **退出码 0**。
- `bash scripts/ci-local.sh --fast` 原样执行：**退出码 1**，停在第 3 步 `debt ratchet`（脚本 `set -euo pipefail`），输出仅有：
  `x unannotated_defs: app/services/workflow_runtime/notification_delivery.py 1 > baseline 0 (+1)；定位: L664` 与 `unannotated_defs 总量: 1867 > baseline 1866 (+1)`。
  - **外部归属与边界**：该文件属于任务书明确划给 P4 的占用面（`app/services/workflow_runtime/notification*.py`），按「占用文件只标注不改」不得由本分支修改；P4 最新开放分支 `origin/zcode/p4-notification-channels-im-email-20261222-5b4e8b45` 的 `_writeback` 也仍是 `**values` 未注解。纯净 `5b4e8b45b` 对照 `debt_ratchet.py check` 同样退出码 1（基线 8 行违规输出对应 4 组文件来源：lease-renewer assertless、replay/run_compare 注解、notification_delivery 注解、to_workflow `dict_str_any`；本分支已清偿其余全部来源，仅剩 `notification_delivery.py` 这 1 个 per-file 来源及其连带总量 `1867>1866`）。本分支未修改 `debt_ratchet_baseline.json`、未加豁免、未改 `ci-local.sh`。
- **不改 `ci-local.sh` 前提下，逐条补跑其后续全部原命令**（环境变量与 PATH 同脚本）：

| `ci-local.sh --fast` 组成步骤 | 结果 | 退出码 |
|---|---|---|
| ruff (repo-wide, `app/ tests/ scripts/ main.py manage.py`) | All checks passed | 0 |
| mypy (allowlist ratchet) | `Success: no issues found in 41 source files` | 0 |
| debt ratchet | 仅 P4 `notification_delivery.py:664` 1 项失败（P4 占用面，基线同红） | 1（外部占用） |
| dependency bounds | `[dependency-bounds] OK` | 0 |
| eslint (`pnpm exec eslint . --max-warnings 0`) | 通过 | 0 |
| typecheck (`pnpm run typecheck`) | `tsc --noEmit && tsc -p tsconfig.test.json --noEmit` 通过 | 0 |
| vitest (`pnpm run test:ci`) | `Test Files 836 passed (836)`；`Tests 7803 passed \| 1 expected fail (7804)` | 0 |
| contract tier（8 个根级跨模块契约测试文件） | `101 passed` | 0 |
| import boundaries | `[import-boundaries] OK` | 0 |
| skills lock + source registry | skills lock 通过；source registry `[lint] OK — no errors` | 0 / 0 |

证据日志全部归档在 `evidence/wp7/`（含 `ci-local-fast.log` 原始未改脚本执行记录与上述逐条命令日志）。

## 八、提交后终验与合并模拟记录

- `git commit` 后执行 `git fetch origin && git rebase origin/master`：origin/master 仍为 `5b4e8b45b6aa0af691489960a773ca5c00026180`（未前移），rebase 干净完成。
- `git diff --check origin/master...HEAD`：**退出码 0**（归档日志曾含 vitest 表格行尾空格，已统一 strip 并刷新 `evidence/SHA256SUMS` 后复验通过）。
- 合并模拟（rebase 后 `python scripts/simulate_merge.py --branches zcode/p1-local-ready-backend-lane-20261222-5b4e8b45,origin/<B> --stdout`）：
  - 全部 **5 个同基线非依赖开放分支**（P2 #2502 `p2-local-lanes-frontend-journeys`、P3 #2501 `p3-storymap-tour-editor`、P4 #2504 `p4-notification-channels-im-email`、P5 #2503 `p5-pi-v111-upgrade-consumption`、以及 merge-base 同为 `5b4e8b45b` 的 #2505 `r4-review-fixes-20261223`）：**全部退出码 0、`ok=true`**，13 个检查轴全部 `clear`、`unknown=[]`。
  - 另对 **7 个 dependabot 开放分支**一并执行 `simulate_merge.py`：**全部 `ok=true`**。合计当前仓库 **12 个开放 PR 分支合并模拟全部 OK**（结果 JSON 与 `merge-sim-SHA256SUMS` 在 `evidence/`）。任务书快照写「恰两个」为过时信息，实际同基线非依赖开放分支为 5 个，已全部覆盖。
- 提交后复核：`check_integration_preflight.py` RC=0、`check_generated_staleness.py` RC=0、`RELEASE_READINESS.{json,md}` 相对 `origin/master` 零 diff；`origin/master...HEAD` 禁触路径扫描（workflows、ci-local.sh、requirements*、前端 package/lock、tests/quality、tests/benchmarks、tests/cartography、tests/perf、frontend/**、storymap、notification、Pi/model_runtime/webgis-tools 扩展等）命中数为 **0**；`scripts/debt_ratchet_baseline.json` 零改动。
- 独立只读评审：runner 主体与 WP5 fixture 改动分别审阅均为 **No P0/P1 found**；最终提交态完整 diff 评审结论记录在 `REVIEW.md`。
