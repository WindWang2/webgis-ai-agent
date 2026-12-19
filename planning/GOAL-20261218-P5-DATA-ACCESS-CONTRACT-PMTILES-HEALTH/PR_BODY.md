# PR: feat(p5-goal-20261218): 数据访问契约收尾 + PMTiles 元数据适配器 + 公开数据源健康与缓存面板（ADR-0352）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P5 ｜ 增加功能（for 数据接入）：数据访问契约收尾（分页一致性、查询结果默认值治理）+ PMTiles 元数据适配器 + 公开数据源健康与缓存面板」；清偿 12-14 数据访问波 ADR-0343 的 review F-1 遗留（route 层 cursor 契约收口）与其「Out of Scope」明示留后续的 schema 默认值治理；补齐 CONTEXT.md 记录的「PMTiles metadata is deferred to the 后续 Adapter queue」；给 #2462 引入的 `public_api_cache`/`provider_health` 建前端可见的只读证据面。
- Baseline：`origin/master @ fe917e044`（2026-12-19 实测头部；任务书快照 `e0d31b89` 之后仅新增 #2471 worldbank hotfix，`e0d31b89..fe917e044` 只动 `app/tools/worldbank_tools.py` + 其测试，与本波占用面零交集）。
- Dedup：open PR #2472(P1 流水线/派生文件/CHANGELOG)、#2473(P4 e2e 旅程 j87–j89)、#2474(P6 vendor Pi) 与本波零文件交集（j90 + registry 1 行为任务书明确豁免；见 planning/DEDUP_MATRIX.md）；已合并 #2462（缓存/健康模块）只消费不重写；#2469/#2470(P3) 的 security.py/network.py 未触碰。

## 根因与证据（Problem Evidence）

1. **cursor 分页契约漂移**（ADR-0343 review F-1 遗留）：`app/services/data_fabric/adapters/local_file_adapter.py:232/:238`（geojson）、`:284/:289`（sqlite）与 `geopackage_adapter.py:237/:240/:270` 凡 `has_more=True` 必然 `next_cursor=None`（offset 语义，无 cursor 代码）；route `app/api/routes/data_fabric.py:1249-1250` 原样透传无守卫——:1198 docstring 宣称的「`next_cursor=None, has_more=False` 诚实降级」从未在代码层强制。后果：cursor-only 端点把「还有后续数据」报成可继续翻页，前端安全终止却渲染成未截断。
2. **`total_matching` 默认值包袱**：`app/schemas/data_fabric_schema.py:138` `Optional[int] = 0` 使「未赋值」与「可证零」不可区分；实测 40 个 `QueryResult(` 构造点中 15 处不传该字段（STATISTICS/DESCRIPTOR/VECTOR_TILE 应答与 pmtiles/wms/s3/generic 元数据应答），静默回落 0——pmtiles 的 query_evidence 里报 `total_matching=1` 而契约字段为默认 0（`pmtiles_adapter.py:859-874`，现成自相矛盾证据）。
3. **PMTiles metadata 段从未读取**：`pmtiles_adapter.py` 头解析已取 `sections.metadata` 偏移/长度（:354-359）但无读取路径；`describe()`（:635-708）真实端点无 vector_layers/attribution——v3 spec §5 明确 metadata 段为 UTF-8 JSON（gzip/none/brotli 内压缩可解，锁内依赖 zlib + brotli==1.2.1 足够；zstd 无锁内依赖）。CONTEXT.md:538 记「deferred to 后续 Adapter queue」。
4. **公开数据源健康零 HTTP 投影**：`provider_health.py` 的 `ProviderHealthTracker.snapshot()`（:159-181）与 `FabricHealthBridge.states()` 无任何路由消费；`record_success` 不打成功时间戳（「最近成功」不可披露）；`public_api_cache.py` 零统计（无命中/条目/最旧条目年龄）——#2462 引入的状态前端不可见。

## 改动清单（Architecture & Files）

