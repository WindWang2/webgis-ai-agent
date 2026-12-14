# PR: p2(GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO): 六分片终验归零——分片 4 稳定核 24 例 + 分片 1/3 残余 + 分片 2 首测 + 分片 5 golden 漂移 + 派生物 staleness + harness 顺序独立性 + 红灯清单重写

> **结论先行**：任务书基线（`55aff956c`）上的 42 例既有红已全部清偿；终验过程中
> 又抓到 17 类红、清偿 16 类（harness 既有的顺序泄漏 / 量具 4 类、本波派生物账本盲区
> 1 类、并行波次批量合并后的交叉缺陷 10 类——其中结构性能闸只清偿了本波自己的那一半——
> 收尾补跑才暴露的竞态 2 类：测试侧的跨秒重签、产品侧的目录并发读）。最终读数上六分片
> 各三遍（两遍正向 + 一遍逆序），
> **失败并集 3 例，全部是别的波次所有的基线 / 上限决定**（见「需要裁决的残余」），
> 本波按任务书约束未动。标题沿用任务书原文，但「归零」在新头部上尚差这 3 例 ——
> 需要三个一行量级的基线动作，本 PR 无权自行执行。

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO 任务书（P2 基础完善波：对六个后端
  分片做终验——每分片 CI 命令本地两遍 + 逆序一遍，逐例分诊清零「纯净基线同集既有红」，
  重写 `docs/quality/SHARD_RED_LIST.md`）。
- Baseline：`origin/master @ 55aff956c1bc03ef75fbcb1a3354db8cf2133cac`（任务书钉死；
  本波唯一基线表 `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/BASELINE.md`）。
  **执行期间 master 两次前移**：先到 `d018321bb`（12-13 13:15–13:57，P1 / P3 / P4 / P5 /
  #2421 / #2435 / #2436 连同本波的 #2417 被批量合并）→ `git rebase origin/master`，派生物
  在新头部整体重生成，终验在新头部重做；收尾时再到 `029fc4c79`（#2437，只改 7 个派生
  文件，无代码 / 测试改动）→ 再次 rebase 并重新生成派生物（见下「关于取数提交」）。
- Dedup：本波的 PR #2417 被合并时 head 只是 12-12 23:31 的早期快照 `8dfa2f8df`
  （1 提交 10 文件：3 个测试文件的断言对齐 + 早期规划文档）。**本波主体当时未推送，
  不在 master 里**；本 PR 是同一分支在 rebase 后的完整交付，因 #2417 已合并而新开。
  其余同批 PR 均已合并，无 open PR 与本分支重叠；与它们的文件重叠面已在 rebase 中
  处理（9 个两边都改的派生物一律取上游后重生成；`app/services/chat/portable_session.py`
  两侧改的是不同区域，自动合并）。逐文件核对见 `DEDUP_MATRIX.md`。

## 根因与证据（Problem Evidence）

**六分片基线表 → 终验表**（基线 = `55aff956c` 纯净树两遍；终验 = 每个分片在最终读数上
的三遍——两遍正向 + 一遍逆序）：

| 分片 | 模块 | 基线 pass1 | 基线 pass2 | 终验逐遍 | 失败并集 | 取数提交 |
|---|---|---|---|---|---|---|
| 1 | 491 → 494 | 4F / 6824P / 30S / 5xf | 3F / 6825P / 30S / 5xf | D：1F / 5439P / 12S ×3 | `test_debt_ratchet`（残余） | `db12b2f58` |
| 2 | 490 → 494 | 3F / 5833P / 35S | 2F / 5834P / 35S | B：8737P / 37S；8737P / 37S；逆序 8736P / 38S | 无 | `a28a7a3cf` |
| 3 | 490 → 494 | 12F / 5519P / 52S / 1xf | 11F / 5520P / 52S / 1xf | B：6024P / 43S / 5xf ×3 | 无 | `a28a7a3cf` |
| 4 | 490 → 494 | 13F / 5549P / 40S | 13F / 5549P / 40S | C：1F / 5576P / 31S ×2；B 逆序：同 | `test_live_registry_completeness_ratchet`（残余） | `a28a7a3cf` |
| 5 | 490 → 494 | 4F / 5780P / 21S | 4F / 5780P / 21S | B：1F / 5846P / 25S / 1xf ×3 | `test_context_schema_bytes_gate[multi_domain_turn]`（残余） | `a28a7a3cf` |
| 6 | 490 → 494 | 6F / 7701P / 24S | 6F / 7701P / 24S | B：5929P / 54S ×3 | 无 | `a28a7a3cf` |

（F = failed、P = passed、S = skipped、xf = xfailed；B / C / D 为终验轮次，见红灯清单
§一。）顺序独立性裁决六个分片全部 OK。

**关于「取数提交」——读数沿用到了最终提交，六分片没有整体重跑，依据如下**：

1. 「取数提交」是终验实际执行时分支上的提交（当时基于 `d018321bb`）。分支随后 rebase 了
   两次，这些提交保留在执行机的本地备份分支里，不在本 PR 的历史中（对应表见 DECISIONS D54）。
