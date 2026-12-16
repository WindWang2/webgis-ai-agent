# ADR-0340：年鉴与本地制图工作台——指标目录与批量查询产品化、专题制图模板（分级 / 占比 / 排名）、批量出图、质量门、图集审批接入与发布回滚

**Date:** 2026-12-12
**Status:** 已实现
**Branch:** `zcode/p3-yearbook-local-cartography-workbench-20261212-55aff956`
**Baselines:** ADR-0338（图集 v5 审批流 / QA 报告对比）· ADR-0336（图集 v4 / QA 8 门）· `origin/master` `55aff956c`

## Context

年鉴能力在 #2409/#2410 之后只有**后端服务与工具**，没有产品面：
`app/services/local_yearbook.py`（929 行批量查询 / 分级图）与
`app/tools/local_stats.py`（4 个 LLM 工具）之外，没有 HTTP 路由、没有
前端组件、没有用户文档。县域面板数据（2000–2024 年 × 千级县 × 动态
指标词表）与乡镇卷（2014–2025 出版年 × 15 内置指标）缺三块能力：

1. **目录与查询无 REST 面**：指标目录（双数据集词表 + 年份范围）、
   批量查询（region/year/indicators 下钻）、地区目录搜索都只在服务层；
2. **专题制图无模板**：分级图只能经 LLM 工具 `map_local_yearbook_choropleth`
   单次调用，占比 / 排名两类模板缺失，无批量出图与质量门；
3. **无发布语义**：批量产物没有版本指针、审批流接入与回滚。

## Decision

### WP1 指标目录与批量查询产品化

`app/api/routes/local_yearbook.py`（新文件，`app/main.py` 仅 +1 行
`include_router`）：

- `GET /yearbook/indicators?q=`：双数据集目录（乡镇卷 15 内置指标
  `INDICATOR_UNITS` + 县域面板动态词表 `panel_indicators` meta），年份
  范围 = DB DISTINCT 推导；指标名子串过滤；
- `GET /yearbook/query?dataset=&region=&name=&year=&year_from=&year_to=&indicators=&limit=`：
  复用 `query_county_panel` / `query_township`（`limit` 钳 [1,2000] 既有
  口径）；**空过滤 typed 400** `yearbook_query_filter_required`（沿
  #2409 修复的拒绝语义）；非数字 region = city 语义优先、0 命中回退
  province（与工具面 `region_level` 双档同语义）；
- `GET /yearbook/regions?q=&dataset=&limit=`：服务层新增
  `search_regions`（DISTINCT 去重 + adcode 序；ESCAPE LIKE 字面量匹配，
  与 #2409 修复面板 LIKE 通配注入面同纪律）。

全部端点 `Depends(get_current_user)`（auth-enforcing）+ 显式
`response_model`；scope 矩阵域表新增 `"yearbook": ("gis:read", "gis:write")`
（生成器对未知域 SystemExit，域规则是正规机制）。

### WP2 专题制图模板（`app/services/local_cartography/templates.py`）

三构造器（`TEMPLATES` 闭词表 + `build_map` 分派，词表外 typed 400）：

- `build_choropleth`：**复用** `build_yearbook_choropleth`（行政区连接 +
  quantile class breaks 既有口径，不新造算法）→ MapSpec 草稿（fill 层
  `paint.fill-color` = 仓内 `{"method": "step"}` 表达式 + `graduated`
  legend_spec + `label` top_n 标注）。`shared_breaks` 参数：批量面以
  同指标全体区域值集统一断点（跨区域可比）；
- `build_share`：占比图（donut）——屏幕空间 `chart_panel` 组件
  （`options.chart` 载荷契约，`svg_charts.render_chart_panel` 消费），
  各区域指标占总量的百分比（4 位舍入）；总量 ≤ 0 → typed
  `share_total_nonpositive`（占比无定义，不假绿）；
- `build_ranked`：排名图（bar）——值降序、12 类帽（与
  `svg_charts.MAX_BARS` 同值）超额显式披露 `ranked_capped_12`。

**确定性红线**：同输入两次输出 JSON 逐字节相同（区域键排序、值集
排序、草稿零时间戳/零随机源；时间戳只出现在产物层）——三模板各有
专项测试。

**诚实披露红线**：零方差（全值相等）→ `choropleth_zero_variance` 且
`legend_spec=None`（**不产假分级**——既有 `_quantile_breaks` 对全等值集
会编造 `[v, v+1]` 断点，模板层拦截）；空值主导（非空 < 50%）/
极值主导（max ≥ 10×median 且 n≥4）→ 披露码 + 分级仅基于非空真值。

