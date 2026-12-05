# PR: p1(GOAL-20261205-P1-BACKEND-GATES-DETERMINISTIC-RED): 后端门禁确定性红灯清零——契约 response_model ×22、xfail 台账、迁移水位/契约、层边界/flag、assertless 归零、methodology 悬空、路由测试族、CHANGELOG 0.1.7

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书《P1 ｜ 基础完善（后端门禁）：master 确定性红灯清零》（`/goal-loop` 建议模式，八个工作包顺序执行）。
- Baseline：`origin/master @ fdb208fb462d86362eb3743f77140c6660c576d9`（2026-12-05，执行时实测；`git fetch` 后与任务书快照比对：**无漂移**，open PR = 0）。
- Dedup：open PR = 0（核查时点 2026-12-05 14:40Z）。兄弟波次占用面（P2 frontend/.github、P3 atlas_jobs、P4 tools/extensions、P5 chat/model_runtime）零触碰（`git status` 过滤 grep = 0 命中，见 DEDUP_MATRIX.md）。

## 本 PR 清零项 / 仍属环境型（P2/专项）项

**清零项（本 PR）**：
1. contract 闸 OpenAPI 字节一致（12-04 五合并的加性变化 + 本 PR response_model 一起刷新）
2. `test_response_model_coverage` ×22 端点缺模 → 全量挂模（EXCLUSIONS **零新增**）
3. xfail 台账 10≠9（`test_pi_native_surface` 幽灵行）→ 再生 9 条，两口径一致
4. DB Migration Gate：`lifecycle_policies` 唯一索引 drift（反射盲区）→ 方言原生目录旁证修复；`test_pi_model_builder_journey` no such column → 启动水位 0103→0114；FK noop 契约缺登记 ×2 → 登记
5. 层边界 `app/core/signing.py:125` core→services import → 属主回查下沉 services（注入式，#1542 先例）
6. 热路径未登记 GIS_* flag ×2 → 登记
7. debt_ratchet `assertless_tests` 19 文件超基线 → 归零（基线 JSON 零改动）
8. methodology `capability[region_events] event_table 悬空` → artifact 类型登记 + catalog 重生成
9. `tests/raster_sampling/test_api_routes.py` ×5（401 中间件绕过守卫探针 ×4 + pyarrow 缺依赖）→ editor 注入 + pyarrow 依赖申报；`tests/unit/test_project_runtime_routes.py` ×5 403≠404 → ADR-0139 分层修正 + 新增 viewer 403 契约用例
10. ruff F401（master 既有）→ 清零
11. CHANGELOG 0.1.7（6 条 = 合并数）

**仍属环境型/跨波（不在本 PR）**：
- 缺 `rsvg-convert`/`pdftoppm`/`ogr2ogr` 二进制：temporal_media/pdf/flow_publication_formats 局部失败（干净 master 同口径复现一致；stash 实证）
- Real Services Smoke 的 SSRF localhost 拦截、前端 Vitest/i18n、quality-e2e j9（master 既有）
- `scripts/check_generated_staleness.py` 9 个生成物陈旧（master 同列表；含 P4 独占 `app/extensions/webgis-tools/strict-tool-manifest.json`，本 PR 不动）
- debt_ratchet 非 assertless 类别（frontend_explicit_any/except_silent/god_modules/unannotated_defs/dict_str_any）：基线自 2026-10-23（`ea76c74c2`）未重锚，d73b0d47d CI run 47507562442 已红 380 条横跨全类别。修复面与本 PR 文件所有权物理冲突（frontend= P2；`app/tools/registry.py`/`app/services/chat/**` = P4/P5，越界即不合格）→ 本 PR 实证 **零恶化**（stash 对照逐类别计数不变），交后续专项波次重锚基线后收敛
- `tests/quality/snapshots/` 之外 P3 波次的 workflow-templates API 快照缺失部分随本 PR 快照刷新一并携带（openapi.json diff 分解见下）

## 根因与证据（Problem Evidence）

