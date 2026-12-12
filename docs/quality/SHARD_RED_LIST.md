# SHARD RED LIST — 2026-12-12（六分片总账：12-06 基线 → 12-09 → 本波）

> 方法：按 `.github/workflows/production.yml` 的 Backend Tests 分片命令本地执行
> （`scripts/backend_test_shards.py --shard N` 清单 + `pytest -n 2 --dist loadfile
> --no-cov --timeout=180 --timeout-method=thread -m "not perf and not cartography
> and not real_services"`；`-n 2` 对齐 CI 2 核 runner 上 `-n auto` 的实效并行度）。
> 三阶段对照：**12-06 基线**（纯净 `c8b93d7b4`）、**12-09 P2 波**（分片 1/3/4 收敛，
> 结果取自 `planning/GOAL-20261209-P2-SHARD-CONVERGENCE-A/PR_BODY.md` 终验表）、
> **本波**（2026-12-12，最终基线 `ec60e6d24`（rebase 自 `6c8d87af5`）；分片 4 按最终清单（490 模块）三遍 + 逆序实测）。
> 关键验证两遍以上；失败集按 junitxml/`-rfE` 逐案比对。

## 一、总账（三阶段；逐格标注来源，不混合不同基线）

| 分片 | 12-06 基线（纯净 c8b93d7b4） | 12-07 旧账（旧基线混合 pass） | 12-09 P2 终验（本波实际引用的唯一来源） | 本波（2026-12-12，基线 6c8d87af5） |
|---|---|---|---|---|
| 1 | 75 | — | 27 failed（两遍同集：26 例基线同集外部域本地红 + 1 例 P1 派生物 staleness，rebase 后清偿） | 未复测（本波零改动该分片面；按 P2 结果引用） |
| 2 | 31 | — | **P2 未覆盖**（任务书归后续波） | 未复测（不在本波作业面） |
| 3 | 51 | — | 6 failed（两遍同集：4 例基线同集 + 2 例 P1 派生物 staleness，rebase 后清偿） | 未复测（本波零改动该分片面；按 P2 结果引用） |
| 4 | 38 | 39–43 failed（两遍翻转；pass b ⊆ 纯净基线失败集） | **P2 未覆盖**（归本波） | **旧清单（488 模块）：三遍 0 failed + 逆序 0；rebase 后最终清单（490 模块）：24 例残余全部为纯净 ec60e6d24 同集既有红（本波 diff 零新增），翻转 7 例已由本波根治（见 §二）** |
| 5 | 28 | 12–16 failed（旧账三遍） | **P2 未覆盖**（归 P3/后续波） | 未复测；**新披露 1 例**：`pi_surface_metrics::test_golden_surface_quality_gate` 语料面漂移（单跑/`-n 2` 绿，与 registry 重型文件同批串跑显形；归属 P2 所有权域 + P4/P5 lexicon 域） |
| 6 | 75 | 39–40 failed（旧账三遍） | **P2 未覆盖**（归 P3/后续波） | 未复测（本波零改动该分片面） |
| **合计** | **298**（12-06 口径） | —（旧账混合值不进入合计） | P2 实测仅分片 1/3/4 | 分片 4 = 0；他片未复测 + 1 例新披露 |

- **「本波残余 0」的准确口径**：仅分片 4（本波唯一所有权分片）实测失败集连续三遍为空集
  且逆序一致。分片 1/2/3/5/6 **本波未复跑**，数字全部引用 P2 终验表或标注"未复测"；
  本波不改这些分片的测试与产品面（唯一例外是分片 1 既有文件
  `tests/test_pytest_module_name_uniqueness.py` 追加的防泄漏守卫，已核实分片 4 清单不变）。
  P2 未覆盖的分片 5/6 的旧数字仅作 12-07 历史存档，不作为本波结论。
- 环境型项按既有口径处理：`test_mapspec_store::test_validate_and_compile` 依赖
  `frontend/node_modules/.bin/jiti`，backend 分片不装 frontend deps → `skipif(not jiti)`
  显式 skip（1 skipped，P2 已落库）。

## 二、分片 4 本波证据（唯一本波所有权分片）

### 修复前基线（三遍，失败集翻转实证）

| 遍 | 结果 | 失败集（组） |
|---|---|---|
| pass 1 | 19 failed / 5707 passed（29:20） | ogc_tiles_route_v1×5、cockpit_routes×5、spatial_events×3、goal_e2e_scenarios_v1×2、template_versions_v9×1、partition_entries×1、dataset_semantics×1、data_plane_boundaries×1 |
| pass 2 | 16 failed / 5710 passed（28:22） | ogc×5、**composition_template_assets×4（新）**、spatial×3、goal_e2e×2、dataset_semantics×1、data_plane×1；cockpit/template_v9/partition **退出** |
| pass 3 | 19 failed / 5707 passed（25:22） | ogc×5、**api_envelope_1741×6（新）**、spatial×3、goal_e2e×2、dataset_semantics×1、data_plane×1、template_versions_v9×1 |

