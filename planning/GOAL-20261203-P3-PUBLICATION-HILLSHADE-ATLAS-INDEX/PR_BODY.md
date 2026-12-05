# PR: feat(goal-20261203-p3): 出版链地形晕渲嵌入（冻结栅格窗口）+ 图集成员索引页（ADR-0322）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 GOAL-20261203-P3（增加功能方向，for 制图）；本分支为
  `mixed_map_export.py` / `publication_export.py` / `mapspec_to_svg.py` /
  `atlas_batch/*` / `RENDER_EXPORT_PARITY.md` / `raster_cartography_converter.py`
  的唯一所有权波次。
- Baseline：`origin/master @ ca20baee6`（2026-12-04 实测；任务书快照
  `bf00e4a10` 已前移——`git diff --stat bf00e4a10..ca20baee6` 对本目标全部相关
  文件 0 改动，「已核对事实」全部继续成立，另有三处实测修正见
  `planning/.../BASELINE.md`：ADR-0316 已被 #2318 占用→顺延 0317；#2316/
  #2318/#2343/#2344/#2345 已全部合并、无 open PR 占用面；
  CANCELLATION_COVERAGE.md 是生成器产物，更新走 `scripts/gen_resource_certification.py`）。
- Dedup：见 `planning/GOAL-20261203-P3-PUBLICATION-HILLSHADE-ATLAS-INDEX/DEDUP_MATRIX.md`
  ——不触碰 #2316 对比导出合成、#2318 插值曲面（晕渲只来自 DEM）；不触
  `workflow_runtime/*`、`replay/*`、`CHANGELOG.md`、`renderer-parity-matrix.md`。

## 根因与证据（Problem Evidence）

1. `app/services/mixed_map_export.py:146-147`（基线）：hillshade 层被
   `_unsupported_layer_report` 无条件拒绝（`hillshade_not_vectorizable`），
   blocking 下 409 —— live 地图有地形、出版件没有。
2. `app/services/mapspec_to_svg.py:2243-2249`（基线）：编译面对 hillshade 层
   `continue` + 披露，SVG/PNG 链同样拿不到地形表达。
3. `app/services/publication_export.py:11-12`（基线）：矢量 PDF 省略栅格层
   （`raster_layer_unavailable_vector_pdf`）；而 G26 数值栅格冻结窗口嵌入管线
   （`raster_authoring/publication_window.py` + `<image data-g26-raster>` →
   `_layered_page_html`）已存在，只是不覆盖 hillshade。
4. `app/services/atlas_batch/qa.py:3-12`（基线）：四门无成员导航面 —— 多页图集
   无索引页；`plan_publication_pages` 无结构性插入页机制（封面除外）。

## 改动清单（Architecture & Files）

设计要点（详见 `docs/adr/0322-publication-hillshade-embed-and-atlas-index-page.md`
与 `planning/.../DECISIONS.md`）：

- **晕渲嵌入 = 复刻 G26 管线**：`freeze_hillshade_bindings`（terrain ref 冻结
  绑定，cell_size 冻结期固化）→ `render_hillshade_publication_window`（Horn 在
  DEM 原生网格上计算、灰度场重投影到 3857 目标网格）→ 绑定并入
  `raster_bindings`（`mode:"hillshade"`）→ 编译面 hillshade 三态分支（嵌入 /
  哨兵精确披露 / 既有披露 byte-stable）→ PDF 面 `<img>` 层叠**零改动**自动产生
  真实图像 XObject。
- **三码互斥**（`RENDER_DIAGNOSTICS` + `EMITTER_REGISTRY` 登记，服务端专有码
  同 `raster_window_*` 先例）：`hillshade_embedded_frozen_window` /
  `hillshade_dem_missing` / `hillshade_not_vectorizable`；测试锁定按层恰现其一。
- **回退开关**：`PUBLICATION_HILLSHADE_EMBED=0`（读点唯一在 mixed 冻结入口，
  调用时读取）→ 不冻结绑定，字节回归基线行为。