1. **response_model 缺失**：`tests/unit/api_contract/test_response_model_coverage.py:22` 实测 22 端点缺模；只读审计证明 22 个**无一**为流式/二进制（无 StreamingResponse/FileResponse；publications 读者面是 `_json_body` ApiResponse 信封定制 Response、`.../data` 是裸 GeoJSON ETag/304）——goal 预想的「流式豁免」前提不成立，按「非流式不得豁免」全量挂模。
2. **xfail 台账**：`docs/quality/XFAIL_LEDGER.md` 10 行 vs AST 重扫 9 位点；缺口来自 `231f7881a`（12-04 strict 注解波次）摘除 `test_pi_native_surface.py` front-door xfail（改为更强硬门）后未再生台账。修复 = 写模式再生（条目 10→9），不是回加（回加=降级门禁）。
3. **迁移水位滞后**：`app/core/sqlite_schema.py:16` 水位钉 0103；`tests/integration/test_pi_model_builder_journey.py` 实测 `no such column: workflow_instances.batch_job_id`——0111 加列不在启动面、`init_db` 的 create_all 见表已存在即跳过。0104-0114 逐个核查均为加性列/表操作，无静默切换修订（0102 凭据切换在水位之下）。
4. **drift 反射盲区**：模型索引 `uq_lifecycle_policy_org_name` 是 COALESCE 表达式索引（`app/models/data_lifecycle.py` #2209），SQLite 方言反射整体跳过（SAWarning 实证）→ `test_deploy_migration_wiring.py:545` 误报「未被迁移链创建」；迁移 0106 实际已建（sqlite_master DDL 实证）。
5. **层边界**：`app/core/signing.py:125` 函数内 `from app.services.export_storage import get_export_owner`（`tests/test_core_layer_boundaries.py` AST 守卫唯一违例）。
6. **路由测试族**：`app/main.py:1417` 的 `apply_declared_write_scopes` 中间件在依赖解析前拦写端点（F-SEC-01/74e453239）——raster_sampling 探针未带身份 → 401 绕过 `require_owned_session` 探针（KeyError 'seen'）；project_runtime 用 viewer 角色走写端点 → 403 INSUFFICIENT_SCOPE（ADR-0139 D3 既定语义：scope 层 403 先于路由内 404 掩蔽）。pyarrow：`app/services/raster_sampling/publish.py:65` 硬依赖但 requirements/lock 从未申报（d73b0d47d CI Backend Tests (2)/(4)/(6) 日志实证跨文件红灯）。
7. **methodology 悬空**：`app/lib/gis/capabilities/moving_object.py:38` 声明 `output_artifact_types=["event_table"]`（afc5b922c，11-27 起）而 `app/lib/gis/artifacts.py` SEED 词表未登记 → `graph.py:338` fail-closed。

## 改动清单（Architecture & Files）

