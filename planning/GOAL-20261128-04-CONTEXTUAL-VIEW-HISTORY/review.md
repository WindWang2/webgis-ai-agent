# Review — GOAL-20261128-04 视图历史线

## R1（独立审查员 C，2026-11-29）

审查对象：`git diff origin/master...HEAD`（b57afbbae 后端 WP1-WP3、b5ab154fe 前端 WP4-WP5），逐文件读原始 diff 与上下文；未采信主 Agent 摘要。
验证手段：全部新增后端单测实跑（`tests/unit/**` 56 passed、`tests/acceptance/gis_agent/test_view_history_journeys.py` 10 passed，用时 ~100s each）、新增 Vitest 实跑（viewport-origin 5 + view-history-panel 7 = 12 passed）、关键语义逐行核对（游标裁决、pinned 证据链、outbox 合并、锁面、manifest 双闸、边界文件清单）。

结论速览：**无 P0**。P1×3、P2×6、P3×13。整体架构纪律良好（owner 门齐全、restore 不开代不变量成立、有界面可证、antimeridian 拆箱与 selection_handles 同语义、manifest 双闸 payload_keys 已同步、禁改面零触碰），但存在三个 P1：锚点缺省句柄语义与文档相反、outbox 跨 provenance 合并丢事实、pinned 数据版本证据不诚实（MapSpec revision ≠ dataset content_revision）。

---

## P0

（无。跨租户/越权/无限环/平行 truth/禁改面均未发现违例。）

---

## P1

### P1-1 锚点保存缺省 view_ref 与文档语义相反：命名的是「上一张」而非「最新一张」，且有游标时错得更远

- 文件：`app/tools/view_history_tools.py:509-521`（`webgis_view_anchor` save 分支）；同缺陷复制于 `app/api/routes/view_history.py:173-181`（`post_view_anchor`）。
- 证据：工具描述与 REST 语义均写「view_ref 缺省=最新一张图」，实现却是 `ref = view_ref or "previous"`，而 `resolve_view_ref(epochs, "previous")`（无游标）返回的是**最新代的相邻更旧代**（`view_history.py:449-452`：`adjacent_older = _older_than(newest)`）。代码注释「缺省语义：没有游标时 previous 退化为最新一张」对 ≥2 代的历史不成立（仅对单代史的 `no_older_view` 回退成立）。有游标时（恢复导航后）更糟：`previous` 按游标单调向旧走（`view_history.py:456-459`），`save` 缺省会命名游标更旧侧的代。
- 复现：会话 3 个显著视图（epoch 1,2,3），无恢复历史；模型调 `webgis_view_anchor{action:"save", label:"当前图"}`（不带 view_ref）→ 锚点落在 epoch 2。用户之后说「回到当前图」→ 相机回到 epoch 2 而非其当前所在的 epoch 3。
- 修复建议：缺省 ref 改为解析 `str(max(epochs, key=epoch_seq)["epoch_seq"])`（最新代），或在 resolver 增加显式 `latest` 词表；REST 路由同步修。补一条「缺省 save 落在最新代」的回归测试（现测试全部显式传 ref，未覆盖缺省路径）。

### P1-2 outbox `replace_pending` 跨 provenance 合并：500ms 窗口内 user 事实与 agent/restore 事实互相覆盖丢失

- 文件：`frontend/lib/interaction/outbox.ts:236-243`（enqueue 的 replace_pending 按 kind 全量清除同会话 pending）、`frontend/lib/map-commands/viewCommands.ts:213-216`（runCameraCommand 成功落定 emit）、`frontend/components/map/map-panel.tsx:1787-1810`（user 手势 emit）。
- 证据：`viewport_settled` 的 COALESCE_REPLACE_PENDING 在 enqueue 时无条件清除队列中**同 kind 的全部未发条目**（不区分 origin）。默认 flush debounce 500ms（`outbox.ts:76`）。核心旅程「用户拖拽 → 打开面板 → 点回到此视图」中：user settled 事件入队（pending）→ restore 命令 ~数百 ms 后落定 emit origin=restore → **user 事件被 replace，从未上行**；反向（agent 命令落定入队 → 用户随即小幅手势落定）则丢 agent/restore 事实。视图史代因此系统性漏代：被丢的 user 视图在「回到刚才那张图」解析中不存在；被丢的 agent 视图使 Agent 定位不可指代。
- 复现（单测可造）：mock outbox，先 `emitViewportSettled(origin:'user')` 不 flush，再 `emitViewportSettled(origin:'restore')`，断言队列 → 仅剩 restore 一条，user 事实丢失。
- 修复建议：合并键加入 origin（同 kind **且同 origin** 才 replace），或 enqueue 不同 origin 事件前先强制 flush pending；并在 `viewport-origin.test.ts` 补跨 origin 合并行为的 oracle。

### P1-3 pinned「当时的数据版本」证据不诚实：MapSpec `_cartographic_mutation_revision` 相等 ≠ 数据集内容版本相同

