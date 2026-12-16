# PR: p2(GOAL-20261215-P2-SHARD-REDLIST-FINAL): 分片与红灯清单终验——跨波残余 4 项清偿 + 12-14 波与依赖波后的定向复核 + harness 加固 + 六分片各一遍实测 + 红灯清单重写

**合并顺序：P1 之后（派生文件冲突以 P1 为准重放）。本 PR 不合并、不等线上 CI。**

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书《P2 ｜ 基础完善（分片与红灯清单终验）》——在 `314a441fa` 上把六分片跨波残余红灯收尾并产出实测红灯清单（WP1–WP8）。
- Baseline：`origin/master @ 314a441fa`（2026-12-15，merge of #2455；执行时 `git log --first-parent -1` 实测无漂移）。开局 open PR = 0、open issue = 0。
- Dedup：P1（依赖/前端/派生台账/棘轮基线/main.py 限流段/CHANGELOG）、P3（python_exec/前端）、P4（色带/审批会签）、P5（Pi 产品面）占用面与本 diff 零交集（`git diff --name-only origin/master` 全集核对，见 `DEDUP_MATRIX.md`）；52 项清单中 39 项「已由 #2438/#2440 消除」只复跑归属不重复修复；live_registry 进位与 structural 基线 39467 均 #2443 已做，本波只复跑确认。

## 根因与证据（Problem Evidence）

1. **golden_surface 间歇（跨波残余 4 项之一，12-10/12-12/12-14 三波披露未治）**：`app/lib/gis/capability_availability_cache.py` 的快照结构键只盖 reg 指纹（name+schema）、目录代与 caps/algos 摘要，**不含 descriptor 的 status/lifecycle**。同 xdist worker 先序测试把 `finalize_display` 改为 EXTERNAL_UNAVAILABLE 并触发面计算时，毒快照按同键入缓存；受害文件以全新干净 registry 计算面 → 同键命中旧代 → finalize_display 被 availability 投影抑制（scores.pop + availability_suppressed）→ `compute_turn_active_tools` 的「预算后重钉」被 `skip=avail_suppressed` 拦下（`app/services/chat/pi_native_surface.py:946-951`）→ golden 门必达工具不可达。探针两例确定性复现（毒编译 → 干净 registry 命中 → 不可达）与 CI run 49074182547 shard6 gw3 的原始失败输出逐位一致。排除项：tool_metrics error 残留（探针证伪）、语义检索注入（env 未设）、lexical 索引（键含全量 descriptor 指纹）。
2. **structural_perf 仍红（+473）**：314a441fa 实测 39,940 > 基线 39,467。环境等效已证——`60cdbfe14`（#2443 钉基线树）同 venv 实测恰 39,467。逐工具字节差闭合：`switch_base_layer` 248→637（+389）+ `update_layer_appearance` 742→826（+84），均为 #2446（qa 视觉闭环）评审通过的刻意描述文本（BM25 可检索词 + 何时用 + available 如实披露），且同文件注释明示 tier-2 18KB / Pi 32KB 预算已临界。
3. **依赖波两闸确定性红（WP4）**：#2450 把 pypdf 下限提到 7.3.1，`test_pypdf_lock_compatibility.py` 仍钉 7.2.0 ∈ specifier（2 例红）；#2449+#2451 放宽 dateutil<5 / pandas<4.0 后，`test_dependency_runtime_compatibility.py` 的旧 guard「不得同时放行 pandas 2.3.3 与 dateutil 3/4」（4 例红）与声明面契约冲突。两闸均为「跟随声明契约」型守卫，属测试过期。
4. **派生链弱化产物（既有缺陷，WP1 复跑时发现）**：`scripts/gen_frontend_behavior.py` 的 `_MAX_TEST_FILES = 800` 被 #2445/#2446 波后的 809 个前端 `*.test.ts*` 顶爆，字典序排尾的 `tests/behavioral/`（唯一 `@behavior` 打标）被截断 → 再生成写 **0 behaviors**（提交版 2 个）。纯净 314a441fa 上该闸即红（committed 2 vs 再生成 0 字节闸失配），自 12-13 无完整分片读数未暴露。
5. **ruff 存量 5 处（master 既有）**：`test_model_catalog_drift_check.py:153` 的 `cwd=REPO` 笔误（模块只定义 REPO_ROOT，潜伏 NameError）+ F401 ×4（#2444/#2445 带入）。
6. **分片实测（WP6，本地一遍）**：分片 2 全绿；分片 1/5/6 的失败集 = 确定性残余 2（debt_ratchet、structural_perf，均跨波归属）+ 负载型间歇 3（xdist worker 崩溃 ×2、取消收敛竞态 ×1；单跑全绿）；分片 3/4 达 40 分钟帽未跑完（97%，已观测 F 标记 1/4，如实标注）。

