# REVIEW — 独立审查与清偿（三 subagent，全部只读、独立于实现者）

## 审计 A（开局·数据流）+ 审计 B（开局·几何）——实现前设计审计

- **审计 A**（数据流接入缝，Explore）：无 P0；**P1 ×1**（网格模式静默忽略
  `page_budget`，违背全 driver 预算契约）+ P2 ×5。
- **审计 B**（分幅几何，pyproj/PROJ 9.8.1 实测）：**P0 ×2**——
  ① 经度跨度 ≥180° 时横向墨卡托折叠/inf（`|Δlon|∈[86°,96°]` 实测 `x=y=inf`），
  合法形请求可产出垃圾计划；② 反投影经度被 PROJ 卷绕到 −180 侧，合法近 180°
  计划被自家并集覆盖判据打回；**P1 ×3**（aea 标准纬线宽带失真 ±9% / `-0.0`
  JSON 污染 / Transformer 缓存无必要）+ P2（带缘披露、稠密采样对拍、性能 0.65ms 等）。

### 清偿（实现期）

| 项 | 修复 | 证据 |
|---|---|---|
| A-P1 page_budget | `plan_grid_sheets(max_sheets=min(page_budget, MAX_ATLAS_PAGES))`——网格页联合保证覆盖，截断即破约 → **拒绝式**预算帽 + 建议比例尺（D11） | `test_grid_too_many_sheets_rejected_with_code`（budget=5 vs 6 幅） |
| B-P0-1 跨度病态 | `_validate_extent` 增 `E−W ≥ 180° → grid_extent_invalid` + 投影角点 `isfinite` 守卫 | `test_rejection_codes`（跨 180° bbox 用例） |
| B-P0-2 经线卷绕 | `_unwrap_lon`：反投影经度按请求西界分支展开 | `test_union_covers_request_both_planes`（近 180° 用例 (174,54,180,56)）；审计病态用例逐条复验 |
| B-P1 aea 拟合 | 标准纬线 = S+span/6、N−span/6（宽带失真 ±9%→±6% 内） | `test_single_sheet_degrade_and_zone_edge_disclosure`（高纬 aea 投影断言） |
| B-P1 `-0.0` | `_rz`：`round(v,nd) or 0.0` 归一化 | `test_deterministic_json_bytes_and_no_negative_zero`（符号位 walk） |
| B-P2 缓存/披露 | lru_cache 移除（每次现建 <1ms）；`grid_zone_edge_distortion` 带缘披露 | 审计病态用例复验 + 同测试 |

## 审计 C（实现完成后·对抗 review，general-purpose 只读，实测探针 4 轮 + 回归 3 批）

- 结论：**0 P0 / 0 P1 / 4 P2** → 全部随 PR 清偿，**ACCEPT（清偿后）**。
- 通过面（对抗确认，不再重复）：红线越界零触碰（逐文件 probe）；注入路径全
  `_esc`（`A<01>&"x` / `<img>` 实测无原始 XML 落 SVG）；NaN/inf bbox typed 拒；
  overlap=0.2+11mm 页+1:100 → 5.6 亿幅 typed 拒附建议比例尺；|lat|=85/85.1
  边界正确；门 6 篡改必违（count/annotation/coverage 三码）、row/col=0 不被
  falsy 吞、binding 缺身份 fail-closed；job_params 回读闭环幂等；manifest
  bounded；IR golden 键集无 grid 字段、`PUBLICATION_IR_VERSION` 未 bump；
  ADR 码表 15 码逐码 grep 与实现一致；ADR 0320–0322 无撞号。

### 清偿（收尾期）

| 项 | 修复 | 证据 |
|---|---|---|
| C-P2-1 采样声明不实 | ADR/代码注释/PR body 改为「8 点近似 bbox；aea 边内点极值欠报 ≤米级（纸面 ≤0.01mm），方向安全（覆盖判据更保守）」 | `docs/adr/0323-atlas-grid-sheeting.md` D3、`grid_sheeting.py` `_SAMPLE_TS` 注释 |
| C-P2-2 空 sheets 裸 ValueError | `union_covers_request` 空 sheets → False（fail-closed） | `test_union_covers_request_empty_sheets_fail_closed` |
| C-P2-3 指南「提交期即拒」失实 | 指南改为按入口时序如实描述（REST dry-run 即拒；agent 工具 worker 规划期 typed 失败） | `docs/user-guide/atlas-grid-sheeting.md` 上限与拒绝节 |
| C-P2-4 lib 守卫不对称 | `plan_publication_pages` 补对称 typed 拒绝 `grid_sheeting_requires_request`（全调用方枚举：仅 planner 传 sheets） | `test_grid_sheets_without_request_block_typed_rejected` |
| 微瑕 ×2 | 指南补 `include_index` 前提；页尺寸 `>10` 开区间 | 同文件 |

## 基线失败对照（回归诚实面）

`tests/cartography` 全量：4420 passed / **8 failed 全部在干净 master（`d73b0d47d`，
worktree `../wt-baseline-check`）同口径复现**——`test_carto_ir_corpus_v1
[scale_portrayal_cases]`、`test_catalog_docs_fresh`、`test_component_variants_v3`
、`test_component_variants_v4` ×2、`test_label_authoring_model`、
`test_memory_governance` ×2 → **零新增失败**。
`tests/test_tool_meta_contract.py` 2 失败同经基线复现（`extension_example_names_exist`
/`extension_routes_distribution_before_status_pull`），非本目标引入。