- 文件：`app/tools/view_history_tools.py:254-291`（`webgis_view_scope` pinned 分支）。
- 证据：`map_revision` 记录的是落定时 MapSpec CAS 令牌（`contracts.py` additive 键，来自 `getMapSpecSessionCursor().revision` / mapspec lifecycle 写入，`app/services/mapspec/lifecycle_engine.py:858`）。数据集内容版本是该会话独立的 `content_revision` 机制（`app/services/session_data.py:942-948`、`session_data_redis.py:1892-1945` `_stamp_content_revision`，按 ref 记账）——**数据重上传/刷新推进 content_revision 时不必动 cartographic revision**。当前实现 `map_drifted=False`（revision 相等）即返回 `data_freshness:"pinned"` + status usable，向模型声明「当时的数据版本」；此结论对数据面无证据。反向（仅样式微调）则 fail-closed 拒绝，尚可接受；正向（数据已变而 mapspec 未动）的 pinned 放行是**假证据**，模型会把当前数据当作历史数据版本来分析并如实转述给用户。
- 复现：epoch 时 map_revision=7；随后对同一 ref 重上传数据（content_revision+1，mapspec 不变，revision 仍 7）；调 `webgis_view_scope{data_mode:"pinned"}` → `data_freshness:"pinned"` usable。
- 修复建议：pinned 放行前追加数据面证据——至少对 epoch 关联/会话内 ref 的 `content_revision` 与保存时点（无保存时点则如实 unknown→拒绝），或把 `data_freshness` 改名为 `mapspec_pinned` 并在 correction 语义中明确「仅图层面未变，数据内容为当前版」。J1 pinned 拒绝测试（`test_view_history_tools.py:89-102`、journeys `test_j1`）只验证了 revision 不等分支，未覆盖「revision 相等但数据已变」——按任务书口径该 oracle 是重言于 MapSpec 的，需补数据面负例。

---

## P2

### P2-1 `next` 游标裁决忽略恢复后的手动前进：新代已超前 base_seq 时「下一张」反而走向旧代

- 文件：`app/services/gis_situation/view_history.py:471-480`。
- 证据：`next` 只看 `_newer_than(cursor.epoch_seq)`，不看 `newest`/`base_seq` 关系。复现：代 [1,2,3]；restore previous → epoch 2，游标 (2, base=3)；用户手动导航产生 epoch 4（当前实际位置=4）；说「下一张/前进」→ `_newer_than(2)=3`，相机被送往 epoch 3 —— 比用户当前位置（4）更旧的视图被当作「前进」。面板「前进」按钮（`view-history-panel.tsx:262-271`）同样触发。且 restore 后游标被改写为 (3, base=4)，后续导航基准持续错位。
- 修复建议：`next` 增加与 `previous` ③ 对称的裁决——`newest > cursor.base_seq`（恢复后已有手动活动）时按最新代裁决（已在新代 → `no_newer_view`）；补对应单测（现 `test_next_walks_toward_present` 只测无手动活动路径）。

### P2-2 显著性合并以「原地更新后的基线」比较：增量式小幅导航累计漂移不开新代（漏代）

- 文件：`app/services/gis_situation/view_history.py:377-387`（微动原地更新 `epochs[-1]`）+ `view_history.py:272-296`（`_is_significant` 与 `epochs[-1]` 比较）。
- 证据：每次微动都把当前代相机更新为最新状态，下次比较基线随之漂移。真实旅程：用户沿一条 POI 链用方向键/触控板小步导航 30 次（每次位移 < 25% span、每步间停顿 >100ms 触发独立 settle）→ 30 个互异视图全部合并为 1 代，只有终点可指代；同理连续小步 zoom 累计跨越多档也不开代。「回到刚才那张图」对中间视图永久不可解析。这是设计取舍（微动合并）的副作用，但模块文档只声明「中间帧不占历史」，未披露累计漂移漏代面。
- 复现：`project_view_history` 喂 30 个每步 0.05° 的 settle（span 0.35° 时阈值 0.088°）→ epochs==1。
- 修复建议：显著性基线用**开代时相机**而非最新相机（开代锚定），微动只更新展示面不改判定基线；或对累计位移（自开代起算）另设阈值。至少在模块尾注披露该取舍。

### P2-3 mode=content 未真正恢复也写导航游标；REST content 分支游标写在相机未动的前提下

- 文件：`app/tools/view_history_tools.py:404-414`（游标写在 if/else 之后，content 分支也执行）、`app/api/routes/view_history.py:446-450`（注释「view/content 都写」）。
- 证据：工具 content 分支零突变（只建议走面板 preview→confirm），却把游标写到目标代（`epoch_seq=目标, base=最新`）。此后 `previous` 按游标单调向旧走（② 分支），把「从未到达的视图」当作当前位置参与裁决。REST content 恢复成功后相机也未移动（回滚的是 spec），游标同样指向非当前位置。
- 复现：无游标会话调 `webgis_view_restore{view_ref:"1", mode:"content"}` → 返回 confirmation_required 但 `_situation_view_cursor` 已被写为 (1, base=N)；随后 `previous` 解析从 epoch 1 向旧走，与用户真实所在（最新代）不符。
- 修复建议：游标只在 mode=view 且命令实际下发（REST）/前端落定上报后写入；content 分支不写（或 content 回滚完成后由前端落定面写）。

