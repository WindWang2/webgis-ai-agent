# BASELINE — P5 数据访问契约收尾 + PMTiles 元数据 + 公开数据源健康面板

- 基线：origin/master `fe917e044`（2026-12-19 实测头部；任务书基线 `e0d31b89` 之后仅新增 #2471 hotfix）
- 漂移核对：`e0d31b89..fe917e044` 仅动 `app/tools/worldbank_tools.py` + `tests/unit/test_worldbank_tools.py`（P6/SSRF 域，与本波占用面零交集）→ 任务书「已核对事实」无需修正。
- 开放 PR：#2472(P1 流水线)、#2473(P4 e2e 旅程 j87–j89)、#2474(P6 vendor Pi 升级)；无 open issue。
- worktree：`/home/kevin/projects/webgis/wt-20261218-p5`，分支 `zcode/p5-data-access-contract-pmtiles-health-20261218-e0d31b89`。

## 开局审计结论（两个只读 subagent + 主会话复核，2026-12-19）

### 分页面（WP1/WP2 事实基础）

- 适配器注册表唯一真理：`app/services/data_fabric/registry.py:118-225`。
- **返回 QueryResult 的适配器（15 个）**：postgis、ogc_api、wfs、wms（元数据应答）、arcgis、stac、geoparquet、flatgeobuf、pmtiles（元数据应答）、s3（元数据应答）、geopackage、local_file、geojson_url、stats_api、generic(demo)。**不返回**（query 抛 QueryUnsupportedError，3 个）：ogc_api_tiles、ogc_api_coverages、cog。
- **能产真实游标**：postgis（keyset，`postgis_adapter.py:1245-1252`）、ogc_api（links.next，`:466/:487`）、stac（links.next token，`:749`）。其余 12 个均为 offset/无分页语义，无 cursor 代码。
- **不变量违反现状**：local_file（`local_file_adapter.py:232/:238`、`:284/:289`）与 geopackage（`:237/:240/:270`）凡是 has_more=True 必然 next_cursor=None；route `data_fabric.py:1249-1250` 原样透传无守卫（docstring :1198 宣称的诚实降级并未在代码层强制）。
- **total_matching 回落默认 0 的路径（4 个）**：pmtiles（`QueryResult` 构造 :859-874 未传字段；evidence 里传了 1 —— 现成不一致证据）、wms_wmts（:488）、s3（:366）、generic（`connection_manager.py:188`）。其余 11 个均已显式赋值。
- `QueryResult` 契约：`app/schemas/data_fabric_schema.py:129-155`；`total_matching: Optional[int] = 0`（:138）。
- OpenAPI 兼容判定（`app/lib/quality/api_compat.py`）：不看 `default` → 默认 0→None 不触发任何 BREAKING 类别；改必填才触发 `schema_required_grew`。
- 既有契约测试：`tests/unit/test_data_fabric_pagination_contract.py`（ADR-0343 四字段 × 5 适配器），不断言 next_cursor —— 本波补不变量面。
- 联邦层合并点（新增不变量须兼容）：`query/federated/executor.py:366`、`federated/physical.py:156`、`federation.py:625`（`more = truncated or has_more`）。
- manager 收口点：`manager.py` `query_catalog_item`（:462-489）与 `query_catalog_item_async`（:526-579）——两条 REST/工具查询路径的统一漏斗。

### PMTiles（WP3 事实基础）