2. **分片 2–6 的读数取自 `a28a7a3cf`，没有在 `db12b2f58` 上重跑**：两棵提交之间的差异
   只有分片 1 清单内的一个测试文件（六份清单逐字节不变、该文件无任何 import 方）。
3. **rebase（`d018321bb` → `029fc4c79`）带来的差异**：master 只改了 7 个派生文件；在本
   分支重新生成后，质量清单 / 质量报告及其账本与终验时**逐字节相同**，
   `RELEASE_READINESS.{json,md}` 与 `generated-artifacts.json` 各差一行（「生成时的
   提交号」及账本里对应的两个指纹）。
4. **收尾复跑抓到的目录读竞态修复**（`331d22e5d`）是取数树之后唯一的代码改动：产品
   1 个文件（`app/services/generated_files/catalog.py`）+ 测试 2 个文件。点名了该函数
   任一入口的测试共 7 个文件，连同 2 个相关测试在修复提交上跑了三遍（两遍正向 + 一遍
   逆序），每遍 73 passed、裁决 OK；仓内没有「遍历注册表并逐个执行工具」的测试。
5. 最终提交相对取数树的全部差异 = 上面那个测试文件 + 本波文档 + 3 个派生物各一行 +
   目录读竞态修复。读取派生物的测试与可达目录聚合的测试，都已在修复提交上复跑，结果见
   「验证命令」。机械核对与复核命令见 DECISIONS D51 / D54 / D55。

1. **基线既有红 42 例**（稳定核 39 + 只在其中一遍出现的顺序型 3）：逐例同集的证据是
   两遍 junitxml 的 `comm` 比对；分诊见 DECISIONS D1–D26。
2. **两处真实产品回归**（此前没有任何测试经 dispatch 面覆盖）：
   - `app/tools/context_revalidation_tools.py`：`0122fd956` 的 scope 加固后，
     `webgis_context_bind_mission` / `webgis_context_revalidate` 从未把服务端绑定的
     调用方 project 传给服务 → 对所有 project 域 mission 永久 `scope_mismatch`
     （修复：`:22` 的 `_caller_project_id()`，两处调用 `:122` / `:169`）。
   - `app/tools/local_stats.py:432`：#2410 `3fc7a342b` 把新工具的「decorator + def」
     整段插进 `get_township_center` 的 `@tool(...)` 与其 `def` 之间 → 该名字注册到了
     分级图函数，真函数成死代码；新工具又未进 `local_data_query` 平台候选表
     （补登记：`app/lib/gis/algorithms/platform.py:126`）。
3. **补 dispatch 测试时又暴露 5 处工具面缺陷**（27 个「零测试引用」工具的债底下）：
   `ts_smooth_gapfill` 的 `values` 被严格注解收成 `List[float]`，JSON 表达不了 NaN，
   「null 视为缺口」不可达（`app/tools/strict_schema_types.py:215` 的 `NullableNumListArg`，
   用于 `science_temporal_tools.py:249`）；`webgis_diagram_symbol_{inspect,plan,apply}` 的
   函数签名是单个 `args` 形参而 registry 把字段展开成关键字调用，三件全死
   （`diagram_symbol_tools.py:111 / 140 / 175`）；`expected_revision: int = Field(None)`
   省略即校验失败；`webgis_symbol_layer_*` 的 typed 错误被 `_bound_receipt` 投影掉；
   `webgis_print_layout_preview` 从未收 `plan` 字段（`print_layout_tools.py:349`）。
4. **harness 顺序泄漏四处 + RSS 量具两处**：取消令牌表（`CancellationRegistry` 进程级
   `job_id → token` × 每测试全新 sqlite 库的 id 撞号）与工具执行上下文（同步测试体写在
   pytest 主线程 contextvar 上且不复位）——两处复位夹具在 `tests/conftest.py:551` / `:574`；
   在飞 turn 表（`test_runtime_chaos_pi` 栽条目不还原）；根日志器级别（`test_logging_config`
   留在 DEBUG，下游把 1.3 万条 DEBUG 记录计成 26MB「泄漏」，还原夹具
   `tests/test_logging_config.py:14`）；`ru_maxrss` 是 worker 生命期高水位而不是本测试的
   内存（两例）。每处都有「修前单进程确定性复现 → 修后通过」的成对证据。
   收尾补跑还抓到一处**测试侧跨秒竞态**（不是顺序泄漏）：P4 webhook 重放用例的辅助
   函数逐次重签，而签名覆盖时间戳 —— 两次请求一旦跨秒就是两笔合法投递
   （`tests/unit/workflow_runtime/test_p4_webhooks.py:286`，仅测试侧修复）。
5. **派生物**：`scripts/model_catalog_drift_check.py` 被 ADR-0339 与工作流引用，但
   `.gitignore` 的 `/scripts/*` 把它吞掉从未入库；认证表的账本输入声明漏了算法注册表
   （账本报 fresh → 刷新链跳过再生成；补全见 `app/lib/quality/artifact_graph.py:109`）；
   合并后 `RELEASE_READINESS` 陈旧。
