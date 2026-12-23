# ADR-0360：StoryMap 导览编辑器——章节与相机关键帧可视化编辑（属主专用、既有保存接口承载）

**Date:** 2026-12-22
**Status:** 已实现
**Branch:** `zcode/p3-storymap-tour-editor-20261222-5b4e8b45`
**Baselines:** ADR-0196（StoryMapSpec 契约）· ADR-0275 D6（会话资产保存）· ADR-0298（故事简报面板）· ADR-0357（导览规格读取接口与站点校验；「交互式导览编辑器留作后续」在本波兑现）· origin/master `5b4e8b45b`

## Context

StoryMap 受控导览的创作面此前只有 `storymap_author` 工具（对话式一次落成，
ADR-0357 WP5 补齐了读取接口），`/story` 页只有只读播放视图与故事简报面板。
章节顺序、标题/正文/时长、配图与替代文本、可见图层、相机关键帧（时刻、
中心、缩放、俯仰、方位、缓动）都没有人工编辑入口——想改一站的机位或
配图，只能重新走一遍工具编排，覆盖整个资产。

约束：编辑必须落在**既有**规格保存接口（POST /storymap/sessions/{id}/spec，
覆盖式、revision 单调 +1，ADR-0275 D6）上，不新增 mutating 端点；
匿名分享回放保持只读；只读播放器行为零变化；不新增前端依赖。

## Decision

### WP1 编辑范围（可编辑 / 只读字段清单）

- **可编辑**：章节顺序（上移/下移，按钮 + `Alt+↑/↓` 键盘两套入口）、增删
  （至少保留一章）；`StoryChapter` 的 title / narrative / duration_hint_s
  （≥0 或留空 = 模型估算）/ image（http(s) ≤2048）/ image_alt（≤512）/
  visible_layer_ids（当前地图图层列表多选，≤32）；`CameraKeyframe` 的 t
  （0–1）/ center（二元有限值）/ zoom（0–18）/ pitch（0–60）/ bearing
  （−180–180）/ easing（linear | ease_in_out）；「当前视角设为关键帧」
  从内嵌地图读相机写入选中帧（章无帧则新建 t=0 落点帧）；「跳到这一帧」
  经既有 `fly_to` 命令通道预览。
- **只读**：`linked_widgets` 的数据（级联只摘除失效 `chapter_id` 引用，
  widget 本体与数据保留）、`audio_narrative`、`metadata`（引擎字段）、
  章节的 arc_role（只读展示）/ source_stage_ids / highlight_refs /
  linked_widget_ids、关键帧的 scene；`schema_version` 原样透传；未知键
  （`extra="allow"`）经全量 JSON 草稿无损 round-trip；故事简报面板
  （ADR-0298）数据面零改动。

### WP2 草稿与保存

- 前端纯函数草稿模型（`tour-draft.ts`）：结构操作 / 级联 / 校验 /
  422 解析 / 回读比对 / 撤销栈全部可独立单测；编辑器抽屉
  （`tour-editor.tsx`）为 BriefPanel 同构布局，story-view 只做接线
  （入口按钮、地图相机/图层/飞行三座桥）。
- 撤销/重做：有界快照栈（帽 50 ≥ 20 步要求）；脏标记 = 与最近保存快照
  比较；`beforeunload` 提示 + 抽屉关闭 confirm（脏草稿不静默丢弃）；
  换章前未提交文本折叠落栈（切换不丢输入）；撤销跨结构操作后幽灵选中
  回退第一章（待提交文本同步复位，不折到回退章节上）。
- 保存三段：前端先行校验（后端规格同上下限）→ 既有 POST（覆盖式）→
  GET 回读**逐字段比对**（规范化：剥 `asset_revision` 与 null/缺省差异、
  补契约默认，两侧同补保等价）；比对不一致按保存失败处理（草稿保留、
  错误披露），一致才写回播放视图（属主自身操作引发的数据更新，不属于
  只读播放器行为变化）。
- 422 逐字段回显：解析 pydantic 错误文本（`chapters.<i>.<field>` /
  `camera_keyframes.<i>.<field>` 定位回具体输入；兼容 legacy `detail` 与
  统一信封 `message`），无结构文本进总错误条；草稿保留可修正后重试。

### WP3–WP5 级联与素材

- 删除章节 = 删该章全部相机关键帧 + 摘除指向它的 `linked_widgets[].chapter_id`
  （置回默认 ""，widget 数据保留）+ 同删该章解说词条（`audio_narrative`
  以章节为唯一锚点，无锚词条是永久悬空脏数据）——保证保存前规格自洽
  （既有 spec 级 validator：关键帧必须引用真实章节）。
- 「当前视角设为关键帧」读取的是真实内嵌地图实例（`useMap()` →
  `getCenter/getZoom/getPitch/getBearing`），不是本地状态猜测。
- 可见图层数据源 = `map.getStyle().layers`（诚实「当前地图图层列表」，
  滤除 background）；多选结果写回章节 `visible_layer_ids`。

### WP6 权限

- 编辑入口仅对会话属主可见：判定沿用既有通道——owner 令牌
  （`requestStoryOwnerToken` postMessage 握手），**或**登录态且当前凭证
  **成功读取到已保存资产**（GET spec 与 POST 同挂 `require_owned_session`，
  读取成功即属主实证；compile 兜底路径不产生归属证据——登录非属主不显示
  入口，纯 affordance 不误导）。匿名观看者无入口；只读播放器行为零变化；
  服务端归属守卫不因前端入口而放松（保存越权仍 404 fail-closed，有测试）。

### 后端唯一模型改动（收紧非放宽）

- `StoryChapter` 增加 model_validator：`image` 非 None 时必须 http(s) 前缀
  ——作者面（`tour_spec._norm_image_url`，ADR-0357 站点校验口径）与保存面
  同门。说明放注释不放 docstring（docstring 会进 OpenAPI schema
  description，契约面字节漂移）。**存量面如实披露**：GET 路由的
  `response_model=StoryMapSpec` 会对存库 dict 重校验，本波之前旧保存口落库
  的非 http(s) 配图资产（编译路径不产 image，暴露面≈0）会在读取时 500——
  读取面显式降级为同一 typed 422（`story_asset_corrupt`），不放宽、不伪造，
  重新保存即覆盖恢复（有测试）。
- 无新字段、无 schema 变化、无新端点；`PUBLIC_MUTATING_ALLOWLIST` 零新增。

### WP7 旅程 j96（mock、@smoke）

打开编辑器 → 新增一站 → 当前视角设为关键帧 → 上移一章 → 保存（POST
载荷断言）→ GET 回读 → 刷新重开 → 与保存前一致。registry 末尾追加恰 1 行；
既有 j4 / j94 原样通过。

## 边界（本波不做）

- 不做协作实时编辑 / 多人草稿合并；不做关键帧插值预览轨道（播放端取样
  语义不变）；不做拖拽排序（按钮 + 键盘承载，零新依赖）；不做 metadata
  / audio_narrative 编辑；不改 `storymap_author` 工具契约与 `index.mjs`；
  不放宽任何规格校验；不新增迁移与 mutating 端点；不使用 CI。

## Consequences

- 导览创作从「只能对话重编」变为「对话生成 + 可视化微调」闭环；保存仍走
  单一事实源接口，revision 台账不变。
- 配图 http(s) 口径在模型层闭环，保存面 422 与作者面拒绝一致——前端先行
  校验镜像同一口径，越界在打字时即可见。
- 回读比对把「保存成功但落库内容漂移」从静默降级变为显式错误（草稿保留、
  可重试），符合资产面「不存半合法、不伪造成功」的既有纪律。