编译走**既有链**（`mapspec_to_svg.compile_mapspec_to_svg`，纯函数、
inline GeoJSON 无网络依赖），零新渲染器。

### WP3 批量出图（`app/services/local_cartography/batch.py` + `tasks.py`）

- 提交：`normalize_batch_request`（regions ≤50 × indicators ≤20，
  图数帽 200；词表/帽/年份 typed 400）→ `submit_durable_job`（幂等键 =
  规范化 spec；`JobKind.yearbook_batch` 纯加性枚举成员，沿 G23 起的
  「新 kind 纯加性」成文惯例）；REST `POST /yearbook/batch` 经
  `use_origin(JobOrigin(...))` 注入归属（creator_id 落列，与 atlas 提交
  面同纪律）；
- 执行：Celery 薄壳 `run_yearbook_batch`（照 `run_atlas_export` 同模式，
  `durable_job` 上下文承载认领/取消/进度/终态）；逐图「查询 → 模板草稿 →
  QA → SVG 编译 → 落盘」，产物原子写 exports 根 + `.owner` 侧车
  （下载路由 fail-closed 所有权事实源，同 atlas executor）；**批次索引
  清单** `yearbook-<job>-index.json` 同款落盘；
- 逐图失败**不炸 job**：图级失败记录（error_code + detail）在案，job 照
  常完成交付证据，发布被门禁拦截（诚实降级，不假成功）；
- 状态：`GET /yearbook/batch/{id}`（`DurableJobStore.get_for_owner` 归属
  判定，非属主 404 不泄露存在性；审批态只读投影 + 版本族投影）。

### WP4 质量门（`app/services/local_cartography/qa.py`）

结构化报告 `yearbook_qa_report.v1`（`passed` + 逐图 issues + summary），
原因码闭词表（`DISCLOSURE_CODES` 单一事实源，模板层产码、QA 层消费）：

| 原因码 | 判定 | 严重度 |
|---|---|---|
| `choropleth_zero_variance` | 全部非空值相等 | **failure**（阻断发布） |
| `choropleth_null_dominant` | 非空占比 < 50% | warning（披露不阻断） |
| `choropleth_outlier_dominant` | max ≥ 10×median 且 n≥4 | warning |
| `label_collision` | label mode=all 且要素 > 24 | **failure** |
| `ramp_low_contrast` | 相邻档对比 < 1.15 或最浅档白底 < 1.2（WCAG 相对亮度，`palettes.contrast_ratio`） | **failure** |
| `share_total_nonpositive` | 占比无定义 | warning（提交面 typed 400 在先） |
| `ranked_capped_12` | 排名类目截断 | warning |

**失败项逐条披露原因码，不假成功**：`passed=False` ⇔ 存在 failure 级
issue（判定与 `SEVERITY` 映射同源）。词表外码一律按 warning 诚实透传
不吞。

### WP5 图集审批流接入（draft → review → approved → published）

**零重造**：审批四动作直接复用 `/atlas/jobs/{job_id}/approvals/*`
（ADR-0338 既有 REST；`_approval_target` 对 job kind 无限定，yearbook
batch job 行即统一 durable 表 `analysis_tasks` 行）。yearbook 增量：

- 发布端点 `POST /yearbook/batch/{job_id}/publish` 建
  `YearbookPublication` 版本行（**双门禁**）：① 审批面 —— approval 行
  已 `published`（8 门在 atlas publish 已判）；② 年鉴面 ——
  `qa_gates_ok(result_summary)` **同源复核** + `yearbook_qa.passed`（不
  信任跨表状态）；门禁失败 422 `yearbook_publish_qa_failed` / 审批未发
  布 409 `yearbook_publish_not_approved`；
- product = batch job 派生 `yb-{job_id}`（同 job 的多次发布/回滚共享
  版本族，version 递增）。

**8 门年鉴语义映射**（执行器 `_gate_verdict`，字段名 =
`approval.QA_GATE_FIELDS` 权威词表直 import 零漂移）：`ordering_ok` =
落图序 == 提交序；`classification_consistent` = choropleth 同指标图共享
统一断点（占比/排名无分级，语义空真）；`comparability_disclosed` = 每图
披露记录在场；`index_page_present` = 索引清单落盘；
`sheet_grid_complete` = items 全覆盖；`label_overrides_consistent` =
批量面无图级覆写通道（恒真，证据 = 无通道）；`preflight_passed` =
年鉴 QA 无 failure 级问题；`page_count_match` = 期望图数 == 落盘图数。

