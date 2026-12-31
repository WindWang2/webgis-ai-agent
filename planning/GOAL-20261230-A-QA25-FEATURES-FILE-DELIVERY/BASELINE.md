# BASELINE — GOAL-20261230-A QA25 功能闭合与文件交付全链路

- 分支：`zcode/a-20261230-b2494b95b`（独立 worktree `../wt-20261230-a`）
- 基线：`origin/master = b2494b95b`（2026-12-29，Merge PR #2571）——与提示词「已核对事实」完全一致，无需重核对
- 开局时间：2026-12-30

## 四读记录

### a. 最新 master（git log origin/master --first-parent --oneline -25）

```
b2494b95b Merge PR #2571（docs/qa-25-campaign，25 案视觉 QA 战役终审报告与处方教义）
2ed41328d Merge PR #2568（Pi catalog 中毒 worker 一次性 self-heal）
aa02e80b6 Merge PR #2567（requirements.lock 对齐 pyarrow 27 / pypdf 7.4）
d378748c3 Merge PR #2561（dependabot npm minor）
adc490434 Merge PR #2562（dependabot pyarrow）
1e5ae9bf2 Merge PR #2564（python-dateutil）
e015567d3 Merge PR #2563（fakeredis）
72e5dfc0e Merge PR #2559（docker python）
a0505fb3d Merge PR #2560（codecov-action）
778a20d64 Merge PR #2565（QA-25 平台修复五件，+855/−169）
2fa645fc9…d27dc5d04 PR #2558–#2544（R6 审查 F292–F426 清偿）
```

### b. 开放 PR / issue

- `gh api`（graphql）在执行窗口网络不可达（反复 EOF/SSL 中断），无法实时复核。按提示词 2026-12-30 核对事实采信：开放 PR = 0；开放 issue = #2569（frame_product 渲染层断裂）、#2570（产品模板 heatmap 压制用户 spec）。两案取证全文已入仓（`docs/qa/visual-qa-25-campaign-2026-12.md` 第 3 节），本波修复以仓内文档为准。

### c. 最新审查

- `docs/reviews/FULL_PROJECT_REVIEW_2026-12-27.md` **不在基线仓内**（偏差记录）：仓内最新全项目审查为 `FULL_PROJECT_REVIEW_2026-12-25.md`（第五轮，基线 a7896b5ad，P0 1 / P1 16 / P2 50 / P3 15，F209 起）。第六轮（F292–F426）报告文件未入 master，其发现以 issue #2511–#2538 立案并已由 PR #2540–#2558 清偿（近 25 条 first-parent 日志可证）。第 5.2 节「19 个已知仍未修复旧项」依据第五轮报告 `FULL_PROJECT_REVIEW_2026-12-25.md` 对照。
- R6 F355（损坏 PNG warning 升格 ok）已由 PR #2528 修复——本波不重复修单点，只把「不静默吞错」不变式推广到全部预览与 evidence 路径。
- 本方向核心取证文档已全文读毕：`docs/qa/visual-qa-25-campaign-2026-12.md`（73 行）。要点：
  - #2570 三层共谋：recipe 规划注入 kde_contours；product_templates.py distribution 类 primary=heatmap（visual_heatmap）；表达钉选 visual_heatmap 固化当前方案。五轮复现（case12×3/case10/case20），agent 零 heatmap 调用铁证。
  - #2570 四条产品决策（第 6 节）：categorical 数据禁 density 主表达；recipe 密度步骤 opt-in；finalize 自动隐藏非专题 automount；设计方案浮层 finalize 后自闭合。
  - #2569 三处嫌疑：帧内 ref 水合 / preserveDrawingBuffer / 外部 mutation 响应；后端契约链（bind/deep-merge/active_frame/CAS）已证无罪。六轮熔断取证。
  - 横断三模式：spec→style 物化断裂（case12/case17）；空响应/预算暴毙；recipe planner 语义断裂（station_field_interpolation 配 UNESCO 展示）。
  - 参数名铁律（第 4 节 3）：param_slider baseArgsJson 必须用原生契约参数名 eps_m/min_pts；平台侧应做渲染死绑定诚实披露。
  - 遗留（第 7 节）：case07 popup 补验；case08 bivariate STALE_PREVIEW 闭环（手工表达式回退已验可用）；Phase 2 全量视觉回归未启动。
  - driver 取证基建：--activate-frames / --drag-slider / hide-scaffolding。