### P2-4 selection_epoch_seq 归属错位：选择事件不回填当前代，引用挂到下一个显著代

- 文件：`app/services/gis_situation/view_history.py:299-326`（`_selection_tracker` 只改状态）、`view_history.py:388-397`（仅在开新代/微动时采样 `sel_state`）。
- 证据：用户在武侯视图（epoch 3）期间框选（seq 4）→ epoch 3 已开、无后续微动 → 其 `selection_epoch_seq=null`；引用被 epoch 5（锦江代，选择并未发生在该视图）携带。自有语料即呈现该形态：`tests/unit/gis_harness/interaction_ir/view_history_corpus/j1_chengdu_wuhou_back_reference.json` expect 中 epoch 3 `selection_epoch_seq=null`、epoch 5 `=4`。字段语义实为「开代时刻激活的选择」，但工具输出面（`webgis_view_scope` 返回 `selection_epoch_seq`）与「那时选中的东西」自然解释会被下游误读。
- 修复建议：`feature_selected/table_selection_changed/chart_selection_changed` 事件后回填 `epochs[-1]["selection_epoch_seq"]`（选择是该视图期间的事实）；或文档+工具描述明确「开代时点激活选择」语义。

### P2-5 route 负面覆盖不全：409/两类 422 未测，owner 门被全量 stub

- 文件：`tests/unit/test_view_history_route.py:35-39`（`require_owned_session` 全量 override）、全文。
- 证据：已覆盖 404（重复删除）、428（缺 confirmed）、422（unresolvable 一种）；未覆盖：restore `INVALID_MODE` 422、`NO_VERIFIED_CAMERA` 422（camera-only 代走 REST restore/preview）、confirm 后 checkpoint 不可用 → 409（`view_history.py:429-431`）、锚点容量 409（REST 面）、rollback 失败 409、以及跨属主访问（真实依赖下 404 不泄存在性）——安全负例 A4 的 REST 层完全依赖工具层测试（J5）。`test_restore_content_confirmed_applies_cas_rollback` 还 mock 掉了真实 `mapspec_store.rollback`（CAS 链端到端未在此验证，依赖既有 mapspec 测试）。
- 修复建议：补上述 5 类负面；至少 1 条不 stub owner 门的跨会话 404 用例（可复用 `test_situation_views_route` 的鉴权挂线模式）。

### P2-6 e2e 桩与真实投影语义分歧：j27 断言建立在假投影上

- 文件：`frontend/e2e/fixtures/api-stubs.ts:587-654`。
- 证据：桩把每个捕获的 `viewport_settled` 事件 1:1 合成为 epoch（含 origin=restore 事件也开代、无显著性合并、无环淘汰），与真实 `project_view_history`（restore 不开代、阈值合并、≤8 有界）语义相悖。j27 旅程对面板列表/恢复链的断言因此验证的是桩语义；真实后端接入后面板行为差异不会被该 journey 捕获（例如 restore 落定事件在真实投影中不产生新代，桩里会多出一行）。
- 修复建议：桩内复用与后端同构的最小合并规则（至少排除 origin=restore、按 8 条截断），或注明「桩=1:1 合成，非契约投影」并在 journey 中不对其代数/顺序做强断言。

---

## P3

### P3-1 面板 refresh 的会话切换竞态：响应校验用捕获 sid，跨会话旧响应可回填

- 文件：`frontend/components/workbench/view-history-panel.tsx:71-107`。
- 证据：`refresh` 捕获 `sid` 后 await；校验 `view.session_id !== sid` 用的是**捕获值**而非 await 后的当前 `getMapSpecSessionCursor().sessionId`。会话切换瞬间两个在飞 refresh 慢者后至 → 旧会话投影回填显示（后续 restore/删除会打到新会话的错误句柄上，404/错位）。失效订阅的 `sessionId !== cursor.sessionId` 守卫只挡新事件，不挡在飞响应。
- 修复建议：await 后重读当前 cursor 比对；不一致则丢弃响应。

### P3-2 `_visible_span` 无 bounds 代理低估典型视口跨度（256px 基准假设）

- 文件：`app/services/gis_situation/view_history.py:259-269`。
- 证据：`360/2^zoom` 是 256px 视口的全经度宽；典型 1000-2000px 视口实际可见 span 是其 4-8 倍，阈值 25%×span 相应变小 ~4-8 倍 → 无 bounds 的旧事件时代易碎片化（过度开代）。现代前端事件总带 bounds，仅影响 legacy 事件面。位移用 `hypot(dlon,dlat)` 度空间、高纬度纵向跨度和横向不等权（未做 cosφ 折算），成都类中纬度影响小，可接受。
- 修复建议：注释已声明「非近似 Claimed，仅用于归一」，建议再注明 viewport 宽度假设与方向性偏差；或代理乘以典型视口宽度系数。

