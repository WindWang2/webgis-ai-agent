# PLAN — P3 StoryMap 导览编辑器（ADR-0360，旅程 j96）

基线 origin/master `5b4e8b45b`；分支 `zcode/p3-storymap-tour-editor-20261222-5b4e8b45`。

## WP1 可编辑 / 只读字段清单（编辑范围规格）

### 可编辑（编辑器唯一写入面）
| 对象 | 字段 | 约束（与后端 StoryMapSpec 一致，spec.py） |
|---|---|---|
| 章节列表 | 顺序 | 上移/下移（按钮 + 键盘 Alt+↑/↓ 两套入口） |
| 章节列表 | 增删 | 至少保留 1 章（chapters min_length=1）；删除级联（见下） |
| StoryChapter | title / narrative | 字符串（非空由 UI 默认值保证；模型无长度上限） |
| StoryChapter | duration_hint_s | ≥0 或留空 = 自动估算（模型 None → estimate_duration） |
| StoryChapter | image | 仅 http(s)、≤2048（本波把 http(s) 口径补进模型层=ADR-0357 作者面同门；前端先行校验+预览） |
| StoryChapter | image_alt | ≤512 |
| StoryChapter | visible_layer_ids | 从当前地图图层列表多选；≤32；空=不改变可见性 |
| CameraKeyframe | t | 0–1 |
| CameraKeyframe | center | [lng,lat] 恰二元、有限值（allow_inf_nan=False） |
| CameraKeyframe | zoom / pitch / bearing | 0–18 / 0–60 / −180–180 |
| CameraKeyframe | easing | linear / ease_in_out |
| 操作 | 当前视角设为关键帧 | 从内嵌地图读 center/zoom/pitch/bearing 写入选中关键帧（章无关键帧则新建 t=0 一枚） |
| 操作 | 跳到这一帧 | fly_to 预览（走既有 dispatchAction 通道） |
| 级联 | 删除章节 | 删该章全部关键帧 + 摘除指向它的 linked_widgets[].chapter_id（置回默认 ""，widget 数据保留）→ 保存前规格自洽（spec 级 validator：关键帧必须引用真实章节） |

### 只读（编辑器不写，round-trip 原样保留）
- `linked_widgets` 的数据（id/kind/ref/title/data —— 仅级联摘除 chapter_id 引用）
- `audio_narrative` 全部
- `metadata` 全部（含引擎字段 engine_version/theme/language/generated_at/session_id/turn_id/summary）
- 章节的 `arc_role`（只读展示）、`source_stage_ids`、`highlight_refs`、`linked_widget_ids`
- 关键帧的 `scene`（v1.1 保留）、`chapter_id`（随章节归属）
- `schema_version` 原样透传；未知键（extra="allow"）经全量 JSON 草稿保留
- 故事简报面板（ADR-0298）数据面零改动；只读播放器行为零变化

## 架构

**前端**（不新增依赖；拖拽用按钮+键盘）：
- `frontend/app/story/tour-draft.ts` —— 纯函数草稿模型：init/copy、章节增删移、字段更新、关键帧读写、级联、`validateDraft`（后端上下限先行校验，逐字段错误）、`parseSpecValidationError`（422 detail 文本 → 逐字段）、`compareSpecDraft`（保存后 GET 回读逐字段比对）。全量 JSON 结构操作，未知键无损。
- `frontend/components/story/tour-editor.tsx` —— 抽屉编辑器（BriefPanel 同构布局）：章节列表（选中/增删/上下移/键盘）、章表单（标题/正文/时长/arc_role 只读徽标/配图+预览+替代文本/可见图层多选）、关键帧列表（t/easing/四相机数值/跳到这一帧/当前视角写入/删帧）、撤销重做（≥20 步，帽 50）、脏标记、保存（既有 POST → 422 逐字段回显 → 成功后 GET 回读比对）。
- `frontend/app/story/story-view.tsx` —— 仅接线：属主可见的入口按钮（`requestStoryOwnerToken` 或登录态判定）、抽屉挂载、地图相机读取桥（`getMapInstance`）、fly_to 桥（`dispatchAction`）、地图图层列表（`map.getStyle().layers`）。播放链路零改动。
- `frontend/lib/api/storymap.ts` —— 零改动（saveSessionStorySpec/loadSessionStorySpec 已有）。