6. **批量合并后的 master 自带一批交叉缺陷**：纯净 `d018321bb` 在闸门子集上实测
   **5 failed / 74 passed**，终验 A 又抓出 9 类——两波共用迁移号 0119 未登记、三波新增
   模型未进 `migrations/env.py` 的显式清单、术语表 ADR 矩阵与工具名白名单未随动、
   #2436 的工作流违反治理契约、P5 改了 tier-2 预算契约而测试未随动、P3 的测试夹具
   打桩点与代码绑定不符（`app/services/jobs/submit.py:28` 是导入期绑定，夹具只打了
   源头模块）等。逐例见 DECISIONS D32–D48。
7. **收尾复跑抓到一处产品侧读竞态**：会话文件目录对「交付作业」的投影由两个并发查询
   拼成（已完成交付 / 未完成作业行），作业恰在两次读之间完成时两侧都读不到
   （`app/services/generated_files/catalog.py` 的 `list_session_files`）。约 100 次运行
   出 1 次；确定性探针 3/3 复现。逐例见 DECISIONS D55。

## 改动清单（Architecture & Files）

**逐文件修复表**（相对 origin/master `029fc4c79` 共 89 个文件）：

| 面 | 文件 | 改动 |
|---|---|---|
| 产品回归 | `app/tools/context_revalidation_tools.py` | 新增 `_caller_project_id()`（`best_effort`；`ToolExecutionContext.project_id` → `RuntimeContext.project_id` → `""`），两处服务调用透传 |
| 产品回归 | `app/tools/local_stats.py`、`app/lib/gis/algorithms/platform.py` | 装饰器块归位；平台候选表补登记 |
| 产品词表 | `app/services/gis_harness/representation_binding/taxonomy.py` | 分类表补登记 3 个已注册的 intent kind（`PatchLayerLabelAuthoringIntent` / `ApplyFlowProductIntent` / `ApplyTrajectoryProductIntent`）；分片 4 的 fail-closed 闸 `binding_taxonomy` ×2 因此转绿 |
| 产品读竞态 | `app/services/generated_files/catalog.py` | 会话目录对交付作业的两次读改为先读未完成行、再读已完成交付，并以带回执的已完成视图为准去掉过期的未完成行；两条查询本身未改 |
| 工具面缺陷 | `app/tools/strict_schema_types.py`、`app/tools/science_temporal_tools.py` | 新增 `NullableNumListArg`；`ts_smooth_gapfill.values` 恢复缺口入口（参数描述同步精简，守住结构性能闸的字节基线） |
| 工具面缺陷 | `app/tools/diagram_symbol_tools.py` | 签名逐字对齐参数模型；`expected_revision: Optional[int]` |
| 工具面缺陷 | `app/tools/cartographic_asset_tools.py` | `_bound_receipt` 失败路径透传 `code/message/correction_hint` |
| 工具面缺陷 | `app/tools/print_layout_tools.py` | `plan` 形参 → `service.preview(plan_override=…)` |
| 描述符/变体 | `app/tools/{acceptance,session_model,turn_context,feature_proposal}_tools.py`、`app/lib/gis/algorithms/{data_access,network,terrain}.py` | `tags` ×11、`side_effect` ×2；4 个重算法按实现活守卫声明规模窗口 |
| 派生物账本 | `app/lib/quality/artifact_graph.py`、`tests/quality/test_generated_artifact_graph.py` | 两张认证表的输入声明补全（取消扫描根 ×6 + 内省代码 + `json_size` + 算法注册表及域包）+ 防漂移守卫 |
| 他波合并缺陷 | `migrations/env.py`、`.github/workflows/derived-artifacts-refresh.yml`、`migrations/.alloc.json` | 补 5 个模型模块的显式 import（P4 ×2 在基线期，P3 ×1 + P4 ×2 在终验后）；#2436 工作流改为顶层最小权限 + job 级写权限 + PR 条件式取消；0119 撞号登记 |
| 跨波合并面 | `app/services/chat/sse_contracts.py`、`.github/workflows/model-catalog-refresh.yml`、`docs/integration/adr-link-baseline.json` | 词表登记 3 个已发射事件；`concurrency.group`；删除已可解析的悬空引用基线条目（6 → 5） |
| 他波域名文件（仅标记） | `app/services/chat/portable_session.py` | 一行 `# h01:allow` 标记 + 注释（零行为） |
| harness | `tests/conftest.py`、`tests/topology_workbench/test_api_g31.py`、`tests/test_runtime_chaos_pi.py`、`tests/test_logging_config.py`、`tests/unit/workflow_runtime/test_p4_webhooks.py` | 两个 autouse 复位夹具；三处泄漏源各自还原；重放用例的辅助函数改为携带给定签名头（跨秒竞态） |
| harness 量具 | `tests/data_operations/test_scale.py`、`tests/unit/temporal_media/test_faults.py` | RSS 改为进入时基线的增量，阈值不动（1200MB / 2 GiB） |
| 他波测试随动 | `tests/unit/local_cartography/test_batch.py`、`tests/test_adr_numbering.py`、`tests/test_prompt_tool_name_integrity_438.py`、`tests/unit/test_audit4_catalog_and_discovery.py` | 夹具打桩点修正；矩阵 / 白名单 / 预算契约改钉现行事实 |
| 基线期既有测试随动（逐名） | `tests/integration/test_skill_api.py`、`tests/test_critical_auth_hardening.py`、`tests/test_pdf_export_auth.py`、`tests/test_generated_files_journeys.py`、`tests/unit/gis_context/test_revalidation_scenarios.py`、`tests/unit/gis/test_g02_science_oracles.py`、`tests/unit/gis/test_platform_capabilities.py`、`tests/unit/test_gc_process_recovery_review.py`、`tests/unit/test_geocompute_v6_routes.py`、`tests/unit/test_geocompute_v7_cluster.py`、`tests/unit/test_pi_abi_adversarial.py`、`tests/unit/test_planning_v3_scenarios.py`、`tests/unit/test_review_export_harness_5f.py`、`tests/unit/test_simulation_runtime.py` | 基线红的测试侧清偿：断言对齐现行契约 / 夹具隔离，逐例见红灯清单 §二 与 DECISIONS D1–D26 |
| 本波文档 | `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/{BASELINE,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md` | 基线表、分诊、去重矩阵、记账、review、PR 正文：早期快照已随 #2417 入库，这里是 rebase 后的全量版本 |
| 派生物 | `scripts/model_catalog_drift_check.py`（新增）、`.gitignore`、`docs/quality/{QUALITY_MANIFEST,QUALITY_REPORT}.md`、`docs/quality/{generated-artifacts,quality-manifest,quality-report}.json`、`docs/quality/certifications/RESOURCE_SAFETY.md`、`docs/catalog/execution-catalog/{capability-chains,summary,tools}.md`、`docs/catalog/execution-catalog/execution-catalog.manifest.json`、`docs/workflows/workflow-catalog.md`、`docs/science/BENCHMARK_MANIFEST.md`、`docs/integration/RELEASE_READINESS.{json,md}` | 脚本入库 + 白名单一行；在新头部整体再生成（`docs/science/ALGORITHM_CATALOG.md` 已被 master 的 #2437 再生成，本分支与其逐字节相同、不在 diff 内） |
| 棘轮 | `docs/quality/findings-baseline.json`、`tests/unit/gis_tool_conformance/test_live_registry_audit.py` | 上限下调；撤回误钉的 255 → 254 |
| 门与文档 | `scripts/check_import_boundaries.py`、`tests/test_import_boundaries.py`、`docs/architecture.md`、`docs/quality/SHARD_RED_LIST.md`、`planning/GOAL-20261205-P2-FRONTEND-CARTOGRAPHY-CI-ENV-GATES/PR_BODY.md`、`planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/DEDUP_MATRIX.md` | h01 错误信息 / 文档同步；红灯清单重写；一处 file-URL 字面量改述；去重矩阵计数更正 |
| 回归测试 | `tests/test_session_generated_files.py` | 目录读序 ×2（单元）；端到端的那一例在 `tests/test_generated_files_journeys.py` 里（见「基线期既有测试随动」行） |
| 测试 | 6 个新测试文件 + 31 个既有测试文件（基线期 21 / 终验期 10；逐个列在上面的各行、下面的「新增测试」与「跨波同步请求」里） | 见下 |