### P3-3 bounds south>north 不判畸形：可进入 verified extent

- 文件：`app/services/gis_situation/view_history.py:227-235`（`_bounds_of` 不查 s≤n）、`view_history.py:238-256`（`_camera_quality` 只查越域与 w>e）、`app/tools/view_history_tools.py:134-143`（`_bbox_of_epoch` 同样放行）。
- 证据：`[104, 80, 105, -80]` 全部在域内 → quality "ok"、作为 verified bbox 下发给分析工具（span_h=160 加剧显著性阈值失真）。前端 `getBounds()` 正常不产生该形态，属防御缺口。
- 修复建议：`s > n` 按畸形丢弃（记 skipped_malformed）或并入 degraded。

### P3-4 史面读失败与「真实空史」混同：fail-open 成 empty_history 误导澄清

- 文件：`app/tools/view_history_tools.py:88-93`（ledger 读失败 → `[]`）、`app/api/routes/view_history.py:65-70`（同）。
- 证据：Redis 异常时工具返回 `empty_history`（correction_hint「用户先浏览/缩放地图」）、面板渲染空态 —— 基础设施故障被表述为用户事实，违反「如实 unavailable」纪律。ingest 词表外 origin 丢键后投影默认 user（contracts.py 注释声明为兼容语义）同属「静默改写」，但已文档化，一并在此披露。
- 修复建议：读失败区分 typed reason（如 `history_unavailable`），至少日志告警 + 面板错误态。

### P3-5 preview 与 confirm 之间 diff 不复核：确认的 diff 可能过期

- 文件：`app/api/routes/view_history.py:395-442`（restore confirm 只重探 checkpoint 可用性，不重算/不提示 diff 时效）。
- 证据：preview 与 confirmed restore 之间另一变更落到 spec → 回滚仍执行（回滚到固定快照语义正确、checkpoint 可用性 TOCTOU 已被二次探测覆盖），但用户确认时看到的 layers_added/removed 与实际发生的 diff 不一致，无任何披露。
- 修复建议：confirm 响应附 `preview_stale: true`（当前 revision ≠ preview 时 revision 时），或 confirm 时重算摘要入回执。

### P3-6 `created_at_seq` 语义漂移：存的是 epoch_seq 而非保存动作序号

- 文件：`app/services/gis_situation/view_history.py:166-168`（字段注释「保存动作的 ledger 序号上下文」）vs `view_history_tools.py:530`、`view_history.py:193`（实参 `created_at_seq=epoch_seq`）。
- 证据：注入值即锚点指向代的 seq，非保存动作发生时的 ledger 序号；审计面含义与注释不符。
- 修复建议：传当前 ledger `server_seq`（`_interaction_ir_meta.server_seq`），或改字段名 `epoch_seq_at_save`。

### P3-7 跨反子午线同时返回 raw bbox 与拆分 boxes：模型可能误用 raw bbox

- 文件：`app/tools/view_history_tools.py:240-247`。
- 证据：`result["bbox"]=bbox`（w>e 原样保留）+ `result["boxes"]`。模型若直接把 bbox 传给只接受普通 bbox 的分析工具（如 `count_matching`，其对 w>e 的行为未定义——`feature_pages.py:206` 只查值域不查序），得静默错误结果。`correction_hint`/description 已提示用 boxes，但两个键并存是 footgun。
- 修复建议：跨 AM 时置 `bbox=null`（只留 boxes + crosses_antimeridian），或 bbox 上加 `invalid_as_analysis_bbox: true` 标记。

### P3-8 `current_in_extent` 无数据可及性证据面，「经验证」实为仅几何验证

- 文件：`app/tools/view_history_tools.py:216-253`。
- 证据：current 模式返回 usable 时未产生任何数据在范围内可及/覆盖的证据（无 ref 相交、无层数披露）；工具描述「经验证的分析范围」指几何合法性。J1 journey 用独立 `count_matching` 补了消费验证，但那是测试不是工具契约。任务书要求「current_in_extent vs pinned 两种证据必须不同」已满足（freshness=current vs 版本等式），「数据可访问性」维度未落地。
- 修复建议：结果附会话内 layer/ref 计数与 extent 相交披露（可从 mapspec layers 摘要，保持有界）。

### P3-9 overlap.md 共享文件清单不准确

- 文件：`planning/GOAL-20261128-04-CONTEXTUAL-VIEW-HISTORY/overlap.md`（「`frontend/lib/interaction/{bus.ts,contract.ts,contract-manifest.ts}`」）。
- 证据：`contract-manifest.ts` 实际未改（其镜像面只含 kinds/coalesce/上限，不含 payload 键，故双闸仍绿——`contract.test.ts` 通过）。文档不准确无害但会误导并行线排重。
- 修复建议：修正清单。