- **WP1 cursor 分页不变量**（ADR-0352 §1）：新模块 `app/services/data_fabric/query/cursor_contract.py`——`is_cursor_paged`（`page_kind=="cursor"` 或携带 cursor extras，与 normalize 的 CursorPage 分支同判据）+ `enforce_cursor_page_invariant`（`has_more=True ∧ next_cursor 空` → 降级 `has_more=False, truncated=True, truncation_reason="cursor_unavailable"` + metadata `cursor_disclosure`）；manager `query_catalog_item` / `query_catalog_item_async` 两漏斗在 `enforce_result_bounds` 后统一套用（REST 与工具面同源）。**作用域**：仅 cursor 分页查询——offset 分页的 `has_more=True ∧ next_cursor=None` 是合法 offset 语义，不降级（否则正常 offset 翻页被错误截断）。契约：`QueryResult.truncation_reason` + `CatalogFeaturesPageResponse.truncation_reason`（additive）；route `/features` 透传 + docstring 对齐；前端 `data-fabric.ts` 类型同步。
- **WP2 默认值治理**（ADR-0352 §2）：schema 默认 `0→None`（类型不变）；40 个构造点全部显式赋值——15 处 STATISTICS/DESCRIPTOR/VECTOR_TILE 应答显式 `None`（聚合行数 ≠ 匹配行数；geoparquet dict lane 纯 count 时页脚计数可证 → 与 evidence 同源）、pmtiles/wms/s3 元数据应答显式 `None`、generic demo 显式精确计数（顺带补 `returned_count`）、materialization 两处失败占位显式 `None`；AST 守卫测试（零白名单）把「适配器显式赋值」从约定升级为机器强制。
- **WP3 PMTiles 元数据**（ADR-0352 §3）：`pmtiles_adapter.py` 新增 `_decompress_metadata`（gzip→既有有界 zlib；none→原样；brotli→锁内可选包流式解码，输出硬上限；zstd/未知→`MetadataCodecUnavailable`）+ `_read_metadata_section`（段缺失/超帽/坏流/非 JSON/非对象→partial + 机器可读原因码 `metadata_section_absent|metadata_too_large|metadata_unreadable|metadata_not_json|metadata_not_object|codec_unavailable:*`）+ `_normalize_metadata_document`（spec §5 键提取；MVT 期望 vector_layers+attribution，栅格只期望 attribution）+ `read_metadata`（per-endpoint 缓存）；`describe()` 合并（name/description 覆盖、`fields`=图层清单、metadata 增 attribution/vector_layers/vector_field_count/metadata_status/missing/note + `crs` 补齐供就绪度投影）；capabilities 增 `dataset_metadata`。元数据自动进入既有 `GET /data-fabric/catalog/{id}/descriptor`（sync 持久化 descriptor_json）与就绪度判定（`_ref_facts` 的 bbox/field_count/crs）。
- **WP5 健康与缓存观测面**（ADR-0352 §4）：`provider_health.py` `_State`/bridge 增 `last_success_ts`（record_success 打点、snapshot/states 透出）；`public_api_cache.py` 命中/未命中统计 + `cache_stats()`（无请求 `hit_rate=None` 未知，绝不 0 冒充；进程内范围如实声明）；新路由 `app/api/routes/public_source_status.py`（`GET /api/v1/public-source-status`，auth-enforcing `Depends(get_current_user)`，**只读零副作用**——不探活/不清缓存/不改退避；五 provider 全量在列，无记录 → 零事实行）+ `main.py` include_router 1 处。
- **WP4/WP5 前端**：`tile-metadata-disclosure.tsx`（目录卡片瓦片数据集懒加载元数据披露：范围/缩放级/图层与字段数/归属 + 就绪度标注，原生 button aria-expanded 键盘可达）接入 `catalog-item-card.tsx`；`public-sources-section.tsx`（sources 子页签「公开数据源」区：原生 SVG 命中率条形 role=img + `<title>` + tabIndex=0、退避徽标、零事实行）接入 `data-sources-tab.tsx`；`data-fabric.ts` 增类型与 `getPublicSourceStatus()`；i18n `sidebar.json` 的 `ds` 命名空间新增 23 键 ×2 locale（任务书所写 `dataSources.json` 文件在仓内不存在——面板文案既有命名空间即 `ds` 块，68→91 键，zh/en 键集一致；不改 messages.ts）。
- **WP6/WP8 测试**（后端新增 54、前端 vitest 新增 10）：分页不变量 22（含 15 适配器表驱动：postgis/ogc_api/stac 游标保留、local_file×2/gpkg/wfs/flatgeobuf/geoparquet/arcgis/stats_api 降级、geojson_url bounded、wms/s3/pmtiles/generic 元数据应答/拒绝、强器形状矩阵、offset 豁免、manager 两端接线）；默认值治理 8（schema 锚点 + AST 零白名单守卫 + 四回落路径取值 + 物化占位）；PMTiles 元数据 13（gzip/none 全量、zstd/坏 gzip/非 JSON/非对象/段缺失 partial、demo partial、describe 合并与缓存、`_ref_facts` 就绪度事实、raster 期望集）；健康与缓存 11（伪时钟命中/过期/命中率 None 语义/条目年龄/clear 复位/错误不缓存；退避进入与恢复、last_success_ts、bridge；端点 401 + 投影形状）。
- **WP7 旅程**：`frontend/e2e/journeys/j90-data-sources-pmtiles-health.journey.ts`（mock 档；`registry.ts` 末尾恰 1 行）。
- **WP9 文档**：`docs/adr/0352-*.md`（Status: 已实现）；`UBIQUITOUS_LANGUAGE.md` 新 section（截断披露/cursor_unavailable/公开数据源健康/部分元数据）；`CONTEXT.md` PMTiles deferred 表述更新；`SOURCE_QUALIFICATION_MATRIX.md` pmtiles 行 + 分页/观测面段；词表 ADR-section 棘轮补基线漏项（0346）+ 本波 section 进位（0352）。
- **派生面**：OpenAPI 快照（BREAKING=0，唯一变化 path_added additive）、`endpoint-scope-matrix.csv`（新端点 + DOMAIN_RULES 一条）、`api-docs.md`、field-contract 快照（UPDATE 后无 env 验证绿）。
- 新增：`query/cursor_contract.py`、`public_source_status.py`、两个前端组件 + 两个测试、`j90`、4 个后端测试文件、ADR-0352、planning 七件套。
- 修改：上列契约/适配器/管理/面板文件；`tests/test_adr_numbering.py`（棘轮表 2 行进位，含基线漏项修复）。

