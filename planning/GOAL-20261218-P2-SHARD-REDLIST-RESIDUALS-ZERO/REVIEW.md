# REVIEW — GOAL-20261218-P2-SHARD-REDLIST-RESIDUALS-ZERO

## 独立对抗 review（2026-12-19）

- 范围：`origin/master fe917e044...HEAD`，只读审查产品/测试/派生物/planning 证据。
- 初审：**P0×0 / P1×2 / P2×5 / P3×1**。
- 结论：产品改名、契约快照和派生物内容基本正确；P1 测试隔离缺陷已修，P2 全部处理或明确归属。

| ID | 优先级 | 问题 | 处置 |
|---|---|---|---|
| R1 | P1 | 共享 registry 泄漏 cap_o02 的 EXTERNAL_UNAVAILABLE descriptor cache | cap_o02 改 `_registry(fresh=True)`；cap_o03 同样独立；文件 22 passed |
| R2 | P1 | `_embed_state` 复位未持锁、未阻止 lifespan 预热线程，竞态仍可复现 | 测试基线 `GIS_TOOL_SURFACE_WARMUP=0`；复位与检索器同锁；topology+retrieval 配对 48 passed |
| R3 | P2 | 全局 `gc.freeze()` 范围过大、可能掩盖 import 期泄漏 | 改默认关闭、仅 `PYTEST_GC_FREEZE=1` opt-in；GC 敏感测试 4/7/7 passed |
| R4 | P2 | map intent 断言由精确前三键弱化为相对顺序 | 改更强精确四键前缀 `domain/count/pi_activation/next_action` + `next_action<tools`；11 passed |
| R5 | P2 | artifact_graph 未显式声明 manifest 的全部真实输入 | 修正根因叙述；依赖图补齐归 P1 派生工具链后续，本波不越界改 |
| R6 | P2 | debt_ratchet 披露不完整、有非禁触可收敛项 | baseline 路径等值迁移；expression_constraint/task_chain/skill_jobs.store/series_production.tasks 4 个纯注解收敛使 unannotated_defs 1874→1870；余债逐文件归属 |
| R7 | P2 | PR_BODY 有未支持验收声明、WP6 未更新 | 最终分片后回填六分片表并重写红灯清单；本文件同步记录 |
| R8 | P3 | 注释把 D09 新键写成 on_demand_activation | 更正为实际产品键 `pi_activation` |

## 边界核对

- 未触及 P1 工作流/分诊/CHANGELOG、P3 #2469/#2470 产品面、P4 frontend/e2e、P5 数据访问/PMTiles、P6 vendor/Pi/model_runtime 等禁触文件。
- 允许面内的派生刷新、测试 harness、模型登记、红灯相关产品改名与纯注解收敛均已记录来源。

## 二次 review（R1–R8 修正复核）

- P0×0；P1×1（`app/api/routes/series_production.py` 属 #2469 禁触面，已撤回两处注解）；P2×1（WP6 尚未落地，最终分片后立即重写）；P3×1（PR_BODY 缺可原样复跑命令块，收尾补）。
- 替代收敛点：`skill_jobs/store.PreparedStore.__init__` 与 `series_production/tasks._run_async`（均非 #2469 文件）；`unannotated_defs` 仍为 1870，`dict_str_any` 仍为 9641。相关测试 9 / 20 passed。
- 边界复核：`git diff origin/master -- app/api/routes/series_production.py` 为空。

## 最终六分片与新增披露处置

- 分片 1 A/B（opt-in `PYTEST_GC_FREEZE=1`）：各 2 failed / 6570 passed / 24 skipped，崩溃特征 0/0，失败集一致为 P6 Pi SSE ×2。
- 分片 2/3/5/6（6 为修正后补跑）：1/2/4/3 failed，崩溃特征均 0；失败全部归属 P1/P3/P5/P6。
- 分片 4 首轮 5 failed，其中新披露 `scenario_candidates` 顺序断言过期：产品按 `(created_at, candidate_id)` 排序，测试只按 candidate_id。已同步测试契约，`-n 2` 文件 13 passed；修正后分片 4 补跑 **4 failed / 6106 passed / 36 skipped**，崩溃 0，scenario_candidates 已消失。
- 最终七遍合计 45056 passed / 18 failed / 226 skipped / 6 xfailed；失败去重 16 项，全部具名归属 P1/P3/P5/P6，无归属 = 0。
- 精确负载 6 项 `-n 2` 连续两遍验收时捕获 `test_delayed_heartbeat_reclaim` 中间态断言过期：`coord.tick()` 可同 tick 完成，旧断言不允许 `completed`。已修正允许集合，后续终态 `completed` 断言原样保留；修正后连续两遍 6 passed ×2，分片 6 补跑 **3 failed / 5531 passed / 35 skipped（28:54）**，崩溃 0，失败集不变。
- 最终修改子集（20 个显式文件 + `tests/unit/series_production/` 目录，含 geocompute）连续两遍 **380 passed / 1 skipped ×2**；auth/import/结构门 66 passed / 1 skipped。
- 末轮追加 geocompute 全文件 9 passed、capability oracle 22 passed；最终态质量派生物五闸 24 passed、结构性能门 7 passed / 1 skipped。debt ratchet 仍为纯净 master 已有的 9641>9526、359>354 与 P3/P6 per-file/god_modules 余债；修改文件 Ruff 全通过，全仓仅 #2469 禁触文件 1 个 DTZ001。

## 最终独立 review

- 最终只读对抗 review：**P0×0 / P1×0 / P3×2**。
- P3-1（PR_BODY 测试文件数量/索引描述不准）→ 注释改为「19 个显式文件 + tests/unit/series_production/ 目录」；末轮加入 geocompute 修正后同步为 20 个显式文件。
- P3-2（debt_ratchet 摘要遗漏 series_production 2>0）→ PR_BODY 验证摘要与残余风险已补全（68719626c）。
- 边界复核：`git diff origin/master -- app/api/routes/series_production.py` 为空；与 #2469 文件面零重叠。

## 遗留 P2（有归属，不在本波越界处理）

1. `app/lib/quality/artifact_graph.py` 对 manifest 输入声明不完整（tests/ 与全部 registry 未显式覆盖）——归 P1 派生工具链。
2. `debt_ratchet` 的 dict_str_any/except_silent/god_modules 余债含 P3/P6 禁触文件——逐文件表见红灯清单 §四。
3. GC pass 段错误的具体损坏对象未定；opt-in freeze 仅为缓解，根因取证方法见红灯清单 §三。
