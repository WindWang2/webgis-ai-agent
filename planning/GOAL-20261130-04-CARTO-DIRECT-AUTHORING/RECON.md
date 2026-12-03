# RECON — 真实调用链勘察（file:line）

主 checkout 勘察（== origin/master 316d8d159）。行号以该基线为准，实现时以 worktree 实读复核。

## 后端服务链

- 作者模型 `app/lib/cartography/print_layout_schema.py`
  - `PrintLayoutV1` L366；`PrintComponent` L267（id/kind/frame/z/locked 只读投影/typography/text/legend/map_slot/diagram）；`PrintFrameMm` L133（mm，纸面左上原点 y 向下）。
  - 组件词表 L57: title/subtitle/legend/scale_bar/north_arrow/attribution/disclosure/map_slot/text_block/page_number/toc/group/diagram。
  - 预算：32 组件 / 20 页 / 文本 2KB / 图例 ≤4 列 / z ≤31（L33-46）。
  - `validate_print_layout` L408：框出纸=error，出安全区=warning，>1 map_slot=error。
- 服务 `app/services/print_layout_authoring/service.py`
  - `propose` L276（dry-run `_evaluate` L224）、`apply` L292（一次 `apply_gis_mutation(SetLayoutIntent(print_layout=...))` L334，CAS expected_revision，origin user/agent/system，client_optimistic_id，SUPERSEDED L346）。
  - `preview` L364：读 **committed** MapSpec 编译一页（include_svg 可选）；**没有草稿预览**——草稿 ghost 是本任务缺口之一。
  - `submit_export` L454：PDF(rsvg→weasyprint)/SVG(物理 mm 尺寸 L589)/PNG(rsvg-convert L609)；`persist_mixed_export` 落既有 artifact 交付链。
  - CAS revision 真源 = session_data `_cartographic_mutation_revision`（L75-93）。
- 操作 `operations.py`：OPS L24 封闭集（set_frame/set_typography/set_text/set_legend/set_visibility/align/distribute/group/reorder/set_map_slot/set_paper/set_pages/set_safe_area/apply_template/save_template/reset_overrides/replace_plan）；每笔 ≤32 ops L396；锁收口 `_assert_locks_preserved` L333（含页 override 旁路覆盖 L376-379）；锁谓词复用 `app/contracts/workbench_locks._lock_matches`（`__` 族双向）。
- 校验 `validate.py`：`validate_authoring` L90（真实字体度量 wrap_text、图例完整性 layout_legend、map_slot fit、TEXT_OVERFLOW_BLOCKED/TEXT_TRUNCATED/PRINT_LEGEND_INCOMPLETE typed errors）。
- 单位 `units.py`：PX_PER_MM=4，`mm_to_canvas_units(mm,dpi)=mm*4*dpi/72`，pt 换算 L85；TS 镜像 units.ts + golden 对拍 `tests/cartography/golden_corpus/print_layout_units/basic.json`。
- 编译 `compile.py`：`build_draw_plan` L197（mm→user unit，页 override L220-224，z 排序 L244，diagram 等比 L133）；`serializable_receipt` L398（component_boxes_mm —— 导出验证 oracle）。
- SVG 消费 `mapspec_to_svg.py` L600-697 `_render_authored_paper`：map 槽带 `data-g34-map-*-mm` 属性 L622-627（**导出边界验证 oracle**）；text/legend/scale_bar/north_arrow/map_border 真实矢量；group/map_slot 结构性不画；不支持 kind → `publication_component_omitted` 如实披露。
- 渲染支持矩阵 `app/lib/cartography/component_renderers.py` `_SUPPORT_MATRIX` L50（publication 通道真值；inset_map 等 planned 不伪装）。

## 交互现状（缺口面）

`frontend/components/workbench/print-layout-panel.tsx`：
- 组件框是纯 `<button>`（L422-446）：click/shift-click 选择，无 pointer 拖动/resize/吸附；对齐按钮 L204-226（本地预览 patch-plan）；数值框 L471-487；键盘仅 stopMapKeys 防冒泡。
- 提交 = 整份 `replace_plan`（L146），CAS 用 inspect 回的 `state.revision`（L144-145 注释：不用全局 cursor）。
- reducer `contracts.ts` L279-380：generation guard、draft/committed、preview 占位（**无草稿 ghost**——patch-component 会清 previewSvg）。

## 前端生态（Explore agent 实查）

- 挂载：`map-studio-tab.tsx:331-340` modal（`data-testid="print-layout-modal"`）；入口按钮 :512-519。
- **手势参考实现**：`frontend/components/map/map-components/floating-chrome.tsx`（注释明言原生 pointer events + setPointerCapture，无 dnd-kit）：
  - Gesture ref L79-86；startGesture L277-304（主键 guard，capture try/catch 兼容 jsdom）；onPointerMove rAF 单次 flush L313-332；finishGesture L354-404（pointercancel 丢弃瞬态，终局几何重算 snap，无位移=纯点击）；一次 CAS 提交 commitPlacement L262-275，失败回滚。
  - 键盘 nudge L449-514（Arrow=8px，Shift/Alt=24px，Ctrl+Arrow=resize，500ms debounce 同一 CAS 通道）；delta 助手 `frontend/lib/map-components/layout-runtime.ts:95-101 keyboardMoveDelta`。
