# REVIEW — 2026-12-19 P2 分片残余归零

- Reviewer：独立只读对抗 subagent（与实现者分离；commit 8bede24b @ d8cd41025，26 文件）
- 时点：全部改动（产品 ×2 + 测试 ×9 + 派生链再生）完成后、push 前
- 结论：**ACCEPT**（无 P0 / 无 P1；3×P2 已随后续 commit 全部清偿）
- 计数：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×6

## Reviewer 独立复跑证据（全绿）

- 5 个 Pi 测试文件 37 passed；test_chaos_v3 8 passed（含新竞态用例）
- governance + guardrail 23 passed（棘轮 17≤17、说明 220≤640 实测）
- team_v4 + specialist 51 passed；foundation_v2_infra 60 passed（benchmark parity 顺带清偿证实）
- test_job_stale_heartbeat_fence 6 passed；test_generated_artifact_graph 6 passed；staleness exit 0
- 断言弱化检查：5 个 Pi 文件断言行 multiset 严格比对**逐字相同**；chaos 断言全数保留

## 逐条意见与清偿

| # | 级别 | 意见 | 清偿 |
|---|---|---|---|
| R1 | P2 | spawn_subagent 测试索引缩水：重写后 docstring 丢了 `spawn_subagent` 字面量，manifest 发现器（discovery.py:146-152 按标识符 token 匹配）把 test_specialist_data_compute.py 从该工具 tests 列表剔除 | **已清偿**：docstring 补回字面量（保持语义）→ gen_quality_manifest 再生 → 账本 --update；索引回到 9 文件（含 specialist） |
| R2 | P2 | JOBS_WORKER_LOSS 在 sweep 路径注入力诚实退化（cutoff 非空时 stale_after_s 被忽略，#2469 契约使然），且 fixture 的 cutoff=None legacy 分支全仓库无测试触达 | **已清偿**：新增 `test_worker_loss_fault_legacy_find_stale_without_cutoff` 探针（无 cutoff 直调 → 强制 stale_after_s=0 命中新鲜 job + fault.fired） |
| R3 | P2 | 三物化工具经 capability_tool_map 进入检索加权/语料面（tool_surface_v3/semantic_retrieval/runtime_metrics/retrieval_corpus），该边界无断言钉住 | **已清偿**：新增 `test_materialization_tools_derived_face_but_not_reuse_index` 双面断言（入 capability_tool_map 且因 planned 不入 tool_to_capability 复用索引） |
| R4 | P3 | planning 文档与实际 diff 台账出入（SHARD_RED_LIST 当时未含、execution-catalog 漏列） | PR_BODY/DEDUP_MATRIX 已按最终 diff 修正（红灯清单重写随分片实测入库） |
| R5 | P3 | commit message「零派生文档漂移」措辞不精确（应为「ALGORITHM_CATALOG.md 字节不变」） | DECISIONS D3 本就是精确表述；PR body 采用精确口径 |
| R6 | P3 | WP5 发现路径弱化：role 参数说明只点名 7/13 角色 | 合理取舍（护栏 ≤640）；报错清单实测列全部 13 角色，已在 DECISIONS D4 记录 |
| R7 | P3 | 新竞态用例与 test_job_stale_heartbeat_fence 部分重叠 | 新增价值 = 真实心跳播种（非 NULL 腿）+ sweep 层端到端；栅栏敏感性已论证（reviewer 确认非恒过） |
| R8 | P3 | PR_BODY/REVIEW 占位符 push 前需回填 | **已清偿**：六分片实测表、P6 日期炸弹与 manage `-11` 披露已回填 |
| R9 | P3 | 「certifications ×4」实为账本 input_fingerprint 更新（内容指纹不变） | LEDGER/PR body 表述已修正 |

## 未清偿项

无（P0/P1 = 0；P2 ×3 全部清偿；P3 为披露/口径备注）。