### d. 本方向契约与执行记录

- ADR-0320（generated files 只读投影层）与 `docs/features/generated-files-delivery-ops.md`：9 类权威推导状态；File ID 稳定格式；≤64MB 全量 sha256 + LRU(1024) 缓存；超预算 verified_outcome=None；atlas manifest（stem 含点号）不入台账；temporal 沿用任务中心分发未接血缘、len>=50 启发式截断；无新 GC/删除通道；HMAC 票据域 `webgis:download-ticket:v1`、TTL 600s（60–3600）；批包 ≤50 成员/2GiB 总量/1GiB 单成员、30min TTL、容量帽 8；前端 32MiB Blob 阈值；svg/html 永不 inline。
- 实现文件：`app/services/generated_files/{catalog,detail,producers,tickets,preview,batch,export_attempts,media_types}.py`、`app/api/routes/generated_files.py`、`app/schemas/generated_files_schema.py`；旧端点 GET /chat/sessions/{id}/generated-files（#2289）保持字节兼容。
- 编号现状：ADR 最大 0362；迁移单链最大 0131；旅程最大 j96；本波预分配 ADR 0364/0365、迁移 0133、旅程 j97/j98/j99/j103/j104/j105。
- Pi 宿主：vendor/pi gitlink 968e9384（v1.11.0）；上游 v1.12.0（2026-12-25）本波不升级（不在本波所有权范围）。

## 本地质量读数（基线）

- `docs/quality/SHARD_RED_LIST.md` 基线 `5b4e8b45b`：六分片 39199 passed / 4 failed / 18 errors（负载敏感偶发已归属）。
- PR #2565 正文：后端 tests/unit 29043 passed / 71 failed / 25 errors（master 既有+环境性）；前端 8185 passed / 1 failed（mock 漂移）；eslint 9 错（master 既有文件）。

## 环境备注

- worktree venv：主 checkout venv（uv 管理，同 lock）复制 + bin 脚本路径改写；pytest 9.2.0、geopandas/sklearn/httpx 导入通过。网络对 pypi/github 不稳，后续依赖零新增（本波零改动 requirements/pnpm-lock），不需要再联网装包。
- frontend node_modules：pnpm --prefer-offline 安装（store 缓存 + 少量补拉）。
- 不使用 CI；不读任何 CI 运行结果；验收全部来自本地命令。

## 组 A 三层共谋证据固定（A1 判据，只读侦察已核实）

1. **模板层**：`app/services/gis_harness/product_templates.py:105-106`（poi_distribution_overview）、`:125-126`（education_facility_distribution）primary LayerRoleSpec 硬编码 `layer_type="heatmap", cartography="visual_heatmap", source_capability="poi_query"`；`:153-154`（poi_density_overview，deprecated=True 不再入选）。对照非 heatmap 模板：`:189` simple_poi_view（simple_point_map）、`:205` grid_density_product、`:223` proportional_symbol_product。模板层无任何用户 spec 优先分支。
2. **recipe 层**：`app/services/gis_harness/recipes.py:1030-1055` poi_distribution_overview：`primary_cartography="visual_heatmap"`(:1049)、`optional_analysis=["kde_density","hotspot"]`(:1048)；kde_contours 工具注册 `app/tools/spatial_stats.py:665-691`（capability kde_density）；plan 生成 `planner.py:760+`→`_resolve_capabilities :700-757`；workflow executor skip 尊重点 `analysis_workflows/executor.py:425-427`。
3. **表达钉选层**：`app/services/analysis_cartography_converter.py:937-946` `_pin` 判定——`cluster_hint_active → point_cluster`，否则 `heatmap → visual_heatmap`；heatmap_guard :438-470 只 warning 不阻断；pin 固化通道 `app/services/gis_harness/tool_map_design_select.py:104-108`（RequirementDocument patch，actor="user"）；design_candidates.py 为无状态纯投影（无 active_candidate 会话态）；`finalize_display`（`app/tools/layer_manager.py:159-305`，批提交 :284-291）不触达 pin/representation → **overlay 跨 finalize 存活是结构性的**。
4. **泄漏旁路**：(a) 直接工具派发不查 plan skipped（`app/services/tool_dispatch_service.py:1459-1490` 自动挂载通道）；(b) converter 事后 pin 架空 recipe 的 `disable=['native_heatmap']`（recipes.py:1052 只进 planner 图层裁决 planner.py:1451/:1496-1499）。
5. **case12 对照判据**（QA 文档 :19/:29/:47）：同 fixture（大阪 12357 点）r3/r5 heatmap 淹没（平台自主产出，llm_trace 零 heatmap 工具调用）；期望终态=DBSCAN 簇分色 + 凹包 + 聚类滑块组件存活 + 零 product-*-heatmap 主表达 + 设计浮层自闭合。层簿证据结构=frontend/lib/mapspec-runtime/runtime-evidence.ts:156-260（期望 vs map.getLayer 逐层 observation）+ 后端 map_critique.py:88-92。

