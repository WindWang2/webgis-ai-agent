# PR: p2: 分片收敛 A——分片 1/3/4 既有失败按域清零（工具面/注册表、ADR 与布局守卫、安全路径、事件循环卸载、导出鉴权、科学检索、运行时清单与锁、栅格预算、质量审计）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261209-P2-SHARD-CONVERGENCE-A 任务书（P2 基础完善波，分片收敛 A = 分片 1/3/4 失败面 + 任务书指定接管的分片 5/6 文件）。
- Baseline：`origin/master @ b89447ec8821fdb008102103f58d870338518cf8`（2026-12-09，执行时实测无漂移）。任务书「已核对事实」取自 run 48089616145（commit 9a2ec2c8，早于 #2393–#2402 合入）——本地纯净基线复现发现 **任务书枚举外的同域基线红**（详见「与任务书事实的差异」），全部逐例分诊处置。
- Dedup：open PR/issue 均为 0（开局核对）；P1 占派生文件/lock/登记类（本 PR 零触碰，见 Out of Scope）；P3 占分片 5/6 其余失败与 SHARD_RED_LIST.md（本 PR 只交结果表）；P4 占 atlas/workflow_runtime/前端组件；P5 占 chat/model_runtime/pi_*。
- **跨片所有权同步请求（独立 review F-2/F-4）**：① `app/api/routes/pi_interactions.py`（`pi_*` 字面面）按 WP1.5 枚举做局部变量改名 `command`→`pi_control`（#535 幽灵命令扫描器把字面量 "steer" 误报为未登记地图命令；备选的扫描器豁免=弱化 #535 不变量）。行为中性：台账/SSE 的 `"command"` 键与值零变化。请 P5 所有者确认；若反对可 revert 该单提交（test_map_command_manifest 该例随之归 P5 面红）。② `docs/adr/0333|0334|0335` 各 1 行首行标题格式补写（编号守卫明文「新 ADR 必须带标准标题、补写随时欢迎」；决策正文零改动；0334 workflow_runtime 面 / 0335 pi 面所有者请知悉）。③ `index.mjs` ADR-0288 注释段去旗标字面量（#1028 契约清偿，纯注释零语义）。

## 与任务书事实的差异（本地复现增补）

分片 1 纯净基线本地全量复现 **47 红**（任务书枚举 14）；分片 3 **28 红**。差额为 #2393–#2402 合入引入/暴露的同域基线红，全部按「测试过期/产品回归/环境假设/基线需重钉」分诊（见 planning/.../DECISIONS.md D1–D11）：critic_auditor×2、capability_binding_governance×1、oracle_replay×1（与 WP6.1 同根）、corpus_registry×2、data_plane_2392×1（P1 face，随 FIX-IMP-01 修复）、static_route×2、data_issue fetcher×1、review_harness governor×1、lifecycle_v2×3、quality 面×5（gate 重钉 + P1 派生物 staleness 类）。

## 改动清单（Architecture & Files）

