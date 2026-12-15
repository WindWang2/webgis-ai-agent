# 年鉴与本地制图工作台（Yearbook Local Cartography Workbench）用户指南

> 状态：与代码同步（2026-12-12）。决策依据见
> [ADR-0340](../adr/0340-yearbook-local-cartography-workbench.md)（产品面边界 /
> 三模板口径 / QA 原因码 / 审批接入 / 回滚语义）；审批流与 QA 8 门见
> [ADR-0338](../adr/0338-atlas-v5-workflow-v5-sharing-approval-cost.md)。

English version: [yearbook.en.md](yearbook.en.md)

## 年鉴工作台是什么

年鉴工作台把**本地年鉴数据**（县域面板 2000–2024 年 × 千级县、乡镇卷
2014–2025 出版年）做成一条从「查数」到「出版」的完整产品链：

```
指标目录 → 批量查询 → 专题制图模板（分级 / 占比 / 排名）→ 批量出图
        → 质量门报告 → 图集审批流 → 发布版本指针 → 回滚
```

所有数据都在本地库（`data/yearbook/yearbook.sqlite`），不出网；产物
SVG 走既有导出下载面。

## 前置：年鉴库入库

年鉴库需要先本地入库（一次性）：

```bash
python manage.py yearbook-ingest
```

库未生成时，目录 / 查询 / 地区端点都**诚实降级**（返回
`available=false` 与入库提示），不会给假空目录。

## 如何使用（UI 工作台，推荐）

地图工作台 → 制图模式 → 制图排版侧栏 → 「**年鉴制图工作台**」分区：

1. **指标目录**：打开即加载全量目录；搜索框按指标名子串过滤。乡镇卷
   15 个内置指标（带单位），县域面板动态词表（入库时从 xlsx 列名
   生成）。点指标卡片选中（目录 / 查询 / 出图三处共享同一选中态）。
2. **批量查询**：填地区（省 / 市名或 6 位 adcode）与年份 → 查询 →
   结果表 + 原生 SVG 迷你条形图预览（值降序前 12）。
3. **专题制图与批量出图**：选模板（分级图 / 占比图 / 排名图）→ 填
   地区列表（逗号分隔多地区）与年份 → 「出图」。出图是异步 durable
   作业，状态行实时轮询；完成后显示：
   - **逐图产物**（每图一份 SVG 下载引用）；
   - **质量门报告**（`yearbook_qa_report.v1`）：通过 / 未通过 + 逐图
     原因码（failure 红 / warning 黄，悬停看明细）。
4. **审批与发布**（复用图集审批流）：出图 job 完成后走「提交评审 →
   批准 → 发布」（draft → review → approved → published，动作按状态
   启闭）→ 「发布版本」建发布版本指针（v1、v2…）。
5. **回滚**：当前发布版本行上有「回滚到上一版本」按钮；回滚 = 以上一
   版本内容建**新版本行**（历史不删，血缘 `rollback_of` 留痕）。首版
   不可回滚（typed 409）。

## 三模板口径

| 模板 | 输出 | 分级口径 |
|---|---|---|
| 分级图（choropleth） | 指标接到行政区面的 fill 分级图 + graduated 图例 | 分位数分级（quantile class breaks，既有口径）；批量模式同指标跨区域**共享断点**（可比） |
| 占比图（share / donut） | 各区域指标占总量的百分比环图 | 无分级；总量 ≤ 0 typed 拒绝（占比无定义） |
| 排名图（ranked / bar） | 值降序条形图（有界 12 类，超额显式披露） | 无分级 |

**确定性**：同输入两次出图输出逐字节相同（模板层零时间戳/零随机源）。

## 质量门原因码（不假成功）

| 原因码 | 含义 | 严重度 |
|---|---|---|
| `choropleth_zero_variance` | 全部非空值相等——无有效分级，**不产假图例** | failure（阻断发布） |
| `choropleth_null_dominant` | 非空值占比 < 50%（分级仍基于真值） | warning（披露） |
| `choropleth_outlier_dominant` | max ≥ 10×median（分级被极值主导） | warning（披露） |
| `label_collision` | 全量标注要素超预算（预计遮挡） | failure |
| `ramp_low_contrast` | 相邻档 / 白底对比度不足（WCAG 口径） | failure |
| `share_total_nonpositive` | 指标非正值合计 ≤ 0，占比无定义 | 提交期 typed 400 |
| `ranked_capped_12` | 排名类目 > 12 显式截断 | warning |

发布门禁 = 图集审批 QA 1–8 门 **+** 年鉴 QA 全过（双门禁同源复核，
任何一段证据缺失都拒绝发布）。

## REST 面（与 UI 同链）

| 端点 | 用途 |
|---|---|
| `GET /api/v1/yearbook/indicators?q=` | 指标目录（双数据集 + 年份范围） |
| `GET /api/v1/yearbook/query?dataset=&region=&year=&indicators=` | 批量查询（空过滤 typed 400） |
| `GET /api/v1/yearbook/regions?q=&dataset=` | 地区目录搜索 |
| `POST /api/v1/yearbook/batch` | 批量出图提交（durable job，幂等） |
| `GET /api/v1/yearbook/batch/{id}` | 状态与结果（逐图产物 + QA + 审批态 + 版本族） |
| `POST /api/v1/yearbook/batch/{id}/publish` | 发布版本指针（双门禁） |
| `GET /api/v1/yearbook/publications/{id}` | 版本详情 + 审计时间线 |
| `POST /api/v1/yearbook/publications/{id}/rollback` | 回滚到上一发布版本 |

审批四动作走既有 `/api/v1/atlas/jobs/{id}/approvals/*`（不重复建面）。
全部端点需认证（auth-enforcing）；scope 为 `gis:read` / `gis:write`。

## 与 Agent 工具的关系

`query_local_yearbook` / `map_local_yearbook_choropleth` 等 LLM 工具与
REST 面共用同一服务层（`local_yearbook.py` / `local_cartography/**`）
——工具产出的分级口径、披露码语义与工作台一致。