## 关键事实纠正：param 名「铁律」与真实契约相反

- QA 文档第 4 节称原生契约名=`eps_m/min_pts`、sklearn 名=`eps/min_samples` 须禁用。**实测基线代码**：`spatial_cluster` 真实签名（`app/tools/spatial_stats.py:159-161`）就是 `eps/min_samples`（单位米）；全仓无任何 `min_pts` 参数名（grep 实证，仅 component_abi.py:272 描述文本举例提到）；qa-deep5 分支 `feat/qa-deep5-review` 同签名、rerun 路由无别名翻译层。
- 处置：A5/C3 按**工具 schema 真名通用交叉校验**实现（参数键 ∉ registry schema 参数名 → typed 披露），不硬编码任何名字；测试断言用真实契约名 `eps/min_samples`。验收清单里「eps_m/min_pts 正常绑定」按功能意图（真实契约名正常绑定无回归）交付，偏差记录于 DECISIONS.md。

## #2569 渲染层基线（B1 判据）

- 帧数据水合链形似对称但活帧零渲染：frame-grid.tsx:480-523 `liveFrameSpec`→`injectResolvedRefSources(spec0,{sessionId,ownerToken},hudOwnedRefs)`（:491-497）；主图同函数（map-panel.tsx:1185-1191）；resolver=frontend/lib/mapspec/ref-source-resolver.ts:191-261（失败墓碑 30s :143-155）。
- **resolved 事实上报用期望值**：frame-viewport.tsx:166 `lastReconciledRef.current={spec:desiredSpecRevision,data:desiredDataRevision}`（成功即回填 desired，非实测）→ 帧徽标 r27/r4 漂移构造性根源；CAS settle（frame-grid.tsx:176-181）只比 specRev 不比 dataRev；warmup 驱动 effect deps 缺 `refSourcesGeneration`（:322-345）。
- 快照：preserveDrawingBuffer 未开（exporter.ts:111 等注释），必须 idle 同步读 canvas（frame-viewport.tsx:206-237）；warmup 轮播 frame-grid.tsx:305-345；快照「当前」三元组判定 frame-runtime.ts:151-159。
- 激活：frame-grid.tsx:923-932 按钮（data-testid=frame-grid-activate）→ :226-237 activateFrame（setActiveFrameRuntime+advanceLiveSlot+commitFrameProductPatch，409 superseded 静默 :232-234）；状态机=frame-runtime.ts:132-199 projectFrameRuntime（mountState ∈ unmounted/loading/live/stale/snapshot/error）。
- 后端契约（frame_product_tools.py）：bind :170-238（params/ref_id/product_kind/layer_id/field/split_field/frames_limit≤6/semantics）；update :240-280（patch+expected_revision 键级 CAS、frames 按 frame_id 深合并 :248-251）；status :282-316。

## D–F 组契约基线（subagent 侦察核实）