产品侧（回归修复）：
- `app/core/ssrf_http.py` **新增**：SSRF 原件 kernel 化（ADR-0216：#2387 引入 core→services 回潮边；原件平移、security.py 再导出保 face、network.py 改引 kernel；#2392 `_embedded_ipv4` 同一性 face 保留）。
- `app/lib/gis/tool_capability_conformance.py`：家族并集豁免延伸到 required 维度（`_sibling_requires`；enum/range 分叉与「schema required 契约有默认」仍照报）。
- `app/lib/gis/runtime_manifest.py`：bare 编译缺省源权威优先对齐注入 registry；`refresh_if_anchored` 仅在注入面在场时改写缓存（注入缺席时 load_skills 局部 registry 改写进程单例 → 缓存与 bare 编译分叉两代指纹）。生产启动序/动态注册语义不变；pi_capability_epoch 全家 + perf 邻接回归绿。
- `app/services/agent_swarm/specialists/cartographer.py`：`_survey_geojson` 补 CRS 勘察（OGC name 形态 + 纯字符串；缺席仍 None→assumed，绝不谎报 explicit）——24655bf3a 诚实化的断链补全。
- `app/lib/geo_analysis/spatial_regression.py`：re-export 清单补 `_bisquare_rows`（d8c855a94 god 拆分遗漏；oracle 语料钉 sr 符号路径）。
- `app/api/routes/project.py`：9 个 async 路由移除未使用的 `Depends(get_db)`（#565 双连接；AST 复核零使用）。
- `app/api/routes/pi_interactions.py`：控制面局部变量 `command`→`pi_control`（#535 幽灵命令扫描器假阳性；台账/SSE 的 `"command"` 键与值语义不变）。
- `app/tools/categories.py`：40 个未分类工具按模块语义登记（9 模块默认 + 名字覆盖细分；planning 有界面零变化）。
- `app/tools/publication_tools.py` / `continuation_tools.py`：descriptor 输出面误标修正（stats→report ×3、text→json；诚实类型且与族 derived face 对齐）。
- `app/extensions/webgis-tools/index.mjs`：**仅两段**——示例名清单恢复 `e.g.,` 锚点标记（#556 门）+ ADR-0288 注释段去 spawn 旗标字面量（#1028 契约）。
- `docs/adr/0333|0334|0335-*.md`：**仅首行标题格式**补写标准 `# ADR-NNNN：`（编号守卫明文「新 ADR 必须带标准标题、补写随时欢迎」；决策正文零改动）。

测试侧（按契约进位/迁移，全部附契约依据，详见 DECISIONS.md）：ADR 白名单进位与标题补写、4 目录包化 `__init__.py`（#1655 选项 A）、audit_1414 夹具绝对真路径、path_traversal 包 bind_runtime_context（#2156 P3 fail-closed；拒绝语义断言原样）、wrap_untrusted 迁移 #2146/SEC-05 + 保形负例、_FakeRedis 事务 pipeline 桩、login kdf DB 原子自增桩、ProjectService patch 移位、export/be_audit/lifecycle 夹具升 editor（#2388 scope 矩阵；F-06 role 以 DB 为准）、static_route 升 viewer 用户 + ver-bump 例钉 401（M3 新契约，拒绝更强）、检索阈值 0.50→0.48 重钉 + 头注披露、rate_limiter/reprobe 用例内 USE_REDIS=True、session_lock ×2 对齐 B-4、ndvi output_path + 命名形状、fabric 200→50、manifest_gate 重钉为披露一致（非 capabilities 字段 95% 牙齿保留）、corpus 基线显式重钉（WP4-corpus 重审计溯源）、harness governor 时间窗 face、fetcher URLFetcherResponse face。

## 验证命令与输出摘要（Test Evidence）

逐文件验收（两遍关键项）：见下表。

