# PLAN — P5 数据访问契约收尾 + PMTiles 元数据 + 公开数据源健康面板

九个工作包，顺序执行；每轮单一改动 → 亲自验证 → 记 LEDGER。

## WP1 分页契约一致性（route/manager 层不变量）

- 新模块 `app/services/data_fabric/query/cursor_contract.py`：
  - 常量 `CURSOR_UNAVAILABLE_REASON = "cursor_unavailable"`（截断原因码词表首项）；
  - `is_cursor_paged(spec) -> bool`：`page_kind == "cursor"` 或携带 `cursor` extras；
  - `enforce_cursor_page_invariant(result) -> QueryResult`：`has_more=True ∧ next_cursor 空` → 降级 `has_more=False, truncated=True, truncation_reason="cursor_unavailable"`，metadata 记 `cursor_disclosure`；其余原样。
- 接线：`manager.py` `query_catalog_item` 与 `query_catalog_item_async` 在 `enforce_result_bounds` 后套用（仅 cursor 分页查询生效；offset 分页的 `has_more=True ∧ next_cursor=None` 是合法 offset 语义，不动）。
- `QueryResult` 增 additive 字段 `truncation_reason: Optional[str] = None`；`CatalogFeaturesPageResponse` 增 `truncation_reason: Optional[str] = None` 并在 route `/features` 透传。
- 前端类型同步：`frontend/lib/api/data-fabric.ts` `QueryResult.truncation_reason?`。
- 测试：`tests/unit/test_data_fabric_cursor_invariant.py` —— 表驱动覆盖全部 15 个返回 QueryResult 的适配器（贴适配器清单；本地适配器真实文件、远端适配器既有 fake 模式、元数据应答类断言 has_more 恒 False）；manager 级 local_file/gpkg 降级 + postgis/ogc/stac 游标保留。

## WP2 total_matching 默认值治理

- `app/schemas/data_fabric_schema.py:138`：`total_matching: Optional[int] = 0` → `Optional[int] = None`（语义：None=未知，0=可证零 —— ADR-0343 既有词表）。
- 四条回落路径显式赋值：pmtiles（QueryResult 补 `total_matching=None`，metadata-only 应答无行数概念）、wms_wmts（:488 补 None）、s3（:366 补 None）、generic（connection_manager:188 补 None）。
- 测试：`tests/unit/test_query_result_default_governance.py` —— 断言（a）schema 默认 None；（b）4 条修复路径显式赋值；（c）grep/AST 级守卫：所有 QueryResult 构造点要么显式传 total_matching 要么属于白名单（诚实未知路径）。
- OpenAPI：0→None 不判 BREAKING（api_compat 不看 default）；快照按 `API_SNAPSHOT_UPDATE=1` 显式刷新（additive 计数）。取舍记 DECISIONS.md。

## WP3 PMTiles 元数据读取

- `pmtiles_adapter.py` 新增：
  - 常量 `MAX_METADATA_BYTES`（1MB）/ `MAX_METADATA_DECOMPRESSED_BYTES`（4MB）；
  - `_decompress_metadata(buf, internal_compression)`：gzip→既有 `_bounded_gzip_decompress`；none→原样；brotli→锁内 `brotli` 可选解码（import 失败→typed 部分元数据）；zstd/unknown→typed 部分元数据；
  - `read_metadata_section()`：`sections.metadata` 区段读取 → 解压 → `json.loads`（非 JSON/解析失败 → 部分元数据披露）→ 归一 dict（name/description/attribution/vector_layers/提取字段数）；
  - `describe()` 真实端点分支合并元数据：title/description 允许被 JSON 覆盖、`fields=[{name: layer_id, type: vector_layer}, ...]`、metadata 增 `attribution/vector_layers/metadata_status("full"|"partial")/metadata_missing[]/metadata_note`；
  - capabilities 增 `dataset_metadata`。
- 测试：`tests/unit/test_pmtiles_metadata.py` —— 合成样本生成器（header + metadata 段 gzip JSON）：完整元数据（min/max zoom、图层与字段、attribution、tile 格式与压缩）、zstd→部分元数据、坏 JSON→部分元数据、无 metadata 段→部分元数据、describe 经 descriptor 响应可取、`_ref_facts` 消费 PMTiles descriptor 的 field_count/bbox。

