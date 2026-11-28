# feat(gis-situation): grounded view history and contextual reference restoration (GOAL-20261128-04)

## 用户旅程（交付能力）

1. **J1 核心**：用户在成都全市学校图上缩放到武侯区、框选学校、切去另一专题后，对 Agent 说
   「回到刚才那张图，按那个范围算密度」——`webgis_view_scope(view_ref="previous")` 经真实
   dispatcher 返回**经验证的历史范围**（epoch 序号、bbox、数据模式证据），模型把 bbox 显式传给
   分析工具；后端 J1 journey 以 `feature_pages.count_matching`（G24 selection handles 同链）对
   实际命中数手算对账（武侯框 8 / 全市框 12）。
2. **J2**：「只回到上一视图」——`webgis_view_restore(mode=view)` 返回与 fly_to 同族的 typed
   相机命令（前端经既有 map action 队列执行），图层/样式/用户锁/科学结果零突变，MapSpec 无业务
   写入（journey 断言 map_state 无 mapspec 键）；恢复导航写有界游标，previous 单调向旧游走、
   next 在手动前进后如实失效 —— 无无限导航环。
3. **J3**：显式恢复历史内容 —— REST preview 零突变给出 checkpoint 可用性与有界 diff；确认门
   （无 confirmed → 428）之后才经既有 `RollbackIntent` CAS 回滚；撤销点被裁剪时 typed
   `content_checkpoint_unavailable` + 替代（只恢复视图 / 按历史范围+当前数据分析）。
4. **J4/J5**：重名锚点返回候选列表（不随机挑）；伪造 epoch 序号/恶意字符串句柄/跨会话句柄/
   存储读失败全部 typed 拒绝（`epoch_unavailable` / `unknown_ref` / `unknown_anchor` /
   `view_history_unavailable`）。
5. **命名锚点（数据 pin 分级）**：`webgis_view_anchor save` 服务端快照保存时刻的数据集
   `content_revision`（≤8 refs 有界）；pinned 模式**只在锚点面强成立**（逐 ref 对账，漂移
   fail-closed 列出）；自动史的 pinned typed 拒绝并引导存锚点 —— MapSpec revision 与数据内容
   版本互不蕴含，弱证据不冒充数据 pin。
6. **共享投影**：`GET /chat/sessions/{sid}/situation` 与 Pi turn context 携带同一有界
   `geographic.view_history` 事实（最近 ≤3 代 seq/origin/zoom/center/revision + 锚点计数 +
   淘汰披露）；前端工作台「视图历史」面板与对话共享同一 typed command（map action 队列）。

## 真实基线 / pin / 上游裁决

- 基线 = origin/master `c8d27ebb268ea598a34c8a2042b5cccec5155361`（任务书参考 commit，分支
  自其直接分出，提交时无漂移）。
- 契约留白权威：`docs/SITUATED_WORKBENCH_CONTRACT.md` §2.3「视口史代不在本契约……留待后续」
  + ADR-0297 Consequences「不建视口史代——留待后续」——本线即该后续；选择真相仍在
  `selection_history`，视图史只引用 selection epoch 序号，不复制 id 集。
- 上游裁决：IR 词表 additive（`viewport_settled` + `origin`/`map_revision` 两键，manifest
  三闸 backend pytest ≡ JSON ≡ frontend 常量已同步）；不触碰 #2275 scenario harness 的
  alternatives/adopt 语义（仅复用其 map_state 注册表存储模式）；不修改 01 线 Pi host 协议
  /pin（真实 Pi journey 通过既有 bridge + `tool_search` 发现链驱动）。

## 排重与 Ownership

- Open PR 仅 #2295（GOAL-20261128-03 制图验收，cartography_acceptance 族文件）——与本线
  `gis_situation/view_history`、interaction IR additive 键、历史 UI 零交集（文件清单核对见
  `planning/.../OVERLAP.md`）。
- 本线独占：`app/services/gis_situation/view_history.py`、`app/tools/view_history_tools.py`、
  `app/api/routes/view_history.py`、REST `/chat/sessions/{sid}/view-history*`、situation
  `geographic.view_history` fact、前端视图历史面板 + i18n `viewHistory` ns。