- 9 类 File ID kind（detail.parse_file_id :57-59）：ref/report/delivery/georef/brief/atlas/temporal/batch/export-action；catalog._aggregate_items :562-573（10 投影函数）；list_session_files :503-552（truncated_sources :545-552）。
- atlas manifest（stem 点号）现状：`artifact_registry.py:356-358` _EXPORT_NAME_RE stem 字符族不含点号 → 不入 ref:export 台账（已知边界）；但 producers.py 已有成员行投影 `atlas:{job}:manifest`（atlas_list_items :238-279；atlas_detail :291-397 focused member path）；executor.py:626-627 **PDF 与 manifest 均写 owner sidecar** → URL 可铸。遗留工作=契约测试证明投影+下载链，ops 文档撤陈旧边界注记。
- temporal：`producers.py:407-447` `capped = len(jobs) >= 50`（:417，假阳性=恰好 50）；store.list_jobs 硬帽 `out[-50:]`（temporal_media/store.py:478）无截断标志；store.py 不在本波所有权 → 修法=producers.py 用 store 公开导出（media_root/owner_key/read_json ∈ __all__）精确计数可读 job 状态数，`truncated = 总数>50`；temporal_detail FileProvenance 已有（:610-622 data_refs=temporal-plan:hash+mapspec_revision+acceptance）。
- 票据：tickets.py:36 域 `webgis:download-ticket:v1`；TTL 600/60/3600（:38-40）；签名覆盖长度前缀五元组+exp（:62-69）；恒时 compare（:148）。
- 路由 8 端点（routes/generated_files.py）：files/sessions/{id} :48、files/detail :84、files/download-ticket :110（pre-mint mismatch 409 :152-166）、files/download :205（Range/206/416/ETag 纯继承 FileResponse :299-300）、batch-collection :337、batch-download :415（一次性 unlink :467-470）、files/preview :473、files/projects/{id} :515（get_current_user 必登录）。**该文件零 logger 调用**（应用层无 sig 泄漏点）。
- evidence：detail.py:41 _VERIFY_BUDGET=64MiB；evidence.py:21 DEEP_VERIFY_BUDGET_BYTES=64MiB、LRU(1024) 键(path,mtime_ns,size)；verified_outcome ∈ match/mismatch/missing/error/None（detail 不产 mismatch，mismatch 由 producers._detail_evidence :161-162 与 mint 409 使用）。
- preview：preview.py:22-29 预算常量；:32-44 preview_kind_for（.manifest.json→manifest；未知→None）；media_types.py:43-45 INLINE_MEDIA_TYPES={png,jpeg,apng,gif}——svg/html 恒 attachment（mint :137-144 + redeem :281-285 双侧）。
- batch：batch.py:46-54 帽（2GiB/1GiB/50 成员/_MAX_INFLIGHT=2）；staging 30min TTL/容量帽 8（:65-70）；ZIP_STORED :464；manifest.json 含 skipped 清单 :475-487；原子 os.replace :488；组 id 四类 delivery/atlas/temporal/batch（:57）。
- 旧端点：chat_session_views.py:42-56 + session_generated_files.py:17-22（list_generated_files → v2 catalog .items，字节兼容基准）。
- Agent 工具：app/tools/generated_files_tools.py 三工具（list :36/get :115/check_batch :173），refs-only 断言测试 tests/test_generated_files_tools.py:90-107；工具名完整性 tests/test_prompt_tool_name_integrity_438.py（NON_TOOL_BACKTICKED_TERMS 白名单）。
- ownership.json（docs/integration/ownership.json）：37 rules，无 generated_files 专属行；本波零新增 HTTP 端点（F4 只加 Agent 工具查询）→ 无需新登记，PR body 明示。
- 前端：authenticated-download.ts:24 阈值 32MiB；ticket fallback :176-205（mint 失败回退 Blob :195-199）；面板 generated-files-panel.tsx 562 行；测试基线 authenticated-download 28 / generated-files 5 / panel 12。

## 本地基线读数（本波实测，worktree @ b2494b95b）

- 后端 generated-files 5 文件（session/versions/producers/scale/tools）：**62 passed**（9:53，coverage 开启）。
- tests/test_generated_files_journeys.py：后台运行中（待补）。
- 前端 generated-files 3 文件：**45 passed**（2.90s）。
- 环境注：vitest 4 无 `basic` reporter（用默认）；后端 pytest 建议 `--no-cov` 提速。
