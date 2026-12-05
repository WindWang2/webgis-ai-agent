# ADR-0321: 情境化多地图对比与跨视图联动 Harness

日期：2026-12-02 · 状态：已实现（GOAL-20261201-06）

## 背景

既有 `ComparisonView` 已提供 swipe / side-by-side、同 committed MapSpec 的层族
过滤、pan/zoom 双向同步、副图图例与 swipe 导出合成。但它没有稳定窗格身份、
独立时相/候选/历史来源、pane-aware 选择归属、科学可比性证据、Agent 对比工具，
且副图未注入主图同款时间过滤；side-by-side 导出按 swipe 几何合成，存在错位。

## 决策

### D1 单一真相：ComparisonState + 既有领域权威

- 对比 UI 投影仍只有 `workbenchSlice.comparison`；加性可选字段承载 panes、
  五维同步、活动窗格、场景版本。旧 layer-only 比较零迁移。
- 数据/候选/历史/MapSpec/选择/工具注册仍分别由既有权威管理；本线不建第二
  MapSpec、渲染器、候选 runtime、视图史或工具注册表。

### D2 PaneBinding v1：稳定身份 + 判别来源 + 正交时相

`view_id`（`pv-<8hex>`）是窗格身份，不随左右交换改变。来源限定为
`current / candidate / history_anchor / checkpoint`；时相限定 `linked / independent`。
只存引用与小型配置，客户端不能夹带 MapSpec、geometry、分支会话 id 或任意 URL。

### D3 双窗格宿主与生命周期

主图恒为左窗格当前来源宿主；右窗格复用同一 MapLibre + `MapSpecRuntime` 通道。
活跃对比窗格硬上限 2，副图计入既有 `mapInstanceRegistry` 预算。关闭只释放
runtime/listener/canvas 引用，不删除数据或候选。

### D4 相机同步：五维纯函数 + 回声门

`resolveSyncPairByDims` 推广既有 `resolveSyncPair`，pan/zoom/bearing/pitch 独立；
旧函数等价性由取值网格锁定。时间联动是独立维度。写入期间 move 视为回声，
重挂/关闭/会话切换解绑，不以中心相同冒充地理覆盖一致。

### D5 时相与历史字节诚实性

- linked 跟随主图有效帧（live > committed cursor），修复副图全时段 parity 缺陷。
- independent 帧必须存在于该来源 spec 的帧序列，否则 `frame_unavailable`。
- 历史锚点复用既有 `ViewAnchor` 数据版本 pin；历史 MapSpec 仅从有界 undo-point
  指向的真实 checkpoint 读取。不可读时 typed unavailable，绝不拿当前 spec 替代。

### D6 候选只读审阅投影

候选预览在父会话授权内按 `candidate_id` 查注册表，分支会话 id 由注册表派生并
核对；GET 零突变，不触发 adopt/stale 写回。受约束 ref 仅允许被候选当前分支
spec 引用的数据，分支自有 ref 优先。预览恒 `publishable=False/export_allowed=False`。

### D7 场景同步与命名现场

服务端 `_map_comparison_scene` 保存 refs-only 活动场景，`_map_comparison_scenes`
保存 ≤8 个命名现场；持会话锁写、16KB/条上限、CAS 版本。恢复逐项重验来源、帧、
族、MapSpec revision 与数据 pin；失效拒绝并返回 per-pane verification。

### D8 选择与科学可比性

- 选择真相仍是 `selection-store`（≤50 ids / predicate / handle）；pane 归属只存
  `view_id + selection_revision + ref@revision`，不复制 id 集。异源同 id 不联动。
- 可比性封闭四态 `comparable / visual_only / not_comparable / unknown`；确定性
  消费范围、时相、数据版本、分级、单位、分母、候选 staleness。失败/缺失不填 0，
  不静默重投影/重采样/归一化，不可比不排名。

### D9 Agent 与用户同链

`webgis_comparison_inspect/open/configure/close` 经现有 ToolRegistry 调同一服务；
写操作返回 `set_comparison` 命令，由现有 dispatcher/SSE/map-command 通道执行。
GISSituation 增加 `analysis.comparison` 加性事实。「左/右/基准/之前的对比」必须
解析到 view_id/场景版本；CAS 拒绝过时指令。工具返回 ≠ 地图已渲染。

### D10 导出诚实性

- side-by-side 从主图原始半宽画布重绘左半幅、副图重绘右半幅；swipe 保持旧几何。
- 导出附 pane 标题/来源/时相/revision/fingerprint 披露。
- 未采纳候选/历史审阅来源不进入正式导出，typed
  `comparison_review_only_not_exported`；SVG 不含副图时显式披露。

## 后果

- 用户与 Agent 在相同 view_id、真实 ref/revision、CAS 场景版本上协作。
- 候选审阅不会写父 MapSpec、不会 adopt、不会借导出泄露。
- 旧客户端/旧比较保持兼容；新增字段/路由/工具均加性。
- 正式多画幅产品仍走既有 frame product / PublicationIR / 交付链，本线不重做排版。

## 证据

- `tests/unit/map_comparison/`：场景/CAS/历史/候选/可比性/工具投影。
- `tests/unit/test_map_comparison_routes.py`、`test_map_comparison_scene_routes.py`。
- 前端 `lib/map-comparison/*.test.ts`、`comparison-view.*.test.tsx`、
  `comparisonCommands.test.ts`、`comparison-export-registry.test.ts`。
- 独立手算 oracle：可比性/指标缺失与不同分母/单位/时间/范围拒绝。
- 真实 Pi stub 旅程与 Playwright 浏览器/压力旅程见 planning `TESTS.md`。