### P3-10 j27 锚点保存分支可静默跳过断言

- 文件：`frontend/e2e/journeys/j27-view-history.journey.ts:88-94`（`if (await anchorInput.isVisible())` 包住 save+断言）。
- 证据：输入框不可见时整段 save 链断言被跳过而 journey 仍绿（列表为空/超时等场景）。
- 修复建议：改为前置 `expect(anchorInput).toBeVisible()` 或把跳过显式标记为 skip 计数。

### P3-11 J8 披露断言弱（同义反复 or 条件）

- 文件：`tests/acceptance/gis_agent/test_view_history_journeys.py:362-363`。
- 证据：`any("粗略" in d ...) or result.get("camera_quality") == "degraded"` —— 后半条件恒为真（该 epoch 即 degraded），披露文案实际未被断言。
- 修复建议：断言 `result["disclosures"]` 非空且包含「粗略」。

### P3-12 property test 掉线分支仅断言良构性；重复注入仅单条

- 文件：`tests/unit/gis_harness/interaction_ir/test_view_history.py:248-255`。
- 证据：掉线 oracle 只查单调与条数上界（诚实地未声称语义等价）；重复只插 `noisy[0]` 一条。乱序 oracle 本身有效（fold 后 shuffle 按 server_seq 收敛同一投影）。属「诚实但弱」，不是假绿。
- 修复建议：掉线用例补「被删事件对应的代如实缺席/合并结果与删减后真值一致」的可计算 oracle（如对不含 selection 事件的子集做等价投影比对）。

### P3-13 恢复游标写在命令下发时而非前端落定后

- 文件：`app/tools/view_history_tools.py:404-414`、`app/api/routes/view_history.py:446-450`。
- 证据：命令下发即写游标；前端执行失败/被用户接管（`runCameraCommand` superseded 分支不 emit restore 落定）时游标已指向从未到达的代，后续 `previous` 裁决基线错位（无环性不受影响，方向语义受损）。
- 修复建议：游标改由 restore 落定事件（origin=restore 上报）在服务端 ingest/投影侧驱动写入；或工具返回中带游标延迟写令牌，前端 ack 后落。

---

## 逐维度裁决摘要（任务书 9 项）

1. **领域正确性**：阈值组在单次手势（一次 settle 一事件）下不碎片化；但 P2-2 累计漂移漏代、P3-2 无 bounds 代理偏差。`_visible_span` 拆箱（`abs(180-w)+abs(e+180)`）与 `_camera_quality` 的 w>e degraded 自洽；scope 拆箱 `[(w,s,180,n),(-180,s,e,n)]` 与 `app/services/selection_handles.py:96` **逐字同语义** ✓。游标 previous 三裁决 + 每次 restore 重写游标 → 反复交替无 ping-pong（J7/单测/语料三层验证）；但 next 侧裁决缺口 P2-1。
2. **并发与竞态**：ingest `apply_event` server_seq 单调 + 投影防御排序（property oracle 真有效）；restore 写游标持会话锁但 base_seq 读在锁外（陈旧 base 影响有界，P3-13 相关）；多标签独立水位 J6 覆盖；**replace_pending 跨 origin 丢事实 P1-2**。
3. **权限与注入**：5 条 REST 全挂 `require_owned_session`；registry 对 session_id 服务端注入/模型参数剥离（`app/tools/registry.py:690-691,1492-1494,1780-1781`）→ 工具跨会话越权不可达（J5 负例）；anchors 键为服务端 mint 的 `vwa-*`，label/note 仅作值且有长度界，无键注入；epoch_seq 解析 ≤20 位数字封闭词表，越界 typed ✓。
4. **状态一致性**：锚点=冻结快照、环淘汰不破坏（evicted 时回退快照并如实 `selection_epoch_seq=None`）✓；游标指向被淘汰代有优雅回退 ✓；**pinned 判定语义不诚实 P1-3**（MapSpec revision ≠ dataset content_revision，`_ref_revisions`/`_stamp_content_revision` 是独立机制，未消费）；REST content 二次探测覆盖「可用性 TOCTOU」，diff 时效未覆盖（P3-5）。
5. **失败恢复**：normalize 词表外 origin 丢键=兼容语义（已文档化，P3-4 附带披露）；锁注册表 Redis 缺席回退进程内（`distributed_lock.py:396-397`），单进程语义等价、生产多副本走 Redis ✓；投影/史读失败 fail-open 成空史（P3-4）；工具面全部 typed 错误 + 顶部注册 `app/main.py`、`app/tools/__init__.py` 均为最小 additive 行。
6. **前端**：map-panel `mapRevision` IIFE try/catch → undefined（异常面闭合）✓；user 手势 emit 有 `originalEvent` 判别、程序性 settle 不重复上报 ✓；但 viewCommands 缺省 origin='agent' 把 UI 发起的 story/workspace/session-restore 相机命令也标为「Agent 定位」（provenance 显示噪音，错标不丢事实）；panel 会话守卫 P3-1；chat 桥注册/卸载对称、无注册如实 false ✓；i18n zh/en 全键齐备（含 commands.json 入口）✓。
7. **测试真实性**：J1 count_matching oracle 用手算 8/12 命中真验证工具链 bbox，非重言 ✓；property 乱序 oracle 有效、掉线弱（P3-12）；route 负面缺口（P2-5）；e2e 桩分歧（P2-6）；pinned oracle 只测拒绝分支未测数据面漂移（并入 P1-3）。实跑：后端 66、前端 12 全绿。
8. **跨线冲突**：`app/main.py`（1 import+1 include）、`app/tools/__init__.py`（2 行注册）、`page.tsx`（palette 条目+挂载）、`context-panel.tsx`（一个 effect）、api-stubs（插在 catch-all `/sessions/{sid}$` **之前**，无路由遮蔽回归）、registry.ts（journey 条目）——均为 additive 尾插/独立块，冲突面小；e2e 桩新增路由与既有 catch-all 顺序正确。
9. **边界遵守**：diff 文件清单 grep 无 vendor/pi、provider router、科学算法、成图验收/渲染器、GeoCompute 分区文件 ✓；IR 契约变更有 manifest 双闸（`contract_manifest.json` payload_keys + `test_contracts.py:40` 后端断言；FE 镜像不涉 payload 键故无需改）✓；无平行 truth（REST/工具/Pi 共用 `project_view_history`/`resolve_view_ref` 单一权威）✓。