- **索引页 = 结构性插入页**（非第五分页驱动）：`AtlasPolicy.include_index`
  （缺省 False=字节稳）+ 成员页 ≥3 自动产出 + `verify_index_page` QA 第 5 门 +
  `MAX_ATLAS_PAGES` 成员页口径（结构页豁免；常量不动，各消费点帽同步）。
- **generated_files 零改动**（ADR-0314 适配器只读投影，索引页随 PDF/manifest
  既有 artifact 面承载）。
- **取消检查点**：mixed 入口 + 编译层循环 + 出版页循环；`OperationCancelled`
  显式穿出编译面 catch-all（取消回执不得伪装成降级桩）；PDF 子进程面由既有
  timeout+killpg 兜底（CANCELLATION_COVERAGE 随生成器更新：
  mapspec_to_svg 0/90→1/93，mixed_map_export 新行 1/28）。
- 新增：`app/services/raster_authoring/publication_hillshade.py`、
  `docs/adr/0322-...md`、`tests/cartography/test_publication_hillshade_embed.py`、
  `tests/cartography/atlas_batch/test_index_page.py`。
- 修改：`mixed_map_export.py`、`mapspec_to_svg.py`、`publication_export.py`、
  `publication_bindings.py`、`publication_ir.py`、`render_diagnostics.py`（两码
  +注册表，additive）、`raster_spec.py`（RASTER_ERROR_CODES +3 码，additive）、
  `verification.py`（闭合词表，additive）、`atlas_batch/{planner,page_compiler,
  qa,executor,manifest}.py`、`print_layout_authoring/{pages,operations}.py`、
  `print_layout_schema.py`（`PrintPage.structural` additive + 页帽 20→22）、
  `jobs/views.py`（一行帽 21→22）、`certification.py`（扫描根 +1 行）、
  `raster_cartography_converter.py`（一行过时注释修正）、
  `RENDER_EXPORT_PARITY.md`（:30 矩阵新行 + :62/:64 过时表述修正）、
  `CANCELLATION_COVERAGE.md`（生成器再生）。

## 验证命令与输出摘要（Test Evidence）

- `ruff check app/ tests/ main.py manage.py` → **All checks passed!（退出码 0）**
- `pytest tests/cartography -q --no-cov -k "hillshade or atlas or publication"` →
  **325 passed**（review 清偿后最终 HEAD；多轮两遍一致：320×2 → 修复后 325×1+
  回归批 381 绿 + 最终 HEAD 复跑）
- `pytest tests/cartography -q --no-cov -n 2`（全量 4417 条）→ **4401 passed,
  7 failed**；7 条失败全部为基线既有（干净 `origin/master` worktree 同口径复现
  7 failed：carto_ir_corpus scale_portrayal / label_authoring / memory_governance
  ×2 / component_variants v3×1 v4×2 —— 均与本 PR 改动域无关）
- 新增子集：`pytest tests/cartography/test_publication_hillshade_embed.py
  tests/cartography/atlas_batch/test_index_page.py -q --no-cov` → **18 passed**
  （含 PDF 图像 XObject pypdf 计数、栅格窗 bbox==帧 extent 逐字节对比、三码
  互斥三场景、取消回执、env=0 回退、索引页页码与 `pages.py` 一致性）
- `grep -rn "仅 circle 层" docs/cartography/RENDER_EXPORT_PARITY.md` → **0 命中**；
  `grep -rn "MapLibre 原生 hillshade 图层未接线" app/services/raster_cartography_converter.py`
  → **0 命中**；`grep "矢量链不含栅格底图(有披露码);"` → **0 命中**
- `git diff --name-only origin/master...HEAD` → 不含 `CHANGELOG.md`、
  `docs/cartography/renderer-parity-matrix.md`、`app/lib/cartography/mapspec_schema.py`、
  `app/services/workflow_runtime/*`（核对 grep 退出码 1）
- `git diff --check origin/master...HEAD` → 退出码 0
- 回归批次（改动面相邻）：dead-code gate + mixed publication + mapspec_to_svg
  227 绿；atlas_batch + publication_atlas_pipeline + vector_pdf_route_atlas +
  publication_basics 103 绿