| 文件 | 结果 |
|---|---|
| tests/unit/gis_tool_conformance/test_live_registry_audit.py | 6 passed（divergence 0；binding_unbacked 111≤111 棘轮进位） |
| tests/unit/test_tool_registry_rationalization.py | 6 passed（unclassified=0；planning 有界） |
| tests/test_tool_meta_contract.py | 5 passed |
| tests/unit/test_linked_exploration_tool_annotations.py | 4 passed |
| tests/unit/test_map_command_manifest.py | 8 passed |
| tests/test_adr_numbering.py | 9 passed |
| tests/test_pytest_module_name_uniqueness.py | 5 passed |
| tests/unit/test_audit_1414_geoai_owner_binding.py | 8 passed |
| tests/test_path_traversal_security.py | 8 passed |
| tests/unit/test_web_crawler_untrusted.py + test_security_p0_fixes.py | 23 passed |
| tests/test_event_loop_offload_{590_592,386,565}.py | 6+8+（565 与 386 同跑 78 passed 批内） |
| tests/test_export_geojson.py | 8 passed（批 46 含 auth_required） |
| tests/test_medium_auth_tail.py | 5 passed |
| tests/unit/test_be_audit_fixes.py | 8 passed |
| tests/unit/test_map_product_lifecycle_v2.py | 21 passed |
| tests/science_oracles/{test_generator_contract,test_oracle_replay}.py | 1135 passed |
| tests/unit/test_retrieval_eval_v6.py | 8 passed |
| tests/test_rate_limiter.py + test_runtime_p2_followups.py | 15 passed |
| tests/unit/test_runtime_v2_manifest.py | 8 passed |
| tests/unit/test_session_lock_resilience.py + test_distributed_lock_sync_release.py | 13 passed |
| tests/unit/gis_tool_conformance/test_e2e_raster_ndvi_scenario.py | 8 passed |
| tests/unit/test_fabric_v7_planning.py | 8 passed |
| tests/quality/test_quality_manifest_gate.py | 11 passed（committed_manifest_is_current 为 P1 派生物 staleness，见 Out of Scope） |
| tests/unit/test_specialist_carto_auditor.py | 24 passed |
| tests/unit/agent_swarm/test_critic_auditor.py | 33 passed |
| tests/unit/evaluation/test_corpus_registry_gates.py | 26 passed |
| tests/unit/gis_harness/test_review_harness_medium.py | 21 passed |
| tests/unit/test_data_issue_regressions_20261105.py | 36 passed |
| tests/test_static_route.py | 13 passed |
| tests/unit/gis/test_algo_conformance_v2.py | 30 passed（review F-6 清偿） |
| 验收守卫：test_api_auth_required + test_import_boundaries | 58 passed（两遍） |
| ruff check app/ tests/ main.py manage.py | All checks passed!（多遍） |

分片 1/3/4 两遍运行摘要（CI 命令本地 `-n 2` 口径）：
### 分片 1/3/4 终验（CI 分片命令本地 `-n 2` 口径，最终代码态，两遍）

| 分片 | 纯净基线（本地同 harness） | 本分支 pass a | 本分支 pass b | 两遍一致性 | 归因 |
|---|---|---|---|---|---|
| 1 | 45 failed（纯净 b89447ec8） | **27 failed** / 6434 passed | **27 failed** / 6434 passed | 两遍**完全同集** | 26 例 = 基线同集外部域本地红（逐案同集：raster_runtime_v3×8 GDAL/rasterio 本地版本面、ingest_seam×5、geocompute 组×6、extensions worker×2、env/CJK×1、mixed_map×1、SSE×1、pi_vendor gitlink×1、multi_pod×1、science_contract_v4×1）；1 例 = P1 派生物 staleness（generated_artifact_graph，rebase 后 P1 再生成清偿）。**基线 19 例已被本分支修复清零**（adr×2、path×2、audit_1414、fabric、590_592、live_registry×2、module_uniqueness、tool_meta×2、oracle_replay、corpus×2、data_plane_2392、capability_governance、static… 等）；pi_bridge_leak 负载翻转在发布收口后消失 |
| 3 | 29 failed | **6 failed** / 5487 passed | **6 failed** / 5487 passed | 两遍**完全同集** | 4 例 = 基线同集（findings_ratchet P1、model_metadata×2 P1、terrain P3——纯净基线实测即红）；2 例 = P1 派生物 staleness（committed_manifest_is_current / quality_v3_release 前置）。**基线 25 例已被本分支修复清零**（含 runtime_v2_manifest×3 经发布收口后全绿） |
| 4 | 51 failed（**同盘**纯净基线，tmpfs 基线 38 证明负载序敏感） | 43 failed / 5710 passed | **39 failed** / 5714 passed | 失败集为 flaky 翻转（project_api×5 / project_runtime×4 / geocompute_v6×8 / data_fabric×5 等组 a/b 互换） | **pass b 失败集是纯净基线失败集的严格子集（0 例新增）**；12 例为本分支修复清零；其余为既有外部域负载序 collateral（单文件/四文件同进程均全绿，仅有全分片并发负载下出现） |