## 建议的 R2 复核点

1. P1-1/P1-3 修复后补「数据面漂移下 pinned 拒绝」与「缺省 save=最新代」回归。
2. P1-2 修复后观察 j27 真实链路事件序（restore 前的 user settle 是否存活）。
3. P2-1 修复与 `previous` ③ 对称性补测：restore → 手动前进 → next → 应 no_newer_view。

---

# R2（独立审查员 C，2026-11-29）

审查对象：`git diff b5ab154fe..HEAD`（fe898b92c R1 修复、d26ca1688 分级 pinned、5a1e6f876 真实 Pi journey、d7629c5ab/5d6bc5cfa 台账），逐文件读原始 diff；对每项修复做代码级裁决 + 测试真实性核查。
独立复跑（本环境，非采信声明）：
- `pytest tests/unit/gis_harness/interaction_ir/ tests/test_gis_situation_selection_history.py tests/unit/test_view_history_tools.py tests/unit/test_view_history_route.py tests/unit/test_view_history_situation.py` → **206 passed**
- `pytest tests/acceptance/gis_agent/test_view_history_journeys.py tests/integration/test_pi_view_history_journey.py` → **10 passed, 1 skipped**（Pi journey 无门控时显式 skip——「绝不静默绿」属实）
- `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_view_history_journey.py` → **1 passed (24.7s)**；`/tmp/vhist_verdict.json` 全部子断言为 true（VH-J1 六项 / VH-J2 六项）
- `npx vitest run lib/interaction/outbox.test.ts lib/interaction/viewport-origin.test.ts components/workbench/view-history-panel.test.tsx` → **30 passed**（outbox 18/18 属实）
- `npx playwright test journeys/j27-view-history.journey.ts` → **1 passed (10.4s)**

## 结论：**R2 可合并**

P0=0、P1=0；行动项 P2=0（P2-4/P2-5 残留已裁决降级 P3，见下）。合并前需在 PR 正文披露「已知限制」清单（见文末），其中两项（preview diff 时效、created_at_seq）建议顺手修，不作为合并门槛。

---

## 逐项复核（任务书 7 问）

### 1. P1-1 缺省锚点语义 —— 修复正确，无漏

- 证据：`app/tools/view_history_tools.py:587-595` 与 `app/api/routes/view_history.py:174-177` 同改为「缺省 = `str(epochs[0]["epoch_seq"])`（最新代）」，彻底移除 previous 缺省与 no_older 回退；空史时 ref 保持空 → `empty_history` typed 不变（原 422 测试仍绿）。
- 回归 `test_anchor_default_ref_names_newest_epoch`：覆盖无游标（3 代史缺省 → epoch 3）与**有游标**（先 restore previous 写游标到 2，再缺省 save → 仍 epoch 3）两条路径 —— R1 指出的「有游标时错挂更旧代」精确覆盖 ✓。
- 残留（P3-nit）：REST 缺省路径本身无直接测试（与 tool 同形代码）；可补 1 行用例，不设门槛。

### 2. P1-2 outbox 合并键含 origin —— 修复正确，与后端无新分歧

