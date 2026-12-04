# XFAIL 台账（棘轮：只减不增）

<!-- 本文件由 scripts/xfail_ledger.py 生成，勿手改；
     变更后重跑 python scripts/xfail_ledger.py 重新生成。 -->

条目数：10（扫描面 tests/**/*.py；`--check` 断言本文件与重扫结果逐行一致 —— 新增 xfail 不登记即红，摘除后重新生成本文件记账）。

| 位置 | 测试 | strict | reason | 归属 |
| --- | --- | --- | --- | --- |
| `tests/cartography/test_h02_issue_regression_contracts.py:23` | `test_vlm_mode_enforces_c13_revision_gate` | False | #1713 item 1（视觉观测归属）：_eval_vlm/_eval_hybrid 整体跳过 C13 revision/指纹硬门与会话绑定（仅 _eval_rules 实现）—— 旧像素可被 归因到新 spec 产生跨代误修复；摘标条件：_eval_vlm/_eval_hybrid 接入 C13 revision/指纹硬门后，改 strict=True 并删除本标 | 共享 |
| `tests/cartography/test_h02_issue_regression_contracts.py:64` | `test_vlm_mode_enforces_session_binding` | False | #1713 item 1（视觉观测归属）：vlm/hybrid 无会话绑定（跨会话猜 ref 在解析面不拒绝）；摘标条件：解析面拒绝跨会话 screenshot ref 后，改 strict=True 并删除本标 | 共享 |
| `tests/unit/evaluation/test_corpus_registry_gates.py:125` | `TestRegistrationCompleteness::test_every_corpus_module_registered` | True | 生产缺口（#1552）：chaos/closed_loop/retrieval 语料模块与 golden_cases 未登记进 index 注册表，无 manifest 计数与 version_hash 漂移跟踪；生产补登记后本 gate 转 XPASS | 共享 |
| `tests/unit/evaluation/test_corpus_registry_gates.py:138` | `TestIdChainAndHash::test_id_chain_nonempty_for_all_registered_cases` | True | 生产缺口（#1552）：runtime_situation 的 3,456 案例 id 为 runtime_id，不在 index 的 id 链上（链提取全空）；生产把 runtime_id 纳入 id 链后转 XPASS | 共享 |
| `tests/unit/evaluation/test_corpus_registry_gates.py:150` | `TestIdChainAndHash::test_runtime_version_hash_order_independent` | True | 生产缺口（#1552）：runtime 语料 id 链全空 → version_hash 排序键恒为 ''（稳定排序 = 构建顺序敏感），同语料不同顺序哈希不同；id 链修复后转 XPASS | 共享 |
| `tests/unit/evaluation/test_corpus_registry_gates.py:171` | `TestIdChainAndHash::test_no_cross_prefix_shadowing` | True | 生产缺口（#1552）：retrieval_eval 的 306 个 EV-* id 以 evidence_grounding 登记的 EV- 前缀开头 —— 现有 manifest 前缀检查（按登记串精确比对）与 benchmark-only 唯一性检查都探测不到该碰撞向量；生产重命名 id 或改登记前缀后转 XPASS | 共享 |
| `tests/unit/evaluation/test_corpus_registry_gates.py:197` | `TestIdChainAndHash::test_runtime_ids_carry_expected_prefix` | True | 生产缺口（#1552）：runtime 案例 id 链为空（首段 <none>）；生产把 runtime_id（RUNTIME-*）纳入 id 链后转 XPASS | 共享 |
| `tests/unit/evaluation/test_corpus_schema_pins.py:168` | `TestFamilyAndCorpusTables::test_chaos_node_pins_unique` | True | 生产缺口（#1552）：chaos 语料 17 条 pin 只有 16 个唯一 pytest node —— CH-cancel-no-retry 与 CH-pi-bridge-cancellation 指向同一 node（test_durable_context_continuation_v6.py::test_continuation_unrecoverable_failure_aborts）；生产去重后转 XPASS | 共享 |
| `tests/unit/test_export_semantic_corpus.py:416` | `_matrix_params` | True | publication renderer landing in F14 WP2 | 共享 |
| `tests/unit/test_pi_native_surface.py:309` | `test_native_frontdoor_schemas_are_openai_strict_clean` | True | strict-hostile front-door nodes (pre-engagement hygiene): query_local_poi 已补 typed args_model（goal-pi-native-decision-governance WP3：bare/keyword 桶清零，tests/unit/test_pi_schema_poi_typed.py 锁定），剩余违规为 subtype OR 列表与坐标数组的 typed union（真实语义，C20 纪律禁止删约束换 strict）；webgis_component_update 的 placement/style/options/chart/stats 五个自由对象参数为 anyOf[{type:object, additionalProperties:true}]（v1.5.2 既有 structured_union + additional_properties_not_false，开放字典为组件样式合并的语义必需）——全部修复后 XPASS 翻红 → 摘除本标记 | P5（文件归 P5，台账只读标注） |
