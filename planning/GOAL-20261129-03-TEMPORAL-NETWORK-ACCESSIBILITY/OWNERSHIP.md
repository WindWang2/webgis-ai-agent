# OWNERSHIP — GOAL-20261129-03｜时变交通网络线

## 独占新增（本线拥有）

| 路径 | 内容 |
|---|---|
| `app/services/network/temporal/` | 时间网络子包：契约（时区/服务日/时刻表/FIFO 边成本）、GTFS 最小导入、CSA 公交求解、time-dependent Dijkstra、分时可达性 |
| `app/tools/temporal_network_tools.py` | 新工具文件（不动 `network_tools.py` 既有 10 工具），经 `@tool(registry, ...)` 注册 |
| `tests/unit/test_temporal_network_*.py`、`tests/test_network_temporal_*.py` | 本线单测/契约/旅程测试 |
| `tests/fixtures/temporal/` | 合成 GTFS/网络 fixture（明确标注合成与版本） |
| `frontend/components/network/temporal-*`、`frontend/lib/network/temporal-*.ts` | 前端时变子面板与 API 客户端（新增文件） |
| `frontend/e2e/journeys/j20-network-temporal.journey.ts` | 本线 journey（registry 加性登记；mock 档已跑通，real-Pi 档 not_run——开发机无 Redis/Celery/Pi rpc 栈） |
| `docs/adr/0307-temporal-network-accessibility.md` | 本线 ADR（0307 = 当前最高 0306 撞号后的下一个空号） |
| `planning/GOAL-20261129-03-TEMPORAL-NETWORK-ACCESSIBILITY/` | 本线台账 |

## 加性最小接线（共享文件，只加不改语义）

| 文件 | 改动 |
|---|---|
| `app/tools/__init__.py` | +1 注册行（`app.tools.temporal_network_tools`） |
| `app/lib/gis/algorithms/network.py` | 追加 `network.temporal_*` 算法 id（不动既有 id） |
| `app/lib/gis/capabilities/network.py` | 追加能力声明（同上） |
| 前端导航/i18n root、journey registry | 加性条目，不重排既有行 |
| `app/api/routes/*` | 如需 REST 面则新建 route 文件 + main.py 一行挂载；优先纯工具面 |

## 只读消费（不改）

`app/services/network/{graph_builder,snapping,routing,od_matrix,service_area,accessibility,allocation,facility,engine,models,contracts,scale_guard}.py`、`app/services/jobs/*`（submit_durable_job / durable_job worker 上下文）、ToolRegistry / ToolDispatchService / pi_native_surface、`frontend/lib/map-kit/renderer.ts`、frame/temporal/series 接口（消费不修改）、Playwright 基建与 LLM stub。

## 明确不触碰

moving_object、spatial_decision、geocompute、raster、Pi host / turn-context / vendor/pi、地图模板内核、chinese_maps（高德透传族）、其他 25 个 worktree、master、CI workflow。

## 已知共享基线（本线只记录不修复）

- `tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event` 在 BASE_SHA 红（attachment_receipt/model_status/turn_context_receipt 未登记 CHAT_EVENT_TYPES；#2298 披露并复验仍在）
- `scripts/check_generated_staleness.py` 报 docs/quality、docs/science、api docs 漂移（跨线合并累积；本线承诺新增工具的生成物同步刷新，不代他线重生成）