- 关键契约：registry 的调用形状 = 「`args_model` 校验后把**全部字段**（含缺省值）
  展开成关键字调用工具函数」——工具函数签名必须逐字对齐参数模型字段。
- 新增测试——新文件 6 个：`tests/unit/tools/test_{session_runtime,science,dataset_authoring,cartography}_tools_dispatch.py`
  （22 / 17 / 21 / 28 例）、`tests/unit/gis/test_event_table_artifact_contract.py`（7）、
  `tests/unit/test_model_catalog_drift_check.py`（10）；既有文件里新增的守卫：
  `tests/test_tool_registry.py`（AST 守卫 2 例）、`tests/test_context_revalidation_tools.py`
  （透传守卫 1 例）、`tests/quality/test_generated_artifact_graph.py`（账本输入面守卫 1 例）、
  `tests/unit/workflow_runtime/test_p4_webhooks.py`（契约边界 1 例：换时间戳重签是新投递）、
  `tests/test_session_generated_files.py`（目录读序 2 例）与
  `tests/test_generated_files_journeys.py`（目录读序端到端 1 例）。

## 跨波同步请求（均可 revert 单 hunk）

- **P1**：`migrations/env.py` 两次补模型 import；`.alloc.json` 的 0119 登记；本 PR 把
  master 上的 `binding_unbacked` 上限从 255 改回 254 —— 255 来自本波 12-12 早期快照
  `8dfa2f8df` 的一次误诊重钉（已随 #2417 合入），本波后来撤回并改为修产品。
  另：`Lockfile Freshness` 在当前 master 上是红的——按 CI 同款命令重新解析
  `requirements.txt`（`uv 0.13.1`，`--python-version 3.12`）得到 `filelock==4.5.3`、
  `soupsieve==4.1.5`，仓库里的 `requirements.lock` 钉的是 4.5.1 / 4.1.4（上游 PyPI 新
  发版）。本分支未触碰 lock 与 requirements，需 P1 重钉。