**后端**（唯一模型改动 = 校验收紧到既有文档口径）：
- `app/lib/storymap/spec.py` —— `StoryChapter` 增 model_validator：image 非 None 时必须 http(s) 前缀（作者面 `_norm_image_url` 同门；说明放注释不放 docstring——docstring 进 OpenAPI description 造成契约面字节漂移）。无新字段、无 schema 变化、无新端点、`PUBLIC_MUTATING_ALLOWLIST` 零新增。
- 保存/读取/revision 语义全部既有（覆盖式保存，revision 单调 +1；跨用户统一 404）。

## WP7 旅程 j96（mock、@smoke、registry 末尾恰 1 行）
`frontend/e2e/journeys/j96-storymap-tour-editor.journey.ts`：seedAuthUser → restoreWorkspace（j4 同缝）→ openStory popup → GET spec 状态化 stub（首读返回三站规格；POST 捕获载荷并更新 stub 状态；后续 GET 回 POST 体）→ 打开编辑器 → 新增一站 → 「当前视角设为关键帧」→ 上移一章 → 保存（断言 POST 体：新章在、顺序对、关键帧级联自洽）→ GET 回读 → 刷新 story 页重开 → 编辑器/播放视图与保存前一致。j4、j94 原样通过。

## WP8 测试矩阵
- 后端 `tests/unit/test_storymap_tour_editor_api.py`（自包含 fixture 同 test_storymap_tour_read_api 模式）≥14 例：保存回读一致、revision 单调（首存 1、再存 2）、删章级联（关键帧清除+widget 摘除+第三留存）、zoom/pitch/bearing/t 越界 422 ×4、关键帧引用未知章节 422、空章节 422、重复章节 id 422、image 非 http(s) 422（新口径）、image >2048 422、image_alt >512 422、visible_layer_ids >32 422、跨用户 POST 404、跨用户 GET 404、匿名无令牌 404、payload 深度 >64 422、>512KiB 422、easing 非法 422、GET 无资产 404。
- 前端 vitest ≥22 例：`tour-draft.test.ts`（纯函数：增删移/级联/校验/422 解析/回读比对/撤销重做栈）+ `tour-editor.test.tsx`（渲染/交互/保存流/预览/图层多选）+ `story-view-tour-editor.test.tsx`（属主入口门卫、只读态无入口、保存后播放视图跟进）。story 命名空间 zh-CN/en-US 键集一致。

## WP9 文档
- `docs/adr/0360-storymap-tour-editor.md`（首行 `# ADR-0360：`，Status: 已实现）
- `docs/user-guide/storymap-tour.md` 增「编辑导览」一节
- `UBIQUITOUS_LANGUAGE.md` 新节 `## StoryMap Tour Editor (ADR-0360)`（ASCII 括号，插在 `## Python 执行工作台 v3（ADR-0354）` 之前）
- `tests/test_adr_numbering.py` GLOSSARY_SECTION_ADRS 紧跟 `"Ramp Editor & Approval Countersign": "0346",` 后加 `"StoryMap Tour Editor": "0360",`
- `CONTEXT.md` 新节插在 `## Public API batch-2 closeout (ADR-0357)` 之前

## 风险与对策
- 422 信封双态（legacy detail str / 统一信封 message）→ 解析器双兼容 + 先行前端校验把 422 概率压到最低。
- 收紧 image http(s) 可能伤存量 → 存量读取不重校验（GET 不 model_validate），仅下次保存时须合法；全库检索确认编译路径不产 image、现有测试仅 https 一例。
- j96 真浏览器地图相机 → mock 档真实 maplibre 有默认样式与相机，getCenter/getZoom 可读；stub 掉外网瓦片由既有 mock 档样式承担（j94 已证明 /story 可跑）。
- 文件所有权：只碰任务书允许的路径；registry.ts 仅末尾 +1 行；story.json 仅新增键；三文档仅指定位置插入。
