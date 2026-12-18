# ADR-0352：数据访问契约收尾——cursor 分页不变量与截断披露、total_matching 默认值治理、PMTiles 元数据读取、公开数据源健康与缓存观测面

**Date:** 2026-12-19（基线 2026-12-18/19）
**Status:** 已实现
**Branch:** `zcode/p5-data-access-contract-pmtiles-health-20261218-e0d31b89`
**Baselines:** ADR-0343（分页四字段契约）· ADR-0094（Data Fabric V2 additive 字段）· #2462（公开 API 会话缓存与 provider 健康记账）· origin/master `fe917e044`

## Context

12-14 数据访问波（ADR-0343 / GOAL-20261214-P4 review F-1）披露两项遗留，另有
两项能力缺口：

1. **cursor 分页契约漂移（P2-F-1 遗留）**：只支持游标分页的端点
   （`GET /data-fabric/catalog/{item_id}/features`，`page_kind="cursor"`）在
   local_file 与 gpkg 适配器上出现 `has_more=True ∧ next_cursor=None` ——
   适配器按 ADR-0343 诚实报告「还有后续行」（offset 语义），但 cursor 端点
   无法翻译成游标；前端虽能安全终止，却把「还有后续数据」渲染成未截断。
   route docstring 宣称的「诚实降级」从未在代码层强制。
2. **`QueryResult.total_matching` 默认值历史包袱**：schema 默认 `0` 使
   「未赋值」与「可证零命中」不可区分；实测 pmtiles/wms/s3/generic 四条
   路径静默回落 0（pmtiles 的 evidence 里报 1、契约字段却是默认 0 ——
   现成的不一致证据）。
3. **PMTiles 元数据延期**：`PMTilesAdapter` 按 v3 spec 解析 127 字节头并
   服务瓦片字节，但 metadata 段（spec §5：UTF-8 JSON）从未读取；
   `describe()` 真实端点没有 vector_layers/attribution，CONTEXT.md 记
   「PMTiles metadata is deferred to the 后续 Adapter queue」。
4. **公开数据源健康无前端证据面**：#2462 引入 `public_api_cache` 与
   `provider_health`（含 fabric bridge），但没有任何 HTTP 只读投影，
   前端只在开发环境地图探针里有间接证据。

## Decision

### 1. Cursor 分页不变量与截断披露（route/manager 两面统一）

- 不变量：**cursor 分页查询的应答满足 `has_more=True ⇒ next_cursor 非空`**。
  判据 = `page_kind=="cursor"` 或携带 `cursor` extras（与 normalize 的
  CursorPage 分支同口径）。
- 强制点：manager 两条查询漏斗（`query_catalog_item` /
  `query_catalog_item_async`）在 `enforce_result_bounds` 后统一套
  `apply_cursor_page_invariant`（`query/cursor_contract.py`）；工具面
  `query_dataset`（`data_fabric_tools.py`）的 cursor 分支经
  `execute_query` 后同口径套用 —— REST 与工具查询面同源。物化分页泵
  （`_paginate` 策略页）不经此强制：泵以自身 checkpoint/budget 判定续页
  （聚合结果的 `has_more=not complete` 由泵构造），cursor 适配器策略页
  不受降级影响。
- 违反时的诚实降级：`has_more=False, truncated=True,
  truncation_reason="cursor_unavailable"`，metadata 记
  `cursor_disclosure{downgraded, reason, adapter_has_more}`；绝不伪造游标。
- **作用域（重要）**：不变量只在 cursor 分页查询上强制。offset 分页的
  `has_more=True ∧ next_cursor=None` 是合法 offset 语义（客户端以
  offset+limit 续页），不得降级——否则正常 offset 翻页被错误截断。
- `truncated` 的分层语义：ADR-0343 的 `truncated == has_more` 描述的是
  **适配器级**取值规则；本 ADR 在 cursor 端点响应面引入的是**端点级派生
  披露**（数据未取全且本端点不可继续翻页）。两层各管各面，不互改。
- 契约字段：`QueryResult.truncation_reason` 与
  `CatalogFeaturesPageResponse.truncation_reason`（additive，Optional）；
  前端 `QueryResult` 类型同步。
- 表驱动测试覆盖**全部返回 QueryResult 的适配器**（registry 注册面 2026-12-19
  实测 15 个：postgis、ogc_api、wfs、wms、arcgis、stac、geoparquet、
  flatgeobuf、pmtiles、s3、geopackage、local_file、geojson_url、stats_api、
  generic；ogc_api_tiles / ogc_api_coverages / cog 抛 QueryUnsupportedError
  不产 QueryResult，不在表内）——游标能力三源验保留、offset 语义源验降级、
  元数据应答源验恒 `has_more=False`。

### 2. `total_matching` 默认值治理（ADR-0343 §1 词表的 schema 落地）

- schema 默认 `0 → None`（类型保持 `Optional[int]`）：缺省语义 =
  「未知」，`0` 只表示可证零。
