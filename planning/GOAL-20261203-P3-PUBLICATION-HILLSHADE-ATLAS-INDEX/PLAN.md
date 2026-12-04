# PLAN — GOAL-20261203-P3 制图出版链（晕渲嵌入 + 图集索引页）

## 工作波次

### WP1 出版链地形晕渲嵌入
1. 诊断词表：`mapspec_to_svg.py` diagnostics 与 `frame_products/verification.py` OBSERVATION_MODES 新增
   `hillshade_embedded_frozen_window` / `hillshade_dem_missing`；`hillshade_not_vectorizable` 收窄为
   「DEM 存在但无法冻结窗口」；三码互斥测试。
2. 混合导出：`mixed_map_export.py` 对 hillshade 层改「冻结栅格窗口嵌入」（Horn 预渲染 PNG，按 MapSpec
   层序），DEM 缺席 → `hillshade_dem_missing` 披露并继续；栅格窗口生成循环加取消检查点。
3. 矢量 PDF：`publication_export.py` 含 hillshade 帧把同一冻结窗口作为 `<image>` 进 HTML → WeasyPrint；
   其他栅格层维持 `raster_layer_unavailable_vector_pdf`。
4. 回退：`PUBLICATION_HILLSHADE_EMBED=0` → 恢复诚实省略（读取既有 env 开关先例模式）。
5. 测试 ①–⑥（tests/cartography 新增文件）。

### WP2 图集成员索引页
1. 成员页 ≥3 的图集自动产出索引页（缩略图或简化矢量框 + 范围框 + 页码，页码取最终启用页序）；
   首页之后、成员页之前插入。
2. `atlas_batch/qa.py` 第 5 门 `index_page_present`（≥3 时索引页必须存在且页码集合==成员页页码集合）。
3. 成员页 <3 → 不生成，披露 `index_page_skipped_few_members`。
4. 索引页进 generated_files atlas 适配器（ADR-0314 producers），血缘指向图集批次。
5. `MAX_ATLAS_PAGES` 计数口径在 ADR 写明。
6. 测试 ⑦–⑩。

### WP3 文档与契约
1. **ADR-0322**（分配时为 0317；0316 已被 #2318 占用，顺延）：决策、边界、`PUBLICATION_HILLSHADE_EMBED=0` 回退、
   MAX_ATLAS_PAGES 计数口径；Status: 已实现。
2. `RENDER_EXPORT_PARITY.md`：:62 「矢量链不含栅格底图」对 hillshade 解除（保留其他栅格层）；:64
   「标注避让障碍仅 circle 层」过时修正；:30 矩阵行同步。
3. `raster_cartography_converter.py:210` 过时注释修正。
4. `CANCELLATION_COVERAGE.md`：跑 `scripts/gen_resource_certification.py` 再生（勿手改）。

## 验证命令（Oracle）

```bash
ruff check app/ tests/ main.py manage.py
pytest tests/cartography -q --no-cov -k "hillshade or atlas or publication"   # 不新增失败
# 新增子集连续两遍
git diff --name-only origin/master...HEAD   # 不含 CHANGELOG.md / renderer-parity-matrix.md / mapspec_schema.py / workflow_runtime/*
git diff --check origin/master...HEAD
grep -rn "仅 circle 层" docs/cartography/RENDER_EXPORT_PARITY.md          # 0 命中
grep -rn "MapLibre 原生 hillshade 图层未接线" app/services/raster_cartography_converter.py  # 0 命中
```

## 资源纪律

并行度 ≤2；内存 >70% 降串行；WeasyPrint 逐帧串行；pytest 按文件分批；perf/real_services 跳过；
`--no-cov`。
