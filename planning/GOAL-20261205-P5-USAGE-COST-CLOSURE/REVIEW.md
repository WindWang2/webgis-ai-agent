# REVIEW — GOAL-20261205-P5-USAGE-COST-CLOSURE（ADR-0329）

- Reviewer：独立只读 review subagent（general-purpose，独立上下文，与实现者不同）
- 审对象：reviewer 起点 663e18eac；清偿复核实读 0a9a15712；**终版判定 ACCEPT（P0/P1/P2 清零）**，合并以最终 HEAD `4894f6258` 为准
- 计数：P0 ×0 / P1 ×1（已清偿）/ P2 ×2（已清偿）/ P3 ×7（已清偿或注释化/记录）

## 硬闸核验（reviewer 实测）

- 越界：`git diff --name-only fdb208fb4..HEAD` 全部在允许清单内；migrations/frontend/CHANGELOG/.github/app/api 其它/app/tools/provider.py/strict_compat/pi_doctor/atlas_jobs/strict-tool-manifest.json **零触碰**。PASS
- 契约零漂移：合流披露走 `extra="allow"` 未声明键 + `continuation`（Dict）内加性键；schema 文件零改动；api_contract 仅 `test_all_json_endpoints_have_response_model` 败 = 干净 fdb208fb4 同败（继承基线红）。PASS
- 测试质量：15→16 用例真断言（手算算术无自证循环）；四态各 1；幂等重放 + 跨会话隔离；runtime usage_summary 经 `get_session_runtime` 真调；typed 投影封闭键集断言。PASS

## 逐条清偿（终态 HEAD）

| # | finding（reviewer 原文要点） | 清偿 | 验证 |
|---|---|---|---|
| P1-1 | 合流段 Pi 分支把宿主 None + Pi 全缺价翻成 0（违反缺价不出 0 红线） | `session_usage_summary` Pi 分支改仅当 `cost_entries.provider+estimated > 0` 才并金额 | 新增断言：Pi 全缺价 → cost `None` + `unknown`、token 合流照常；套件 22 passed |
| P2-1 | persist exists-check 与 insert TOCTOU：并发败方 IntegrityError 被误报失败 | 捕获 `IntegrityError` → 幂等命中返回 True（debug 日志），其它异常仍 error+False | 套件回归通过 |
| P3-1 | `requested_model` 参数收下不落盘 | 写入 `usage_json["requested_model"]`（有界词） | 套件回归通过 |
| P3-2 | `session_usage_projection` 读路径经 `ledger_for_session` 向 LRU 插空台账、可驱逐活跃会话 | 改纯读（`_LEDGERS.get`，不再插条目）；从未观测会话与空台账同形 `available=false` | diagnostics/runtime view/integration 88 passed（回落路径行为不变） |
| P3-3 | 无归属时双层重复 INFO 日志 | 删 transport 侧重复层，保留 `record_out_of_band_call` 单点 | 代码核对 |
| P3-4 | 测试文件一处并行粘连行（合法但丑） | 拆回标准两行 | ruff + 套件通过 |
| P3-5 | `usage_recorder.count` 是环窗口计数（≤64）易误读为累计 | 块内加注释明确窗口语义（不改键名 —— 消费方零破坏） | 代码核对 |
| P3-6（记录） | ①review 起点 commit 曾带跨会话幂等缺陷，review 期间已修（实现者自查 + reviewer 确认），**合并以最终 HEAD 为准**；②review 期间工作区曾见未提交编辑/SyntaxError —— 为 reviewer 读到实现者 mid-edit 状态，已全部完成提交 | 最终 HEAD 全量提交；Oracle 子集连续复跑通过 | `git status` clean、22 passed ×多遍 |
| P3-a（终版新观察） | `out_of_band_turn_id` 长度算术：caller 上界 64 时合成 id 最长 101 > 列宽 64（今日安全仅因 caller 是 ≤16 的代码字面量；未来长词会 Postgres DataError） | caller 裁到 27：`4+27+1+32=64` 恰为列宽上界 + 新增长 caller 断言锁定 | 22 passed + ruff 0 |
| P3-b/c/d（终版复核） | b=粘连行（已在 9d6d123af 拆分，reviewer 复核时点早于该 amend）；c=count 窗口语义（docstring 已注明，接受）；d=合并以 amend 链最终 commit 为准 | 已处理/接受；最终 HEAD `4894f6258` | — |

## Reviewer 终版复核要点（0a9a15712 实读 + 实测）

- 归属链无缺口：`map_plan_tools.py:182`（scope=sid）→ wiring `bind_out_of_band_scope`（全 app/ 唯一 `.assist(` 调用点）→ `pi_decision.py:466` 唯一 classify 调用点（无重试、in-flight 去重防双跑）→ HostDecisionTransport（唯一生产构造，kill-switch 门控）；ContextVar 覆盖整个 await 同一 task，无泄漏。
- P1/P2 清偿逐项实读确认：Pi 金额计数门（host=provider + pi=全 unknown → mixed 且金额不翻转的边角无新问题）、IntegrityError 幂等面即 `uq_cur_turn_seq`、projection 纯读两侧消费行为不变（90 邻接测试过）、requested_model 有界落盘、日志单点。
- api_contract：仅 `test_all_json_endpoints_have_response_model` 失败，与干净 fdb208fb4 逐字同败（继承基线红）。
- **终版结论：ACCEPT（P0 ×0 / P1 ×0 / P2 ×0；P3 均清偿或注释化/记录）**。

## 实现者自查先于 review 修复（reviewer 确认为亮点）

1. 幂等域补 session 维度（turn_id 全局唯一约束下跨会话同 event_id 的误判重放）+ 跨会话隔离断言。
2. `out_of_band_usage_totals` 的 SUM 去 COALESCE（全缺价保持 None，不显示 0）。

## 未清偿项

无 P0/P1/P2 未处理；P3 全部清偿或注释化。基线红两项（`test_response_model_coverage` 端点缺 response_model、workflow 测试 F401）不属本目标产物/已顺带清，归属与理由见 PR_BODY「验证命令」节。
