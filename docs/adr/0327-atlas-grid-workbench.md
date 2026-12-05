# ADR-0327：图集网格分幅工作台——REST 白名单放行 + 前端表单 / 网格预览 / 提交 / 结果面板

日期：2026-12-05 · 状态：已实现 · 关联：ADR-0323（网格分幅纯函数，本决策
只做入口放行不改算法）、GOAL-20261205-P3、ADR-0317（索引页口径，只读引用）

## 背景与问题

ADR-0323 落地的网格分幅（`atlas_batch.grid_sheeting` 纯函数 + 批次页装配 +
QA 门 6）只有 Agent 工具 `export_atlas` 一个入口：REST `_ALLOWED_POLICY_KEYS`
封闭白名单不含 `grid_sheeting`（传 grid 键 = typed 400 诚实拒绝），前端无
任何 UI。系列图幅产品的日常使用者（非 Agent 用户）无法按比例尺分幅出图。

## Decision

### D1 REST 放行 = 白名单加一键 + 归一化校验，拒绝面单一位移到规划期

`_ALLOWED_POLICY_KEYS` 增加 `grid_sheeting`（**snake_case**，与
`AtlasPolicy` 字段名、agent 工具参数名一致——单一词表，不引入 camelCase
别名）。请求块在路由层经 `GridSheetingRequest.model_validate` typed 校验：
形状非法（非对象 / 未知键 / 值域越界 / 边距吃光幅面）→ 400
`grid_sheeting_invalid`（沿 ADR-0323 码表）；合法则 `model_dump()` 归一化
（缺省填充 margin_mm=10 / overlap_ratio=0.05）进 AtlasPolicy。**几何不可
分幅**（`grid_crosses_antimeridian` / `grid_polar_unsupported` /
`grid_extent_invalid` / `grid_too_many_sheets` 附建议比例尺）不在此层判定
——由 dry-run 规划（planner 内 `plan_grid_sheets`）沿既有
`MapSpecSchemaError → 400` 透传，REST 与 agent 工具消费同一拒绝面（单一
词表，不发明第二套）。属主守卫（401/404）与幂等语义零变化。

### D2 提交响应加性回显 `grid_summary`；预览走专用只读端点

- 提交响应增 `grid_summary`（rows / cols / sheet_count / projection /
  scale）：dry-run 成功后用同一 `GridSheetingRequest` 重放一次纯函数取摘要
  （确定性、<1ms；拒绝码不可达——同参请求已在 dry-run typed 400）。非网格
  提交恒 None，既有响应形状零变化（契约快照加性刷新）。
- 新增只读端点 `POST /api/v1/atlas/jobs/preview-grid`（atlas_jobs.py 内，
  无新文件）：请求 = grid 请求块，响应 = rows/cols/sheet_count/projection/
  scale/coverage_ok/disclosures + 逐幅 `{sheet_id, row, col, scale,
  bounds_wgs84, neighbors}`。选端点而非前端 TS 镜像的原因：**投影数学
  （UTM/aea）不可在浏览器零依赖复刻**——镜像近似会在行列数临界与叠加几何
  上发散；端点是同一纯函数（毫秒级、无 IO），预览与提交天然同词表同几何。
  预览无会话数据访问 → 无属主面（不挂 `verify_session_owner`，与提交面
  守卫分离）；预算帽固定 `MAX_ATLAS_PAGES`（表单级提前拒绝，提交面再按
  `min(pageBudget, 20)` 复判）。
- **不做**「在既有预览路由上加性返回」：现有预览/校验路由均无 atlas 语义，
  跨域注入污染契约面；专用端点登记契约（字段快照 + OpenAPI 加性刷新）。

### D3 前端 = 独立工作台组件，叠加走既有 `add_layer` 命令通道

- 新目录 `frontend/components/atlas/`：`grid-sheeting-form.tsx`（表单 +
  防抖预览 + 叠加开关 + 提交）、`grid-sheets-result.tsx`（图幅列表）、
  `grid-preview-layer.ts`（GeoJSON 构造 + 命令载荷）、`grid-sheet-model.ts`
  （纯规则镜像）。挂载点 = 地图工作台制图排版 tab 的新 `StudioSection`
  （import + 2 行 JSX，既有图集批次表单与提交路径零改动）。
