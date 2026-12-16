# BASELINE — GOAL-20261215-P2-SHARD-REDLIST-FINAL

- **基线**：`origin/master @ 314a441fa`（2026-12-15，merge of #2455）。执行时实测无漂移（`git log origin/master --first-parent -1` = 314a441fa）。
- **环境**：独立 worktree（仓库根父目录的 `wt-20261215-p2`）；venv = uv + Python 3.12 + `requirements-dev.txt -c requirements.lock`（含依赖波后版本：pypdf 7.3.1 / osmium 4.4.0 / pandas 2.3.3 / python-dateutil 2.9.0.post0 / pytest-xdist ≥3.9）；frontend `pnpm install --frozen-lockfile` 完成（jiti 运行时在位）。
- **开局三读**：`gh pr list --state open` = 0、`gh issue list --state open` = 0；`docs/quality/SHARD_RED_LIST.md`（12-14 版，基线 8e78987a1）全文 + 12-14 波 P2/P3/P4 PR_BODY。

## 一、WP1 红灯清单对账（run 49074182547 的 52 项 → 314a441fa 当前状态）

方法：git 范围对账（`8e78987a1..314a441fa`，68 提交：#2441–#2446 + 依赖波 #2447–#2455）证明
52 项测试文件**全部健在、无一删除/改名**；范围只改动了 3 个清单内测试文件且均为其自身修复 PR
（#2442：test_data_query_issue_regressions、test_pi_bridge_leak；#2443：test_live_registry_audit 上限 254→256）。
两个「文件已迁」项（test_sse_contracts、test_model_metadata_registration）迁移先于 8e78987a1。
依赖波 #2447–#2455 对 tests/ scripts/ .github/ **零改动**。
52 项的当前状态全部以本分支**单文件/定向复跑**实证（每文件一遍，命令见 LEDGER）：