单跑复测证明：**12 例稳定核单跑即红（确定性）**，翻转集（cockpit/composition/envelope/template_v9/partition）
单跑/同进程串跑全绿——翻转由跨测试状态泄漏驱动，非负载本身。

### 根因与修复（详见 `planning/GOAL-20261210-P3-…/DECISIONS.md` D4–D6）

1. **确定性红三根因**：
   - `ogc_tiles_proxy._dataset_id_of` #2231 契约（dataset_id = 目录条目 `name`，`cid:tms` 形状）
     与测试种子的展示标题错位 → tileset URL 404 → 502（ogc×5 + goal_e2e scenario1）。
   - `app/tools/ogc_service_tools.py` 异常分支顺序：`CoverageReadError`（DataFabricError 子类）
     被泛化分支截获 → 封闭 reason_code 被类级 `SOURCE_BAD_RESPONSE` 吞掉（goal_e2e scenario3）。
   - #2388 M6 声明式写 scope 中间件兜底 `admin:write` 后，spatial_events 夹具默认 editor 用户
     在 drain 前被 403（spatial×3）。
   - 另两例测试过期：`dataset_semantics` 的 `safe_record_memory` patch 目标已迁 `store` 模块 +
     fake DB 缺 `begin_nested`；`data_plane_boundaries` 扫描器把函数级惰性 import 当加载期依赖
     （P5 `portable_session` 唯一形态，扫描器改只钉 import-time 层级）。
2. **翻转集单一泄漏源**（D6）：`tests/integration/spatial_events/test_api.py` 的
   `monkeypatch.setitem(app.dependency_overrides, get_current_user, …)` —— setitem 的 undo
   在夹具 pop 与 TC-09 快照恢复之后执行，把 override 重新插回进程级 dict，同 worker 后续
   文件读到 alice/org-a 覆盖（envelope 401→200+org 校验炸、cockpit 401→200、composition 401→200、
   template_v9 404、partition Session-not-found）。两处改直接赋值（TC-09 快照恢复兜底）。

### 修复后终验（三遍正向 + 一遍逆序）

| 遍 | 结果 | 失败集 |
|---|---|---|
| pass 1 | **5726 passed / 21 skipped / 0 failed**（26:42） | 空集 |
| pass 2 | **5726 passed / 21 skipped / 0 failed**（29:04） | 空集 |
| pass 3 | **5726 passed / 21 skipped / 0 failed**（30:07） | 空集 |
| 逆序（最终树） | **5726 passed / 21 skipped / 0 failed**（21:50） | 空集（`--compare-only --expected-modules 488`：`testcases=5747/5747`、`ORDER-INDEPENDENCE OK: failure sets identical`，正向 0 vs 逆序 0） |

- 总数恒等交叉验证：修复前三遍 5707+19 = 5710+16 = 5707+19 = 5726 —— 修复未增减用例面，
  失败全部转绿。
- 顺序独立性：新增 `scripts/check_shard_order_independence.py`（默认序 vs 逆序 junitxml
  failed/error 集比对；`--compare-only` 对既有报告裁定），不改分片数与 marker 口径。

### rebase 后最终清单（ec60e6d24，490 模块）四轮取证

提交前 origin/master 两度前移（`6c8d87af5`→`ec60e6d24`，#2410–#2413；210 文件 +19k 行），
零冲突 rebase 后六分片 round-robin 清单轮转位移：分片 4 由 488→490 模块（旧 shard-4 的
5 个本波修复文件移出他片、多组既有外域红移入）。按最终清单四轮实测：

| 轮 | 结果 | 失败集 |
|---|---|---|
| p1 | 24 failed / 5538 passed / 40 skipped（22:08） | 24 = 稳定核 |
| p2 | 26 failed / 5536 passed（26:41） | 24 + 翻转 2 |
| p3 | 25 failed / 5537 passed（32:35） | 24 + 翻转 1 |
| 逆序 | 29 failed / 5533 passed（33:14） | 24 + 翻转 5 |

- **稳定核 24 例（四轮 4/4 全现）**：fabric_arrow_lane×6、structural_perf_gates×3、
  gis_context/revalidation×4、binding_taxonomy×2、tier_guardrail×1、model_metadata×1、
  import_boundaries×1、workflow_guards（catalog 新鲜度）×1、science_oracles×1、
  simulation_runtime×1、pi_abi_adversarial×1、geocompute_v6_routes×1、bivariate_reliability×1
  —— 全部为**纯净 ec60e6d24 同文件集单跑同口径复现**（baseline 25 failed 的同集；差集为
  翻转项），归 P1 棘轮/P2 外部域/域专项波次既有红，**本波 diff 零新增**（逐案 comm 比对：
  本分支四轮并集 31 = 基线 25 + 翻转 6）。