- **WP1 契约**：6 个路由文件挂 response_model ×22；`app/schemas/diagram_symbol_schema.py`（新增，3 模型）；`print_layout_schema.py` +3 模型；`publication_schema.py` +GeoJSONFeatureCollectionResponse；`cube_window_schema.py` +2 回执镜像；`model_authoring.py` route-local `ModelDiffResponse`（extra="forbid"，同文件惯例）。派生快照只用既有生成命令刷新：`scripts/gen_api_docs.py`、`scripts/generate_endpoint_scope_matrix.py`、`API_SNAPSHOT_UPDATE=1`、`API_CONTRACT_FIELDS_UPDATE=1`。openapi.json diff 分解：+5 路径（P3 波次加性）+22 schema（13 波次 + 9 本目标），0 路径删除、0 既有 schema 改动。
- **WP2**：`docs/quality/XFAIL_LEDGER.md` 再生（10→9，diff 1 insertions/2 deletions）。
- **WP3**：`tests/test_sqlite_fk_noop_contract.py` 契约清单 +2 表（g30/g37，迁移 g3001/g3701 已在场）；`app/core/sqlite_schema.py` 水位 0103→0114 + docstring 记录裁决；`tests/unit/test_review_migration_cutover.py` 水位断言 ×2 同步；`tests/test_deploy_migration_wiring.py` `_drift_report` 增 `raw_index_names` 旁证（sqlite_master/pg_indexes，表达式索引反射盲区；可反射索引仍走列元组比对，检查强度不减）。**未新增迁移文件**——goal 供述的两张表已有迁移（g3001/g3701），唯一索引已由 0106 建好。
- **WP4**：`app/services/export_storage.py` +`export_owner_for_path`（原 `_lookup_export_principal` 解析/异常吞噬逐字保留）；`app/core/signing.py` 移除 services import（docstring 注明注入契约）；5 个服务侧 sign_path 调用点显式注入；`flag_registry.py` +2 条目（stable/default_on=True，owner/purpose 齐备）。
- **WP5**：19 个测试文件补真实断言（委托型 helper 改返回值断言；探针型断言判别字段保形往返；自定义 `expects_scientific` 改单 yield holder + 测试体 isinstance 断言）。顺带清偿 master 既有红灯：`app/lib/gis/algorithms/platform.py` plan_workflow_orchestration 候选 +24 工具（batch/method_experiment_prediction/model_builder 三族，声明面早已在场）+ `test_platform_capabilities.py` 测试侧镜像同步。
- **WP6**：`app/lib/gis/artifacts.py` +`event_table` 类型登记；`python -m app.lib.gis.execution_catalog_docs` 重生成 4 文件（diff 经 stash 对照证实为 12-04 合并既有陈旧 + 本目标指纹）。
- **WP7**：`tests/raster_sampling/test_api_routes.py` fixture 注入 editor（对齐 `tests/unit/model_authoring/test_api.py:105` 既有范式；清理对称）；`tests/unit/test_project_runtime_routes.py` 角色分层（editor 走 404 掩蔽路径 + 新增 viewer 403 契约用例）；`requirements.txt` +`pyarrow>=14.0`（注释注明申报缺口根因）、`requirements.lock` +`pyarrow==26.0.1`（uv 格式保真，numpy via 链更新）。
- **WP8**：`CHANGELOG.md` +`## [0.1.7] - 2026-12-05` 节（6 条 = `git log --merges --first-parent d73b0d47d..fdb208fb4` 行数，分组沿用 0.1.6 格式）。
- **杂项**：`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py` 移除未用 `import os`（master 既有 F401，一行）。

## 验证命令与输出摘要（Test Evidence）

统一环境：worktree venv（Python 3.12.15，lock-constrained）+ `.env` 对齐 CI Backend lane 四键；`.venv/bin/python -m pytest`（显式解释器，规避宿主 PATH 旧 venv）。