- 其他可复用：spatial-sketch-tool.tsx:165-200（框选 overlay + Escape）、geoai-panel.tsx:353-386（rubber-band 多选）、model-canvas.tsx:138-176（canvas 拖动）、use-dialog-focus.ts（focus trap）。
- Agent 提交到达前端：SSE `use-sse-stream.ts:619-645`（mutation_revision → setMapSpecRevision；mapspec → commitMapSpecDocument）；订阅范式 `lib/mapspec/studio-layout.ts:90-92`（useSyncExternalStore + subscribeMapSpecLive）。session-cursor.ts 单例 + 单调 revision guard。
- 锁：前端只读（`inspect().locks` → PrintComponent.locked 投影 + 🔒 显示）；无编辑 UI。
- i18n：`frontend/messages/{zh-CN,en-US}/workbench.json` `printLayout.*`（现有键组见 BASELINE 补充）；useT.ts:19-25。
- 主题：tailwind.config.ts tokenFamily；暗色 `.dark`/`[data-theme=dark]`（globals.css:234+）。
- 测试：vitest（print-layout-panel.test.tsx / contracts.test.ts / units.test.ts）；Playwright `frontend/e2e/**.journey.ts` + api-stubs fixtures；**无 print-layout journey**（缺口→本任务新增 J4）。

## 后端 agent 侧（Explore agent 进行中，待补）

- [ ] print_layout.py 路由清单；Pi tool 注册；SetLayoutIntent 字段；undo/checkpoint；remediation API；situation 投影现状。

## 初步缺口结论（待 DEDUP_MATRIX 确认）

1. UI 无直接手势（drag/resize/snap/框选/nudge）→ WP1+WP2 核心。
2. 无草稿预览/ghost（preview 只渲染 committed）→ WP3。
3. Agent 无作者 context（selection/page/frame 投影）→ WP3。
4. 无 print-layout 浏览器旅程 → WP5 J4。
5. 后端 operations 已有 set_frame/align/distribute 原子操作——**前端手势只需映射到现有 ops，不需要新 op**（待确认 reorder/多选原子性已满足）。

## 后端 agent 侧（Explore agent 实查完成）

- 路由 `app/api/routes/print_layout.py`（prefix /print-layout）：capabilities/inspect/pages/propose/apply/preview/export/templates；全部 `Depends(require_owned_session)`；apply 强制 expected_revision，actor="ui:print-layout-workbench"。错误映射 `_raise` L35-45。
- Pi 工具 `app/tools/print_layout_tools.py`（`app/tools/__init__.py:189` 注册）6 个：capabilities/inspect/pages/propose/apply/preview/export；apply origin="agent" actor="pi:webgis_print_layout_apply"；preview refs-only（include_svg=False）；export 先查 revision 拒 SUPERSEDED。selection 经 op["component_ids"]（≤32）传递。
- `SetLayoutIntent` intents.py L212-231（print_layout 整份 additive 字段 L231）。mutation facade `gis_world_state/mutation.py` L384+：CAS 在 lifecycle engine 内执行；provenance/collab bus/spatial-events/kernel journal 全在链上。
- Undo：`app/services/mapspec/agent_undo.py`（_agent_undo_points FIFO 20，随 spec commit 事务写）；checkpoint.py 内容寻址；用户撤销入口 `POST /chat/sessions/{id}/mapspec/mutations` intent=undo_agent_commit（mapspec_mutation_schema.py L255-264）。
- 锁：写入口是 mapspec_mutations 路由 patch_workbench_state/delta（locksAdd/locksRemove, collab/delta.py L112-123）；print-layout 只读锁。collab WS 有 lease（谁在编辑）。
- **修正**：`app/services/cartography_remediation.py` 不存在——#2302 修复 authority = `app/api/routes/visual_repairs.py`（plan L134/apply L283/reject）+ visual_healer.py；它们不读 print_layout。本线按任务约束"诊断 repair 用原服务"，不新造引擎。
- Situation 投影 `app/services/gis_situation/compiler.py`：compile_map L387-485 只投影 layout.components；**零 print_layout 感知**（本线 WP3 缺口确认）。canvas affordances/selection_history 是 feature 域非纸面域。
- collab WS `ws_collab.py`：SetLayoutIntent 只发 `op` journal 事件（seq=revision），无 doc/delta 推送 → 前端并发对账走 revision 重取。
- 既有测试资产：test_g34_print_layout_authoring.py（T01-T38 产物 oracle）、test_g34_apply_chain.py（T27-T33：首建/重绑/锁/模板/物理 mm/页 override 锁）、test_pi_g34_print_layout_journey.py、golden units corpus。
