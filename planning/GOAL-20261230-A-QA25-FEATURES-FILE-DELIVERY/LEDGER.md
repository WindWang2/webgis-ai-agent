# LEDGER — GOAL-20261230-A

格式：`轮N | 改动 | 验证 | 判定 | 下一步`

- 轮1 | worktree 创建 + venv（uv 环境复制改路径）+ pnpm prefer-offline 安装 | pytest 9.2.0 导入、vitest 就绪 | 通过 | 开局四读
- 轮2 | 四读：master 日志 25 条 / gh 网络不可达（采信提示词事实）/ R6 报告不在仓（偏差记录）/ QA 战役文档全文 / ADR-0320 与 ops 文档（subagent 侦察）| BASELINE.md 落盘 | 通过 | 测试基线
- 轮3 | 基线读数：generated-files 后端 5 文件 62 passed（9:53 cov 开）；journeys 11 passed；前端 3 文件 45 passed | 45+73 全绿 | 通过 | 组 A
- 轮4 | A-1 语义矩阵：product_templates.py（conflict/template_primary_conflict/data_semantics_from_query + 词表）+ template_selector.select_product(data_semantics) 硬排除证据 + planner 传信号 + 测试（30 例）| 44 passed（catalog+planner） | 通过 | A-2
- 轮5 | A-2 集群语义探测：tool_map_product `_has_cluster_semantics`（style/paint/metadata/provenance 四类信号）+ 未绑定同数据聚类层守卫 | 新文件 4 tests passed（含 2 条真实 dispatch e2e：抑制热图 + 密度正例不回归） | 通过 | A-3
- 轮6 | A-3 pin 守卫：converter `_product_origin`（algorithm=webgis_map_product 热图不固化 visual_heatmap user pin）| 3 tests passed（产品热图不 pin / 用户热图 pin 不变 / cluster hint 优先） | 通过 | A-4
- 轮7 | A-4 密度 opt-in：planner optional_analysis 门（kde_density/hotspot 须 query 显式密度语义）+ `plan.skipped_capabilities` 审计字段 + 3 tests | catalog 33 passed + planner 面 41 passed | 通过 | A-5/A-6
- 轮8 | A-6 组件存活：**抓到真 bug**（E-7 保留白名单缺 param_slider → case12 components=0 复现）；白名单补 param_slider；测试锁定不变式 | 5 tests passed（cluster_user_wins 全文件） | 通过（bug 修复） | A-5b 浮层闭合
- 轮9 | A-5b 浮层自闭合：design_candidates.py `close_design_candidates_overlay`（layout_set 摘除缝）+ finalize_display 收口成功后自闭合（design_overlay_closure 收据）+ design_select action="dismiss" 关闭通路 + 工具描述 | 2 tests passed（finalize 闭合幂等 + dismiss 通路 + 重复 dismiss typed overlay_absent） | 通过 | gis_harness 全量回归
- 轮9.5 | 回归排查：test_chain2_raster 在干净基线同样失败（master 既有，非本波回归）；pnpm-lock 被 install 改写已恢复（零改动红线） | git stash 对照实证 | 通过 | 组 B

## 组 A 累计证据

