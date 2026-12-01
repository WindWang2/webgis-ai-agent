# DECISIONS — 架构裁决（D1–D14）

## D1 单一对比真相 = HUD store `ComparisonState`（加性扩展），不建平行世界状态
- `workbenchSlice.comparison` 继续是对比 UI 投影的唯一权威；以**加性可选字段**承载 pane 身份（`panes`）、同步维度（`syncBearing/syncPitch/syncTime`）、活动窗格（`activePane`）、场景版本（`sceneId/sceneVersion/sceneOrigin`）。
- 图层族仍只存于既有 `primaryLayerId/secondaryLayerId`（= 左/右 pane 的族过滤），binding 对象不重复携带 → 无双真相。
- 不写 MapSpec、不建第二持久 MapSpec；异步解析缓存（候选预览、checkpoint）走模块级有界缓存（ref-source-resolver 同模式），随会话失效。
- 备选「独立 module 级 scene store」被否：会与 `ComparisonState` 形成双真相。

## D2 PaneBinding v1：稳定 `view_id` + 判别联合来源 + 正交时相
```ts
{ schema:'map_comparison.pane_binding.v1', view_id, role:'baseline'|'comparee',
  source:
    | {kind:'current'}                                   // 当前 committed MapSpec（主图宿主）
    | {kind:'candidate', candidate_id}                   // scenario 候选（父会话授权内只读）
    | {kind:'history_anchor', anchor_id}                 // 既有命名视图锚点
    | {kind:'checkpoint', map_revision}                  // 历史版本（仅 checkpoint 可读时）
  time: {mode:'linked'} | {mode:'independent', frame_id} }
```
- 左右交换 = 交换 binding 与族 id（原子），`view_id` 随 binding 移动 → 身份不依赖视觉顺序。
- 旧 layer-only 对比：`panes` 缺席即旧语义，零迁移、零强制。
- 时相正交于来源：`independent.frame_id` 必须存在于**该 pane 解析后的 spec** 的 `temporal.frames`，否则 pane `unavailable(frame_unavailable)`（不以最近帧冒充）。

## D3 主图恒为左窗格宿主；左窗格为非当前来源时由 ComparisonView 自带左覆盖宿主
- 左=`current`：主图零改动（现有路径，零回归）。
- 左=`candidate/history_anchor/checkpoint`：ComparisonView 在左半幅挂一个覆盖视窗（与主图同一 Map 组件范本），主图在其下方休眠；活跃对比窗格恒为 2。此时帧网格本就被预算挡住（对比占用 2），不新增活帧。
- 备选「map-panel 主图 spec 覆写」被否：主图 chrome/选择/交互层均以 committed spec + HUD 为据，覆写会造成渲染与交互面不一致。

## D4 Pane 宿主复用 `FrameViewport`（加性可选 props），不写第二渲染器
- 获得：实例登记预算、WebGL context lost 代际重建、挂载事实上报（resolved revision / error code）、idle 快照捕获（导出真实字节）。
- 新增 props 均可选且默认等价旧行为（`instanceKind`、`onMapClick`、`onMove`、`interactiveLayerIds`、`registryKey`）。

## D5 相机同步：按维度纯函数 + 单一回声门 + 代际守卫
- `resolveSyncPairByDims(source,target,{pan,zoom,bearing,pitch})`（`comparison-sync.ts` 加性；pan/zoom 子集与旧 `resolveSyncPair` 同值）。
- 控制器同构 `FrameCameraHub`：写入期间一切 move 视为回声；端点带代际（context loss/重挂后旧事件丢弃）；关闭/换绑定即解绑。维度独立可锁，UI 显示已锁/未同步/不兼容。

## D6 时相：默认 `linked`，独立时相零 MapSpec 写入
- 右窗格默认跟随主图有效帧（live 帧 > spec cursor）→ 修复 parity 缺陷。
- committed `temporal.compare.frame_id_b` 启用时，右窗格默认 `independent(frame_id_b)`（复用既有「两期对照」权威意图，不重算分级）。
- 独立时相是**审阅用临时显示覆写**：不进 MapSpec、不发 mutation；正式改时间仍走 `SetTemporalViewIntent`/CAS。

