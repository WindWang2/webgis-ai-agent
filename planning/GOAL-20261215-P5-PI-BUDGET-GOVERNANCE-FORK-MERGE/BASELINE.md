# BASELINE — GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE

- 基线 commit：`314a441fa`（origin/master，2026-12-15；实测未前移）
- vendor pin：v1.8.0（gitlink `867444aa6`）· floor：v1.5.1（均不变）
- 实测时间：2026-12-16 ｜ 环境：`.venv`（Python 3.12）· node v24.21.0
- 测量单一来源：`app/services/chat/pi_surface_budget_report.py`（与
  pi_doctor / 端点 / 前端 / 闸同源）；量纲 = `len(json.dumps(...,
  ensure_ascii=False))` **字符数**（历史口径名 "byte" 实为字符数）。

## 1. pi_doctor 基线（改动前，实测原样输出）

```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ surface    PASS  675 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=675; exposure direct=7 deferred=668; strict_ratio=638/675 (94.5%); strict_upload_eligible=638 optout_transform_unsafe=0; strict_upload_eligible_ratio=0.945; constrained_sampling_enabled=true; constrained_sampling_ratio=638/638 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=1.0 (chaos 55/55; sample_source=chaos); cache_hit_rate=unavailable (OperationalError); provider_switch_count=0 (decision_log); provider_switch_attributed_ratio=unavailable
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
✔ continuation PASS  restore seam supported (entries: 4); export_import_check=ok; fork_seam=supported
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```

任务书口径修正：#2446 时代的 `strict_upload_eligible=637/672` 在本树实测为
**638/675**（投影面 675 工具：direct 7 + deferred 668）—— 以代码实测为准。

## 2. 两道 schema 预算实测（改动前 / 改动后）

改动 = ADR-0347 三件套（装入保留带默认 1KB + 说明压缩 + 护栏）。
「改动后」为同一测量源的实测（贪心均衡口径，非冻结名单）。

| 面 / case | 预算 | 改动前占用（余量） | 改动后占用（余量） | 改动后被挤出（tier-2 前 8 / 动态面计数） |
|---|---|---|---|---|
| tier-2 no_domain | 18432 | 0（**18432**） | 0（**18432**） | 0 |
| tier-2 network_turn | 18432 | 18274（**158**） | 16938（**1494**） | 9 件：service_area_simple, plan_route, search_transit_route, network_shortest_path, network_temporal_inspect, network_temporal_route, network_temporal_accessibility, od_flow_edges, network_service_coverage_consistency |
| tier-2 multi_domain（自适应 24576） | 24576 | 24434（**142**） | 23535（**1041**） | 220 件（packed 22 不变，count 门 55 不涨） |
| tier-2 mapspec 跟进（「把这个图层删掉」） | 18432 | 18168（**264**） | 17233（**1199**） | 172 件 |
| 动态面 no_domain | 32768 | 32693（**75**） | 31596（**1172**） | 7 件 |
| 动态面 network_turn | 32768 | 32750（**18**） | 31495（**1273**） | 8 件 |
| 动态面 multi_domain | 32768 | 32647（**121**） | 31373（**1395**） | 12 件 |
| 动态面 golden_export（「把地图导出成图片」） | 32768 | 32420（**348**） | 31620（**1148**） | 7 件 |

**任务书验收口径**：「tier-2 余量 ≥ 1 KB、动态面余量 ≥ 1 KB（贴前后值）」
—— 全部 canonical/边缘面在改动后 **≥1024 字符**（表见上）；余量由装入
保留带按构造保证（贪心在 `预算 − 1024` 收口），不是冻结名单口径。改动前
「≥1KB」在任何有候选的面上不可达：贪心回填把余量钳在
`min(未装入候选 schema)` 以内（实测：network 716、mapspec 284、golden
424）——这是「把临界余量变成可维护预算」必须走保留带机制的实证依据
（详见 DECISIONS.md D2）。

### structural gate（tests/quality/test_structural_perf_gates.py，基线文件零改动）

| case | 基线 chars | 改动前实测 | 改动后实测 | 判定 |
|---|---|---|---|---|
| no_domain_first_turn | 20195 | 19166 ✔ | 19166 ✔（33 count） | PASS |
| network_turn | 35755 | 34726 ✔ | 33608 ✔（48 count） | PASS |
| multi_domain_turn | 39467 | **39940 ✘（+473，#2446 自认基线即红）** | **39336 ✔**（55 count 不变） | PASS（基线未上调） |

`pytest tests/quality/test_structural_perf_gates.py`：改动前 1 failed →
改动后 7 passed 1 skipped（`structural_baselines.json` 在 git diff 中零改动）。

## 3. 工具说明长度（护栏前后）

护栏上限：tier-1 ≤ 512 / tier-2 ≤ 640 字符（依据见测量模块 docstring）。

| 工具 | 层级 | 改动前 | 改动后 | 处置 |
|---|---|---|---|---|
| webgis_component_update | t2 | **1307** | **615** | 压缩：逐案例举例段删除（Args Field descriptions 已承载），语义约束全保留（单组件突变/多实例显式 id 规则/注记与插图形状/乐观并发） |
| spawn_subagent | t2 | **1009** | 压缩（<640） | role 预算清单移入 role 参数描述（模型仍可见），何时用/不用收紧 |
| vector_change_proposal_create | t2 | **804** | 压缩（<640） | 中英双语去重，英文检索词句保留 |
| 其余注册面工具 | — | — | 全部 ≤ 上限 | `--check` 实测 0 违例 |

压缩后面内效果：动态面 network 占用 32750→31495 的贡献之一；
`finalize_display` 描述按其冻结注释**未动**。

## 4. 分叉族合并基线（改动前 = 无合并能力）

- 12-13 波把跨分叉族会话合并列为未入选候选；`session_fork.py` 只有
  fork / fork-compare / fork-tree，无 merge。
- 改动后：`POST /chat/sessions/{id}/fork-merge` + 服务层
  `merge_fork_sessions` + `artifact_registry.merge_session_artifacts` +
  `session-fork:merge-index` 幂等账；16 用例全绿（清单见 §23.4）。

## 5. 哨兵基线（WP7）

- 改动前最新哨兵节：SENTINEL §10（12-15，main=`036562183`）。
- 本波复跑：main=`43445a305`（v1.10.0-1586，无正式 tag）领先 3465
  commits / 5734 files；协议四文档零 diff；隔离构建 PASS + doctor 全
  PASS + 契约 23 passed → **不升 pin、不改 floor**；新节 §11，报告原文
  `sentinel-v1.8.0-to-main-20261216.md`。