## WP4 数据源面板 PMTiles 元数据展示

- `catalog-item-card.tsx`：PMTiles 目录卡片显示元数据摘要行（bbox、zoom 范围、图层数与字段数、attribution）+ 就绪度徽标；键盘可达（既有按钮模式，无新交互面）。
- 文案：`messages/{zh-CN,en-US}/sidebar.json` `ds` 块新增键（两语言同键集）。
- vitest：`catalog-item-card` 元数据渲染测试。

## WP5 公开数据源健康与缓存面板

- 后端：
  - `provider_health.py`：`_State` 增 `last_success_ts`；`record_success` 打时间戳；`snapshot()` 输出增 `last_success_ts`；
  - `public_api_cache.py`：进程内统计 `_STATS{hits,misses}`（cached_get_json 命中/未命中各计一次）+ `cache_stats()`（hits/misses/hit_rate/entries/oldest_entry_age_s）+ `clear_memory_cache()` 同时清统计（测试隔离）；统计读取有锁（线程安全与 _MEM 同级即可——单线程 asyncio 面 + to_thread 写入，用 threading.Lock）。
  - 新路由 `app/api/routes/public_source_status.py`：`GET /public-source-status`（`Depends(get_current_user)`）→ `{providers: [{provider, consecutive_errors, last_success_ts, last_failure_ts, circuit_open/backoff, calls_last_minute}], cache: {hit_rate, entries, oldest_entry_age_s, ...}}`；`app/main.py` include_router。
- 前端：sources 子页签新增「公开数据源」区组件 `public-sources-section.tsx`（原生 SVG 条形：连续失败数/命中率；键盘可达）；`data-fabric.ts`（或新 api 文件 `public-source-status.ts`）类型 + fetch；文案 ds 块新键。
- vitest：区组件渲染测试。

## WP6 缓存与健康的伪时钟测试

- `tests/unit/test_public_source_status.py`（或分两个文件）：
  - 缓存：命中/未命中计数、过期（伪时钟推 TTL）、命中率、条目数、最旧条目年龄；
  - 健康：伪时钟连续失败 → circuit_open（退避）、恢复后 record_success 退出退避 + last_success_ts 更新；
  - 端点：伪 tracker/缓存注入 → 响应形状 + auth（无 Bearer 401）。

## WP7 旅程 j90

- `frontend/e2e/journeys/j90-data-sources-pmtiles-health.journey.ts`：mock 档；route 内联回放 catalog（含 PMTiles 条目）+ descriptor + public-source-status；断言：面板 PMTiles 卡片显示元数据摘要、公开数据源区显示健康与缓存命中率、SVG 条形 tabindex 可聚焦；截图。
- `registry.ts` 末尾追加 1 行（j90，smoke: true，owner: p5-data-access-contract-pmtiles-health）。

## WP8 测试清单

- 后端 ≥40：WP1 ≥10（表驱动 15 行 + manager 级）、WP2 ≥6、WP3 ≥12、WP5 端点 ≥8、WP6 伪时钟若干、守卫 ≥4（auth 依赖断言、PUBLIC_MUTATING_ALLOWLIST 零新增由既有测试承担）。
- 前端 vitest ≥10：catalog 卡片元数据 ≥4、公开数据源区 ≥4、类型/契约 ≥2。

## WP9 文档

- `docs/adr/0352-*.md`（分页不变量与截断披露、默认值取舍、PMTiles 元数据范围与降级、健康缓存披露边界、不做瓦片渲染/不做外部源管理界面）；Status: 已实现（收尾时改）。
- 数据织物文档 `docs/data-plane/v3-foundation/architecture.md`（适配器清单段落补 PMTiles 元数据）；用户指南（docs/user-guide/ 无数据源章节 → 记 DECISIONS：落在 CONTEXT.md 与词表 + architecture 段）；`UBIQUITOUS_LANGUAGE.md` 补「截断披露/公开数据源健康」；`CONTEXT.md:538` 「PMTiles metadata is deferred」表述更新。

## 构建节流

- 中间过程只跑单文件定向 pytest/vitest；全量 typecheck/lint/test:ci 各 ≤1 次收尾；`pnpm run build` 1 次；并行 ≤2。
