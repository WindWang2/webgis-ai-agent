# DECISIONS — P3 StoryMap 导览编辑器

- D1（image http(s) 校验落点）：任务书 WP8 要求「配图非法返回 422（经由既有保存接口）」。现状仅作者面 `tour_spec._norm_image_url` 拦 http(s)，保存面模型只有 ≤2048。决定：在 `StoryChapter` 增加 model_validator（image 非 None 必须 http(s) 前缀）——口径与 ADR-0357 文档一致，属收紧非放宽，落在本波所有目录 `app/lib/storymap/**`；说明写注释不写 docstring（避免 OpenAPI description 契约面字节漂移）。存量资产读取不经过 model_validate，不受影响。
- D2（级联语义）：删除章节 = 删其全部关键帧 + `linked_widgets[].chapter_id` 摘回默认 ""（widget 本体与数据保留——「linked_widgets 的数据」是只读面，删 widget 会毁只读数据）；`linked_widget_ids`/`highlight_refs` 随章节本体一起消失。规格自洽由既有 spec 级 validator（关键帧→章节）保底。
- D3（草稿保真）：编辑器草稿 = 全量 JSON 深拷贝结构操作（未知键/extra 字段无损 round-trip），不做「从类型化字段重建」。
- D4（属主判定）：入口可见条件 = `sessionId` 在场 && specView 已就绪 &&（`requestStoryOwnerToken` 解析到令牌 || 登录态 accessToken 在场）。与既有令牌/登录判定同源；匿名无令牌观看者无入口，播放器零变化。
- D5（保存后跟进）：保存成功且回读比对一致后，把回读规格写回 `storySpec` 状态（属主自身操作引发的播放视图数据更新，不属于「只读播放器行为变化」）；比对不一致按保存失败处理（草稿保留、错误披露）。
- D6（422 逐字段回显）：解析 `ApiError.body.detail`（legacy str）或 `body.message`（统一信封）里的 pydantic 错误文本；`chapters.<i>.<field>` / `camera_keyframes.<i>.<field>` 定位到具体输入框，未识别行进总错误条。前端先行校验（后端同上下限）把 422 概率压到最低。
- D7（新章节默认）：id `chapter-{Date.now().toString(36)}`（唯一性由生成时戳+校验重名兜底）、title 本地化默认、narrative 空、arc_role `focus_dissection`（tour_spec 中段默认同源）、duration_hint_s 留空=自动估算。
- D8（键盘入口）：章节列表行可聚焦，`Alt+ArrowUp/ArrowDown` 移动（`aria-keyshortcuts` 标注），按钮 `aria-label` 全 i18n；不引入拖拽依赖。
- D9（撤销重做）：快照栈（JSON.stringify 比较），上限 50（>20 达标），脏标记 = 与最近保存快照不等；`beforeunload` 提示 + 抽屉关闭 confirm。
- D10（可见图层来源）：`map.getStyle().layers` 过滤 `type!=='background'` 取 id 列表（诚实「当前地图图层列表」）；>32 时多选禁用增量并提示上限。