| # | 分片 | 失败项（run 49074182547 读数） | 12-14 归属 | 314a441fa 复跑证据 | 当前状态 |
|---|---|---|---|---|---|
| 1 | 1 | test_generated_files_journeys.py::test_j2_cancelled… | #2438 消除 | 批1：11 文件组 90 passed | 绿 |
| 2 | 1 | unit/test_pi_bridge_leak.py::…[deferred-gc] | #2442 修复 | 批A：4 passed（阈值 5.5MB 保持） | 绿 |
| 3 | 1 | test_sse_contracts.py::TestVocabulary::… | #2438 消除 | 批1（现路径 unit/）：绿 | 绿 |
| 4 | 2 | cartography/test_g34_apply_chain.py::test_t33… | #2442 修复 | 批2：两 g34 文件绿 | 绿 |
| 5 | 2 | quality/test_generated_artifact_graph.py::test_ledger_is_current | #2442 修复 | 批1：绿（账本随本波派生刷新后复绿） | 绿 |
| 6 | 2 | test_adr_numbering.py::test_ubiquitous_language… | #2438 消除 | 批1：绿 | 绿 |
| 7 | 2 | unit/test_simulation_runtime.py::…geoparquet_sink_roundtrip | #2438 消除 | 批3b：68 passed + 1 skipped（既有 pyarrow 环境型） | 绿 |
| 8 | 3 | integration/test_skill_api.py::test_list_skills_empty | #2438 消除 | 批3a：4 passed | 绿 |
| 9 | 3 | integration/test_skill_api.py::…returns_loaded_skills | #2438 消除 | 同上 | 绿 |
| 10 | 3 | unit/gis/test_foundation_v2_infra.py::test_catalog_doc_matches… | #2438/#2439 消除 | 批3a：绿 | 绿 |
| 11 | 3 | unit/gis_tool_conformance/test_live_registry_audit.py::…ratchet | **P2 残余** | 定向：6 passed（#2443 已披露进位 254→256，实测 ≤256） | **已清偿（#2443）** |
| 12 | 3 | unit/temporal_media/test_jobs.py::test_video_codec_probe… | #2442 修复 | 批3a：17 passed | 绿 |
| 13 | 4 | integration/test_quality_v3_release.py::test_no_evidence… | #2442 修复 | 批3a 红 → 根因 = 派生 staleness（frontend-behavior 扫描上限 800 被 #2445/#2446 的 809 个前端测试顶爆 → 再生成退化为 0 behaviors）→ 本波修扫描上限 + 全链刷新 → 复绿 | 绿（本波修复派生链） |
| 14 | 4 | quality/test_findings_ratchet_gate.py::test_ratchet_passes… | #2438 消除 | 批3a：14 passed（#2446 新工具未产生新 findings） | 绿 |
| 15 | 4 | quality/test_quality_manifest_gate.py::…is_current | #2442 修复 | 批3a 红（staleness，同 #13）→ 刷新后复绿 | 绿 |
| 16–18 | 4 | test_ci_workflow_governance_contract.py ×3 | #2438 消除 | 批1：绿（.github/ 全范围零改动） | 绿 |
| 19 | 4 | test_critical_auth_hardening.py::test_s30_tier3… | #2438 消除 | 批2：绿 | 绿 |
| 20 | 4 | test_docs_no_absolute_file_links.py::… | #2438 消除 | 批1：绿（新 planning 文档无绝对路径字面） | 绿 |
| 21–22 | 4 | test_pdf_export_auth.py ×2 | #2438 消除 | 批2：20 passed | 绿 |
| 23 | 4 | unit/local_cartography/test_batch.py::…durable_job | #2438 消除 | 批2：绿 | 绿 |
| 24 | 4 | unit/test_data_query_issue_regressions.py::test_large_ring… | #2442 修复 | 批A：9 passed（比值口径保持；#2444 动过 flatgeobuf/wfs 适配器无回归） | 绿 |
| 25 | 4 | unit/test_geocompute_v6_routes.py::…admin_only_shape | #2438 消除 | 批2：绿 | 绿 |
| 26 | 4 | unit/test_pi_abi_adversarial.py::test_kill_switch… | #2438 消除 | 配对复跑（与 pi_surface_metrics 同批）：13 passed（#2445/#2446 动过 bridge/surface 无回归） | 绿 |
| 27 | 5 | cartography/test_g34_print_layout_authoring.py::test_t08… | #2442 修复 | 批2：绿 | 绿 |
| 28 | 5 | quality/test_structural_perf_gates.py::…[multi_domain_turn] | **P5 残余** | 定向：**仍红 39940 > 39467**（归属与终态见 §二） | **仍红（归属记录）** |
| 29 | 5 | test_import_boundaries.py::test_real_tree… | #2438 消除 | 批1：17 passed | 绿 |
| 30 | 5 | unit/test_model_metadata_registration.py::…（现路径 tests/） | #2438 消除 | 批1：绿 | 绿 |
| 31 | 5 | unit/test_audit4_catalog_and_discovery.py::…tier2_bytes | #2438 消除 | 配对复跑：15 passed（#2446 动过 llm_result_formatter/tool_dispatch_service 无回归） | 绿 |
| 32 | 5 | unit/test_local_stats_data.py::test_local_stats_tools_registered | #2438 消除 | 批3b：26 passed | 绿 |
| 33 | 5 | unit/test_planning_v3_scenarios.py::test_p1a_real_registry… | #2438 消除 | 配对复跑：34 passed | 绿 |
| 34 | 6 | data_operations/test_scale.py::test_scale_300k… | #2438 消除 | 批3b：3 passed（RSS 增量口径本机绿） | 绿 |
| 35 | 6 | integration/test_quality_v3_coordination.py::test_preflight_full_pass… | #2442 修复 | 派生刷新后复跑：35 passed | 绿 |
| 36 | 6 | 同文件 ::test_referenced_files_ratchet… | #2440 消除 | 同上（known_dangling=5 保持） | 绿 |
| 37 | 6 | test_alembic_metadata.py::test_alloc_check_passes… | #2438 消除 | 批1：绿（#2444/#2445 新增路由未破坏领号登记） | 绿 |
| 38 | 6 | test_prompt_tool_name_integrity_438.py::test_backticked… | #2438 消除 | 批1：4 passed（#2446 改过 SYSTEM_PROMPT/LEGACY_MAP 无回归） | 绿 |
| 39–42 | 6 | unit/gis_context/test_revalidation_scenarios.py ×4 | #2438 消除 | 批3a：9 passed（#2446 动过 scope_ref_guard 无回归） | 绿 |
| 43–44 | 6 | representation_binding/test_binding_taxonomy.py ×2 | #2438 消除 | 批3a：15 passed（#2446 工具面改动后分类表仍全覆盖） | 绿 |
| 45 | 6 | unit/gis_harness/test_workflow_guards.py::test_catalog_matches_registry | #2438 消除 | 批3a：17 passed（catalog 派生件随账本刷新） | 绿 |
| 46 | 6 | unit/gis/test_g02_science_oracles.py::TestO12… | #2438 消除 | 配对复跑：22 passed（#2446 动过 aggregation.py 无回归） | 绿 |
| 47 | 6 | unit/test_debt_ratchet.py::TestCheckGate::… | **P1 残余** | 定向：**仍红**（归属与终态见 §二） | **仍红（P1 所有，只记录）** |
| 48–50 | 6 | unit/test_gc_process_recovery_review.py ×3 | #2438 消除 | 批3b：7 passed | 绿 |
| 51 | 6 | unit/test_pi_surface_metrics.py::test_golden_surface_quality_gate | **P4/P5 间歇** | 单跑 6 passed；**本波已定位根因并隔离**（见 §二） | **已隔离（本波修复）** |
| 52 | 6 | unit/test_review_export_harness_5f.py::…cjk_font | #2438 消除 | 批2：15 passed | 绿 |

