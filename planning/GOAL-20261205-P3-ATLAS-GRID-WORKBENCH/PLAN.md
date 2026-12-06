# PLAN — GOAL-20261205-P3 图集网格分幅工作台

方向：把 12-04 落地的网格分幅（ADR-0323，仅 Agent 工具可达）推进到 **REST + UI 可达**。
唯一后端改动文件：`app/api/routes/atlas_jobs.py`（`app/services/atlas_batch/**` 只读）。

## WP1 REST（atlas_jobs.py 单文件）

1. `_ALLOWED_POLICY_KEYS` 增加 `grid_sheeting`（snake_case，与 AtlasPolicy 字段名、
   agent 工具参数名一致；camelCase `gridSheeting` 不放行——保持单一词表）。
2. `_policy_from_request`：`raw["grid_sheeting"]` 经 `GridSheetingRequest.model_validate`
   typed 校验——非 dict / 未知键 / 值域越界 / 边距吃光幅面 → 400
   `grid_sheeting_invalid`（沿 P2 ADR-0323 码表语义：请求块形状非法）；合法则
   `model_dump()` 归一化（缺省填充 margin_mm=10 / overlap_ratio=0.05）进 policy dict。
   `grid_crosses_antimeridian` / `grid_polar_unsupported` / `grid_extent_invalid` /
   `grid_too_many_sheets`（message 含建议比例尺）由 dry-run 的 planner 路径自然
   typed 400（路由既有 `MapSpecSchemaError → 400` 透传，`:173` 不改）。
3. 响应加性：`AtlasSubmitResponse.grid_summary: Optional[Dict] = None`；grid 在场且
   dry-run 通过后，路由用同一 `GridSheetingRequest` 再跑一次 `plan_grid_sheets`
   （纯函数 <1ms、确定性）取 rows/cols/sheet_count/projection/scale 回显。不改既有字段。
4. 守卫不动：`verify_session_owner`（401/404 语义）、无新端点、预览不走新路由
   （前端预览为本地纯计算镜像，见 WP2-D2）。
5. 测试 ≥4：放行成功（grid_summary 回显 + 提交体含 grid_sheeting）、未知键 400、
   `grid_crosses_antimeridian` 400（原因码）、`grid_too_many_sheets` 400（message 含
   建议比例尺）、`grid_sheeting_invalid` 400（形状非法）、非本人项目按既有守卫拒绝。

## WP2 前端工作台（零新依赖）

1. `frontend/lib/api/atlas-jobs.ts` 加性：`AtlasGridSheetingRequest`（camelCase
   `bboxWgs84` 等与现有请求风格一致——提交时映射回 snake_case）、`grid_summary`
   响应类型、`GridPlanSummary`。
2. 新目录 `frontend/components/atlas/`：
   - `grid-sheeting-form.tsx`：bbox（手填 W/S/E/N + 「取当前视图」）、目标比例尺
     （常用枚举 + 自定义）、页面尺寸（A4/A3 landscape 枚举 → mm）、边距 mm、
     重叠率 %；实时本地预览 rows/cols/图幅数（纯 TS 镜像 `_grid_shape` 口径，
     不发请求——DECISIONS D2）；越界/跨 180°/极区 → 原因码文案；叠加开关
     `<button aria-pressed>`；提交按钮 → `submitAtlasJob` 带 `grid_sheeting`。
   - `grid-sheets-result.tsx`：`grid_summary` + plan.first/last_page_id 展示图幅
     列表（本地由 rows/cols 重建 id：行字母+两位列号，与后端 `_sheet_id` 同规则）、
     页码、四向邻接；错误原因码展示；链接任务中心。
   - `grid-preview-layer.ts`：GeoJSON FeatureCollection 构造（本地预览计划 →
     图幅矩形线要素 + 图幅 id 属性）；地图叠加复用既有 map-kit 图层入口（按
     前端审计结论接入），带图层 id 与卸载清理。
3. 接入点：`map-studio-tab.tsx` 的 atlas 区块内加「网格分幅」子表单（组件化，
   map-studio-tab 只加挂载点与最小接线，遵守「不改既有图集提交路径行为」——
   既有 `handleAtlasBatchSubmit` 原样保留，网格走独立提交函数）。
4. a11y：label + `aria-describedby` 错误提示、`aria-pressed` 叠加开关、全键盘可达。
5. i18n：`frontend/messages/{zh-CN,en-US}/atlasGrid.json` 新命名空间（同键集），
   `frontend/lib/i18n/messages.ts` 注册 1 行；全部可见文案走 `t()`。

## WP3 旅程与文档

1. vitest ≥6：`frontend/components/atlas/grid-sheeting-form.test.tsx`（表单校验、
   预览行列计算、原因码展示、提交成功、叠加开关、键盘可达）+
   `grid-sheets-result.test.tsx`（结果面板渲染）。mock `submitAtlasJob` / map action。
2. Playwright `frontend/e2e/journeys/j63-atlas-grid.journey.ts`：打开图集面板 →
   填表 → 预览 → 提交 → 结果面板 ≥4 图幅；`e2e/helpers/registry.ts` 末尾 1 行注册。
3. `docs/adr/0327-atlas-grid-workbench.md`（Status: 已实现）：REST 放行决策、
   预览口径（本地镜像 vs 端点）、叠加层生命周期、边界（不做拖拽分幅/走廊分幅/
   不改算法）。
4. `docs/user-guide/atlas-grid-sheeting.md` 补「网格分幅工作台」小节。

## 轮次预算（15 轮上限）

R1-WP1 后端+测试 → R2-WP2 API 类型+i18n → R3-R4 表单+叠加+结果面板 →
R5 vitest → R6 Playwright → R7 文档 → R8-R9 终验两遍 → R10 review+PR。
每轮：单一改动 → 亲自验证 → LEDGER 记账。