- **P3 / P4**：术语表 ADR 归属矩阵补 0340 / 0341（归属按 ADR 标题核验）；
  `migrations/env.py` 补 3 个模型 import；P3 的 `test_batch.py` 夹具打桩点修正（产品
  代码零改动）。0119 的两个迁移保持原样（单头、revision id 唯一）；是否把 yearbook
  迁移重编号为 0120 由 P3 定。P4 的 `test_p4_webhooks.py`：重放辅助函数改为必须携带
  给定签名头（产品代码零改动；跨秒竞态的分诊与复现见 DECISIONS D50）。
- **P5**：`portable_session.py` 的 `# h01:allow` 标记（ADR-0216 逃生口，
  `tests/test_import_boundaries.py` 同步为「恰好登记 1 处 + 计数钉死」并保留负向
  fixture）；`scripts/model_catalog_drift_check.py` 请 owner 复核与 ADR-0339 WP6 本意一致；
  tier-2 预算测试改钉 ADR-0342 WP5 的自适应契约（原 18KB 硬断言在该 ADR 自己的回滚
  开关口径下原样保留）；`ts_smooth_gapfill` 参数描述精简。
- **数据交付 / 生成文件域**（GOAL-20261130-02）：`app/services/generated_files/catalog.py`
  的 `list_session_files` 把「已完成交付」与「未完成作业行」两次读由并发改为先读未完成行、
  再读已完成交付，并按带回执的已完成视图去掉过期的未完成行。两条查询本身未改；这是
  独立提交 `331d22e5d`，可单独 revert 或拆出，请该域 owner 复核。
- **#2421 / #2436**：`input_refs` 入非工具术语白名单；工作流治理契约修复。
- **已合并的 12-06 波** `PR_BODY.md` 一处：历史文档里的 grep 命令含三斜杠 file-URL
  字面量，触发 `test_planning_markdown_has_no_absolute_file_links`（对 `planning/**`
  fail-closed）。处置为就地改述并注明，**没有**为历史文档给门开豁免。

## 验证命令与输出摘要（Test Evidence）

- 命令（每分片，清单由 `scripts/backend_test_shards.py --shard N` 在干净检出上生成，
  六分片各 494 模块）：
  `pytest -n 2 --dist loadfile --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography and not real_services" -v -rfE --junitxml=… @targets`
  → 结果见上表；逐遍日志在执行机 `/tmp/p2zero/final2`（A 轮）、`final3`（B 轮）、
  `final4`（C 轮）、`final5`（D 轮）。
- `python scripts/check_shard_order_independence.py --compare-only --xml-a … --xml-b … --expected-modules 494`
  → 六个分片全部 `ORDER-INDEPENDENCE OK: failure sets identical`（分片 1 / 2 / 3 / 5 / 6
  为同一轮内正向 vs 逆序；分片 4 为 C 轮正向 vs B 轮逆序，同一提交）
- 以下命令在修复提交 `331d22e5d` 与第六轮 review 的测试加固提交 `1c0dabae2` 的干净检出上
  各执行一遍（两树之间及其后只有测试加固与文档，无产品代码改动；`1c0dabae2` 一遍的日志
  即 `verify-fix-chain2.out`，读数与下述完全一致）：
- `pytest tests/test_api_auth_required.py tests/test_import_boundaries.py -q` → 59 passed ×2
- 文档门（`tests/test_docs_no_absolute_file_links.py`、`tests/test_dependency_consistency.py`）
  → 7 passed ×2（文档定稿后与文档提交之后各再跑两遍）
- `python scripts/check_import_boundaries.py` → `[import-boundaries] OK`（exit 0）
- `ruff check app/ tests/ main.py manage.py` → `All checks passed!`（exit 0）
- `git diff --check origin/master...HEAD` → 无输出
- `python scripts/refresh_derived_artifacts.py --check` → 18 PASS / 1 FAIL。唯一的 FAIL 是
  `lockfile-freshness`：按 CI 同款命令重新解析 `requirements.txt` 得到 `filelock==4.5.3`、
  `soupsieve==4.1.5`，仓库里的 `requirements.lock` 钉的是 4.5.1 / 4.1.4（上游 PyPI 新
  发版）。本分支没有触碰 `requirements.lock` / `requirements.txt` / `pyproject.toml`，
  master 上同样红，需 P1 重钉。派生物 18 项全部 PASS（含 `RELEASE_READINESS`）。