- 证据：`frontend/lib/interaction/outbox.ts:236-250` `coalesceKeyOf` 仅对 `viewport_settled` 追加 origin 维度（缺省 origin 按 user 归键），其余 replace_pending kind（temporal_window_settled）语义不变；`outbox.test.ts` 新用例真实断言 user/restore/agent 三条并存、同 origin 内最新胜出。
- 后端对账：ingest/ledger 不做 kind 级丢弃（全事件入 128 环），无「每 kind 至多一条」假设 —— FE 每轮最多 3 个 origin 事件不会引发服务端分歧；环填充略快，有界不变。观察项：`interaction_ir/projection.py:296-336` `_recent_interactions` 的 recent 窗仍按 kind-only 合并（ADR-0227 既有面，非本线权威面——视图史读原始 ledger 自行合并），不受影响、无需改。

### 3. P1-3 分级 pinned —— 修复正确，R1 精确负例已被 typed 拒绝

- 证据链：锚点 `data_revisions`（`view_history.py:177-178`，保存时 `collect_data_revisions` 从当前 MapSpec sources 收集 `ref:` 绑定的 descriptor `content_revision`，≤8 有界）→ 消费时 `verify_pinned_data_revisions` 逐 ref 对账（`view_history.py:668-702`，漂移/缺失/不可读全部分型）→ 不一致即 `data_version_unavailable` + `drifted_refs`/`missing_refs`；自动史 pinned 一律 typed 拒绝并引导先存锚点（`view_history_tools.py:316-330`）。R1 的精确负例（数据 rev 3→4 而 MapSpec revision 不动）现被拒绝 —— `test_scope_pinned_anchor_drift_typed_refusal` 真实覆盖（descriptor 返回 4 ≠ 快照 3 → 拒绝 + current_in_extent 替代）✓。原「same_revision usable」测试同步改为诚实拒绝语义（`test_scope_pinned_auto_epoch_honest_refusal`）✓。
- 「保存→立刻 pin」窗口残留风险评估（按问 3 要求）：快照取**保存时刻**当前 descriptor；保存与验证之间数据刷新 → content_revision 前进 → 验证侧检出 → typed 拒绝，方向为 fail-closed ✓。两点如实披露：① 快照语义是「保存时刻」而非「 viewing 时刻」（锚点是用户显式命名动作，语义自洽且 docstring 已写明「保存时刻」）；② 若存在**不推进 content_revision 的数据内容变更路径**，pin 会假阳——这是 session_data V5-E 平台不变量（content_revision 为权威），不属本线可修，须在 PR 披露为假设。建议在工具 correction_hint 或 docstring 加一句该假设。
- 小 nit（P3）：无 ref 绑定源的锚点（纯底图视图）或修复前旧锚点 `data_revisions={}` → pinned 落入「自动视图史不能证明…请先命名锚点」分支——对已是锚点的对象，hint 文案误导（应区分「锚点无可 pin 数据快照」）。

### 4. P2 六项逐项裁决

- **P2-1 next 失效裁决** ✓：`view_history.py:519-524` 新增「newest > base_seq → `no_newer_view`」，恢复后手动前进不再绕回旧代；回归 `test_next_invalidated_by_manual_forward_navigation` 真实。与 `previous` ③（回到刚离开的恢复目标）的不对称是自洽的（用户已在新代，前方无可前进）。
- **P2-2 开代相机基线** ✓：`openings` 平行表与 epochs 同步裁剪（`view_history.py:379-380,434-436,447`），`_is_significant` 改签名取开代相机/范围；回归 `test_slow_incremental_drift_opens_epoch` 数值可手算（0.58 基线、第 4 步累计 0.32>0.25 开代、最新代相机=终态 1.06）——真回归非重言；3 个既有语料期望不受影响（实跑通过）。
- **P2-3 content 不写游标** ✓：工具面游标写移入 `mode=="view"` 分支（`view_history_tools.py:479-493`），回归断言 content 调用后 cursor 为 None；REST content 分支在回滚**成功后**自写（真实发生的恢复），可接受。
- **P2-4 selection 回填 —— 部分修复，残留裁决降级 P3**：回填只作用于**最后一代**（`view_history.py:436-440`，停留期内选择归属当前代 ✓，回归真实）。R1 所列 J1 语料模式（选择夹在两个显著代之间 → 引用挂下一锦江代、武侯代 null）**仍保持原状**（语料未改、语义=「开代时点激活选择」对该模式依然成立）；且回填用「流末选择状态」——最后一代若开代后有 deselect，会把开代时点的引用覆写为 None（与前代的开代时点语义不一致）。裁决：主导旅程已修、残余模式语义可辩护但**必须在工具描述/模块文档写明 `selection_epoch_seq` 的确切语义**（开代时点 + 末代停留期末状态），否则下游仍会误读。不设合并门槛。
- **P2-5 路由负面 —— 2/5 已补，残留降级 P3**：已补 409 容量（`test_anchor_limit_conflict_409`）与 INVALID_MODE 422（restore+preview 双端点）。仍未测：`NO_VERIFIED_CAMERA` 422、confirm 时 checkpoint 不可用 409、rollback 失败 409、owner 门跨租户 404。裁决：均为薄 typed 分支（1-2 行），跨租户门是共享依赖（他线测试覆盖），残留风险低 → P3。
- **P2-6 e2e 桩过滤 restore** ✓：`api-stubs.ts:596-598` 按 origin 过滤；仍为 1 事件=1 代（无显著性合并），但 j27 只断言存在性不断言代数，分歧无害；如实保留为已知简化。