- 新测试：test_template_catalog.py（+13）、test_map_product_cluster_user_wins.py（5，新建）、test_converter_product_heatmap_pin_guard.py（3，新建）、test_design_overlay_closure.py（2，新建）
- 修改：product_templates.py / template_selector.py / planner.py / tool_map_product.py / analysis_cartography_converter.py / design_candidates.py / layer_manager.py / tool_map_design_select.py
- 轮10 | 组 B 全部：B2 hudOwnedRefs 可用性过滤（症状 a 根因）+ B5 实测物化事实（r27/r4 根因）+ B4 settle 补 dataRev/已活帧 requestReconcile 收敛 + B3 捕获失败记账 | 前端 frames 49+新增 13 全绿（grid10/viewport9/stores8/evidence12/runtime45 中帧相关） | 通过 | 组 C
- 轮11 | 组 C 前端：C2 runtime 逐层失败账本（getLayerAddFailures + style wipe 清账）+ C1 observation materialization 块（typed 缺层原因 ≤32） | runtime-evidence 12 passed、runtime 45 passed | 通过 | C5 遗留闭环
- 轮12 | C5：case08 STALE_PREVIEW 闭环（b27d 可操作披露 + 回退路径立即可用）+ case07 popup 交互补验（hover-tooltip-overlay 3 交互测试新建） | bivariate 29 passed、popup 3 passed | 通过 | C3 后端（待套件完成）
- 轮13 | E2/E6 前端面：面板 ticketStale typed 409/410 + 一键重铸按钮 + i18n（zh/en ticketStale/retryDownload）+ 测试 | panel 13 passed | 通过 | j103/j104/j105 旅程
- 轮14 | 旅程 j103（权威矩阵）/j104（票据重铸）/j105（预览安全）落盘（运行批次后置） | 待 playwright 批跑 | 进行中 | 等套件
- 轮15 | 组 D 后端：D3 显式截断探针（producers 精确计数 > 50）+ D2/D3/D4/D5 closure 测试（14 例之一部分）| closure 文件绿（跑两遍确认） | 通过 | ops 文档
- 轮16 | ops 文档：9 权威覆盖矩阵节 + temporal 截断语义改写 + atlas manifest 边界闭合注记 + 409/410 排查行 | 全文零禁用词 | 通过 | E 组
- 轮17 | E5：uvicorn access sig 脱敏契约测试（TransportQueryFilter 已有设施 + 2 例钉死票据面）| 17 passed | 通过 | F 组
- 轮18 | F4：Agent check_download_eligibility（refs-only 资格/保留语义）+ _retention_note + 5 passed 工具面测试；工具名完整性 6 passed | 5+6 passed | 通过 | F1-F3
- 轮19 | F1/F2/F3 closure 测试（inline 白名单/svg 降级+兑换头/损坏 typed/超预算/仅下载格式）| closure 全文件 14 passed | 通过 | 迁移 0133
- 轮20 | 迁移 0133：alloc 段位登记 + 领号 + 审计表迁移（upgrade/downgrade 实跑 + heads 单头 0133）+ ORM 模型 + writer + 水位上抬 0133（钉子同步）+ writer 单测 | alembic 三跑 OK；cutover 18 passed；writer 1 passed | 通过 | ADR/文档
- 轮21 | ADR-0364/0365 落盘 + UBIQUITOUS_LANGUAGE 两节（ASCII 括号）+ 白名单同步 + CONTEXT.md 尾段 | ADR 编号 12 passed | 通过 | 旅程批跑
- 轮22 | 旅程 j97/j98/j99/j103/j104/j105 首跑：2 绿 4 红。逐一定位：j104 4MiB 夹具不铸票（<32MiB 走 Blob）→ 改 48MiB + Blob 路径同步 409；j103 route.fetch 绕开 stub 直连真实后端 → 被动 response 监听 + 展开按钮锚定 atlas 行 + 成员断言锚定成员列表（strict 歧义）；j98 window 挂点名错（`__g25FrameObservation()` 函数非属性）+ revision 徽标 Oracle 虚假（徽标读 store liveGeneration 非 SSE mutation_revision → 改为与 fp-q1 同代际 + data r5）；j105 断言了不存在的 UI 面（无 `/files/preview` 调用方）→ 改真实面（svg 零内联/损坏 typed 不可下载/生成中暂不可下载） | 6 旅程全绿 26.0s | 通过 | j97 崩图根因
- 轮23 | j97 崩图根因（夹具二分 3 轮）：`legend_spec:{type:'categorical'}` 缺 `categories` → `CategoricalLegend` 直接 `categories.map` → 整图落入地图错误边界。后端 `legend_spec` 为无类型 Dict，categories 缺席可上线。**越界发现 #1**（`categorical-legend.tsx` 非本 PR 所有权）→ 主代码不动，夹具按 schema 全形修正 | j97 绿 | 通过 | ci-local --fast
- 轮24 | ci-local --fast 在 ruff 阶段中止（master 纯净基线 16 错亦中止）。我的 ruff 命中 5 文件全修（db_model `func`/tool_map_product `_json`/closure F811×8 `noqa (imported fixture)` 仓约定/cluster_user_wins F401×3）→ 我的 = 基线 16，零新增。余阶段逐跑：mypy ✓ 42 文件；debt-ratchet 我的文件 0（runtime.test 2 处 `any` 已修；planner.py god_modules master 既有 2204>2162，我净 +13 全为契约字段/接线，已把密度 opt-in 门抽成 `split_optional_analysis` 纯函数入 product_templates）；eslint 我的 22 文件 0 错（1 警告 frame-grid.tsx:157 master 既有 unused-disable 指令，master 同位同警）；typecheck 我的 0（修 frame-viewport.test `orig?.`/param-slider mock ApiError 签名对齐真实 `(status,statusText,body)`）；vitest 8199 passed | 通过 | sleep 棘轮
- 轮25 | sleep-budget 棘轮：j99 `waitForTimeout`×3 为我的回归（master 该测试通过）→ 重写。**重写中发现 j99 原为假通过**：popup 断言 `>=0` 恒真 + 等 2s 后仅断言无 pageerror，从未断言坏层可见。改为真实 Oracle：帧网格内注入坏类型层 → 活帧瓦片 typed `materialization_incomplete` + 观察行 `source_error` 披露 `missing_layers=ly-bad`。首跑失败（帧显示 LIVE）→ **B5 真缺陷**：门控以 `rt.getAppliedSpec()`（runtime 账本）为差集基准，但 MapLibre `Style.addLayer` 对非法层经 style-spec 校验 fire ErrorEvent 后**静默 return 不 throw** → runtime 不进 catch、账本无失败、applied 照常推进、地图上无此层 → 假 live。修复：差集基准改**真实地图样式** `map.getStyle().layers`（账本仅作无地图回退），与 runtime-evidence 已用的 `map.getLayer` 同源。新增静默拒绝单测（突变验证：回退旧 Oracle 必红 1/10） | frame-viewport 10 passed；j99 绿；sleep 棘轮 waitForTimeout 项转绿 | 通过 | 收尾验证
- 轮26 | popup 浏览器级面：flat-id spec 层（无 `__` 子层）经 `syncSpecLayersToStore` 入 HUD 后 `interactiveIds` 仍为 `[]`（`qRendered` 命中 1 但无弹窗）。仓库无既有旅程在浏览器级驱动过 HoverTooltipOverlay（j94 popup 是 window.open）。**越界发现 #2**（map-panel/interactive-ids 非本 PR 所有权）→ 不在旅程断言；popup Oracle 由单元测试 hover-tooltip-overlay 3 例承担 | — | 通过 | 收尾验证
- 轮27 | 收尾验证：ADR 编号 12 passed；alloc --check 121 迁移 OK；alembic 单头 0133；零改动红线空；空白检查空；禁用词 0（19 新 + 42 改全扫）；派生工件漂移 master 10 = 我的 10（新增 0，stash 对照）；`test_api_docs_drift`/`endpoint-scope-matrix`/`use-sse-stream.explorer`/sleep 单元固定延时 84>83 均经 stash 对照证实 master 既有；vitest 8199 passed / 1 master 既有 fail | 全部通过 | 通过 | simulate_merge + review