- **地图叠加**：`dispatchAction({command: 'add_layer', params: {layerId:
  'atlas-grid-preview', type: 'line', geojson, style}})` + 对称
  `remove_layer` 清理——复用 map-kit renderer 入口与 custom-overlay 台账
  （basemap 切换后重挂），sidebar→地图 单一既定通道，不直取 MapLibre 实例。
- **前端镜像边界**：`grid-sheet-model.ts` 只镜像**无投影依赖的纯规则**
  （图幅 id 行字母+列号、四向邻接行列封闭规则、页码偏移、bbox 即时校验
  的拒绝码判定），投影几何一律以后端预览 / `grid_summary` 回执为权威。
- 零新依赖（无 pnpm add；lucide-react / tailwind / 既有 transport）。

### D4 提交体口径（UI → REST）

`atlas: {driver: 'frames', grid_sheeting, includeCover: true, pageBudget:
20}`，`classification_scope: 'shared'`（网格 × local 互斥是后端语义，
UI 直接给合法组合），`target_dpi: 300`。driver 在网格在场时被
`_grid_sheet_pages` 取代，`frames` 为词表内中性缺省。

### D5 结果面板 = 图幅列表 + 任务中心链接，不伪造产物 URL

提交响应只有计划摘要（无产物 URL——渲染在 durable job 里异步完成）。面板
按 rows/cols 重建图幅（id/页码/邻接，D3 镜像），链接任务中心（逐页状态与
PDF/manifest 产物随完成进度可见）；失败按原因码展示（统一错误信封
`ApiError.body.data.code` → 静态映射文案，legacy `detail.code` 兜底，
`describeApiError` 再兜底）。

## 拒绝 / 披露码（REST/UI 侧新增映射，词表同 ADR-0323）

| 场景 | 码 | 面层 |
|---|---|---|
| 形状非法（路由/预览 typed 校验） | `grid_sheeting_invalid` | 400（提交/预览） |
| 几何不可分幅 | `grid_crosses_antimeridian` / `grid_polar_unsupported` / `grid_extent_invalid` / `grid_too_many_sheets`（附建议比例尺） | 400（dry-run/预览透传） |
| bbox 即时校验（前端镜像） | 同上三码（不发请求即提示） | UI |
| 无权威 MapSpec / 未认证 | `atlas_spec_missing` / `atlas_owner_required` | 404 / 401（既有） |

## 边界（不做）

- **不做交互式拖拽分幅编辑**（格网由参数确定性派生，ADR-0323 边界沿用）；
- **不做走廊分幅 / strip map**；不改 `app/services/atlas_batch/**`（算法与
  QA 门只读消费）；
- **不改既有图集批次提交路径**（vector-pdf + atlasBatch 表单原样）；
- REST 白名单**不放行** `includeIndex`（本波只放行 `grid_sheeting`；索引页
  经 REST 提交暂不可请求，列为后续候选并在 PR body 披露）；
- 不做提交后的轮询 UI（任务中心既有能力，不重造）。

## 机器锁定

- REST ≥4：`tests/unit/atlas_batch/test_atlas_jobs_grid.py`（放行成功 +
  grid_summary 回显 / 未知键与形状 400 / 跨 180° + 极区原因码 / 超预算附
  建议比例尺 / 非本人会话 404 / 零变化回归 / 预览端点成功形状与 typed 400）；
- 前端 ≥6：`frontend/components/atlas/grid-sheeting-form.test.tsx`（跨 180°
  即时文案 / 取当前视图 / 防抖预览与请求形状 / 预览原因码映射 / 叠加添加
  与清理 / 叠加键盘可达 / 提交成功渲染 / 提交原因码）+
  `grid-sheets-result.test.tsx`（页码偏移 / 邻接重建 / 无 grid 不渲染）；
- 旅程：`frontend/e2e/journeys/j63-atlas-grid.journey.ts`（registry 登记）；
- i18n：`frontend/messages/{zh-CN,en-US}/atlasGrid.json` 同键集
  （key-completeness 守门）。