- `python scripts/check_integration_preflight.py` → PASS（exit 0）
- `python scripts/alloc_migration.py --check` → OK（111 个迁移）
- 复跑组 49 个文件（闸门组 36、读取派生物的测试、点名了目录聚合任一入口的测试、三例
  残余所在文件与全部新增回归测试的并集；CI 同款命令 `-n 2 --dist loadfile`）→
  3 failed / 623 passed / 1 skipped，两遍一致；3 例失败即三例残余
  （`test_debt_ratchet`、`binding_unbacked`、结构闸），其余全绿。
- R（点名了 `list_session_files` 任一入口的 6 个文件 + 1 个只用到目录模块分页 / 过滤的
  测试 + 2 个 cartography 标记的测试（CI 的 marker 过滤下 0 例），实际执行 7 个文件）
  在 `331d22e5d` 与 `1c0dabae2` 上各三遍（两遍正向 + 一遍逆序）→ 每遍 73 passed；
  `python scripts/check_shard_order_independence.py --compare-only … --expected-modules 9`
  → `ORDER-INDEPENDENCE OK: failure sets identical`。
- 工具面 / 词表 / ABI / 一致性 41 个文件（在 `a28a7a3cf` 上实测）→ 500 passed / 1 failed
  （同一残余）。
- **棘轮前后值**（本波只降不升）：

  | 棘轮 | 55aff956c | 最终树 | 上限 / 基线 |
  |---|---|---|---|
  | live registry `binding_unbacked` | 255 | 256（本波 −1；+2 为 #2421） | 254（本分支撤回误钉的 255；残余） |
  | live registry `metadata_incomplete` / `result_size_unknown` | 152 / 39 | 152 / 39 | 158 / 76（未动） |
  | tier-1 工具数 | 33 | 33 | ≤ 40（未动） |
  | findings `TOOL_UNTESTED` | 实测 27 | 0 | 基线 8 → **0** |
  | findings `TOOL_DESCRIPTOR_INCOMPLETE` | 实测 11 | 0 | 基线 0（未动） |
  | findings `ALGO_HEAVY_NO_VARIANTS` | 实测 4 | 0 | 基线 1 → **0** |
  | findings `ARTIFACT_TYPE_UNTESTED` | 实测 1 | 0 | 基线 0（未动） |
  | 行为化 dispatch 覆盖（下限，只升） | 320 | ≥ 347 | 基线 163 → **347** |
  | 悬空引用基线条数 | 5 | 5 | 5（P3 曾加至 6，本波删去已可解析的一条） |
  | 结构闸 `context_chars_multi_domain_turn` | 34,698 | 39,467（本波净 −2） | 39,459（P5 钉；残余） |
  | debt ratchet `dict_str_any` | 9530 | 9629（+99 为他波，本波零净增） | 9530（P1 重钉；残余） |

- 环境型 skip：上表 18 遍合计 607 个 skip 趟次，全部是显式条件 skip（缺可选依赖 /
  需显式开启的重型旅程 / 仅有特定后端时适用），各分片 pass1 的分布见红灯清单 §五；
  逐遍有 ±1 抖动（`test_rag_embedding_offline` 运行时探测 huggingface.co 的 TLS
  信任链，#1011）。
- 纪律：本地 `-n 2`、`--no-cov`、`-m "not perf and not cartography and not real_services"`；
  一次只跑一个分片，物理内存 >70% 自动降串行；基线与四轮终验（A / B / C / D）均在
  脱离会话的驱动下串行执行；不等线上 CI。

## 需要裁决的残余（3 例，均其他波次所有）

任务书约束「棘轮上限只降不升」，以下三例的清偿方式都是抬一个基线 / 上限，本 PR 不执行：

| 测试 | 分片 | 事实 | 需要的动作 | 归属 |
|---|---|---|---|---|
| `test_debt_ratchet::test_checked_in_baseline_passes` | 1 | `unannotated_defs 1878 > 1870`、`dict_str_any 9629 > 9530`、新增 2161 行的 `app/api/routes/atlas_jobs.py` | 在新头部重钉基线或各波清偿 | P1 |
| `test_live_registry_audit::test_live_registry_completeness_ratchet` | 4 | `binding_unbacked` 256 > 254；超出的 2 件是 `execute_python` / `python_workspace`（声明型能力、无算法链） | 披露进位 254 → 256 | #2421 |
| `test_structural_perf_gates::test_context_schema_bytes_gate[multi_domain_turn]` | 5 | 39,467 > 39,459；`list_available_tools` 的域枚举因新增 `python` 域多 10 字符 | 抬基线至 ≥ 39,469 | #2421 / P5 |

三者在纯净 `d018321bb` 上同样红。本波自身对三者的贡献分别是零净增、−1、−2。
如授权由本 PR 代做，三处都是一行量级的改动，可在一个后续提交里完成并单独复验。

一次性事件（未复现、不声称已修）：终验第一轮分片 2 首趟 worker 段错误（约 96% 处），
该遍判 VOID；之后分片 2 的所有遍次（九遍）均未再现。嫌疑点
`app/services/chat/pi_rpc_client.py:1385`（P5 域）。

## Review 意见与清偿（Independent Review）