## 改动清单（Architecture & Files）

- **`tests/unit/test_pi_surface_metrics.py`**（WP2/WP5）：autouse `_fresh_availability_snapshot`（每例前后 `invalidate_availability_snapshot()`，与 12-12 D7 runtime manifest 先例同形）+ 两例回归守卫（毒编译例证明缺陷真实存在；幸存例在夹具保护下必达，移除夹具即红；毒例自愈 `_descriptor_cache`）。文件 8 passed ×2。
- **`tests/test_pypdf_lock_compatibility.py`**（WP4）：下限断言跟随 #2450（7.2.0→**7.3.1** ∈ / 7.3.0 ∉），等强。
- **`tests/test_dependency_runtime_compatibility.py`**（WP4）：dateutil 守卫按 #2449/#2451 放宽契约重钉——窗口显式有界（<5 / pandas <4.0）+ 锁定对（2.9.0.post0 / 2.3.3）放行 + 双 lock 联动；运行时 tz/DST 探针（用锁定版本实测）原样保留。
- **`scripts/gen_frontend_behavior.py`**：`_MAX_TEST_FILES` 800→1600（现量 ~2× 余量，「不静默截断」守卫保留）→ 再生成 `behavior_count=2` 与提交版逐字节恢复（diff 零变化）。
- **ruff 存量清偿**：REPO→REPO_ROOT 笔误修复 + F401×4（`test_session_fork_tree_endpoint.py`、`test_data_fabric_pagination_contract.py`、`test_pi_continuation_restore.py`）。
- **派生文件再生成**（本波测试改动指纹同步）：`QUALITY_MANIFEST.md` / `quality-manifest.json` / `quality-report.json` / `generated-artifacts.json`、`RELEASE_READINESS.{json,md}`、`execution-catalog.manifest.json` / `summary.md`；`requirements.lock` 两次被刷新链重写均**还原**（P1 依赖文件，diff 为零接触）。
- **`docs/quality/SHARD_RED_LIST.md`**（WP7）：改写为「314a441fa 基线实测」版——本地六分片命令、各分片读数、逐项归属（确定性残余 2 + 负载型间歇 3 + 未跑完分片 3/4 如实标注）、无归属失败项 = 0（四个跑完分片口径）；12-14 版全文下沉历史存档。
- 新增：无代码文件新增；`planning/GOAL-20261215-P2-SHARD-REDLIST-FINAL/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`。

## 验证命令与输出摘要（Test Evidence）

本地串行；`--no-cov`；CI-lane 文件带 `-m "not perf and not cartography and not real_services"`。完整构建 0 次；后端全量测试仅收尾六分片各 1 遍；其余全部单文件/定向（单命令 ≤10 分钟帽）。