- **翻转 7 例已根治（本波）**：`test_capability_abi_profile`×5、`test_capability_registry_parity`×1、
  `workflow_guards::TestManifestStaleEndToEnd`×1 —— 根因为 runtime manifest 进程级缓存被
  同 worker 的 registry 换绑夹具刷新后残留（探针+配对实证，见 planning DECISIONS D7）；
  三受害文件加 autouse `invalidate_runtime_manifest_cache` 夹具后：受害组 standalone 17×2、
  毒源配对 23/49、stale E2E 2 passed。
- **前端 typecheck**：`frontend/lib/map-kit/renderer.test.ts`（#2410 带入）在纯净基线同样有
  52 个 TS2339（`Map & Record<string, Mock>` 交叉遮蔽）——本波以跨波维护修复（显式
  `Map[K] & Mock` 成员面，renderer 45 passed），`pnpm run typecheck` exit 0。

## 三、残余分类（全部已归因；本波零新增未归因失败）

### A. P2 所有权域外部域本地红（分片 1/5/6，引用 12-09 P2 终验表）

纯净基线同命令逐案复现的本地环境面：raster_runtime_v3×8（GDAL/rasterio 本地版本面）、
fabric_arrow_lane×6、ogc_tiles×5（#2231 后已由本波在分片 4 的两个文件修复；proxy 文件在
分片 1 仍归 P2 面）、tier_guardrail×3、spatial_events 残余面、project_runtime_routes×6、
project_data_refresh×6、issue543×6、ingest_seam×4、export_geojson×4、geocompute_v7×6、
env/fonts/CJK×4 等。证据：P2 PR_BODY 终验表 + `/tmp/base-sh{1..6}.txt` 逐案 `comm` 比对；
归属：P2 域后续专项波次（本波零触碰）。

### B. P1 派生物类（12-09 之后已清偿）

P2 波末的 P1 派生物 staleness（committed_manifest / quality_v3_release 前置 /
generated_artifact_graph）由 P1 波生成器再生成清偿（P1 PR 已合并）；本波分片 4 面零涉及。

### C. 分片 5 新披露：golden surface 语料面漂移（P4/P5 lexicon 域）

`tests/unit/test_pi_surface_metrics.py::test_golden_surface_quality_gate`（分片 5）：
与 registry 重型文件同批串跑时 golden 查询「把地图导出成图片」不可达 `finalize_display`
（surface 挤出）；**单跑与 `-n 2` 两遍实测均绿**（6 passed ×2），属语料/init 顺序敏感。
归属：文件落分片 5（P2 所有权域）+ golden 语料（P4/P5 lexicon 域，9518b0fbe 后漂移）。
本波只登记披露，不改他域语料（PR body 同步 P2/P5）。

### D. 他分片测试卫生债（登记，不改）

`tests/test_ws_auth.py:104-106`、`tests/unit/test_ws_collab_reauth.py:111-112,265-266` 直接
赋值 `core_db.async_db_session` 且永不恢复（与分片 4 已根治的 D6 泄漏同类；两文件不在分片 4
清单，未在本波三遍中显形）。登记供其分片波次治理。

### E. 环境型 skip（既有口径）

`tests/unit/test_mapspec_store.py::test_validate_and_compile`：依赖
`frontend/node_modules/.bin/jiti`（coordinator fail-closed 不运行时下载）；backend 分片不装
frontend deps → `skipif(not jiti)` 显式 skip（1 skipped）。另 `perf` marker 在分片 lane 由
`-m "not perf …"` 排除（#664 隔离口径，非失败）。

## 四、纪律与证据文件

- 本波原始日志（执行机 `/tmp`，临时文件，供复核时检查、不入库）：
  `/tmp/p3-shard4-pass{1,2,3}.log`（基线）、`/tmp/p3-shard4-passpost{1b,2,3}.log`（修复后）、
  `/tmp/p3-shard4-passreverse.log`（逆序）；junitxml：`/tmp/p3-shard4-passpost1b.xml`、
  `/tmp/p3-shard4-reverse.xml` 等（逐遍文件名以日志内 pytest 横幅为准）。
- 修复前失败集：`/tmp/p3-shard4-pass{1,2,3}-fails.txt`；单跑复测：`/tmp/p3-bisect-alone-core.log`。
- P2 波证据（引用）：`planning/GOAL-20261209-P2-SHARD-CONVERGENCE-A/PR_BODY.md` 终验表
  （其 `/tmp/base-sh{1..6}.txt` 为 P2 执行机历史归档，本机不可用，以 PR 内表为准）。
- 分片模块数（本波实测）：分片 1 为 489 模块，分片 2–6 各 488；修复后分片 4 三遍
  passed 总数恒定 5726（junitxml testcase 5747 = 5726 passed + 21 skipped）。
- 失败行提取已清洗 pytest stdout/stderr 交织（`LLM_API_KEY is set to placeholder` 后缀）。