- Reviewer：只读 subagent（独立于实现者，不改文件、不跑测试）；六轮。

  | 轮 | 范围 | 结论 | 计数 |
  |---|---|---|---|
  | 1 | `96e2b4aba` | ACCEPT-AFTER-FIXES | P0 0 / P1 0 / P2 1 / P3 6 |
  | 2 | 第一轮清偿增量 | ACCEPT | P0 0 / P1 0 / P2 0 / P3 2 |
  | 3 | `095d2ff61` + `9d8a41803` | ACCEPT | P0 0 / P1 0 / P2 0 / P3 3 |
  | 4 | `a28a7a3cf` | ACCEPT | P0 0 / P1 0 / P2 1 / P3 4 |
  | 5 | `db12b2f58` + 文档增量 | ACCEPT-AFTER-FIXES | P0 1 / P1 3 / P2 2 / P3 4 |
  | 6 | `331d22e5d` 的 3 个回归测试 | ACCEPT-AFTER-FIXES | P0 0 / P1 0 / P2 2 / P3 1 |
| 6b | 未提交文档增量（文档层面复核） | ACCEPT-AFTER-FIXES | P0 4 / P1 2 / P2 1 / P3 10 |

- **未清偿的 P0 / P1 / P2：无。** 逐条清偿：
  - 第一轮 P2-1「42 例全部修复」言过其实 → 改为如实披露残余与合并顺序依赖。
  - 第四轮 P2-1：D46 照抄测试报错文案「autogenerate 会生成 drop_table（数据丢失）」。
    实际 `migrations/env.py` 另有 `pkgutil.walk_packages` 兜底循环，显式清单只是静态
    检查强制的防御纵深契约 → 文档已更正；修复本身被确认正确且完整（41 / 41 表模块）。
    提交 `a28a7a3cf` 的说明里沿用了同一句夸大表述，以 DECISIONS D46 为准。
  - 第五轮 P0-1：正文「`a28a7a3cf` 之后的提交只含文档」是错误陈述 → 已改正，并加粗
    声明分片 2–6 的读数取自 `a28a7a3cf`、没有在 `db12b2f58` 上整体重跑。
  - 第五轮 P1-1：产品文件 `taxonomy.py` 在逐文件修复表里没有覆盖 → 补「产品词表」一行。
  - 第五轮 P1-2：「文档门 / refresh 在最终提交上复跑」当时没有留痕 → 在含全部文档增量的
    最终内容上实跑并留日志；措辞改为「在包含这些改动的最终内容上」。
  - 第五轮 P1-3：「由脚本生成、不成立即拒绝生成」指向不在库里的工件 → 改为列出可独立
    复核的命令，并写明生成脚本是不入库的临时件。
  - 第五轮 P2-1：探针计数按单次运行读不通 → DECISIONS D50 写明探针三部分与算术。
  - 第五轮 P2-2：聚合短语把 14 个测试文件与 6 个 planning 文档藏了起来 → 逐名列出。
  - 第六轮 P2-1：D55 读序用例的桩无让出点，挡不住「先入 gather 仍并发」的等价写法 →
    桩在读中间 `await asyncio.sleep(0)`，断言序能区分顺序 await 与并发（`1c0dabae2`）。
  - 第六轮 P2-2：去重用例两侧都用字符串，删 `str(row.id)` 也通过 → 按真实类型构造
    （行主键 int / 视图 job_id str），钉住字符串化对齐（`1c0dabae2`）。
  - 第六轮补充 P0-1：红灯清单把修复涉及的两个测试文件写成了分片 1 的 webhook 文件 →
    改为「分片 1 与分片 4 的清单内各一个」。
  - 第六轮补充 P0-2：R 的构成被写成「7 个 + 2 个相关测试」→ 点名入口 6 个、另 1 个只用
    到目录模块分页 / 过滤、2 个 cartography 标记（0 例）。
  - 第六轮补充 P0-3：逐文件表与 diff 成员不一致（`ALGORITHM_CATALOG.md` 已被 #2437
    吸收，`tests/test_import_boundaries.py` 漏进表）→ 改正，计数仍 89。
  - 第六轮补充 P0-4：LEDGER 完结行的提交数多算 → 改为 8 个非文档提交 + 2 个文档提交。
  - 第六轮补充 P1-1 / P1-2：文档门留痕与复核命令 → 定稿内容与提交之后各跑两遍并留日志；
    D54 / D55 补上可独立复核的命令。
  - 第六轮补充 P2-3：兼容性一节补目录读序带来的可见变化。
  - 第六轮补充其余 P3：措辞与计数（账本差两行、根因 7 条、回滚清单、D55 的「12 遍」标签）、
    中止运行披露（23:27 一次来源无法确认的运行，见 D57）。
