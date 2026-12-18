# DECISIONS — GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG

## DEC-1：R2 规则覆盖默认分支上的 schedule/dispatch 运行（任务书「master push 运行」的口径扩展）

任务书字面是「master push 运行的提交不是当前 origin/master 头部」。实现为：head_branch = 默认分支的全部活动运行（push/schedule/workflow_dispatch）按 SHA 与 origin 头部比较。依据：schedule 运行的 head_branch 恒为默认分支、无 PR 可反查，只能按 SHA 判新度（两个只读 subagent 之一线上实测确认）；12-16 分诊实测取消的「被取代的旧 master 提交」正是 schedule 运行（Pipeline 49803695840）。schedule@tip 不受影响（判保留），与「不取消当前头部的运行」边界一致。

## DEC-2：R1 取「分支最新 PR（编号最大）」判定

同分支历史上可有多个 PR（subagent 实测 `gh pr list --head <branch> --state all` 语义）；取编号最大一条的 state 判定，避免分支复用时误杀 OPEN PR 的运行。无 PR 的分支（release/** 等）保守保留。

## DEC-3：脚本分层 = 纯函数（parse_active_runs / triage）+ 薄 IO 封装（gh_*）

测试经 `importlib.util.spec_from_file_location` 加载脚本模块、monkeypatch `gh_*` 薄封装与注入 `latest_pr` 查询函数，夹具内联、零触网。注意：模块须先注册 `sys.modules` 再 `exec_module`（否则 `@dataclass` 解析注解抛 `AttributeError: 'NoneType' object has no attribute '__dict__'`）。

## DEC-4：lockfile-freshness 漂移用工具 `--lock` 面重编译（吸收 19 个上游 patch/minor 上移）

时间耦合闸（上游 PyPI 发版即红）是设计语义（docs/quality/README.md 明文）；12-15 重编译后 5 天窗口内上游发版属预期漂移。相对 origin/master 的累计 diff 共 **19 项版本前移（全部 patch/minor**：fastapi 0.168.1→0.168.3、torch 2.15.0→2.16.0、uvicorn 0.57.0→0.58.0、filelock 4.6.1→4.6.2、platformdirs 4.15.1→4.16.0 等）**+ 2 处 via 重挂**（nvidia-cublas / nvidia-cusolver 的依赖来源 `# via cuda-toolkit → torch`，非版本移动），无大版本、无反向回退。分两次时间耦合刷新（初次 17 项版本前移，收尾前因上游发版再吸收 3 项）；`check_dependency_consistency.py` 复跑 exit 0。requirements.lock 是派生文件，不在 P2–P6 占用面。

## DEC-5：RELEASE_READINESS 自引用不动点配方

其内容内嵌 `check_integration_preflight.py --report` 证据，其中「手改检测」对比账本记录哈希 vs 实际内容；每次再生都会使两者错位一轮。收敛配方（实测两次迭代后 `gen_release_readiness.py --check` exit 0）：`regen → check_generated_staleness --update → regen → --update → --check`。NOT-READY + lanes not-run 是本机不跑全量车道的诚实状态（--check 只做归一化字节闸、不要求 READY，commit 字段已剥离比对）。

## DEC-6：WP6 补账 = 5 完结行 + 1 补账核验行（沿 12-13/12-14 先例）

任务书验收「新增 5 行」按**完结行数**口径计（12-13 波补账同款先例：核验行自证计数、不计入任务口径）；diff 纯追加（+18 行，0 删改），grep 实测五个目录此前完结行计数为 0。

## DEC-7：master 基线 ruff 红灯（#2457 残留 DTZ001）不动，归属并行 P3 波

`tests/unit/python_exec/test_runs_orchestration.py:314` 的 DTZ001 在 master 基线即红（CI pin ruff 0.16.8 与 venv 0.17.6 双确认；其合入时 Pipeline 被取消、无人看到红灯——恰是本波「门禁不可信」主题的又一实证）。但该文件属并行 P3 波的 python_exec 占用域，任务书边界「越界即不合格」优先于验收命令的绝对退出码：本波不改该文件，ruff 全目标结果如实记录为 exit 1（唯一违规、基线已有、非本 PR 引入），本 PR 改动面 ruff exit 0，PR body 披露并归属 P3 清偿。

## DEC-8：WP3 契约面 = 双快照测试 + refresh --check（零手改快照）

`expose_headers` 是 CORSMiddleware 运行时 kwarg、不进 `app.openapi()`（快照内 0 处 expose 字样，subagent 实测）；因此 OpenAPI/字段契约/realtime 快照预期零漂移，契约流程以「双快照测试通过（字节闸含 BREAKING 分类、本波漂移 0）+ refresh --check exit 0」收口，不手改任何派生快照。

## DEC-9：--apply 执行时点 = 独立 review 通过后、PR 创建前，一次性执行

按协议第 6 条：执行前清单已写入 PR body；执行对象仅为清单内 5 条 R1 过期运行；头部运行（49756620547/49809795630）与 open PR #2462 的运行不在清单、绝不触碰。