- 共享文件最小 additive 改动：`interaction_ir/contracts.py`（+2 payload 键）、`projection.py`
  （origin 透传）、`gis_situation/contract.py`（additive field，default=unknown 零破坏）、
  `compiler.py`、`main.py`（路由注册行）、`app/tools/__init__.py`（注册行）、frontend
  `bus.ts`/`contract.ts`/`map-panel.tsx`/`viewCommands.ts`/`outbox.ts`/`page.tsx`/
  `context-panel.tsx`/`types.ts`、e2e `api-stubs.ts`/`registry.ts`。

## 实现清单（实际文件）

后端：
- `app/services/gis_situation/view_history.py`（新）：纯投影（≤8 代、确定性显著性合并——基线=
  开代相机、provenance 三分、restore 不开代、选择代引用/回填、跨反子午线与极端相机披露）+
  typed 解析（previous/next 游标裁决/<seq>/anchor:label，重名候选）+ 锚点/游标注册表（会话锁
  写、≤12、extra=forbid）+ 数据版本快照/对账。
- `app/tools/view_history_tools.py`（新）：`webgis_view_scope`（三层诚实分级 +
  current_in_extent/pinned 双模式 + 数据可及性证据 ≤8 refs）、`webgis_view_restore`（view=
  相机命令零突变；content=确认门引导）、`webgis_view_anchor`（save/list/delete）。
- `app/api/routes/view_history.py`（新）：GET 投影 / anchors POST+DELETE / restore preview
  （零突变）+ restore（view 命令；content 必须 confirmed=true 才 RollbackIntent CAS）。
- `app/services/gis_harness/interaction_ir/{contracts,projection}.py`：origin 封闭词表 +
  map_revision 有界域 + viewport 视图透传。
- `app/services/gis_situation/{contract,compiler,projection}.py`：additive fact + 渲染行。
- `app/main.py` / `app/tools/__init__.py`：注册。

前端：
- `frontend/lib/interaction/{contract,bus,outbox}.ts`：ViewportOrigin 类型 + emitter
  origin/mapRevision + 合并键含 provenance（跨 origin 事实互不覆盖）。
- `frontend/components/map/map-panel.tsx`：用户手势 settle 携带 origin=user + 会话游标
  map_revision（FE-3 诚实语义保持——程序性移动不冒充用户手势）。
- `frontend/lib/map-commands/viewCommands.ts`：收敛成功的程序性相机落定以 origin=agent/restore
  上报（restore 命令 params.view_origin 标记）。
- `frontend/components/workbench/view-history-panel.tsx`（新）+ `lib/api/view-history.ts`（新）
  + `lib/hooks/{use-view-history-panel,use-chat-send-bridge}.ts`（新）+ i18n
  `messages/{zh-CN,en-US}/viewHistory.json` + 命令面板入口 + `types.ts` view_origin。
- e2e：`journeys/j27-view-history.journey.ts`（新，@smoke）+ `api-stubs.ts` 视图历史端点桩
  （restore 落定不开代，与真实投影同语义）+ `registry.ts` 注册。

## 测试命令与退出码（本地实测）

```
pytest tests/unit/gis_harness/interaction_ir/ → 170 passed
pytest tests/unit/test_view_history_tools.py → 22 passed
pytest tests/unit/test_view_history_route.py → 10 passed
pytest tests/unit/test_view_history_situation.py → 4 passed
pytest tests/acceptance/gis_agent/test_view_history_journeys.py → 10 passed  # J1–J8
PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_view_history_journey.py → 1 passed
frontend: pnpm typecheck → exit 0；eslint（本线 10 文件）→ 0 problems；
  npx vitest run lib/interaction/ components/workbench/view-history-panel.test.tsx
  → 51 passed；npx playwright test journeys/j27-view-history.journey.ts → 1 passed
ruff check（本线全部后端文件）→ All checks passed
```

## E2E / 真实链路证据

- **真实 Pi/dispatcher ×2**（`tests/integration/test_pi_view_history_journey.py`，stub LLM +
  真实 vendor/pi ef4a1cfcc bridge + 真实 uvicorn app）：VH-J1 `webgis_view_scope` 经
  `tool_search` 发现链真实 dispatch，`step_result` 携带**实际工具结果**（usable、epoch_seq 2、
  bbox [103.95,30.55,104.08,30.72]、data_mode/current_in_extent、map_drifted 披露）；stub 实收
  prompt 含情境视图史块（共享投影到供应商边界）。VH-J2 `webgis_view_restore` → set_map_view
  命令（view_origin=restore）+ 游标 epoch 2 落位 + MapSpec 零业务突变。