- `.venv/bin/python -m pytest tests/unit/api_contract -q --ignore=tests/unit/api_contract/test_schemathesis.py --no-cov` → **62 passed**
- `.venv/bin/python -m pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py -q --no-cov` → **29 passed**
- `.venv/bin/python scripts/xfail_ledger.py --check` → **exit 0**（`OK: xfail 台账一致（9 条）`）
- `.venv/bin/python -m pytest tests/test_xfail_ledger.py -q --no-cov` → **7 passed ×2**（连续两遍）
- `.venv/bin/python -m pytest tests/test_deploy_migration_wiring.py tests/test_sqlite_fk_noop_contract.py tests/integration/test_pi_model_builder_journey.py -q --no-cov` → **33 passed**；`alembic upgrade head`→`downgrade -1`→`upgrade head` 可逆；`alembic heads` = 1（0114_workflow_package_project_scope）
- `.venv/bin/python -m pytest tests/test_core_layer_boundaries.py tests/unit/test_hotpath_flag_registry.py -q --no-cov` → **7 passed**；`git grep -n "app.services" -- app/core` 仅注释/prose 提及（AST 守卫 = 真闸，0 违例；任务书的 grep 字面 oracle 与仓库既有 prose 提及冲突，见 DECISIONS）
- `.venv/bin/python scripts/debt_ratchet.py check` → assertless 违规行 **0**（master stash 对照：19→0，其余类别逐位不变）；`git diff origin/master...HEAD -- scripts/debt_ratchet_baseline.json` = **空**
- `.venv/bin/python -m pytest tests/unit/gis/methodology tests/unit/gis/test_capability_binding_conformance.py -q --no-cov` → **107 passed, 3 skipped**
- `.venv/bin/python -m pytest tests/raster_sampling/test_api_routes.py tests/unit/test_project_runtime_routes.py -q --no-cov` → **14 passed**；`tests/raster_sampling/` 全目录 **74 passed**
- `uvx ruff@0.16.8 check app/ tests/ scripts/ main.py manage.py` → **All checks passed**（CI 钉版）
- `git diff --check origin/master...HEAD` → exit 0；边界自查（frontend/.github/chat/tools/extensions/pi_doctor/baseline/atlas_jobs）0 命中
- **两遍一致**：上述 oracle 集合连续两遍全绿（记录见 LEDGER 行 17/18）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，审查 `git diff origin/master...HEAD` 62 文件；关键结论实际执行验证）
- 结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×1 / P1 ×2 / P2 ×5
- 逐条清偿：
  - `P0-1 execution-catalog 派生文件过期（platform.py 23 候选晚于再生成）` → HEAD 态重跑生成器；`test_execution_catalog_docs_drift.py` 3 passed（修复前复现 FAILED）
  - `P1-1 diagram apply 并集模型 wire 形态变化（Optional 补 null + 键序）而 docstring 宣称逐字节一致` → docstring 如实披露（absent→null + 键序 + `is not None` 判别指引）；语义零变化、无字节消费者
  - `P1-2 ModelDiffResponse extra="forbid" 把 service 加性演进反转为 500` → forbid→allow；OpenAPI additionalProperties 变化随快照三件套重刷入库
  - `P2-1 drift 闸名字旁证旁路列级比对` → 收窄到「含非 Column 表达式」的索引；deploy_migration 26 passed
  - `P2-2 「4 个读者端点 wire 是裸 payload、快照记虚构信封」` → **驳斥（不成立）**：4 端点全经 `_json_body`（=ApiResponse.ok 序列化）返回信封体；裸 GeoJSON 仅 `.../data` 且已按 FC 模型如实建模
  - `P2-3 0106 脏数据启动失败面` → sqlite_schema docstring 增补「先清重再启动」注记（响亮失败语义不变）
  - `P2-4 两个 schema 文件缺末尾换行` → 已补；`P2-5 LEDGER/PR_BODY 未入库` → 随收尾提交入库
- 未清偿项：无（P2-2 以证据驳斥，非清偿）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：response_model 挂载对「直接 return Response/JSONResponse」的端点仅进 OpenAPI（FastAPI 跳过序列化，字节零风险）；对 return dict 的端点按 extra="allow"/字段镜像序列化，`tests/unit/api_contract` + 派生闸全绿为字节语义不回归的证据。API 面纯加性（0 路径删除、0 既有 schema 改动）。
- 迁移：无新迁移文件；启动水位 0103→0114 仅扩大 SQLite/dev 启动面到既有加性修订（0104-0114 逐个核查无静默切换操作），PG 部署路径（alembic）不变；`revert 单 commit` 即回滚。
- flag/回滚开关：无新增 env 开关；pyarrow 为纯依赖申报（lock 钉版可精确回退）。
- 残余风险：① diagram apply 多形态回执经并集模型序列化后，各形态缺席的 Optional 字段显式补 `null`、键序按模型声明序（语义/值零变化，无 ETag/字节消费者；`"key" in resp` 型消费者需改 `is not None`——review P1-1 披露）；② 水位上抬后未来新修订按既有「毕业后上抬」机制维护（docstring 已注明），0106 表达式唯一索引对存量脏数据（重复 org/name 归一行）会在启动时响亮 IntegrityError——需先清重（docstring 注记）。

## 合并顺序

**本 PR 与 P2 先于 P3/P4/P5**（本 PR 的 openapi.json / api_contract_fields.json 快照与 P2 前端面无关但含 12-04 波次加性段；若 P2 先合，本 PR rebase 后按快照刷新纪律重刷一次即可；与 P3/P4/P5 无文件交集）。

## Out of Scope

- 环境型红灯（缺二进制/SSRF/Vitest/j9）→ P2 交接口径见「仍属环境型」清单
- debt 非 assertless 类别基线重锚与收敛 → 后续专项波次（需跨波所有权协调）
- `check_generated_staleness` 的 9 个陈旧生成物（含 P4 独占面）→ 归属波次自行再生成
- `app/core` 内 13 处 prose 提及 `app.services` 的注释/字符串（AST 守卫明确容忍，非 import）→ 不做字面清零