## 验证命令与输出摘要（Test Evidence）

均在 worktree 本地串行执行（venv=主仓 `.venv`，`--no-cov`）：

- `pytest tests/unit/test_data_fabric_cursor_invariant.py -q --no-cov` → 22 passed
- `pytest tests/unit/test_query_result_default_governance.py -q --no-cov` → 8 passed
- `pytest tests/unit/test_pmtiles_metadata.py -q --no-cov` → 13 passed
- `pytest tests/unit/test_public_source_status.py tests/unit/test_provider_health_tracked_get.py tests/unit/test_weather_tools.py -q --no-cov` → 49 passed（新 11 + 健康/缓存回归）
- 新测试子集连续两遍：`pytest tests/unit/test_data_fabric_cursor_invariant.py tests/unit/test_query_result_default_governance.py tests/unit/test_pmtiles_metadata.py tests/unit/test_public_source_status.py -q --no-cov` → 54 passed × 2；review 清偿后终态 **59 passed × 2**（cursor 26 / 治理 8 / PMTiles 16 / 健康缓存 11）
- 适配器回归：`pytest tests/unit/test_data_fabric_pagination_contract.py tests/unit/test_data_fabric_postgis_v2.py tests/unit/test_ogc_wfs_arcgis_v2.py tests/unit/test_geoparquet_fast_lane_v5.py tests/data/test_ads_local_adapters.py -q --no-cov` → 122 passed；`tests/unit/test_file_adapters_v2.py tests/unit/test_pmtiles_tile_route.py` → 46 passed
- `pytest tests/test_api_auth_required.py -q --no-cov` → 42 passed（PUBLIC_MUTATING_ALLOWLIST 零新增）
- `pytest tests/test_adr_numbering.py -q --no-cov` → 9 passed（修复基线漏项后）
- `pytest tests/test_endpoint_scope_matrix.py -q --no-cov` → 15 passed（域规则补后）
- OpenAPI 兼容：diff 计算 → total 1 change，**BREAKING 0**（path_added additive）；`API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` → 14 passed 1 skipped
- 后端静态：`ruff check app/ tests/ main.py manage.py` → 仅 1 项基线继承错误（review 后新增/修改文件零告警）（`tests/unit/test_job_stale_heartbeat_fence.py:36` DTZ001，P2 占用文件，本波零 diff，干净 master 同红）
- `alembic heads` → 恰 1 个（`0123_python_workbench_v2`）；本波零迁移
- 前端：`pnpm exec vitest run components/sidebar/data-sources` → 42 passed（新 10 + 既有 32）；`pnpm run typecheck` 退出码 0；`pnpm run lint` 退出码 0；`pnpm run test:ci --maxWorkers=2` → 7669 passed + 1 failed（`components/map/map-action-handler.test.tsx` V3 export_map ack，**stash 干净基线复跑同红** —— 基线继承，非本波引入）；`pnpm run build` → 退出码 0（.next 产出完整路由表）
- 旅程：`pnpm exec playwright test --project=journeys --grep "journey-90"` → 1 passed；冒烟集 42 passed + j72 1 failed（**stash 干净基线复跑同红** —— 基线继承，P4 e2e 车道归属；旅程跑动覆盖的 P4 既有截图已 `git checkout --` 还原）
- `python scripts/refresh_derived_artifacts.py --check` → 残余 6 项漂移，经 `git stash -u` 干净基线复跑对照**完全一致**（RELEASE_READINESS / QUALITY_MANIFEST / CANCELLATION_COVERAGE / DETERMINISM / generated-artifacts.json / lockfile-freshness——P1 派生面 + lockfile，12-14 波同款归属，本波不动）；本波引入的 5 项漂移（openapi/field-contract/api-docs/scope-matrix）已全部刷新清零
- `rg -n ": any"` 本波新增前端文件 → 0 命中；`git diff --name-only` 不含 package.json/pnpm-lock.yaml/security.py/network.py/CHANGELOG.md
- 关键 Oracle 两遍一致：新测试子集 54×2；cursor 表驱动修复后两轮全绿

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（general-purpose，与实现者独立）；结论：**ACCEPT-AFTER-FIXES**（首轮 REJECT：1×P1 + 1×P2；修复 + 回归测试后复验转 ACCEPT；对抗点 a–j 全过，详见 planning/REVIEW.md）
- 计数：P0 ×0 / P1 ×1 / P2 ×1 / P3 ×6
- 逐条清偿：
  - `P1-1` query_dataset 工具 cursor 分支绕过不变量（ADR「工具面同源」声明超出实现）→ **已修**：工具 cursor 分支补 `apply_cursor_page_invariant`（与 manager 两漏斗同口径），ADR §1 措辞更新 + 分页泵豁免说明；回归 `test_tool_face_cursor_query_downgrades` / `test_tool_face_offset_query_not_downgraded`
  - `P2-1` brotli 解压首块无前置上限 → **已修**：分块（64KB）喂入 + 每段 cap 检查；测试 `test_brotli_decompress_output_cap`
  - `P3-1` metadata 封顶 PLAN/实现偏差 → 已记 DECISIONS D10；`P3-2` brotli 零覆盖 → 补 3 用例（roundtrip/超 cap/无流式 API）；`P3-3` AST 守卫强度边界 → 测试 docstring 如实声明；`P3-4` 归一化死分支 → 删除；`P3-5` `is_cursor_paged` cursor 判据与 normalize 对齐；`P3-6` DEDUP_MATRIX 行修正