- **全部** `QueryResult` 构造点显式赋值（AST 守卫测试零白名单强制，40 处
  实测）：STATISTICS/DESCRIPTOR/VECTOR_TILE 应答 `None`（聚合行数 ≠ 匹配
  行数；geoparquet dict lane 纯 count 时页脚计数可证 → 与 evidence 同源）；
  pmtiles/wms/s3 元数据应答 `None`；generic demo 显式精确计数。
- OpenAPI 兼容判定（`api_compat.py`）不比较 `default` —— 字段类型与
  required 均不变，不构成 BREAKING；快照按显式闸
  `API_SNAPSHOT_UPDATE=1` 刷新（additive 计数面）。取舍详见 planning
  DECISIONS.md D3：**改默认 + 显式赋值 + 机器守卫**三条同做，而非只靠约定。

### 3. PMTiles 元数据读取（spec §5 JSON + 内部压缩）

- metadata 段 = UTF-8 JSON（v3 spec §5；early draft 的 protobuf 已废），
  Internal Compression 适用于 metadata 段（§3.2）。解码只用锁内依赖：
  gzip → 既有有界 zlib 解压；none → 原样；brotli → 锁内 `brotli==1.2.1`
  可选流式解码（有输出硬上限）；**zstd 无锁内依赖 → 如实部分元数据**
  （`metadata_status="partial"` + `metadata_note="codec_unavailable:zstd"` +
  `metadata_missing[]`）。坏流/非 JSON/段缺失/非对象同走 partial + 机器可读
  原因码（D7 词表），绝不猜测字段。
- `describe()` 合并：JSON 的 name/description 覆盖合成标题、`fields` =
  矢量图层清单（与 demo 形状一致）、metadata 增 attribution / vector_layers /
  vector_field_count / metadata_status / metadata_missing / metadata_note /
  tile_type / internal_compression；`crs` 补齐（就绪度事实投影 `_ref_facts`
  读 crs）。元数据因此自动进入既有数据集元数据接口
  （`GET /data-fabric/catalog/{id}/descriptor`，sync 持久化 descriptor_json）
  与数据集就绪度判定（bbox/field_count/crs 事实）。
- 传输与解压各自封顶（8MB / 32MB）；per-endpoint 缓存与根目录同模式。

### 4. 公开数据源健康与缓存只读观测面

- `provider_health`：`_State`/bridge 条目增 `last_success_ts`（0.0 =
  从未成功），`record_success` 打点，`snapshot()`/`states()` 透出。
- `public_api_cache`：命中（内存或磁盘回填）/未命中计数 +
  `cache_stats()`（hits/misses/hit_rate/entries/oldest_entry_age_s）；
  无请求时 `hit_rate=None`（未知，绝不 0 冒充）；进程内范围如实声明
  （落盘目录不进投影）。
- 新路由 `GET /api/v1/public-source-status`（`public_source_status.py`）：
  五个地图 provider 全量在列（无记录 → 零事实行，时间戳 `null`=未知），
  认证走 auth-enforcing `Depends(get_current_user)`；**只读观测面**——
  不触发探活、不清缓存、不改退避状态；不进 PUBLIC_MUTATING_ALLOWLIST
  （GET 且 enforcing 认证）。
- 面板：数据工作台 sources 子页签新增「公开数据源」区（原生 SVG 命中率
  条形，`role="img"` + `<title>` + `tabIndex=0` 键盘可达）；目录卡片对
  瓦片数据集（`feature_type='tile'`）提供懒加载元数据披露区（键盘可达）；
  文案全部进既有 `sidebar.json` 的 `ds` 命名空间（zh/en 同键集）。

## Consequences

- cursor 端点上「有后续数据」不再被谎报为可继续翻页；前端可以按
  `truncation_reason` 区分「末页」与「源不支持游标导致的截断」。
- `total_matching` 的 None/0 语义分离落到 schema 层，新增构造点漏赋值
  直接红（AST 守卫），「默认值依赖」这一故障形态被机器封死。
- PMTiles 数据集在目录面板披露范围/缩放级/图层与字段数/归属说明与就绪度；
  zstd/历史 protobuf 元数据归档如实降级为部分元数据。
- 公开数据源健康与缓存统计获得前端可见的只读证据面（j90 冒烟旅程钉契约）。
- 兼容性：全部 additive（新字段/新端点/新键），无迁移，`alembic heads`
  恰 1 个不变；唯一行为变更（cursor 端点降级 + 默认值语义）都朝诚实方向，
  仓内消费方安全（翻页泵按 `has_more or truncated` 判续页）。

## Rejected Alternatives / Deferred（边界）

- **不做瓦片渲染**：PMTiles 元数据只进目录/就绪度面；MVT 解码与瓦片渲染
  仍归 Raster Runtime（ADR-0094 State Ownership 3 不变）。
- **不做外部数据源管理界面**：健康观测面是只读的；改配置/清缓存/手动
  复位退避不在本波（需要时另立决策，须先过 mutating 认证面审查）。
- **不引入 zstd/protobuf 运行时依赖**：锁内无解码器时如实 partial，
  不扩依赖面（requirements.lock 零变化）。
- **不把不变量套到 offset 分页**：会把合法 offset 语义错误降级（见 Decision 1
  作用域）。