- `pmtiles_adapter.py`（903 行）：127 字节头纯 struct 解析（:299-363）；`sections.metadata` 偏移/长度已解析但**从不读取**（:354-359）；`describe()`（:635-708）真实端点只回头部字段，vector_layers/attribution 仅存在于 demo fixture（:252-281）。
- PMTiles v3 spec（protomaps/PMTiles spec/v3/spec.md §5，已下载核对）：**metadata 段 = UTF-8 JSON 对象**（MVT 时必含 TileJSON 3.0 风格 `vector_layers`；可选 name/description/attribution/type/version/encoding）；**Internal Compression 适用于 root_dir、metadata、leaf_dirs**（§3.2:167）；压缩码 0-4（unknown/none/gzip/brotli/zstd）。
- 解码依赖（requirements.lock）：zlib 标准库 ✓（`_bounded_gzip_decompress` :119 既有）、brotli==1.2.1 ✓（锁 :43；adapter 现拒绝 brotli :448-451）、protobuf/MVT 库 ✗（**无需** —— 元数据是 JSON）。
- 合成样本先例：`tests/unit/test_file_adapters_v2.py:276`（`_build_pmtiles_v3_header` 支持 metadata 段偏移入参）与 `:475`（`_build_pmtiles_archive`，metadata length 置 0 —— 本波补 metadata 内容生成器）。
- 元数据对外接口：`GET /data-fabric/catalog/{item_id}/descriptor`（`data_fabric.py:784-801` → `CatalogDescriptorResponse`）。
- 就绪度钩子：`app/services/dataset_semantics/readiness_projection.py:129-158` `_ref_facts` 读 descriptor 的 crs/bbox/feature_count/`fields` 数量 —— WP3 填充 `DatasetDescriptor.fields`（现恒 []）后自动进入判定。

### 健康与缓存（WP5/WP6 事实基础）

- `app/services/provider_health.py`（433 行）：`PROVIDER_NAMES={amap,baidu,tianditu,overpass,nominatim}`（:13）；`ProviderHealthTracker.snapshot()`（:159-181）每 provider 输出 consecutive_errors/last_failure_ts/circuit_open/calls_last_minute/...；`FabricHealthBridge`（:197）键 `fabric:<source_id>`；单例 `health_tracker`（:187）、`fabric_health_bridge`（:429）。**缺 last_success_ts**（record_success :132-138 不打时间戳）。**无 HTTP 路由暴露**。
- `app/lib/public_api_cache.py`（123 行）：`_MEM` 进程内缓存 + 可选落盘；**零统计**（无命中/未命中/条目数/最旧条目年龄）。
- 只读路由模式：`app/api/routes/dataset_readiness.py`（prefix + `Depends(get_current_user_optional)` + owner token）；挂载 `app/main.py:1435-1441`。auth 测试只扫 POST/PUT/DELETE/PATCH；GET 无 allowlist 义务，但本波端点按验收标准用 auth-enforcing `Depends(get_current_user)`。

### 前端（WP4/WP5/WP7 事实基础）

- 数据源面板：`frontend/components/sidebar/data-sources-tab.tsx`（子页签 catalog/sources/dataset/explain/prepare/supply，WAI-APG tablist）。
- **「dataSources 命名空间」事实**：任务书所写 `frontend/messages/*/dataSources.json` 在仓内不存在；面板文案实住 `frontend/messages/{zh-CN,en-US}/sidebar.json` 的 `ds` 块（68 键，zh/en 键集一致）。新增键进 `ds` 块（不改 messages.ts）。
- 前端类型：`frontend/lib/api/data-fabric.ts`（`CatalogItem` :49、`DatasetDescriptor` :70、`QueryResult` :154 含 has_more/next_cursor/total_matching/truncated）。
- 旅程：最大编号 j86（j87–j89 归 P4 #2473）；registry.ts 尾部 filter 收尾，末尾追加 1 行即 j90。

## 与任务书的偏差（如实记录）

1. 任务书写 `frontend/messages/*/dataSources.json` → 实际命名空间是 `sidebar.json` 的 `ds` 块（见上）。
2. 任务书说 PMTiles 元数据瓦片可能需要「最小读取器」→ 实际 v3 spec 元数据是 JSON+内部压缩，zlib/brotli 足够，无需手写 protobuf。
3. 基线前移 `e0d31b89 → fe917e044`（无影响面）。