- **浏览器 E2E**（j27 @smoke，mock 档）：真实键盘手势/相机命令 → viewport_settled 三种
  provenance 上行可辨 + map_revision 同源；面板渲染服务端投影；restore 命令链经 map action
  队列；锚点保存请求落桩。
- **工具输入 oracle**：J1 journey 以真实 `count_matching`（非助手文字）对历史 bbox 实际命中
  数手算对账。

## 性能对照（有界性）

- 自动史 ≤8 代 × ~400B ≈ ≤3.2KB 投影面；锚点 ≤12 × ≤1KB；游标单条 —— 全部有界、无 TTL 需求
  （序号驱动 + 会话生命周期）。
- 500 次 settled 事件 ingest+投影 <1.7s（journey 护栏断言）；投影纯读环，**零逐帧写库**；
  恢复/锚点只在显式用户动作时会话锁内写 map_state。
- 新增 Pi turn 上下文增量：`geographic.view_history` 一行有界摘要（≤3 代）。

## 独立 review 两轮记录

- R1（审查员 C，独立读全量 diff，实跑全部新增测试）：**无 P0**；P1×3 / P2×6 / P3×13
  （`planning/.../review.md` R1 节）。
- R1 修复（d26ca1688 + fe898b92c）：P1×3 全部关闭（缺省锚点语义、outbox 跨 provenance 合并、
  分级 pinned 语义 + 漂移负例）；P2×6 全部修复；P3 可行动项修复（分型 reason、可及性证据、
  s>n 规范化、AM boxes-only、面板竞态守卫、j27/J8 断言收紧）。
- R2（同一审查员 C 复审，独立复跑全部测试含 Pi journey）：**P0=0、P1=0、行动项 P2=0，
  结论「R2 可合并」**（review.md R2 节）。R2 顺手修已落实：restore 成功回执携带执行时刻的
  checkpoint 内容摘要（预览时效收口）、`created_at_seq` 语义对齐（= 锚定视图代序号）、
  Pi journey 调试产物不落仓。

## 迁移 / 回退 / 兼容

- 无 DB 迁移（map_state 键 + IR 载荷 additive；alembic 单 head 未动）。
- 回退 = revert 分支（无数据迁移需要逆转）；旧事件无 origin 键 → 缺席=user 兼容语义；旧客户端
  不发新键不受影响；situation `view_history` fact default=unknown，旧构造方零改动。
- IR 词表变更已过 manifest 双闸（backend pytest + JSON + frontend 常量）。

## 已知限制（诚实披露；R2 复审裁决的 P3 全集）

- `360/2^zoom` 仅作为 bounds 缺席的 legacy 事件的显著性归一代理（不宣称精确视口跨度）；bounds
  缺失的旧事件为 camera-only 层级，不可作分析范围（typed `no_verified_extent`）。
- `selection_epoch_seq` 语义 =「开代时点激活选择 + 末代停留期末回填」（夹心选择模式残留归属
  到下一显著代 —— 文档口径）。
- view 恢复的导航游标在命令下发时写入（非前端落定后；服务端无法观测落定时刻，落定事实由
  origin=restore 上行提供）。
- 锚点数据 pin 依赖平台不变量「内容变更必推进 content_revision」（session_data V5-E，非本线
  可修）；自动史的 pinned 数据版本不可证明（分级裁决：锚点面才强成立）。
- restore preview 与 confirm 之间 diff 可能过期 —— 已收口：成功回执携带执行时刻的
  `applied_diff`（实读 checkpoint）。
- REST GET 存储故障当前显示空态（未分型为 unavailable；后续线可补）。
- e2e 桩合成不做显著性合并（j27 只断言存在性与 provenance，合并语义由后端 30+ 测试覆盖）。
- `webgis_view_scope` pinned 依赖会话 ref descriptor 当前可读；跨会话/项目级历史数据 pin 不在
  本线范围。

## 线上 CI 未等待声明

按任务纪律未等待/未触发线上 CI rerun；全部验证为本地实测（命令与退出码如上）。基线甄别：本
worktree 环境全量 vitest 有 11 文件/51 测试**基线失败**（map-panel 家族 visibility-pin 环境
漂移、publication i18n key、carto-ir golden、geoai/topology），已用 stash 同 SHA 对照逐一证实
与本线无关（本线零引入，见 PROGRESS.md）。

🤖 Generated with [ZCode](https://zcode.ai)
