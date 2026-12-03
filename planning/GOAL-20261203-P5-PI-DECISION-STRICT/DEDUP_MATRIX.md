# DEDUP_MATRIX — GOAL-20261203-P5-PI-DECISION-STRICT

> 与并行波次 / open PR / 已合并工作的重叠核查（2026-12-04 实测）。

## 基线偏移对占用面的影响

任务书快照基于 `bf00e4a10`；执行时 origin/master 已前移至 `ca20baee6`
（merge-base 仍为 bf00e4a10，线性前移）。**#2344/#2343/#2345 在此前移中
已全部合入 master**——它们原占用的 `index.mjs`/`pi_post_dispatch.py`/
`model_authoring_tools.py`/`task_data_supply_tools.py`/`data_fabric/*`/
`requirements*`/`pyproject.toml` 已是 master 内容。本目标仍按边界保守
不触碰这些文件（排除名单维持：model_authoring/task_data_supply 两族
不注解，实测均为 0 违规，不影响交付）。

## 现存 open PR 对照（gh pr list 实测）

| PR | 波次 | 占用面 | 与本目标交集 |
|---|---|---|---|
| #2347 | P1 基线门禁收口 | CHANGELOG.md、ADR-0301/0305/0308-0311、journey 测试、XFAIL_LEDGER、workflows、check_dependency_consistency.py | **零交集**（本目标的 ADR-0318 是新文件；矩阵 C20 段、pi_doctor.py、pi_decision*、test_pi_native_surface.py 均不在其 54 文件清单内） |
| #2348 | P3 制图出版链 | cartography/atlas/print 链 | **零交集** |

## 并行 prompt 波次边界（任务书约定）

| 波次 | 所有权 | 本目标处置 |
|---|---|---|
| P6 | `continuation_checkpoint.py`、`pi_event_mapper.py`、`pi_rpc_client.py`、新建 `docs/PI_UPSTREAM_SENTINEL.md` | 未触碰 ✓ |
| P1 | 3 个旅程测试环境行、CHANGELOG.md、xfail 台账 | 未触碰 ✓ |
| 本目标 | 矩阵 C20 段、`scripts/pi_doctor.py` surface 域、`pi_decision*`、`test_pi_native_surface.py`、ADR-0318、五族工具注解 | 独占 ✓ |

## 与已合并工作的去重

- 决策辅助出题/验题/闸（`pi_decision.py`）= goal-pi-native-decision-
  governance WP2 既有产出，本波**只接传输不重写编排**——`DecisionAssist`
  语义、reason 词表、闸函数全部原样消费，新增面仅 transport 实现与
  additive 披露字段。
- `query_local_poi` typed args_model = 同期 WP3 既有产出（bare 清零），
  本波在其上做 bbox/subtype 等价投影，`test_pi_schema_poi_typed.py`
  既有断言零改动通过。
- strict 谓词移植 = 既有测试资产，本波上移共享模块（行为逐行保持），
  非重写。

## 结论

无重复建设；与现存 open PR（#2347/#2348）文件级零交集；分支可安全
rebase origin/master。
