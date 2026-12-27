# GIS Agent Harness — ZCode-style Workbench Prototype

这是一个**独立、可运行的原型**，用来验证之前讨论的方向：不是把现有 Web 应用换成 GeoLibre/ZCode 技术栈，也不是“Pi + 薄壳”，而是把**会话/轮次/事件/权限/计划/子代理/分支**做成核心 Agent Harness，Web 只是第一个 thin client。

原型完全位于 `prototype/agent_harness/`，不导入生产 `app.*`，不会影响现有应用；核心只用 Python 标准库 + 仓库已有的 FastAPI/uvicorn。

## 它验证了什么

- **事件溯源会话模型**：`AgentSession` / `AgentTurn` / `AgentEvent`（SQLite `events` 表，按 `session_id + seq` 单调追加），UI 通过回放事件重建 transcript。
- **ZCode 风格会话管理**：新建、重命名、置顶、归档、搜索、首条消息自动命名、fork 分支、压缩上下文（compact）、Markdown 导出。
- **统一事件协议（SSE）**：`turn.started`、`user.message`、`assistant.delta`（text/reasoning）、`plan.updated`、`todo.updated`、`tool.call` / `tool.result`、`permission.requested` / `permission.decided`、`subagent.started` / `subagent.completed`、`artifact.created`、`usage.updated`、`context.updated`、`session.compacted`、`session.forked`、`turn.completed` / `turn.cancelled` / `turn.failed`。
- **权限门（ask / auto / plan）**：工具调用前挂起等待用户批准/拒绝；`auto` 自动批准；`plan` 自动拒绝副作用工具（真实 Pi 模式走只读规划，不加载工具）。mock 模式由 Python 场景直接产出 permission 事件；真实 Pi 模式下 `pi_extension.mjs` 对写操作工具回调 `PiTurnLoopAdapter` 的本地权限服务，再由 Harness 挂起等待用户批准/拒绝并回传 Pi，批准后继续执行同一条事件流。等待期间 SSE 保持打开。
- **计划 / Todo / 子代理 / 产物**：右侧 Workbench 面板实时显示 plan 步骤、todo、子代理树（子代理有独立 child session）、产物与上下文/用量。
- **GIS 地图工作区**：Workbench 中央上方嵌入 MapLibre GL JS 地图（复用 `frontend/node_modules/maplibre-gl`，无需 CDN/网络瓦片），事件 `map.layer.updated` 驱动 POI 点层、300m 缓冲区面层与图层显隐/图例；支持缩放、平移、点选弹窗、「适应」视图以及展开/收起地图（把地图提升为主工作区）。
- **可替换 Turn Loop Adapter（Mock + 真实 Pi）**：`TurnLoopAdapter.run_turn(ctx)` 是接缝；`MockTurnLoop` 用于离线确定性演示；`PiTurnLoopAdapter`（`pi_turn_loop.py` + `pi_extension.mjs`）通过 `pi --mode rpc` 调用真实 LLM 与工具调用，把 Pi RPC 事件归一化为同一 `AgentEvent`。模型选 `pi/glm-5.3` 走真实 Pi，选 `mock-gis-*` 走离线演示；`/api/health` 会返回 `pi_available`，Workbench 新会话默认优先真实 Pi，不可用时回退 mock。
- **Workbench 首客户端（原网页版布局 + 对话深度融合 + 全量面板迁移）**：`static/workbench.html` 保留原版布局：48px TopBar + 48px 竖向 NavRail + 可拖宽/折叠的左侧 ContextPanel + 全屏 MapLibre 地图 + 26px 底部状态栏 + 历史抽屉，并复用原版 Light Glass 设计 token（绿色 accent、`#e3eaf2` 画布、`#f7fafd` 面板）。对话是主时间线：思路折叠块、紧凑工具行、自然语言权限确认卡、子代理协作行、地图更新/产物 chips 按真实发生顺序穿插；右侧不再有独立任务面板。助手文本不出现 Mock/内部工具 jargon。
- **全部 19 个原版导航面板 + 产物面板**：NavRail 由 `static/panels/index.js` 注册表驱动，按原版顺序提供 对话 / 项目 / 数据 / 数据湖 / 图层 / 产物 / 组件 / 分析 / 任务 / 结果 / 制图 / 导出 / 市场 / ModelOps / 运维 / 控制台 / 建模 / 精度核查 / 批量生产 / Python 工作台；除内置的对话/图层/产物外，其余面板按需懒加载 `static/panels/*.js` ES 模块，复用共享 demo 数据与组件样式（`shared.js`）。分析/制图/数据/模型/批量等面板可直接「在对话中运行」把任务交给 Agent 时间线，导出面板读取制图面板生成的本地导出记录。

