# DECISIONS — GOAL-20261219-P1

## D1 漂移清单收缩：6 项 → 实际 1 项 + WP3 二次触发
任务书所记 6 项漂移是 12-18 P5 波时点快照；12-18 晚合并的 6 个 PR 已把
RELEASE_READINESS / QUALITY_MANIFEST / CANCELLATION_COVERAGE / DETERMINISM /
generated-artifacts.json 清零，开局只剩 lockfile-freshness。WP3 的 app 改动
会二次触发 RELEASE_READINESS 与 strict-tool-manifest 指纹过期——按依赖序在
全部代码改动完成后一次性重生成（refresh 全量 + gen_release_readiness +
staleness --update），不逐轮反复刷。

## D2 锁文件重编译只接受新鲜度差异
4 包 diff 逐行核对：cuda-pathfinder 1.10.0→1.10.1、filelock 4.6.2→4.7.0、
regex 2026.12.10→2026.12.19（日期版本码）、starlette 1.11.0→1.11.1——全部
补丁/次位级，无大版本跳变；starlette 是 requirements.txt 显式 `>=1.3.1`
浮约束。二次重编译字节稳定（仅 uv 头注释含 -o 路径不同，被 `-I '^#'` 滤除）。

## D3 production.yml 锁文件步骤：`diff -q` → `diff`
保留步骤级 `continue-on-error: true`（非阻塞语义不变、uv pin 0.13.1 不变），
只去掉 `-q`：失败时输出逐行差异（包名 + 新旧版本），`-I '^#'` 保留。
改动前后输出对比已存档（BASELINE/PR_BODY）。

## D4 god-module 拆分取「纯数据/纯函数叶子模块 + 原名重导出」
- `agent_pi_bridge.py` 5228→5188（基线 5164，slack 带内）：超时常量块迁
  `app/pi_bridge_timeouts.py`。测试经 `monkeypatch.setattr(bridge_mod,
  "PI_*", …)` patch 桥命名空间——桥内代码读桥的模块全局，from-import
  保名后 patch 路径行为不变（tests/test_pi_bridge_lock.py 实测通过）。
- `pi_agent_harness.py` 2305→2255（基线 2212，slack 带内）：#797 保留投影
  纯函数段迁 `app/lib/harness/retention_projection.py`。tests/unit/
  test_audit2_perf.py 经 `harness_mod._slim_args_for_retention` 访问——
  重导出保名。
- 不拆行为复杂面（PiBridge 类、事件泵），最小拆分只消 slack 超限。

## D5 `check_generated_staleness.py` 补 `--check` 显式旗标
任务书验收命令含 `--check`，脚本实际无此旗标（默认无旗标即检查；12-18 P1
review P3-6 已指出措辞问题）。派生文件生成脚本归本目标所有 → 加显式
`--check` 别名（与 `--update` 互斥，parser.error），默认行为零变化。

## D6 dict_str_any 收敛走「接缝具名化」（棘轮文档 sanctioned 路径）
- `CurrentUser = dict[str, Any]` 落在 `app/core/auth.py`（get_current_user
  系列返回的真实消费形态）；project.py 48 处 / model_authoring.py 18 处
  user-principal 注解改写（另 3 处非 user 形态的 helper 参数注解不动）。FastAPI 对 `Depends()` 参数注解不做校验消费、
  运行时别名与原注解同一对象——零行为差异；app/core 在 mypy files 内，
  `python -m mypy` 实测 Success。
- `JsonPayload = Dict[str, Any]` 落在三个 schema（project /
  feature_proposal / session_context_views）：字段均为「自由结构 JSON 对象
  载荷」同一概念（仓内同款先例：field_compute_schema.py 六个
  `*Response = Dict[str, Any]` 别名）。pydantic 解析别名与字面类型同一，
  校验/序列化零变化（模块导入 + 定向 API 测试实测）。
- 不动 P2–P7 占用面文件；剩余高频文件（data_fabric、mapspec/intents 等）
  不碰——需 −128 实得 −180 即止，不做大面积扫荡。

## D7 本机工具与 CI pin 的版本差
mypy 本机 2.4.1 vs CI pin 2.3.1、ruff 本机与 CI 同 0.16.8、uv 同 0.13.1。
mypy 差异为常量（master 与本分支同受影响），且改动面（auth.py 别名）在
2.4.1 下 Success；CI 侧以真实 lane 为准（不等待）。

## D8 Debt Ratchet 基线下调范围
只下调 WP3 触及类到实测值（dict_str_any 9474、except_silent 352、
unannotated_defs 1866、pct 6.97）；except_silent/unannotated_defs 的逐文件
下调条目是 master 既有余量（先前 PR 修了代码没降基线），如实贴合实测；
god_modules 基线值不动（slack 带语义）；frontend/assertless 非本波面不动。
格式保持原样（indent=2、原键序、条目排序）使 diff 仅含下调行。

## D9 python_exec 三文件的触及依据（边界例外，显式登记）
任务书 WP3 明确把 `python_exec/runs 1 > 0` 与 except_silent 354 类列为收敛项
（逐类必须含 `_sandbox_entry.py`×2、`runner.py`×1 才能归零）；与「不改 P5
python_exec 文件」的一般边界冲突时，取具体条款优先。改动全部为注解补齐、
探针结构化与 debug 日志，零行为变更（tests/unit/python_exec/ 108 passed，
known-red 的 test_runs_sandbox_e2e.py 归 P5，不在验证面）。PR body 明示
合并顺序与该例外。

## D10 WP4 不等待、不监视
三条头部运行两次单次读取均 queued（入队 2.5h+）；如实标注「未完成」，
失败步骤与错误行如实写「无（未开始执行）」，后续波次单次重读。

## D11 时区口径与 CHANGELOG 区间修正（review 清偿）
- 仓库 git committer date 为 +0800：本波初稿把墙钟误标 UTC（P1-1）。已全部
  按 −8h 修正为真 UTC（#2471 2026-12-18T15:55Z；12-18 波 2026-12-19
  10:49–11:04Z；本波读取 13:33Z/13:41Z/13:43Z），与 0.1.17 节既有口径一致。
- 任务书口径「0.1.17 之后 = #2471–#2477 共 7 个」与 master 实况不符：
  0.1.17 的区间 `b828b3f90..origin/master`（9 merges）已含 #2471（其「安全
  热修（2 条）」节明列）。0.1.18 区间改取 `fe917e044..origin/master`
  （6 merges，条目 6=6），#2471 以注脚说明归属 0.1.17——去重优先于任务书
  快照（P2-1 清偿）。

## D12 拆分后的 logger 名披露（review P3-2，不改行为）
`_env_float_drain` 的 CONFIG-04 warning 由 logger `app.agent_pi_bridge` 变为
`app.pi_bridge_timeouts`（代码随常量块迁移）。经 grep 核实无测试/代码断言该
logger 名；仅运维侧按 logger 名过滤的仪表盘需知悉。
