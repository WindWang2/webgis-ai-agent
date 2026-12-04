# PLAN — GOAL-20261129-02 可复用空间查询、派生图层与数据探索 Harness

分支：`zcode/goal-spatial-query-views-20261129-20261129T140039Z`　BASE：`5c3d95a4f`
循环：discover → define failing/acceptance tests → vertical slice → implement → targeted tests → commit → review → next WP

## 工作包 → 验收 → 依赖

### WP0 基线与共享修复（先行）
- ADR 撞号最小根因修复（0306×2 → 重编号其一，单独 commit）
- 基线：`ruff check`（改动范围）+ `tests/test_adr_numbering_contract.py` 转绿 + 本线最小旅程可跑
- 验收：仓库级 ADR 契约测试 3/3 passed

### WP1 查询定义与语义目录
- `app/services/spatial_query_views/definition.py`：查询定义 typed 模型（pydantic）
  - 源：session ref（source_ref + content_revision 钉版）
  - 谓词：属性谓词复用 feature_pages 词表与语义（evaluate_where 同口径）+ **空间谓词**
    `within | intersects | touches | distance_within`（精确子集，几何 = GeoJSON geometry，
    distance 必须米 + 显式 CRS（ECEF/等面积近似口径如实披露），bbox 仅作预筛披露）
  - 参数化：`params` 类型化占位（number/string/string_list/date），默认值，引用语法 `${param}`
  - 约束：AST 深度/节点数/参数长度/geometry vertices/最大行/扫描预算（复用并扩展 feature_pages 常量纪律）
  - 编译：canonical fingerprint（stable json + sha），资格检查 typed receipt（unknown field / type mismatch / unsupported predicate 拒绝）
- 测试：属性谓词与 feature_pages.evaluate_where 对拍（metamorphic：同一 AST 走两实现同结果）；
  空间谓词 oracle 用手算小样本；fingerprint 稳定性/差异性

### WP2 查询计划与精确执行
- `app/services/spatial_query_views/execute.py`：
  - 计划：pushdown 部分（bbox 预筛 + 属性下推走 feature_pages 扫描）+ 精确几何余量（shapely prepares/bench）
  - CRS：源 CRS 声明（session ref descriptor）；几何谓词在显式 CRS 平面执行；跨 CRS 输入 typed 拒绝或显式变换记录
  - 证据：scanned / matched / rejected（无效几何）/ budget_stopped 计数保留
  - 取消/预算：Windows 预算复用 feature_pages 纪律；持久执行走 worker（复用 durable jobs）
- 测试：SQLite/GeoJSON fixture 全口径（零结果、null 三值、中文字段、反经线、重复 id、无效几何、时区字符串窗口）；
  100k 要素规模测试（预算与分页正确性）；PostGIS 实测若无服务 → blocked 记录

### WP3 持久化视图、参数化与物化
- `app/services/spatial_query_views/store.py`：命名视图存储（复用项目资产/会话资产的既有持久资源服务——
  以探索报告为准选定；definition + params + 编译 receipt + fingerprint + snapshot refs）
- 物化：`materialize` → 新 ref（不覆盖源）；幂等（同 definition+params+source revision → 同 content）；
  源 revision 前进 → stale；preview 零突变；diff（新增/删除/变化计数）显式确认后切换
- 测试：幂等、stale、diff 正确性、重启可加载（持久存储真介质）、revoke 后 fail-closed

### WP4 双入口
- `app/tools/spatial_query_view_tools.py`：最小工具面
  `webgis_query_view_inspect / plan / preview / materialize / refresh / list / delete`
  （注册进 ToolRegistry，tier-2，参数严格，返回有界 receipt + ref）
- UI：条件构建器面板（字段选择、AND/OR、空间范围取自 selection/bbox、样例、预览、另存、刷新、来源披露）
  + 地图派生层（MapSpec UpsertLayer 经既有 CAS）+ 表格（复用 paged-table-data）
- 测试：工具 schema/资格；UI vitest；地图与表格 id 对应

### WP5 视图产品模板与 evidence
- 3 模板：属性+空间交集 / 区内同类实体参数筛选 / 时间区间+空间范围
- evidence：谓词/版本/分母进 bounded evidence（只消费既有 evidence/legend 模板接口）
- 测试：模板实例化 → 与手写 definition fingerprint 等价；legend/条件说明由实际 ref 生成

### WP6 真实旅程与规模
- J1（成都小学+区县 fixture）：圈选→筛选→保存→物化→图层/表格/统计→改条件→旧 snapshot 不变→导出
- J2（两版本源）：源字段变化 + ref revoke → 提醒/阻止；preview 无 mutation；重启可加载
- J3（100k+）：分页/索引/精确谓词 oracle、反经线、CRS、并发刷新、取消、游标过期、注入对抗
- 至少 1 条真实 Pi + browser（vendored rpc-entry + 真实 dispatch + stub LLM）+ 普通 UI 链路
- 性能：首次/重复查询/分页/内存、索引命中与扫描数（同基线对照）

### 完成门槛
- 本线完成条件（任务书 §7）逐条对照 TESTS.md
- 独立 review R1→fix→R2→R3 全关
- `scripts/ci-local.sh --fast` + 改动范围 pytest + ruff + 前端 lint/typecheck/vitest(+build 如有 UI 变更)