## 运行

```bash
# 仓库根目录；Windows 使用 .venv/Scripts/python.exe
python -m prototype.agent_harness --reset
# 打开 http://127.0.0.1:8787/
```

默认 SQLite 在 `~/.webgis-agent-harness/prototype.sqlite3`，可用 `--db` 或 `AGENT_HARNESS_DB` 覆盖。

真实 Pi 模式默认使用本机 `~/.pi/agent/bin/pi-launcher.js`（provider `zai-coding-cn`、model `glm-5.3`）；可用 `AGENT_HARNESS_PI_LAUNCHER` / `AGENT_HARNESS_PI_BIN` / `AGENT_HARNESS_PI_PROVIDER` / `AGENT_HARNESS_PI_MODEL` 覆盖。Pi 不可用时 `pi_available=false`，新会话回退 `mock-gis-1`。

## 桌面化（Electron）

`desktop/` 提供 Electron 桌面壳：原生窗口与菜单、单实例、自动拉起/关闭 Python 后端子进程（独立动态 `127.0.0.1` 端口）、Fluent 启动加载页与重试、后端日志/重启入口、窗口状态记忆，以及与 Workbench UI 互通的 `window.agentDesktop` preload 桥。

**桌面版默认 `real` 模式，直接承载真实产品栈**：`desktop/real-stack.cjs` 在本机空闲端口拉起 fakeredis（单机开发用的本地 Redis）、真实 FastAPI 后端（`app.main:app`，711 个真实工具 + 真实 Pi runtime）与真实 Next.js Web 前端，窗口加载的是真实 Web 版——所有面板/API/数据都是真实的，没有演示数据。设置 `WEBGIS_DESKTOP_MODE=prototype` 才回退到上面的静态 Workbench 原型。真实栈的 LLM 配置依次读 `WEBGIS_LLM_*` 环境变量 → `~/.webgis-agent-harness-desktop/llm-config.json`（或 `WEBGIS_LLM_CONFIG`）→ `LLM_*` 环境变量 → `~/.pi/agent/auth.json`；密钥只存本机 userData，不入库。细节与限制见 `desktop/README.md`。

```bash
cd prototype/agent_harness/desktop
npm install
npm start
```

打包原型目录包可执行 `npm run pack`（详情与 Python 运行时打包限制见 `desktop/README.md`）。

演示步骤：

1. 打开网页版，或桌面版的 `prototype` 模式（`WEBGIS_DESKTOP_MODE=prototype`；桌面默认 `real` 模式加载的是真实 Web 版），直接说：`把成都小学 POI 做 300m 缓冲区`（也可点欢迎页里的示例气泡）。
2. 助手边说边把 POI 点位投到地图；`ask` 模式下弹出对话内的确认卡，点「批准」继续、「拒绝」保留现状。
3. 接着追问：`把缓冲区改成 500 米` —— 它沿用刚才的上下文，只调整缓冲区距离并原地更新地图图层，不重复介绍数据。
4. 再追问：`看看地图上现在有什么`，助手按当前图层用自然语言回答。
5. 也可以试「Fork」分支继续另一段对话、「压缩」整理上下文、「导出」下载 Markdown。

## 测试

```bash
python -m pytest prototype/agent_harness/tests -q -p no:cov -o addopts=""
```

## 目录

