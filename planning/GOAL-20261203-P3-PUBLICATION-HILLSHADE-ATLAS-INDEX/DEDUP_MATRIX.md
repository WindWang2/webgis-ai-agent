# DEDUP_MATRIX — 与相邻工作/既有能力的去重

| 相邻项 | 状态（2026-12-04 实测） | 去重裁决 |
|---|---|---|
| #2316 多视图比较（对比导出合成） | **已合并**（5c113330b） | 不触碰其合成产物面；晕渲只来自 DEM，不做对比视图 |
| #2318 插值曲面（spatial prediction workbench） | **已合并**（a92abd5c4），占 ADR-0316 | 不做插值；ADR 编号顺延为 0317 |
| #2344 workflow/replay、#2343 autonomous geodata supply | **已合并** | 不触 `workflow_runtime/*`、`replay/*`、`docs/api-docs.md` |
| #2345 lock 冲突修复 | **已合并**（d7c16abef） | 环境按 `requirements-dev.txt` 正常安装（本 worktree 复用主 venv + 3 包增量） |
| 既有 `hillshade_not_vectorizable`（mapspec_to_svg） | 在库 | 收窄语义为「DEM 在但窗口冻结失败」，三码互斥测试锁定 |
| 既有冻结栅格窗口（mixed_map_export，basemap 用） | 在库 | **复用**同一机制嵌入晕渲 PNG，不新造第二条栅格窗口路径 |
| atlas 四门（qa.py） | 在库 | additive 第 5 门，不重写既有门 |
| generated_files atlas 适配器（ADR-0314 producers.py） | 在库 | 索引页作为 artifact key 走既有适配器面，不新造投影层 |
| 走廊分幅/网格分幅/索引图产品面、headless MapLibre、栅格多画幅交互 | 全部明确不做 | ADR-0317 边界记录 |

## 本目标唯一所有权

`mixed_map_export.py`、`publication_export.py`、`mapspec_to_svg.py`、`atlas_batch/*`、
`RENDER_EXPORT_PARITY.md`、`raster_cartography_converter.py`、
`CANCELLATION_COVERAGE.md`（经生成器）、ADR-0317、`print_layout_authoring/*`（页码消费侧只读，
若需写入面另行核对）、`tests/cartography` 新增测试文件。
