# LEDGER — 2026-12-19 P2 分片残余归零

格式：`第N轮 | 改动 | 验证结果 | 判定 | 下一步`

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-20261219-p2` @ `d8cd41025`；venv(uv, py3.12) + requirements-dev(-c lock)；frontend pnpm install；开局三读（master 无前移、open PR/issue 0、红灯清单+规划文档） | — | 完成 | WP1 |
| 1 | WP1 基线复核：12 文件定向运行（16 项去重） | 仍红 12：Pi×7、chaos×1、capability×1、guardrail 分片红×2（单文件绿）、debt×1；部分清偿 foundation_v2（2→1）；已清偿 cancellation/determinism（#2473–#2477 跨波） | 完成，BASELINE.md 对账表落盘 | WP2 |
| 2 | WP2（1a/1b）`test_pi_sse_idempotency.py` 两用例脚本补 text_delta（D04 `31119bbcd` 空响应守卫；断言零改动） | 文件 5 passed | 通过 | WP2 续 |
| 3 | WP2（2）`test_pi_stream_nonstream_parity.py` fake_request 补 text_delta（同 D04） | 文件 8 passed | 通过 | WP2 续 |
| 4 | WP2（3）`test_pi_turn_state_machine.py::_feed_tool_turn` 补 text_delta（同 D04，共享喂入器单点修） | 文件 19 passed | 通过 | WP2 续 |
| 5 | WP2（4a/4b）`test_pi_bridge_nested_no_progress.py`：D03 `3b6b67b8d` 只读豁免后，顶层改用 `qa_mutate`(state_mutation)，嵌套保持 `qa_read`(pure) | 文件 3 passed | 通过 | WP2 续 |
| 6 | WP2（5）`test_review_settle_timeout_bridge.py` 流式脚本补 text_delta（D04 只改流式泵；拒答降级腿需 completed 态） | 文件 2 passed | 通过；**WP2 7/7 清偿** | WP3 |
| 7 | WP3 chaos `_hyper_stale_find` 补 `cutoff` 形参并同口径转发（#2469 SELECT/UPDATE 共用 cutoff）；worker-loss 用例播种真实陈旧心跳（heartbeat_age_s=2×300s）；新增竞态用例 `test_sweep_loses_race_to_concurrent_heartbeat`（find_stale seam 注入 SELECT→心跳→UPDATE 交错） | `test_chaos_v3.py` 8 passed（105s） | 通过 | WP4 |
| 8 | WP4 `public.observation.materialize.tool_candidates` += materialize_dataset / materialize_remote_raster_asset / read_coverage_subset（补算法链；目录 bullet 不投影 tool_candidates、算法计数 276 不变） | governance 文件 21 passed；棘轮 20→**17**（上限 17 未动） | 通过 | WP5 |
| 9 | WP5 spawn_subagent 说明移除角色预算表（`_role_budget_lines` 删除）；按需发现 = role 参数说明 + 未知 role fail-closed 报错清单；两个契约测试同步（team_v4 + specialist_data_compute） | guardrail+team_v4 30 passed；分片态（先 specialist 后 guardrail）25 passed；注入态说明 762→**220**（护栏 640） | 通过 | 派生链 |
| 10 | 派生链再生：stash 对照证明干净 master 账本全鲜、7 项 stale 全为本波改动引入（manifest×2 ← app+tests 编辑；certifications×4 ← 测试引用输入；BENCHMARK_MANIFEST ← 同链）；按 #2477 先例跑 `refresh_derived_artifacts.py`（后台） | 进行中 | — | WP6/7 |

## 关键决策摘录（详见 DECISIONS.md）

- D1：WP2 七例全部分诊为**测试过期**（D04/D03 为有集成测试锁的刻意产品变更），产品零改动；不弱化断言。
- D2：WP3 故障注入与生产同 cutoff 口径；「worker 丢失」由播种数据承担（强制 stale_after_s=0 会让条件 UPDATE 匹配 0 行）。竞态用例确定性重排（find_stale seam），权威缝隙覆盖另有 `test_job_stale_heartbeat_fence.py`。
- D3：WP4 选「扩既有描述符 tool_candidates」而非新增描述符——新增描述符会改变 ALGORITHM_CATALOG.md 字节（P1 派生面）；tool_candidates 不进目录投影、算法计数不变，零派生漂移。修 output_semantic_type 被否（谎报输出面，有真实消费方）。
- D4：WP5 选「移出+按需发现」而非压缩——压缩是算术打地鼠（每新增角色 +20 chars 必复发），且不消除 import 顺序耦合（762 vs 632 的根源）。
- D5：派生文件再生——本波自己的漂移自己再生（#2477 先例：其 diff 含 QUALITY_MANIFEST/quality-manifest.json/quality-report.json/generated-artifacts.json）；P1 边界指基线文件与 P1 自身漂移的再生，非禁止清理本波引入的 stale。
| 11 | 独立对抗 review（subagent，commit 8bede24b 全 diff） | **ACCEPT**：P0×0 / P1×0 / P2×3 / P3×6；断言 multiset 逐字相同、分诊成立、越界干净、复跑全绿 | 通过 | P2 清偿 |
| 12 | P2 清偿：①specialist docstring 补回 spawn_subagent 字面量 + manifest 再生；②fault legacy 分支探针用例；③capability_tool_map 双面断言 | 54 passed；manifest 索引回 9 文件；账本 fresh | 通过 | 分片实测 |
| 13 | WP6 诊断遍 #1 终态（PYTHONMALLOC=debug，修复前代码态） | **4 worker 崩溃**（gw0/gw1/gw3/gw2 全崩，node down ×4）→ 10 failed / 7671 passed（VOID 读数）；debug 分配器把损坏放大为近确定性崩溃，普通配置历史 ~1/8 遍 | 取证价值已提取（无转储：stderr 管道丢失） | 取证重跑 #2（fh 落盘插件）+ 分片波次 |
| 14 | WP7 波次 1：取证重跑 #2（PYTHONMALLOC=debug + fh_dump_plugin 落盘）+ 分片 1A 终测并行 | 进行中 | — | 波次 2-4 |
| 15 | WP6 取证突破：diag2（debug+fh v1）与分片 1A（普通配置，VOID 诊断）再崩——**毒源区跨配置跨运行锁定**：`tests/integration/modelops/*` ×4 + `test_rag_embedding_offline.py`（shard 1 尾部 88–97%）；分片 1A 终态 9 failed / 7672 passed / 9 node down（VOID，不入总账） | 三次运行 worker 死亡 zone 完全一致；fh v1 dump 0 字节根因 = 插件局部 file 对象被 GC 关闭 fd（已修 v2：模块级持引用） | 重大线索 | 毒源簇单进程探针（serial + debug + fh v2）+ 分片 1A'（PYTEST_GC_FREEZE=1，12-19 同口径）并行 |
| 16 | WP6 口径澄清：12-19 红灯清单的分片 1 两遍显式带 PYTEST_GC_FREEZE=1（「崩溃特征 0」）——本波分片 1A（普通配置）崩溃重现**不是新回归**，是该已知问题在未缓解配置下的表现；正式分片 1 读数沿用同口径缓解 | 口径记录 | 完成 | 见 15 |
| 17 | WP6 取证 #2 终态（diag2，debug + fh v1）：9 failed / 7672 passed / 52:44 / node down ×9 —— 与普通配置 1A 同型（modelops 簇失败 = worker 死亡）；全部 fh dump 0 字节 | 根因实锤：pytest 自带 faulthandler 插件在 configure 之后重新 enable(stderr)，覆盖插件目标 → 转储走 stderr 管道丢失；v2 修正（模块级持引用）仍被覆盖，最终修法 = `-p no:faulthandler` | 完成 | diag3（no:faulthandler + fh v2 + debug） |
| 18 | 毒源簇单进程串行探针（5 文件 + debug + fh）：99% 处挂死（两个扩展平台 worker 子进程握手不退，25:58/13:57 elapsed），**无崩溃**（dump 0 字节）→ 损坏需 xdist 前置文件累积 + 触发区组合；串行不崩 | 探针 SIGTERM 终止（取证价值已提取） | 完成 | diag3 |
| 19 | 运维事故披露：kill 挂死探针时误伤 shard 1A'（freeze）master（85% 处 SIGTERM）——进程身份未先核验；1A' 日志被重启覆写，普通配置 1A 的读数（9 failed / 7672 passed / 51:43 / node down ×9）已录 LEDGER 第 15 行 | 已重启 1A'(freeze) 与 1B(freeze) 双遍 | 重启运行中 | 波次 2-4 |
| 20 | WP6 根因定论：LD_DEBUG 抓到 glibc `elf_machine_rela_relative` 断言（libtorch_cpu.so），独立 `import torch` 复现 exit 127；换回上一波 `torch==2.16.0+cu132` 构建 | 原失败两例 2 passed；毒源簇 xdist 21 passed / 1 skipped / 0 crash；lock/仓库代码零改动 | **根因已定并修复（环境侧）** | 六分片实测 |
| 21 | WP7 分片 1A（修正 torch cu132 环境，默认 GC，无 freeze） | **7694 passed / 24 skipped / 0 failed / 0 crash（45:36）** | 通过 | 1B 顺序运行中 |
| 22 | WP7 分片 2（修正环境，默认 GC） | **6983 passed / 14 skipped / 5 xfailed / 0 failed / 0 crash（40:20）** | 通过 | 分片 3 启动 |
| 23 | WP7 分片 1B（修正环境，默认 GC，顺序第二遍） | **7693 passed / 25 skipped / 0 failed / 0 crash（50:56）**；与 1A 同失败空集，skip ±1 为环境探测 | 通过；**分片 1 连续两遍零崩溃** | 分片 4 启动 |
| 24 | WP7 分片 3（修正环境） | **6086 passed / 29 skipped / 1 failed / 0 crash（51:46）**；唯一失败 test_debt_ratchet（P1 基线，纯净 master 同红，本波零恶化） | 通过（归属 P1） | 分片 4 修正后复跑 |
| 25 | 分片 4 首轮 2 failed 分诊：quality_report 为 P2 review 后 manifest→report 下游漏再生（已修并账本 --update）；manage_cli 子进程 -11 原生段错误待单文件复跑 | 派生链 fresh | 部分修复 | 分片 4 final2 复跑 |
| 26 | manage_cli 单例隔离复跑 | PASSED；全文件 7 passed；首轮 `-11` 未复现，无原生转储，不宣称根治 | 保留首轮记录 | 分片 4 final2 |
| 27 | WP7 分片 4 final2（修正环境 + 派生链 fresh） | **5891 passed / 35 skipped / 1 xfailed / 0 failed / 0 crash（38:26）** | 通过 | 分片 5/6 |
| 28 | WP7 分片 5（修正环境） | **6140 passed / 47 skipped / 1 failed / 0 crash（39:09）**；唯一失败 `test_session_fork_merge` 日期炸弹 | 单文件同红；纯净 `d8cd41025` 同红；归 P6 禁触面 | 分片 6 |
| 29 | WP7 分片 6（修正环境） | **5860 passed / 53 skipped / 0 failed / 0 crash（19:18）** | 通过；六分片完成 |
| 30 | WP7 总账：7 个最终读数 | **46347 passed / 2 failed / 227 skipped / 6 xfailed / 0 worker crash**；失败并集 P1 debt×1 + P6 日期炸弹×1；无归属=0 | 完成 | 文档收尾 |
| 31 | SHARD_RED_LIST 重写 + PR_BODY 六分片表回填 + BASELINE/DEDUP/PLAN 口径修正 | 文档落库 | 完成 | 最终验收 |
| 32 | WP8 最终回归：修改面 10 文件 121 passed；manage_cli 7 passed；auth+import 59 passed；结构门 7 passed/1 skipped；`uvx ruff` All checks passed；debt_ratchet 与纯净基线逐字节同红（零恶化） | 全部通过（debt 按 P1 归属） | 完成 | 提交/rebase/push/PR |