- 未清偿项：无 P0/P1/P2 未清偿；P3 全部清偿。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive（新字段 truncation_reason/last_success_ts、新端点、新键）+ 两项朝诚实方向的行为变更：① cursor 端点降级（此前谎报「可继续翻页」的组合不存在合法依赖——仓内消费方全部安全终止，翻页泵按 `has_more or truncated` 判续页，联邦层 `more = truncated or has_more` 语义不变）；② `total_matching` 默认 0→None（api_compat 判定规则不比较 default，字段类型/required 不变，非 BREAKING；`materialization_service._honest_truncation` 对 None/0 的既有容错不变，ADR-0343 既有词表）。无迁移、无 flag、无新依赖。
- 回滚开关：无 flag——按 revert 单 commit 回滚；各 WP 分文件独立可逐包 revert。
- 残余风险：① `test_job_stale_heartbeat_fence.py` 的 ruff DTZ001 与 j72 旅程失败为基线继承（干净 master 复现，P2/P4 占用面）；② 派生面残余 6 项漂移为 P1 账本面归属（stash 对照一致）；③ PMTiles brotli 元数据路径依赖锁内可选包，缺席时如实 partial（不崩溃、不伪造）。

## Out of Scope

- 不做瓦片渲染 / MVT 解码（Raster Runtime，ADR-0094 State Ownership 3 不变）。
- 不做外部数据源管理界面 / 缓存清除与退避复位的 mutating 面（健康端点只读观测）。
- 不引入 zstd/protobuf 运行时依赖（锁内无解码器 → 部分元数据如实披露；requirements.lock 零变化）。
- 不把不变量套到 offset 分页（会把合法 offset 语义错误降级，ADR-0352 §1 作用域）。
- j72 旅程失败与词表棘轮外的 quality 账本漂移：P4/P1 车道归属，本波不动。
- `CHANGELOG.md` 不改（P1 占用）；「CHANGELOG 条目」草稿见下。

## CHANGELOG 条目（草稿，不改 CHANGELOG.md）

- `feat(data-fabric)`: cursor 分页端点强制「has_more=true ⇒ next_cursor 非空」不变量，不能产游标的源诚实降级为 `truncated=true + truncation_reason="cursor_unavailable"`（ADR-0352）。
- `fix(data-fabric)`: `QueryResult.total_matching` 默认值 0→None（未知），全部 40 个构造点显式赋值并以 AST 守卫强制，消除「未知谎报 0 命中」。
- `feat(data-fabric)`: PMTiles 适配器读取 v3 metadata 段（JSON+内部压缩），目录契约披露矢量图层/字段/归属说明与就绪度，解码不可用时如实部分元数据。
- `feat(observability)`: 新只读端点 `GET /api/v1/public-source-status`（auth-enforcing）披露公开 API provider 健康（退避/连续失败/最近成功）与会话缓存统计（命中率/条目数/最旧条目年龄）；数据源面板新增「公开数据源」区（原生 SVG，键盘可达）与瓦片数据集元数据披露区。