- P3 共 30 条：采纳 20 条（第一、二轮 7 条，第三轮 2 条，第五轮 3 条，第六轮 1 条：
  端到端门控用例 `finally` 放行 runner 并有界等待、不把模块级 `_WRITER_SEMAPHORE`
  占用留给后续用例；第六轮补充 7 条：措辞与计数、回滚清单、D55 的「12 遍」标签、中止
  运行披露）；保留并记录理由 8 条（第三轮 1 条、第四轮 3 条：与仓内既有写法一致、
  备选方案被规则挡死、wire 是 JSON；第五轮 1 条：PR 标题沿用任务书原文；第六轮补充
  3 条：去重判据的注释、`_MAX_PENDING_DELIVERIES` 边角、既有的授权不对称——三者都不改，
  修复至此已验证，改产品文件会让「取数树 → 最终提交」的等价论证失效）；无动作 1 条
  （第一轮 P3-5，reviewer 自认处置合理）；1 条记为后续建议（tier-2 预算测试补
  `assert relevant >= 2` —— 加固成立，但本 PR 不再改动已进入终验的测试文件）。
- 第五轮 reviewer 独立复算为真的部分：竞态诊断与「断言删 0 / 增 3」；终验表 18 个
  junitxml 逐格一致、合计 113,286、失败并集恰为 3 例；沿用论证的三条事实（并独立重算
  六份清单逐字节相同）；88 个文件的计数与 P1 所有权文件零触碰；13 处 `file:line` 引用。
- reviewer 明确声明无法只读复核的项（各闸的绝对实测值、探针计数、新增测试的参数化
  展开数），以本波实测为准：数字见上，探针与展开数见 DECISIONS D50 / D52。
- 全文见 `planning/GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO/REVIEW.md`。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 API / DB schema 变更；`migrations/env.py` 只补显式 import，
  `.alloc.json` 只增一条登记。工具参数模型变化三处——`ts_smooth_gapfill.values` 元素
  放宽为可空；`webgis_diagram_symbol_apply.expected_revision` 可省略；
  `webgis_print_layout_preview` 新增可选 `plan`。均为「让文档承诺的入口可达」。
- 两个 `side_effect` 补全：`webgis_map_acceptance_inspect` → `pure`（inspect / preview /
  diff 三模式零写路径）；`webgis_map_remediation_plan` → `state_mutation`（plan 模式把
  提案持久化进会话数据）。
- 目录读序修复的可见变化（`app/services/generated_files/catalog.py`）：①窗口内「一条
  未完成行 + 多条已完成成员」的瞬时重复条目不再出现；②窗口内过期的 running 行不再
  出现在已完成作业的目录里；③单次目录请求多一次串行的小查询（未完成行先读）。
- 回滚方式：按提交 revert —— `412f62cbf`（基线期 42 例 + 派生物）、`fcd1b8883`
  （终验第一轮 3 类）、`cf5cc40b1`（第一次 rebase 后派生物 + 工作流）、`dc58fbb07`（合并后
  9 类）、`4a9b082d1`（测试侧跨秒竞态）、`43d4f3f72`（第一次收尾的文档提交）、`afb730091`（第二次 rebase 后派生物再生成）、
  `331d22e5d`（目录读竞态修复）、`1c0dabae2`（其回归测试加固，仅测试）、其后的文档提交。
  回滚派生物再生成会同时回退红灯清单。
- 残余风险：上面 3 例未清偿则分片 1 / 4 / 5 各有 1 红；#2417 已把早期快照合入 master，
  其中的误钉重钉由本 PR 撤回。

## Out of Scope

- 不合并 PR，不等线上 CI。
- 六分片没有在最终提交上整体重跑（取数提交与最终提交的关系见上；如需字面意义上的
  「六个分片都在最终提交上跑过」，驱动脚本与清单都在，一条命令约 2.3 小时）。
- 三个基线 / 上限动作（见上）；`requirements.lock` 的重钉（P1 所有：上游 PyPI 新发版使
  `Lockfile Freshness` 在 master 上转红，本分支未触碰 lock 与 requirements）；Mypy
  allowlist 棘轮只跑了 `--check`（通过），未复核其基线。
- P3 年鉴 / 本地制图、P4 atlas / workflow、P5 Pi、#2421 的新功能；他域 golden 语料
  （`test_golden_surface_quality_gate` 本基线不复现，未改）。
- 后续建议（来自第四轮 review，本 PR 未做）：tier-2 预算测试补 `assert relevant >= 2`；
  `migrations/env.py` 与 `scripts/alloc_migration.py` 里沿用旧前提的注释更新。
- 不新增 ADR；不改共享 `.goal-loop-ledger.md`。

## 字段核对（模板自校验）

- [x] 标题含 `p2(GOAL-…)`；本波不新增 ADR
- [x] 来源：任务书可追溯；baseline sha 与前移后的处理方式；Dedup 结论（#2417 早期快照已合并）
- [x] 根因与证据：7 条，含 `file:line` 级引用
- [x] 改动清单：89 个文件按面归类；关键契约成文；新增测试列全
- [x] 验证命令：可原样复跑；含输出摘要与两遍一致结论
- [x] Review：六轮 + 一次文档层面的补充复核；P0 / P1 / P2 全清偿；逐条可追溯
- [x] 风险与回滚：兼容性结论 + 按提交 revert 的方式
- [x] Out of Scope：边界成文
