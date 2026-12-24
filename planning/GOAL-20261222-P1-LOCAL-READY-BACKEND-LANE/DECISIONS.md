# DECISIONS — GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE

## D1 venv 解释器钉定 3.12（环境级，非仓库改动）

**现象**：宿主默认 `python` = 3.14.10；首建 venv（3.14）跑分片管线演练时，pytest 控制进程在
`coverage/xmlreport.py:123` 段错误（Fatal Python error: Segmentation fault；xdist 汇总→
pytest_cov engine.summary → coverage xml_report 路径，coverage 7.18.0 × CPython 3.14.10）。

**证据**：/tmp/wt-p1-rehearsal/pytest.log（fatal 栈：xmlreport.report ← report_core.render_report
← control.xml_report ← pytest_cov.engine.summary）；同目录 manifest 仅两个纯单测文件，排除
torch/glibc 因素（12-19 波 worker 崩溃根因不适用：本机装的是 torch 2.16.0+cu132）。

**决策**：重建 venv 为 python3.12（`/home/kevin/.local/bin/python3.12`，3.12.15）——与
`requirements.lock` 的编译口径（`uv pip compile --python-version 3.12`）及 CI runtime 对齐。
这是环境侧修复：仓库代码 / requirements* / lock 零改动。旧 3.14 venv 的 collect-only 计数仅作
交叉参考，穷尽核对以 3.12 venv 复测为准。

**WP2 单测不受影响**：聚合纯函数与解析器测试在两个解释器下均过（35/35）。

## D2 分片模式实现要点（WP2）

- 开关：`--backend-sharded` CLI 旗标 ⇄ `QUALITY_BACKEND_SHARDED=1` 环境变量（`main()` 里旗标
  置 env；`_run_lane("backend")` 顶部读 env 分发）。默认无开关 = 原串行车道，行为不变（既有
  `test_quality_runner_lane_mapping.py` 15 例原样通过佐证）。
- `_run_lane` 调用签名保持 `(lane, retry_failed)` 两参不动——`test_comma_separated_lanes_run_in_one_report`
  等既有测试 monkeypatch 该签名，加第三参会破坏兼容。
- 覆盖率数据归位：pytest 子进程带 `COVERAGE_FILE=<shard_dir>/.coverage`；会话结束后若
  shard_dir 无数据文件则从 `REPO/.coverage` 兜底搬移（防 pytest-cov 不认 env 的实现差异）；
  每片 `coverage.xml` 归档进 shard_dir 防止下一片覆盖。
- record 以 `cwd=<shard_dir>` 运行（脚本按 cwd 读 `.coverage`）；combine 以 `cwd=REPO` 运行
  （与 production.yml 相同，`.coveragerc`/合并产物落仓库根）。
- combine 仅在六片全部 exit=0 且 record 成功时执行；否则覆盖率门记为未运行，由
  `aggregate_backend_shards` fail-closed 判失败（与 CI validate 的 `test_outcome=="success"`
  准入语义一致）。
- 判定纯函数 `aggregate_backend_shards`：六片恰为 1..6（缺片/重复即败）+ 每片 exit=0 非超时 +
  junit 工件可解析 + 覆盖率门通过（缺片/重复下覆盖率门证据一律不可信）。junit 计数用 junit
  原生键名（tests/failures/errors/skipped/passed）。
- `--retry-failed` 与分片模式不兼容：WARN 披露后忽略（判定按首次结果）。

## D3 WP6 runner 报告由真实 quick 车道 + WP3 真实 backend 车道合成（不跑第二遍后端全量）

gen_release_readiness 要求单一 runner-report 同时含两车道证据（顶层 `lanes` 列表中各含
`{"lane": ..., "ok": ...}`）。任务书同时硬约束「后端全量只跑 WP3 这一遍」，且 WP3 之后
runner 代码与 python_exec 债务已演进（保守全局输入指纹会使 WP3 旧工件全部不满足 resume），
因此 WP6 **不**再启动六片全量，也不伪造后端重跑：
1. 单独运行 `python scripts/quality_runner.py quick` 取得真实 quick 车道报告（`ok` 以退出码为准）；
2. 从 WP3 归档的 `runner-report.json` 提取真实 backend 车道报告（含六片计数、退出码、
   未运行的 combine 与 fail-closed 原因），原样保留其 `ok=false`；