**对账结论**：52 项 = 49 绿 + 已由 #2443 清偿 1（live_registry）+ 本波根因隔离 1（golden_surface）
+ 归属记录仍红 2（debt_ratchet→P1、structural_perf→#2446 qa-visual 域）= 52。**无归属失败项 = 0。**（分桶口径：49 为「无需本波动作即绿」的剩余桶；已清偿/已隔离两项当前亦绿。）

## 二、WP2 跨波残余 4 项终态

### 1. debt_ratchet（P1 所有 → 只记录；基线文件本波零接触）

`python scripts/debt_ratchet.py check` @ 314a441fa 实测违规（对照基线 `scripts/debt_ratchet_baseline.json`，
最后改动 `4c0b491e1` 2026-12-12，#2441 未重钉）：

| 规则 | 基线 | 实测 | Δ | 增量归属（git 对账 4c0b491e1..314a441fa） |
|---|---|---|---|---|
| dict_str_any | 9530 | 9538 | +8 | 峰值 9606@8e78987a1（#2438 系带 +99 后 P3/P1 清偿）→ #2443 portable_session −10、#2446 atlas_jobs→v5 拆分等收回；残余净 +41/−33，净增持有者：workflow_runtime 家族 +19（template_subscriptions +7、workflow_templates +5、sla +4、templates +3、budgets/notifications/approval_rbac +4 —— P4 审批会签面）、local_cartography/qa.py +4、label_template.py +4、session_context_views_schema.py +3 等，全部他波文件 |
| assertless_tests | 58 | 65 | +7 | journeys L242 ← `1c0dabae2`（#2438 波）；test_data_fabric_pagination_contract ×7 ← `aaf637cae`（#2444 P4 数据访问波） |
| frontend_explicit_any | 382 | 386 | +4 | frontend/lib/map-commands/layerCommands.test.ts ← `2cc23e7ad`（#2446 qa-visual；P1 前端占用面） |
| god_modules | semantic_checks.py ≤2658 | 2717 | +109（超 slack 50） | `bf669a1a6`（#2446 qa-visual：图例等价/必需图例门认识原生热力色带与图例族） |

**终态**：基线文件归 P1（本波禁触，diff 零接触）；以上违规全部**他波带入**，按任务口径如实记录，
由 P1 在新头部重钉（与 12-14 版口径一致）。本波对债务面**零净增**（唯一 app 侧 diff 无——本波只改测试与脚本上限）。

### 2. live_registry binding_unbacked（已由 #2443 清偿）

`tests/unit/gis_tool_conformance/test_live_registry_audit.py` 定向复跑 **6 passed**。
#2443（`2f44f0afe`）已按文件先例披露进位 254→256（逐名比对 +2/-0 = #2421 的 execute_python/python_workspace）。
本波上限**零改动**（前后值：进波前 256，出波后 256）。

### 3. structural_perf multi_domain_turn（仍红 → 逐字节归属记录；基线本波零改动）

