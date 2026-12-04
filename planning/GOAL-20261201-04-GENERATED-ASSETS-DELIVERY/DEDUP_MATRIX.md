# DEDUP MATRIX — 排重证据

## 检索动作（2026-12-01）

- `git fetch origin --prune`；`origin/master = bdda4a03c`（含全部已合并线）
- `gh pr list --state open --limit 100` → 仅 #2314（属性表，回避集见下）
- `gh pr list --state merged --limit 30` → #2311（生成文件目录）/2312/2313/2315 等
- #2311 reviews/comments：**0 条**（无未消化 review 发现）
- `git ls-tree origin/master vendor/pi` → pin `fb0fe823`（01 线 Pi host 上一版本已合并，vendor 不动）

## 工作包排重判定

| WP | 现状证据 | 判定 |
|---|---|---|
| WP01 生产者清单 | #2311 只接 5 producer（`parse_file_id` 白名单）；atlas/temporal/batch/publication 未接（其 routes/store 独立存在） | deepen（增量接入，非重做） |
| WP02 目录覆盖 | `catalog.list_session_files` 聚合仅五源；multi-member 仅 delivery | missing→新增 adapter |
| WP03 版本身份 | tickets 无 revision claim；export 有 revision/replaces（registry）但票据/兑换不锚定 | missing→新增 |
| WP04 票据权限 | s: 绑定 digest 兑换不复核（#2311 明示残留）；无版本绑定 | deepen |
| WP05 批量收取 | `batch.py` 逐文件收取已有；无 group/选择性成员收取 | deepen |
| WP06 预览 | text/geojson/image/pdf 已有；无 manifest/CSV-bounded-rows/缩略图元信息扩展 | deepen |
| WP07 生命周期/跨会话 | lifecycle 投影已有；项目范围目录仅 delivery（`_project_delivery_items`） | deepen |
| WP08 UI | panel + artifact center 已有基础（#2311）；无 group/版本/选择性收取 UI | deepen |
| WP09-10 测试 | #2311 journeys 29 passed；需新增 atlas/temporal/batch/版本/rotate 旅程 | missing→新增 |

## #2314 avoid-list（open PR，属性表线 — 全部回避）

`app/api/routes/upload.py`、`app/services/data_ingest/geojson_guard.py`、
`frontend/components/data-delivery/delivery-dialog.tsx`、`frontend/components/map/map-components/table-panel.tsx`、
`frontend/components/sidebar/data-sources-tab.tsx`、`frontend/components/table/**`、
`frontend/lib/attribute-table/**`、`frontend/lib/map-components/paged-table-data.*`、`frontend/lib/hooks/use-result-descriptor.ts`、
`frontend/e2e/journeys/j53-attribute-workbench.journey.ts`、`frontend/messages/{zh-CN,en-US}/table.json`、
`tests/test_upload_geojson_decimal_regression.py`、planning/GOAL-20261130-03-*。

（`dataDelivery.json` i18n 也在 #2314 集内 —— 本线 generatedFiles i18n 用独立 key 文件，不相交。）