### WP6 发布回滚（revert 语义）

**版本指针**：`yearbook_publications` 表（迁移 `0120_yearbook_local_cartography`，
原领 `0119_yearbook_local_cartography` 后按 alloc 制度改号，见 CHANGELOG 0.1.13
stamp 指引；additive 幂等）——`(product_id, version)` 唯一、`is_current` 单列当前
指针（`AtlasTemplate.is_latest` 同款）、`snapshot` 冻结发布快照
（`yearbook_publication_snapshot.v1`：地图清单 + QA 摘要 + 门证据）。

**回滚 = revert**（照 lakehouse `rollback_branch` 先例，历史只增不减）：
`POST /yearbook/publications/{id}/rollback` 以上一发布版本（version 序
次高、status=published）的**快照内容建新 version 行**，
`rollback_of` 指向被回滚到的版本行（血缘），`is_current` 翻转；被回滚
版本保留（status=published 记录、is_current=False）。再次回滚按版本序
继续前移（v2→v3=v1 内容 → v4=v2 内容，revert-by-version-order）。
typed 拒绝：无上一发布版本 409 `yearbook_rollback_no_previous`（首版
不可回滚）；目标非当前版本 409 `yearbook_rollback_not_current`。

**审计**：`yearbook_publication_events`（append-only，闭词表
`publish` / `rollback`；actor / from_version / to_version / detail 入账）
——列形状照 `AtlasApprovalEvent`，**独立表独立词表**（P4 的
atlas_approval 模型与 CHECK 词表零接触）。

### WP7 前端工作台（`frontend/components/yearbook/**`，零新依赖）

`yearbook-workbench.tsx`（容器，挂载于制图侧栏 map-studio-tab 一处
StudioSection）= 指标目录（搜索 / 双数据集分组 / 年份范围）+ 批量查询
结果表（th scope 语义 + 原生 SVG 迷你条形图 `yearbook-mini-chart.tsx`，
值降序有界 12 + `role=img` aria 摘要）+ 批量出图面板
（`yearbook-batch-panel.tsx`：模板 radiogroup / 参数表单 / 提交 / 轮询 /
QA 报告逐码披露 / 审批四动作按状态启闭 / 发布 / 回滚）。API 客户端
`frontend/lib/api/yearbook.ts`（snake_case 契约，审批动作复用
`lib/api/atlas-jobs` approvals 客户端）。i18n 命名空间 `yearbook`
（`messages.ts` 最小注册，zh-CN / en-US 同键集，key-completeness 闸）；
键盘可达（原生控件 tab 序 / Enter 提交 / aria-pressed / role=radiogroup）。

### WP8 旅程（mock 档）

`j73-yearbook-choropleth`（选指标 → 批量查询 → 分级图模板 → 单图出图 →
QA 报告）与 `j74-yearbook-batch-approve-rollback`（批量出图 → QA 披露码
→ 审批流 → 发布 v1 → 首版回滚 409 → 再发布 → 回滚 revert v3），
`registry.ts` 末尾 2 行，均 `@smoke`。

## Boundaries（本波明确不做）

- **不做**自定义色带编辑器（palette 固定走 `COLOR_PALETTES` 词表）、
  服务端 headless MapLibre（编译面 = 既有 `mapspec_to_svg`）、跨组织
  共享（发布版本行不设 visibility 语义）；
- **不重复建**审批四动作端点（复用 ADR-0338 面）；不触
  `atlas_batch/**` 与 `atlas_approval` 模型（审批/事件服务函数只读复用）；
- `app/main.py` 仅 +1 行；`messages.ts` 仅命名空间注册；registry 仅
  末尾 2 行；无前端依赖变更（`package.json` / lockfile 零 diff）；
- 不做 yearbook 产物在线渲染预览（前端图表为查询结果的屏幕空间预览，
  产物 SVG 走既有下载面）。

## Consequences

- 批量出图 QA 报告对空值 / 零方差 / 极值三种数据各给出披露码；零方差
  阻断发布（不假分级），空值 / 极值披露不阻断（分级基于真值）；
- 同一 batch job 可多次发布（显式动作显式入账）——版本族
  `(product_id, version)` 单调递增，回滚是 revert 新行；
- 审批流 = 唯一发布前置（draft → review → approved → published），
  发布双门禁对 8 门 + 年鉴 QA **同源复核**，任何一段证据缺失都拒绝
  （诚实降级）；
- 后续方向：choropleth 产物地图级预览（前端 inline 渲染）、发布版本
  跨 job 归并（product 显式键）、回滚到任意历史版本（当前仅上一版）。