### 5. 真实 Pi journey（5a1e6f876）—— 真实链路、断言实际工具结果，无假绿

- 架构核实：独立 driver 子进程 = 真 uvicorn（`app.main:app`）+ 真 Pi bridge（vendor entry）+ stub LLM（HTTP SSE 剧本驱动 `tool_search` → 目标工具）；断言对象是 **SSE `step_result` 载荷中的实际工具结果**（武侯 bbox 四个数值逐值在场——stub 参数只有 `view_ref="previous"`，数值只能来自工具结果；`epoch_seq=2`；`set_map_view`+`view_origin=restore`）与 REST 只读面对账（游标 epoch=2、epochs 稳定 3 代=restore 不开代、map_state 无 mapspec 写入）——**非助手文字** ✓。生产同路：真实 chat engine → dispatcher → 工具注册面（含 dormant 工具须先 tool_search 的真实发现链）✓。
- 门控诚实：无 `PI_JOURNEY_E2E=1` 时显式 skip（实跑确认），node/构建缺席亦显式 skip。
- 假绿风险扫描（2 处轻微）：① `stub_prompt_has_view_history` 用「视图史」/「view_history」子串匹配 stub 实收 prompt——若 prompt 其它部位（如 situation JSON 字段名）含同串可假阳；建议改为断言渲染行签名（如「最近: #3(user」或「#2(user」）。② 测试向仓库树写 `tests/integration/_vh_journey_driver_last.py`（stderr 尾巴，untracked）与 /tmp verdict——建议改 TEMP 目录。
- 本环境实测 passed，verdict 全 true（见头部）。

### 6. R1 未修 P3 逐项裁决

| R1 项 | 状态 | 裁决 |
|---|---|---|
| P3-2 `360/2^zoom` 代理低估 | 未修 | **可接受为已知限制**：现代 FE 事件恒带 bounds，仅 legacy 无 bounds 事件受影响；代理只归一显著性阈值，不产生错误事实。PR 正文披露即可。 |
| P3-5 preview diff 不复核时效 | 未修 | **建议本线内修（小）**：confirm 成功响应附 `preview_stale`（当前 revision ≠ preview 时 revision）或重算摘要——~20 行，关掉内容恢复最后一块诚实缺口；不修则必须披露「确认的 diff 可能过期」。 |
| P3-6 created_at_seq 语义漂移 | 未修 | **建议本线内修（极小）**：传 `_interaction_ir_meta.server_seq` 而非 epoch_seq，或改字段名；审计面语义与注释目前不符。 |
| P3-13 游标写在命令下发时 | 半修 | content 路径已修（P2-3）；view 路径仍下发即写。裁决：**可接受为已知限制**——仅影响后续 previous/next 的方向基准（无环性不受影响），FE ack 驱动写属跨层改造，披露即可。 |
| （其余 R1 P3：会话竞态守卫 ✓ 已修；s>n 已按 selection_handles 同语义规范化交换 ✓；跨 AM 不再带 raw bbox ✓；读失败分型工具侧 ✓；J8 断言已收紧 ✓；j27 条件跳过已除 ✓） | | |

R2 新增小项（全部 P3）：① REST `GET /view-history` 的 `_view_history_readings` 仍 fail-open 空史（工具侧已分型，路由侧未跟进——存储故障时面板显示空态，建议后续补 `view_history_unavailable` 披露键）；② 锚点空快照 pinned hint 文案误导（见第 3 节）；③ Pi journey prompt 断言特异性与产物落仓（见第 5 节）。

### 7. 全量回归 —— 独立复跑全绿（命令与结果见本节头部）

PROGRESS.md 声明的数字与实测一致（interaction_ir 目录+selection+工具+路由+情境 206；验收 10；outbox 18；j27 1 passed）。台账（FINDINGS/PROGRESS/ACCEPTANCE）与代码事实对账无虚报：ACCEPTANCE 仅对有命令佐证项打 [x]，其余保持未勾——诚实。

---

## R2 最终裁决

- **P0：0；P1：0；行动项 P2：0**（P2-4/P2-5 残留已裁决降级 P3 并给出披露要求）。
- **结论：R2 可合并。**
- 合并前 PR 正文须披露的已知限制（全部 P3）：`360/2^zoom` 代理仅用于无 bounds 的 legacy 事件归一；selection_epoch_seq 语义=「开代时点激活选择 + 末代停留期末回填」；view 恢复游标在命令下发时写入（非前端落定后）；锚点数据 pin 依赖「内容变更必推进 content_revision」的平台不变量；preview 与 confirm 之间 diff 可能过期（建议顺手修）；created_at_seq 现值为 epoch_seq（建议顺手修）；REST GET 存储故障显示空态（后续补分型）；e2e 桩无显著性合并（j27 只断言存在性）。