- 纪律：本地 `-n 2`（资源纪律 ≤2）；全程 `--no-cov`；不等线上 CI。
- 关键 Oracle 验证连续两遍一致：验收子集 320 绿 ×2；全量 7 基线失败两轮完全
  同名单。

## Review 意见与清偿（Independent Review）

- Reviewer：subagent C（只读对抗审查，独立于实现者）；结论：见下（待回填）
- 计数：P0 ×<n> / P1 ×<n> / P2 ×<n> / P3 ×<n>
- 逐条清偿：见 `planning/.../REVIEW.md`
- 未清偿项：<如实列出 + 理由 + 归属>

## 风险与回滚（Compatibility & Rollback）

- 兼容性：**MapSpec schema 零改动**；`AtlasPolicy.include_index` /
  `PageLayoutIR.index_members`（exclude=True，不进 IR dump/指纹）/
  `PrintPage.structural` / `AtlasQaReport` 两字段 / `RASTER_ERROR_CODES` 三码 /
  诊断词表两码全部 additive 缺省关闭 —— `include_index=False` 且无 hillshade
  绑定的既有链路字节不变（IR golden 全量对拍 4 条 + mixed/atlas 回归批锁定）。
- 回滚开关：`PUBLICATION_HILLSHADE_EMBED=0` → 晕渲回到诚实省略（字节=基线）；
  索引页不设 env 开关（`include_index` 缺省 False 即关闭；revert 单 commit 亦可）。
- 残余风险：Web Mercator 面上晕渲斜率按原生网格计算后重投影（保真优于先重投影
  DEM，但极高纬度仍受 Mercator 投影固有形变影响——有界披露于 ADR Consequences）；
  manifest `qa` 块新增两个 additive 键（`index_page_present`/`index_page_skipped_
  few_members`），旧消费者按未知键忽略。

## 导出前后对比产物（planning/.../artifacts/）

- `after_embedded.svg` / `after_embedded.pdf` / `after_embedded.manifest.json`
  （嵌入版：manifest `raster_layers[].layer_id="hillshade-layer"` embedded=true，
  bounds_wsen==帧 extent；诊断含 `hillshade_embedded_frozen_window`）
- `before_honest_omission.svg` / `.manifest.json`（`PUBLICATION_HILLSHADE_EMBED=0`
  = 基线行为：omitted_layers 含 `hillshade_not_vectorizable`）
- `dem_missing_disclosed.pdf` / `.manifest.json`（DEM 缺席：omitted 含
  `hillshade_dem_missing`，其余层继续导出，PDF 无图像对象）

## CHANGELOG 条目（草稿——按边界不改 CHANGELOG.md，归 P1）

- feat(cartography): 出版链地形晕渲嵌入——含 hillshade 的 MapSpec 经混合导出
  （PNG/SVG/PDF）以预渲染 Horn 晕渲冻结栅格窗口地理对齐嵌入；DEM 缺席诚实披露
  （`hillshade_dem_missing`）；`PUBLICATION_HILLSHADE_EMBED=0` 回退（ADR-0322）。
- feat(atlas): 图集成员索引页——`AtlasPolicy.include_index` 对成员页 ≥3 的图集
  自动产出索引页（成员范围框 + 页码，页码与作者计划最终启用页序一致），纳入
  QA 第 5 门 `index_page_present`；`MAX_ATLAS_PAGES` 口径明确为只数成员页。

## Out of Scope

- 走廊分幅 / strip map、网格分幅、独立索引图产品面（G34 红线；后续方向）。
- 服务端 headless MapLibre（live 语义不在出版链复刻）；栅格多画幅交互与
  frame 级标注覆写（ADR-0299 其余后续项）。
- 插值曲面（#2318）、对比导出合成（#2316）、`workflow_runtime/*`/`replay/*`
  （#2344/#2343）、`CHANGELOG.md` 与 `renderer-parity-matrix.md`（归 P1）。
- 前端孪生改动（新诊断码为服务端专有；前端 `hillshade_not_vectorizable`
  发射面保持原语义）。