3. 按 `quality_runner.py` 自身的报告 schema 合成 `lanes=[quick_report, backend_report]` 写入
   `.agent-work/quality-v2/runner-report.json`，并保留 `lanes_run`/`total_s` 字段（`total_s` 如实
   记两条车道各自实测耗时之和，另在说明字段写明 backend 证据来源为 WP3 单次全量）；
4. 将 `runner-report.json` 副本归档到 `evidence/wp6/`，再运行
   `gen_release_readiness.py --runner-report ...` 取得本地判定（预期 `NOT-READY`，因为
   backend `ok=false`），记录 verdict 与文件 SHA-256 后立即 `git checkout --` 还原
   `docs/integration/RELEASE_READINESS.{json,md}`。

## D4 若 WP4 修改 app 代码，派生文件再生成提前到 WP6 之前

quick 车道含 `check_generated_staleness.py` 与 manifest/drift 闸；WP4 若触碰 app 面，先按
生成脚本头注顺序重生成派生文件（lock 若被动则还原）再跑 WP6，避免 quick 因过程性漂移红。

## D5 断点恢复（WP3 中断后）

用户中断导致 WP3 后台任务在分片 2 结束后被终止（日志无 rc/traceback，进程消失）。为同时满足
「不重复启动第二份后端全量」与「六片完整实测」，分片模式新增 `--backend-resume`：
每片完成后原子写 `.agent-work/quality-v2/backend-shard-state.json`；复用前核验
coverage-manifest 的 shard/commit/run_id/test_outcome、`.coverage` sha256 与 junit 计数
完全一致。分片 1/2 状态从真实工件重建并核验（`STATE_OK`），恢复运行只新增分片 3–6。
`--backend-rerun-shards 3,4` 可在恢复模式下强制重跑指定片，供 WP4 定向清偿使用。
默认不启用恢复，首次运行行为不变。独立 review 后补强：复用前重新生成清单并核验
`manifest_sha256`，同时计算保守全局输入指纹：遍历当前仓库全部相关文件（含未跟踪源码），
仅排除运行时缓存、依赖安装目录、构建产物与本地证据目录。任一相关输入新增/删除/编辑使
所有旧片失效；本轮启动、每片启动与每片结束指纹必须一致，否则该片失败。分片子进程在
未显式设置时固定 `PYTHONHASHSEED=0`（显式数值 seed 原样保留）。子进程超时与 Ctrl-C/SIGTERM
中断均 kill 整个进程组，避免旧 worker 污染恢复轮。

## D6 rehearsals / scratch 全部放 /tmp（wp1-collect 例外，在 .agent-work 下、gitignored）

## D7 debt_ratchet 残余按当前占用面重新归属（WP4）

分片 4 的 JUnit 是 runner 静默 `except` 修复前的现场；修复后复扫确认 runner 项已消失。
剩余项逐路径对照当前任务书占用面后，只有
`app/services/workflow_runtime/notification_delivery.py:664` 属 P4，只标注不修改；不存在 P5/Pi
残余。`app/services/python_exec/{replay,run_compare,to_workflow}.py` 与
`tests/unit/python_exec/test_runs_queued_lease_renewer.py` 均未被 P2–P5 占用，按「其余失败在本分支
修掉」清偿：补 7 个函数参数注解、3 个精确 FlowGraph TypedDict、2 个显式断言。债务基线只减不增，
不更新基线、不加豁免。P4 的 1 个 per-file 注解缺口若仍阻塞 `ci-local.sh --fast`，如实记录为占用面
外部依赖，不以越界修改或放宽棘轮换取通过。
