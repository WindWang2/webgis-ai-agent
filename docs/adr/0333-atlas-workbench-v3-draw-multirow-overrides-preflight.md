# ADR-0333：图集出版工作台 v3——拖拽绘制分幅范围、走廊多排带、frame 级标注覆写、出版预检与索引图增强

**Date:** 2026-12-08
**Status:** 已实现
**Branch:** `zcode/p3-atlas-workbench-v3-nightly-real-20261207-4a73b678`
**Baselines:** ADR-0327（atlas_batch）· ADR-0330（出版工作台 + 索引图）· origin/master `4a73b6787`

## Context

ADR-0330 交付的网格/走廊分幅与索引图留下五个能力缺口：① 范围只能手填
bbox 四值——不规则研究区（流域、行政区边缘）只能整框出图浪费页数；
② 走廊宽于单幅横向幅面时直接拒（`corridor_width_exceeds_page`）——宽河
道/廊道带只能人为改小比例尺；③ 图幅标注（标题/副题/注记）全局统一，无法
对个别 key 图幅（如核心区幅）做 frame 级改写；④ 提交前无预检——字体缺失、
页数超预算、索引请求非法都要到 job 执行中期才以 typed error 失败；⑤ 索引
图只有示意图，缺图例/比例尺/指北针/图幅清单，独立成页后不满足单页产品
的最低整饰要求。同时 nightly real 车道 j1/g48 因超时误报需要两态口径收口。

## Decision

1. **拖拽绘制分幅范围（WP1）**：`GridSheetingRequest.polygon_wgs84`
   （可选，≤200 顶点）。契约：**多边形凸包络 == 请求 bbox**（1e-9° 容差）
   ——前端绘制后以包络回填 bbox 四值，保证网格骨架与无 polygon 时逐字节
   一致。裁剪在**投影平面**判定（格是投影矩形）：格心在多边形内 → 保留；
   跨界格按裁剪后面积比 ≥0.3 保留（`_CLIP_KEEP_RATIO`），否则剔除。
   披露 `grid_cells_clipped`；拒绝码 `grid_polygon_invalid`（自交/顶点越界）
   / `grid_polygon_too_small`（裁剪后 0 格）。邻接按**保留格集合**诚实重算
   （剔除格不再出现在四向邻居）；页数预算按裁剪后计数；覆盖率按
   `unary_union(保留格) ∩ polygon ≥ 0.999` 判定。确定性红线：判定在
   shapely 2.x（GEOS 同构建）投影坐标下进行，序列化输出**不携带**
   GEOS 派生浮点（坐标仍走 `_rz` 规整路径），同机同 PROJ 逐字节复现。
2. **走廊多排带（WP2）**：横向幅面 < 走廊宽时不再拒，自动排成
   `ceil(宽/幅面)` 排带：id 改为 `S-<排>-<序>`（`S-1-001…`），**单排保持
   `S-001` 旧形态逐字节不变**。各排共享同一套里程锚（沿程切分一次），
   横向偏移 `off_v = ((n_rows+1)/2 - row_1b) × across_m`（第 1 排在 +v 侧），
   排间**同里程邻接**（`n`/`s` 指向同里程邻排图幅）；页脚整饰附
   `排 r/n` 标注。投影收敛导致包络 y 向重叠 ≈2·hl·|uy|（轴线倾斜）属正常
   ——排间邻接在 (u,v) 里程系断言，不按 bbox 判断。覆盖率按
   ±((n_rows-1)/2×across) 横向采样带判定；总排数×列数超预算 →
   `corridor_too_many_sheets`（附建议比例尺），`corridor_width_exceeds_page`
   退役。
3. **frame 级标注覆写（WP3）**：计划级 `AtlasPolicy.label_overrides =
   {sheet_id: {title?, subtitle?, note?}}`（≤20 条；键 2–16 字符；值域
   title ≤200 / subtitle ≤160 / note ≤400，REST 与 planner 双侧校验）。
   **边界裁定：覆写不参与 binding_digest**——digest 绑定的是分幅几何与
   页序，标注是出版整饰层；覆写增删不改变幂等键，同几何不同标注复用
   同一 job 是特性（改标注不必重算渲染管线），执行期在 compile 阶段以
   `model_copy` 注入。空标题在**规范化前**判拒（先查空再跳过 norm，
   不让空白串静默消失）。QA 第 7 门 `label_overrides_consistent`：
   引用 sheet 必须存在（含编辑后计划）、title 非空、**禁用格不可覆写**
   （不出成员页却改标注 = 幽灵引用）。页编译注入：subtitle 插在页码行前、
   note 落右下角。