- **WP1（52 项复跑）**：批1（10 文件）90 passed；批2（7 文件）128 passed；批3a（9 文件）158 passed + 2 failed（派生 staleness，见下条修复后四闸 65 passed）；批3b（4 文件）104 passed + 1 skip（既有 pyarrow 环境型）；配对复跑（pi_abi 13 / audit4 15 / planning_v3 34 / g02 22）全绿。逐项状态入 `BASELINE.md` §一。
- **WP2**：`test_live_registry_audit.py` → 6 passed（#2443 已清偿）；`test_structural_perf_gates.py` → 仍红 39940>39467（归属记录，基线未动）；`debt_ratchet.py check` → 4 类违规（归 P1 记录）；`test_pi_surface_metrics.py` → **8 passed ×2**（原 6 例无回归 + 2 守卫）。
- **WP3**：#2442+#2445 的 9 个测试文件合跑 → 119 passed + 1 skipped；#2446 的 13 个测试文件 → 287 passed。
- **WP4**：两闸修复后 `test_pypdf_lock_compatibility.py + test_dependency_runtime_compatibility.py` → **14 passed ×2**；`test_local_geodata_tools.py`（osmium 4.4.0）→ 16 passed；`test_export_sample_pdf_text.py + test_g47_publication_readback.py`（pypdf 7.3.1 抽取抽样）→ 18 passed；pandas/xdist 破坏面扫描为空（无 deprecated API 命中）。
- **派生链**：`gen_quality_manifest.py` + `gen_frontend_behavior.py`（上限修复后 behavior_count=2）+ `gen_release_readiness.py` + `refresh_derived_artifacts.py` 收敛；`check_generated_staleness.py` → fresh；`gen_release_readiness.py --check` → ok（verdict=NOT-READY 为 master 预期内容态）；四闸复跑 65 passed。
- **WP6 六分片各一遍**（`-n 2 --dist loadfile`，40 分钟帽/分片，串行）：

| 分片 | 结果 | 失败集 |
|---|---|---|
| 1 | 1 failed / 5944 passed / 24 skipped / 1 xfailed（27:04） | `test_ws_collab_reauth::test_disabled_account_closes_on_periodic_reauth`（worker gw1 崩溃 → 负载型间歇，单跑 10 passed 含合跑绿）；golden 门同批 8/8 绿 |
| 2 | **0 failed** / 5287 passed / 38 skipped（31:58） | 无 |
| 3 | **未跑完**（40 分钟帽 exit 124，97%） | 已观测 1 个 F 标记，summary 未及打印 — 如实标注，不虚构归属 |
| 4 | **未跑完**（40 分钟帽 exit 124，97%） | 已观测 4 个 F 标记 — 同上 |
| 5 | 2 failed / 5898 passed / 37 skipped / 5 xfailed（26:31） | `test_debt_ratchet::test_checked_in_baseline_passes`（P1 残余）+ `test_f6_cancel_mid_wave…`（to_thread 残留竞态 → 负载型间歇，单跑绿） |
| 6 | 2 failed / 5967 passed / 24 skipped（35:01） | `test_context_schema_bytes_gate[multi_domain_turn]`（#2446 归属）+ `test_scale_20k_recall_and_bounded_time`（worker 段错误 Fatal → 负载型间歇，单跑 4 passed） |

- **WP8 两遍一致**：`test_pi_surface_metrics.py` 8 passed ×2；两依赖闸 14 passed ×2；ruff 修复面 4 文件 39 passed ×2。
- **验收 Oracle**：`pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q` → **59 passed**；`ruff check app/ tests/ main.py manage.py`（0.16.8，CI 对齐版）→ **All checks passed!**（exit 0）；`git diff --check` 通过。

## 红灯清单对账表（52 项 → 当前状态，摘要；逐项全表见 BASELINE.md §一）

