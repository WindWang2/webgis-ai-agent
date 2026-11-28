# Overlap / Ownership 排重

## 结论：无在途重叠

- Open PR #2295（GOAL-20261128-03 制图验收）：文件集
  `app/{api/routes,services,tools}/cartography_acceptance*`、
  `export_lineage`、`mixed_map_export`、`acceptance-panel` 前端——与本线
  `gis_situation/view_history`、`interaction_ir` additive 键、历史 UI 零
  交集。
- 本地并行 worktree（20261128 批）：pi-v170-gis-host（vendor/pi）、
  spatial-support-scale（科学算法）——均不触 interaction IR / situation /
  前端工作台历史面。
- #2275 scenario harness（已合并）：候选/锁定/采纳是「多方案推演」域；
  本线视图历史不复制其 registry 之外任何语义（仅复用其 map_state 注册表
  存储模式）。

## Ownership 声明（本线独占）

- `app/services/gis_situation/view_history.py`（新建，视图史投影/解析）
- interaction_ir `viewport_settled` 载荷 additive 键 `origin`（contracts +
  manifest 双闸 + 前端 bus 同步）
- situation `geographic.view_history` additive fact + 投影渲染
- REST `/chat/sessions/{sid}/view-history*` 端点族
- 工具 `webgis_view_scope` / `webgis_view_restore` / `webgis_view_anchor`
- 前端视图历史面板 + i18n 词条 + journey

## 共享文件改动面（additive 最小）

- `app/services/gis_harness/interaction_ir/contracts.py`（+origin 键）
- `app/services/gis_harness/interaction_ir/projection.py`（viewport 视图
  透传 origin； additive）
- `app/services/gis_situation/contract.py`（GeographicContext additive
  field，default_factory=unknown 兼容旧构造）
- `app/services/gis_situation/projection.py` / `compiler.py`（事实渲染）
- `app/main.py`（路由注册一行）
- `frontend/lib/interaction/{bus.ts,contract.ts,contract-manifest.ts}`
- `frontend/components/…`（面板挂载点）、`frontend/lib/api/…`（client）、
  i18n 词典