## D7 候选审阅 = 父会话授权内的最小只读投影
- `GET /chat/sessions/{sid}/map-comparison/candidates/{cid}/preview`：仅按 `candidate_id` 在**本会话**注册表查归属；分支会话 id 由注册表派生并二次核对 `branch_session_id(parent, branch_id)`；不接受任何 `branch_session_id`/session_id 入参。
- 返回分支当前 MapSpec（有界：> 上限 typed `preview_too_large`）+ 状态/stale/影响分级（复用 `scenario_harness.staleness/compare`）+ `compare_digest`。零突变（GET，不触 `apply_gis_mutation`，不写父会话）。
- 受约束 ref 解析：`…/candidates/{cid}/refs/{ref_id}` 仅当 ref 被该候选**当前**分支 spec 的源引用时，从分支会话 store 读取（同 `/layers/data` 序列化/预算纪律）。
- 状态披露：`stale/recompute_required/adopt_blocked/unresolvable` 实时可见；审阅不触发 adopt；基准快照不可读 → pane `unavailable`，不以当前主图冒充旧基准。

## D8 服务端场景记录是「已验证绑定」权威；渲染观测由前端上报
- UI 变更本地先生效（保持旧路径即时性），有会话时经同一服务同步（去抖）；服务端逐来源再验证并给 `scene_id/version`。
- Agent 工具读的是服务端记录（已验证 + 版本）；pane 寻址的写操作必须带 `expected_version`，不符 → typed `comparison_scene_changed`（附当前左右布局），绝不按过时左右名写入。
- 前端在 reconcile 落定后上报 `{view_id, applied_fingerprint, applied_frame, seq}` 渲染观测；「指令已解析 ≠ 已提交 ≠ 已渲染」三态诚实。

## D9 选择：同一 selection-store 权威 + 有界 pane 归属观察
- 窗格点选 → `publishSelection('select', …)`（同主图权威，chart/table 联动不变）+ 场景内 `selection:{view_id, layer_id, selection_revision}` 归属；悬停为临时展示，不入 ledger。
- 异源联动仅在存在可验证对应关系时进行（同 `ref`+`content_revision` 的同 id 字段）；否则显示「不存在已验证对应关系」。不扩 `SelectionContext` 形状、不改 IR 词表。

## D10 可比性：确定性证据 + 封闭四态词表
- `comparable / visual_only / not_comparable / unknown`（对齐既有用法：`AggregationSemantics.scope="visual_only"`、batch `not_comparable`、scenario `incomparable_reason`、SitFact `unknown`）。
- 证据项：空间范围（pane 视口 bbox 关系）、数据版本（ref→content_revision）、时相窗（frame id/start/end/tz/representation）、分级（色带表达式 digest）、单位（既有 field contract / descriptor 事实）、候选 staleness。
- 未知证据 → 至多 `visual_only` 且如实列 `unknown` 项；不静默重投影/重采样/归一化；失败不填 0；不可比不排名。

## D11 指标复用既有数据面，不造计算器
- 指标 = 对两 pane 各自时相窗、**同一**视口 bbox 调用既有要素计数/聚合通道；差值方向明确（right − left）；任一侧缺数 → `null` + reason，绝不为 0。
- 空间差异图不在本线造算法：返回既有可用的差异类工具指引（由 registry 能力发现），不新增科学权威。

## D12 导出诚实性
- side-by-side 按真实几何合成（两半幅各取其画布），swipe 维持旧几何；均附 pane 标题/来源/时相/可比性披露。
- 任一 pane 来源为未采纳候选或历史 checkpoint（审阅用途）→ 该 pane 不进导出件并 typed 披露；主图亦为审阅来源时拒绝导出对比合成。绝不借导出泄露候选。
- 正式对比产品：合法（非审阅）绑定可提升为既有 2 帧画幅产品，经 ADR-0299 逐帧验证与既有出版/交付链。

## D13 命名比较现场 = 有界注册表（refs-only），不是第二视图史
- map_state 分键 `_map_comparison_scenes`（≤8 条、持会话锁写）；只存 label + 布局 + pane bindings + 同步配置 + 数据版本 pin。恢复时逐项重验（锚点/候选/帧/版本），失效项逐一说明，不自动重查/付费。

## D14 Agent 工具面（4 工具，经现有 ToolRegistry / 同一服务函数）
- `webgis_comparison_inspect`（只读：活动场景、命名现场、指代解析）、`webgis_comparison_open`、`webgis_comparison_configure`（bind/swap/sync/time/activePane/save/restore）、`webgis_comparison_close`。
- 写操作返回 `command: "set_comparison"`（经 `app/contracts/map_commands.py` 登记 → dispatcher 转发 → 前端 `comparisonCommands.ts` 执行）；只读工具零写入；deferred 超集注册，不进 `NATIVE_TOOL_NAMES`。
