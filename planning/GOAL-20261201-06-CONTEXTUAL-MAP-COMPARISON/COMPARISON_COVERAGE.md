# COMPARISON_COVERAGE — 现有对比体系审计（WP01）

状态：`已有` ｜ `部分` ｜ `不支持` ｜ `缺失`。file:symbol 均为 BASE `bdda4a03c` 实读。

## 1. 入口与状态真相

| 能力 | 状态 | file:symbol | 实际入口 | 备注 |
|---|---|---|---|---|
| 进入对比（层族 A vs B） | 已有 | `frontend/components/sidebar/layers-tab.tsx: ComparePicker` | 图层面板行内 select | `enterComparison({primaryLayerId, secondaryLayerId})`，origin=user 发 `comparison_mode_changed` |
| spec 驱动进入 | 已有 | `map-panel.tsx:1921-1939`、`lib/mapspec/scenario-mode.ts` | MapSpec `scenario_mode`（split_view/swipe_compare） | origin=spec，不发交互事件 |
| 对比状态 | 已有 | `lib/store/slices/workbenchSlice.ts: ComparisonState / enterComparison / updateComparison / exitComparison` | — | 仅 `active/kind/primaryLayerId/secondaryLayerId/syncPan/syncZoom/position`；不写 MapSpec、不持久化 |
| 模式切换 / 退出 / Escape | 已有 | `comparison-view.tsx`（控制条 + `registerEscapeHandler(10,…)`） | 控制条、Esc | — |
| 会话切换清理 | 部分 | `session-cursor.resetLiveState` 未涉及 comparison | — | 对比态跨会话残留（本线在场景 store 复位中补） |

## 2. 双图渲染

| 能力 | 状态 | file:symbol | 备注 |
|---|---|---|---|
| 副图 MapLibre 实例 | 已有 | `comparison-view.tsx: <Map id="comparison-secondary">` | 与主图同 `mapStyle/transformRequest` |
| 副图业务图层 | 已有 | `comparison-view.tsx: filteredSpec`（`composeLiveMapSpec` → `injectResolvedRefSources` → 族过滤 + 源裁剪） | **同一份 committed MapSpec**；无独立数据版本/时相/候选来源 |
| 主图收缩半幅（side-by-side） | 已有 | `map-panel.tsx:2016`（`comparisonSideBySide` → `right-1/2`） | 主图视口真实半宽 |
| swipe 裁剪 | 已有 | clip-path inset（命中测试同裁剪） | 分割把手 role=slider + 方向键 |
| 图例 | 已有 | `LegendStack`（副族 HUD 行） | 候选/历史独有层无 HUD 行则无图例 |
| 署名 | 已有 | `comparison-attribution` | 按当前底图 provider |
| 3D/terrain、图例过滤、选择过滤 parity | 已有 | `filteredSpec` 透传 `is3D/activeFilters/selectionFilters` | — |
| **时间过滤 parity** | **缺失（缺陷）** | 主图 `map-panel.tsx:961` 调 `applyTemporalToSpec`；副图不调 | 主图显示某帧时副图显示全时段 → 红测钉住 |
| WebGL 丢失恢复 | 不支持 | 副图无 `webglcontextlost` 处理（`FrameViewport` 有 A16） | 本线以 FrameViewport 复用承接 |
| 副图点选/悬停 | 不支持 | 副图 `<Map>` 无 `onClick/onMouseMove` | 右窗格仅可看 |
| 挂载/渲染事实上报 | 不支持 | 无 resolved revision / error code | 本线经 FrameViewport `onMountedFact` 承接 |

## 3. 相机同步

| 能力 | 状态 | file:symbol | 备注 |
|---|---|---|---|
| 双向 move 同步 + 回声门 | 已有 | `comparison-view.tsx: syncSecondaryToPrimary / onPrimaryMove`；`isSyncingRef` | — |
| pan/zoom 独立开关 | 已有 | `ComparisonState.syncPan/syncZoom`；`resolveSyncPair` | UI 无开关入口（仅状态存在） |
| bearing/pitch 独立维度 | 不支持 | `resolveSyncPair` 在 `syncPan` 分支内一并同步 | — |
| 时间维度联动 | 不支持 | — | — |
| 地理范围（extent）同步 / 面板宽高差异披露 | 不支持 | 仅同步 center+zoom | 左右等宽时等价；swipe/resize 后无披露 |
| 代际/迟到守卫 | 部分 | 仅 `isSyncing` 布尔 | 重开/换绑定后旧监听依赖 effect 清理 |

## 4. 数据来源

| 来源 | 状态 | 说明 |
|---|---|---|
| 当前 committed 图层族 | 已有 | 默认路径 |
| 时相（帧） | 缺失 | 纯函数已具备（`applyTemporalToSpec` 第三参） |
| 数据版本 ref | 缺失 | 锚点有 `data_revisions` pin（`view_history.collect_data_revisions`） |
| 历史视图锚点 | 缺失（作为 pane 来源） | 锚点=相机+map_revision+数据版本；历史字节仅 checkpoint 可读 |
| scenario 候选 | 缺失 | 无预览接口；`scenario-panel.tsx` 仅消费 receipts/差异行 |
| 其他项目图层 | 不支持（本线不做） | 需跨项目授权模型 |

## 5. 导出

| 能力 | 状态 | file:symbol | 备注 |
|---|---|---|---|
| 副图画布注册 | 已有 | `lib/map/comparison-export-registry.ts`（module 级单活跃） | 注释「仅 swipe；side-by-side 已诚实下线」与实现不符 |
| swipe 合成 | 已有 | `lib/map-kit/exporter.ts: composeComparisonOnExportCanvas` | 按 `position` 裁剪副图画布 + 分界线；诊断 `comparison_export_composed` |
| side-by-side 合成 | 部分（疑缺陷） | 同上，不分 `kind` | 主图已收缩为半幅却被当作全幅源 → 几何错位仍报 composed；以测试裁决 |
| SVG | 已有（诚实披露） | `comparison_second_view_not_exported` | — |
| 标题/图例/来源/时间/可比性披露 | 缺失 | — | — |
| 候选视图导出阻断 | 缺失 | 副图画布无来源身份 | 候选在右窗格时导出会把候选渲染带出（ADR-0303 边界） |
| 多画幅产品 / 逐帧验证 | 已有（未接线） | `frame-grid.tsx`、ADR-0299 | 可作为正式对比产品通道 |

## 6. Agent 面

| 能力 | 状态 | 说明 |
|---|---|---|
| Agent 进入对比 | 部分 | 仅 MapSpec `scenario_mode` 字段 |
| 对比情境投影 | 缺失 | GISSituation 无 comparison 事实 |
| 左/右/基准指代解析 | 缺失 | — |
| 对比配置命令 | 缺失 | 命令清单无 comparison 命令 |

## 7. 复现场景（WP01 四场景）

| 场景 | 结论 |
|---|---|
| 同图层族对比 | 已有完整（`comparison-view.test.tsx`「committed spec 的 A/B 两族 → 副图只挂 B 族层与 B 源」）。 |
| 不同时间数据 | **缺失**：副图无帧过滤；无独立时相窗格。 |
| 候选差异 | **缺失**：地图上不可见候选；只有 receipts。 |
| 导出前后的视图状态 | swipe 已有；side-by-side 待测试裁决；导出后 `comparison` 状态不变（registry 只读）。 |