```
prototype/agent_harness/
  models.py       # AgentSession / AgentTurn / AgentEvent / PermissionRequest / EventDraft
  store.py        # SQLite 事件日志 + 会话/轮次/权限索引；fork 复制事件
  reducer.py      # 事件回放 → messages/plan/tools/subagents/artifacts/usage/context
  turn_loop.py    # TurnLoopAdapter 接缝 + MockTurnLoop（确定性 GIS 场景）
  pi_turn_loop.py # PiTurnLoopAdapter（真实 Pi RPC）+ TurnLoopRouter
  pi_extension.mjs # 原型 GIS 工具扩展（供真实 Pi 工具调用）
  harness.py      # AgentHarness：会话、流式 turn、权限等待、取消、fork/compact/export
  server.py       # FastAPI + SSE + REST API
  static/workbench.html  # ZCode 风格 Workbench 原型 UI（原版布局 + 对话时间线）
  static/panels/          # 原版 Web 面板迁移：注册表 index.js、共享 shared.js、17 个懒加载面板模块
  desktop/                # Electron 桌面壳：main.cjs / real-stack.cjs（真实栈启动器）/ preload / 打包脚本
  tests/test_harness.py
```

## 与生产架构的映射

| 原型 | 生产方向 |
| --- | --- |
| `AgentHarness` / `AgentSession` / `AgentTurn` / `AgentEvent` | 自建 Python Agent Harness 核心；替代“Pi 内部会话为权威”的现状 |
| `TurnLoopAdapter` + `MockTurnLoop` | 原型已实现 `PiTurnLoopAdapter`（真实 Pi RPC + 原型 GIS 工具扩展）；生产方向是包现有 `app/agent_pi_bridge.py` / `PiRpcClient`，接生产 ToolRegistry 与权限审批 |
| `SQLiteStore` | 迁移到生产数据库/现有 `Conversation`/`Message`/`ChatTurnRuntime` 兼容层；事件日志作为权威 |
| `PermissionRequest` / `ask/auto/plan` | 接入生产权限/审批与工具风险等级（`ToolRegistry` metadata） |
| `subagent.started` child session | 接入现有 `subagent` / `agent_swarm` / `mission_runtime`，形成 SubagentRun 树 |
| Mock GIS tools | 通过现有 Python `ToolRegistry` / HTTP / MCP 调用真实 GIS 工具（`webgis_buffer`、`webgis_layer_upsert` 等） |
| `workbench.html` | 现有 Next.js 前端重构为 Agent Workbench；TUI/CLI/MCP 复用同一 Session/Event API |

## 明确未做 / 下一步

- **真实 Pi 模式的工具仍是原型扩展**：`pi_extension.mjs` 提供确定性演示 GIS 工具（数据查看、缓冲区、叠加、分析、模型、复核、查询、代码检查），由真实 LLM 决定调用；权限门按 `turn_loop.py` 的工具副作用元数据集中判定——只有 `webgis_map_status` 声明为只读、免审批，其余工具（含 `webgis_data_inspect` / `webgis_review` / `webgis_query` / `webgis_python`）在 ask 模式下都弹确认卡，`auto` 自动批准，`plan` 自动拒绝；扩展在回调地址/令牌缺失或权限模式未声明时一律拒绝（fail-closed），Harness 对未经审批的副作用 `tool.call` 同样 fail-closed。尚未接生产 ToolRegistry / MCP 与真实数据库。
- **MockTurnLoop 不调用真实模型**：mock 工具结果是脚本化演示数据，地图上的 982 个 POI/缓冲区由前端按事件中的 `center/count` 确定性生成；适合无网络/无 Pi 时离线演示与自动化测试。
- **认证/多租户**：原型单用户本地运行；生产需复用现有 auth/tenant/session 归属与权限中间件。
- **生产级持久化/并发**：原型 SQLite 单进程；生产需事务/租约/跨实例事件总线与取消传播。
- **上下文压缩**：目前生成 compact summary 事件并重置 context 展示；真实摘要需要模型/策略接入。
- **迁移面板的数据是演示数据**：`static/panels/shared.js` 的 `DEMO` 数据与本地交互（筛选、SQL 演示、制图导出记录、Notebook 单元等）用于验证原版布局/交互已完整迁入 Workbench，尚未逐面板接入生产 REST API；「在对话中运行」已接入原型 Agent 时间线与地图，但生产工具仍待 `PiTurnLoopAdapter` 接入。
- **前端形态**：当前是零构建静态 Workbench + ES 模块面板；正式实现仍应回到现有 Next.js/MapLibre 工程，复用现有画布/地图/数据面板与类型化 API 客户端。