- 实测 `context_chars_multi_domain_turn` = **39,940 > 39,467**（+473）；`schema_count` 55 不变（计数闸绿）。
- **环境等效已证**：临时 worktree @ `60cdbfe14`（#2443 钉 39467 的树）同 venv 实测 **恰 39,467**，逐字节吻合。
- **归属（逐工具字节差）**：+473 全部来自 #2446（qa 视觉闭环）对 `app/tools/layer_manager.py` 的描述面改动——
  `switch_base_layer` 248→637（**+389**：BM25 可检索词中英对照 + 何时用 + available 如实披露 + param_descriptions）、
  `update_layer_appearance` 742→826（**+84**）。相关 4 个 #2446 提交：23ac07b89 / e1fae9672 / 61c76d643 / 941c9066f。
- **为何不裁文本补偿**：该文本是 #2446 评审通过的刻意修复（audit4 Case 1：BM25 检索不到底图工具 →
  检索词入描述），裁剪即撤销其修复；且同文件注释明示其他 schema 预算（tier-2 18KB、Pi 动态面 32KB）
  已卡临界，挪移字节会破坏别处余量。#2446 文件不在本波任何占用面，但「修正实现」的代价是弱化他波契约。
- **终态**：基线 39467 **保持不动**（本波「棘轮只减不增/基线只允许下调」纪律），+473 逐字节归属
  #2446 qa 视觉域，按闸自身章程（「上下文膨胀必须显式抬基线」）需该域后续波次
  `STRUCTURAL_UPDATE_BASELINES=1` 显式抬基线并附 PR 说明。红灯清单如实留红 + 归属。

### 4. golden_surface 间歇（本波根因定位 + 隔离修复）

- **CI 失败形状**（run 49074182547 shard6 gw3 原始日志取回）：`把地图导出成图片: none of {'finalize_display'}
  reachable (surface=['brief_export','brief_preflight','export_atlas','export_batch_maps','export_thematic_map',
  'get_local_admin_boundary','gis_component_query','list_available_tools']...)`。
- **根因（确定性复现）**：`app/lib/gis/capability_availability_cache.py` 的快照结构键 =
  reg 指纹（仅 name+schema）+ 目录代 + caps/algos 摘要 + host/cert/boot，**不含 descriptor 的
  status/lifecycle**。同 worker 先序测试把 `finalize_display` descriptor 改为 EXTERNAL_UNAVAILABLE
  （lifecycle/扩展停用类测试）并触发面计算时，毒快照按同键入缓存；受害文件用全新干净 registry
  计算面 → 同键命中旧代 → finalize_display 被 availability 投影抑制（scores.pop +
  availability_suppressed）→ `compute_turn_active_tools` 的「预算后重钉」被 `skip=avail_suppressed`
  拦下 → 必达工具不可达。探针两例（毒编译→干净 registry 命中→不可达）与 CI 失败形状逐位一致。
  「与 registry 重型文件同批串跑显形、单跑/-n 2 绿」即此机制（单跑无先序毒源）。
  与 12-12 D7（runtime manifest 缓存残留）同族。
- **修复（只改测试与夹具）**：`tests/unit/test_pi_surface_metrics.py` 加 autouse
  `_fresh_availability_snapshot`（每例前后 `invalidate_availability_snapshot()`）+ 两例回归守卫
  （毒编译例证明缺陷真实存在；幸存例在夹具保护下必达——移除夹具即红）。
- **验证**：文件 8 passed **两遍**一致（原 6 例全绿无回归 + 2 例新守卫）。

## 三、派生面（本波改动后的必需收敛）

- 本波改了 3 个测试文件 → 质量清单/报告/账本指纹过期 → 按 12-14 波同款工作流刷新
  （`gen_quality_manifest.py` + `gen_frontend_behavior.py` + `gen_release_readiness.py` +
  `refresh_derived_artifacts.py` + `check_generated_staleness.py`）。
- **顺带修复一个产物弱化缺陷**：`gen_frontend_behavior.py` 的 `_MAX_TEST_FILES = 800` 被
  #2445/#2446 波后 809 个前端 `*.test.ts*` 顶爆，字典序排尾的 `tests/behavioral/`（唯一带
  `@behavior` 打标）被截断 → 再生成写 **0 behaviors**（提交版 2 个）。抬高至 1600（留 ~2× 余量，
  「不静默截断」守卫保留）→ behavior_count=2 如实恢复。该闸在纯净 314a441fa 上已是红的
  （committed 2 vs 再生成 0 的字节闸失配），属**既有缺陷**，非本波引入。
- requirements.lock：refresh 链会重写（无 -c 环境再编译，与提交版逐字节不同）——按 12-14 P3 先例
  **落盘后还原**，diff 零接触（P1 依赖文件）。