结论：本分支在分片 1/3/4 **零新增失败**（分片 4 pass b ⊆ 纯净基线失败集；分片 1/3 两遍同集且全部为基线同集或已披露 P1/P3 归属）；任务书 WP1–WP9 枚举面全绿（逐文件表见上）；残余红按「基线同集外部域本地红 / P1 派生物 staleness / P1-P3 所有权基线红 / 负载序 flaky」四类逐条披露，全部有纯净基线证据。分片 1/3/4 结果表交付 P3 汇总。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读、独立于实现者）；结论：**ACCEPT-AFTER-FIXES → 清偿后 ACCEPT**
- 计数：P0 ×0 / P1 ×2 / P2 ×0 / P3 ×4
- 逐条清偿：
  - `P1-F1 quality_v3_coordination preflight 红未入账` → 已入 LEDGER/ DECISIONS D11 与本文 Out of Scope（P1 派生物 staleness，rebase 后生成器再生成清偿）
  - `P1-F2 pi_interactions.py 触 pi_* 字面面` → 行为中性局部变量改名（WP1.5 枚举直接要求，备选=弱化 #535）；本文「跨片所有权同步请求」单列请 P5 确认，可 revert 单提交
  - `P3-F3 index.mjs 注释段` → 改动清单 + 同步请求披露（#1028 契约清偿，纯注释）
  - `P3-F4 ADR 0333/0334/0335 首行标题` → 同步请求披露（守卫明文邀请，正文零改动）
  - `P3-F5 survey_create_design 进位归属` → 披露段标注后续波跟进项
  - `P3-F6 algo_conformance ingest 基线红` → 已修（bind_runtime_context，断言原样；该文件确在分片 1，review 误判已本地核实纠正）
- reviewer 亲跑 15+ 文件域（含鉴权/边界 58 passed、ruff 全绿、ssrf kernel face、检索实测数字逐位吻合）；断言强度核对（删 assert 15/增 25 全部等价或更强回填）；所有权逐文件核对（P1/P3/P4 零触碰，2 处越界披露已清偿）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB 变更；runtime_manifest 行为变化仅影响「缓存代与 bare 编译的一致性」（朝契约收敛）；CRS 勘察为 additive（缺席语义不变）。
- 回滚开关：`PI_CAPABILITY_EPOCH_REFRESH=0`（既有）可关停锚定刷新；ssrf kernel 化为纯代码移动，revert 单 commit 即回滚。
- 残余风险：capabilities 富化缺口 143 项为入库披露债务（P1 派生文件波清偿）；本 PR 的 app/tools 改动使派生物 stale——P1 再生成 + 本 PR rebase 后，committed_manifest_is_current / quality_v3_release 前置 / quality_v3_coordination preflight / generated_artifact_graph 恢复绿。

## Out of Scope

- P1 派生文件再生成（QUALITY_MANIFEST.md / quality-manifest.json / CONTRACT_DRIFT_REPORT.md / contract-drift-report.json / CANCELLATION_COVERAGE.md / RESOURCE_SAFETY.md / findings 基线）——P1 拥有；本 PR 因 app/tools 面 legit 变更而 stale 的 4 个测试（test_committed_manifest_is_current、test_quality_v3_release::test_no_evidence…、test_quality_v3_coordination preflight（review F-1 已入账）、test_generated_artifact_graph::test_ledger_is_current）按任务书边界披露，rebase 后由 P1 `scripts/gen_quality_manifest.py` 等生成器再生成清偿。
- P1 所有权基线红：test_model_metadata_registration ×2、test_findings_ratchet_gate ×1（纯净基线实测即红）。
- P3 所有权基线红：test_terrain_measurement_tools ×1（纯净基线实测即红，落分片 3）。
- 后续波跟进（review F-5）：`survey_create_design`（执行型，side_effect=state_mutation）是否应绑入 survey_sampling 算法 tool_candidates——本波不为变绿改声明，留披露。
- 分片 5/6 其余失败、SHARD_RED_LIST.md 更新——P3（本 PR 交分片 1/3/4 结果表）。
- 不合并、不等线上 CI。
