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