run 49074182547 的 52 项在 314a441fa 上：**49 绿**（含 #2442 的 9 项修复面经复跑保持绿）+ **1 已由 #2443 清偿**（live_registry binding_unbacked，复跑 6 passed）+ **1 本波根因隔离**（golden_surface）+ **2 归属记录仍红**（debt_ratchet→P1、structural_perf→#2446 域）。52 项测试文件全部健在、无删除/改名；范围（8e78987a1..314a441fa）内被改的清单内测试文件只有 3 个（均为其自身修复 PR）。依赖波 #2447–#2455 对 tests/ 零改动。

## 定向复核清单（WP3/WP4，文件 / 结果）

见 `DECISIONS.md` D4/D5/D6：WP4 两确定性失败文件修复后 14 passed ×2，osmium 16 passed，pypdf 抽样 18 passed；WP3 共 22 文件（批A 119+1skip、批B 287）全绿。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent（Explore，与实现者分离上下文，现场核对 `/tmp/p2final-shards/` 原始 xml/log 与三面声明）；结论：**ACCEPT-AFTER-FIXES**（P1 两项已在提 PR 前清偿）
- 计数：P0 ×0 / P1 ×2 / P2 ×3 / P3 ×4
- 逐条清偿：`P1-1 红灯清单「无归属=0」头条口径` → 改述为双口径（已跑完四分片零未归属；分片 3/4 的 5 个观测标记单列「未能归属」）；`P1-2 HEAD 提交完整性（绝对路径+六件套未入库）` → 工作区全集一次性提交 + rg 零命中复核；`P2-1 dateutil「等强」过夸` → §四/PR body 改述为跨组合禁止退役、组合风险由依赖波承担；`P2-2 幸存例顺序耦合未登记` → docstring 改述同一 module registry + 显式耦合登记；`P2-3 毒例自愈不完整` → 同步清 `_descriptor_fp_cache` 条目、注释收窄；`P3-1/P3-2/P3-4` → 注释计数口径、交叉引用、毒例改名、分桶口径加注，全部已修。
- 未清偿项（归属移交，非本波越界）：分片 3/4 补跑归属、debt_ratchet 待 P1 重钉、structural +473 待 #2446 域抬基线、快照结构键产品面根治待 P5 登记、`requirements.txt` 陈旧注释（:41-52 pandas/dateutil、:142-144 pypdf）待 P1 顺带修。详见 `REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：产品代码零改动（app/ diff 为空）；全部改动限于测试文件、一个质量扫描器上限与派生再生成。两依赖闸为契约随已合并依赖波重钉：pypdf 下限断言等强平移（7.3.1∈/7.3.0∉）；dateutil 闸由「跨组合禁止（pandas 2.3.3 × dateutil 3/4）」退役为「单窗有界 + 锁定对探针」——声明面单独解析（不带 lock）命中损坏组合的风险自 #2449/#2451 放宽后即由依赖波承担，本波不回滚声明窗（依赖文件归 P1），运行时由 lock 钉版（dateutil 2.9.0.post0）+ tz/DST 探针兜底；golden 隔离为纯增量夹具 + 新守卫，不删不弱任何既有断言；frontend-behavior 上限修复使**已提交产物可如实再生成**（修复前再生成即弱化），属堵弱化。
- 回滚开关：无新 flag；回滚 = revert 本 PR（派生文件随 revert 恢复）。
- 残余风险：① 分片 3/4 未跑完（97%），其失败集未知——已如实标注，建议后续波次以 CI 或放宽帽补跑；② 负载型间歇 3 例（worker 崩溃 ×2、取消竞态 ×1）的根因在 native/线程层，本波不复现、不修（与 12-12 V2 段错误披露同族），仅归类披露；③ structural +473 需 #2446 域显式抬基线，debt_ratchet 需 P1 重钉——两项结构性残余按所有权移交，红灯清单留红。

## Out of Scope

不改依赖声明与 lock（P1）、不改任何产品代码、不动任何棘轮上限/基线数值（本波上限前后值逐项见 BASELINE §二与红灯清单 §四）、不新增 ADR、不合并 PR、不等线上 CI。