4. **出版预检（WP4）**：新服务 `atlas_batch.preflight.run_preflight(spec,
   document)`，六项结构化 check（`ok`/`failed`/`not_applicable` 闭合三态
   + detail）：`fonts_available`（CJK 探针，复用 publication_export 的
   `_probe_cjk_font`）、`page_budget_ok`（规划失败本身落 detail，不让
   预检 500）、`dem_available`（无晕渲层 → not_applicable）、
   `index_page_request_valid`（成员 <3 → ok + 披露，**保持既有
   skip-and-disclose 语义**不翻转）、`sheeting_mutual_exclusion`、
   `sheet_count_within_cap`。REST `POST /api/v1/atlas/jobs/preflight`
   **恒 200**（业务失败在 checks 里，不走 HTTP 错误通道——前端面板渲染
   结构化结果而非异常文案）。QA 第 8 门 `preflight_passed`：executor 在
   render 前跑预检，`ok=false` → typed error `atlas_preflight_failed`。
   **前端 fail-open**：预检是显式按钮（不自动跑），只有**显式运行的阻断
   结果**才禁用提交；未运行不拦——预检是提示性关卡，不是提交前置条件。
5. **索引图增强（WP5）**：三格式（PNG/SVG/PDF）统一注入整饰：压缩地图
   区（0.40 版面高）+ 指北针 + 图例（示意色样 + 图幅矩形说明）+ 20 mm
   比例尺（按索引比例尺换算）+ 两栏图幅清单（id · 页码 · 范围）。渲染器
   `embellish=False` 路径**逐字节保留**（册内索引页不受影响），增强仅在
   独立导出路径启用；`mode`/`scale` 从计划快照透传。
6. **nightly real 旅程两态口径（WP6）**：j1 上传就绪 / g48 COG job 超时
   按 mock/real 显式分档常量（real 档放宽并附环境依据注释，非重试掩盖）；
   无 docker 环境的 real 项按逐条目取证 + mock 同路径lane 覆盖（任务书
   明示授权的 fallback），证据与裁定记 BASELINE.md。

## Consequences

- 工作台 v3 面积利用：不规则范围不再为界外出页；宽走廊不再强制改比例尺。
- 标注改写不触发重算（digest 边界），代价是 digest 无法区分「同几何不同
  标注」的意图差异——由 QA 第 7 门 + 提交 payload 携带覆写补偿。
- 预检六项是**提交时点快照**：job 执行期环境变化（字体被卸载等）仍会以
  typed error 失败——预检降低概率，不消除。
- 前端零新依赖：绘制用 `subscribeMapClick` 总线 + GeoJSON 草稿层；包络
  回填纯函数（`polygon-draft.ts`，4 vitest）。
- 边界（不做）：不做多边形编辑顶点级 undo；不做走廊排手动重排；覆写不
  支持 per-field 富文本；预检不做远端字体下载。

## 验证

- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q`
  178 passed（polygon +10 / 多排 +6 / 覆写 +5 / 预检 +6 / 索引 +3 分布）。
- QA 第 7/8 门正反向用例齐备（引用不存在 sheet / 禁用格覆写 / 预检阻断
  → typed error）。
- `pnpm run test:a11y` 四路由 critical/serious=0、color-contrast moderate=0
  （基线全 0 持平）；`/p/[code]` 深层扫描 4 tab。
- j66（绘制→预览→预检→覆写 payload）/ j67（走廊 2 排带）Playwright 通过；
  registry 恰 +2 行。
- `pnpm run lint` / `pnpm run typecheck` exit 0；`test:ci --maxWorkers=2`
  两轮；`build` 一轮；契约快照 additive（preflight 端点 + 覆写字段）。
