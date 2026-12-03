# OWNERSHIP — GOAL-20261201-01-PI-NATIVE-COMPOSITION

## 本线主权（可改）

- Pi extension/bridge 层的 native composition：`app/agent_pi_bridge.py`、`app/services/chat/pi_rpc_client.py`、`app/pi_native_surface.py`、`app/pi_result_abi.py`、`app/pi_event_mapper.py`、`app/pi_turn_*.py`、`app/pi_interaction_envelope.py`、`app/pi_ui_protocol.py`、`app/pi_runtime_interaction.py`、`app/pi_bridge_surface_gate.py`、`app/pi_capability_epoch.py`（additive）
- `app/extensions/webgis-tools/index.mjs`（Pi extension 注册面，additive）
- 既有执行证据的 additive 投影：turn_journal 投影字段、dispatch receipt 附加字段（不改变既有字段语义）
- 相应 chat UI：`frontend/lib/chat/`、`frontend/components/chat/`（父子调用分组、摘要/展开）
- 本线新增测试与 fixture；`docs/PI_RUNTIME_CONTRACT.md`、`docs/PI_UPSTREAM_COMPAT_MATRIX.md` 相关小节更新
- planning/GOAL-20261201-01-PI-NATIVE-COMPOSITION/

## 共享文件（最小 append/接线，改动前先看 concurrent diff）

- `app/services/tool_dispatch_service.py`（如需 admission/budget 挂点）
- `frontend/messages/zh-CN|en-US/*.json`（新增 key append，不动他人 key）
- `src/app`? — 不涉及（那是 rs-studio C++ 线，与本项目无关）

## 回避主权（不改）

- #2314（open draft）属性表全部文件：`frontend/lib/attribute-table/*`、`frontend/components/table/attribute-*`、`frontend/components/data-delivery/delivery-dialog.tsx`、`frontend/components/map/map-components/table-panel.tsx`、`app/api/routes/upload.py`、`app/services/data_ingest/geojson_guard.py`、`frontend/e2e/journeys/j53-attribute-workbench.journey.ts`、`frontend/messages/*/dataDelivery.json`、`frontend/messages/*/table.json`、`frontend/lib/hooks/use-result-descriptor.ts`、`frontend/lib/results/types.ts`、`frontend/lib/map-components/{paged-table-data,table-data}.ts`、`frontend/lib/temporal-map/linkage.ts`（谨慎：最后四个为共享文件，若必须接线需 diff 审查避免冲突）
- 文件目录/数据语义/插值/版式主权（#2311、#2315 等线）：只消费现行入口
- domain 生产算法（app/services 下 GIS 核心算法）、MapSpec 语义、渲染器
- vendor/pi 非 01 线不改（本线即 01 线：仅当 WP01 审计证明必要升级时按纪律评估，默认 pin 不动）
- 其他 worktree、其他分支、主 checkout（`webgis-ai-agent` 目录）、CI workflow 保护

## Subagent 槽位

- A 领域正确性与契约：可实现独占子模块（组合资格/typed 子调用语义/预算记账核心）
- B 真实前后端/测试与性能：独占子模块（E2E 旅程测试/性能基准）
- C 独立审查：只读，不实现，R1 全 diff 审查 + R2 复核
