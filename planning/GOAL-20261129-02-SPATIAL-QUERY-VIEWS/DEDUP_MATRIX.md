# DEDUP_MATRIX — 02 线·可复用空间查询/派生图层/数据探索

判定词：present / partial / missing / covered-by-other / blocked。
证据来自两个只读探查 agent（backend / frontend-API）+ 主 agent 亲读
（BASE_SHA=5c3d95a4f 内容）。

## WP1 查询定义与语义目录

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| typed 属性谓词 AST（闭词表+有界） | present | `app/services/feature_pages.py:297-399`（eq/ne/in/between/contains/startswith/gte/gt/lte/lt + and/or/not；2048B/深度4/16terms） | 直接复用（import，不复制）；不扩其词表 |
| null 三值语义（eq-null 命中缺席/null） | present | `feature_pages.evaluate_where:416-479`；mapspec_filter:107-118 同合同 | 对拍测试钉住一致性 |
| 空间谓词（within/intersects/touches/distance_within） | **missing（session ref 宇宙）** | feature_pages 仅 bbox 包络粗滤（:607-621）；grep 无空间谓词 | **本线核心新建**（D2/D4） |
| 远程源空间谓词 + pushdown 分级 | present | `data_fabric/query/predicates.py:204-247`（BBox/Intersects/Within/Contains/Touches/Overlaps/DWithin）；`pushdown.py` exact/equivalent/coarse/unsupported | 不重写；fabric 是上游供给（D3） |
| canonical fingerprint | partial | `feature_pages.where_digest:402-405`（仅 where）；data_fabric `query_fingerprint`（远程源） | 本线全定义 canonical fingerprint 新建 |
| 参数化（typed params/占位/默认值） | **missing** | grep saved_query/NamedQuery/QueryView/DerivedLayer 零命中 | 新建 |
| 资格/未知字段 typed receipt | partial | feature_pages typed 400（参数层）；无「编译期资格面」 | 新建（源字段存在性/类型/几何合法性） |

## WP2 查询计划与精确执行

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| 会话 ref 分页/游标/revision guard/稳定 id | present | `feature_pages.py:143-185,521-547`；`layer_browse_tools.py:154-187` 双查 | 直接复用 |
| bbox 预筛（保守超集披露） | present | `feature_pages._feature_intersects_bbox:607-621`；selection_handles 反经线拆箱（:76-96） | 复用+披露 |
| 精确几何求值（shapely prepare） | **missing（session FC 宇宙）** | spatial_analyzer 有 buffer/clip/sjoin 但无「谓词扫描求值」入口；feature_pages 无 | 新建（含无效几何拒绝计数） |
| 距离米/显式 CRS | partial | H-6 修复（nearest-neighbor 米）为算子内部；无谓词级 CRS 契约 | 新建（UTM 变换口径，D4） |
| 扫描/命中/拒绝计数证据 | present（部分） | feature_pages scanned/truncated；aggregate reason_codes | 扩展 spatial 维度（invalid/rejected） |
| PostGIS 实测 | blocked | conftest REAL_SERVICES=1 需 Postgres 服务容器；本机无 | blocked 记录；SQLite/GeoJSON 确定性口径为准 |

## WP3 持久化视图、参数化与物化

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| 命名持久视图（CAS revision+源锚） | present（G46 形态可照抄） | `app/models/linked_exploration.py` ExplorationView；迁移 g46（additive+guard） | 新表 `spatial_query_views`（同形态，新 DDL） |
| 查询定义持久化 + 参数集 | **missing** | G46 持久的是图表计划非查询定义 | 新建 |
| 物化为新 ref（不覆盖源） | present（先例） | `selection_handles.materialize_selection:470`（帽 10k）；geocompute `_op_materialize:676` | 新建（帽 250k + 字节帽 + 幂等 content sha） |
| artifact 台账 + lineage 溯源 | present | `artifact_registry.py`、`artifact_revisions.py`、`dataset_semantics.lineage_provenance_mint` | 接线（不新建机制） |
| durable jobs 幂等/取消/重试 | present | `app/services/jobs/submit.py:27-60`（execution_key）；`/jobs` HTTP 面 | materialize/refresh 接线 |
| snapshot 差异 diff（added/removed/changed） | partial | temporal_change（时间维度）；G46 无数据 diff | 新建（稳定 id × digest 对比） |
| ref revoke/会话清理 fail-closed | present | session_data 共享读路径 410/404 语义 | 消费 + typed 包装 |
| lakehouse virtual_object（零拷贝组合） | present | `lakehouse/virtual_object.py` | v1 不接（跨会话 lakehouse 是另一个持久层；session ref + DB 行已满足 J1-J3）；记录后续可挂 |

## WP4 双入口

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| ToolRegistry/Dispatch 注册范式 | present | `app/tools/registry.py:497,2211`；descriptor V2；`_TOOL_MODULES` 接线 | 新工具模块照抄 |
| 工具描述 8 面一致性门 | present | `check_tool_capability_conformance.py`、`test_local_tool_metadata.py`、descriptor coverage | 新工具过门 |
| UI 条件构建器 | **missing** | G46 exploration-panel 是图表条件 chips（无空间范围/无参数化/无保存查询定义） | 新建（复用 FilterAst/selection/paged-table） |
| 地图派生层 + 图例 | present（机制） | MapSpec UpsertLayer CAS；legend_spec → `<ThematicLegend>`（map-panel:1867,2155-2165） | 新定义层接线 + categorical legend 构建 |
| 表格↔地图选中对应 | present | `selection-store.ts` 单一真相（MAX 50）+ FEATURE_ID_KEYS 同链 | 消费 |
| Pi 工具长尾通道 | present | `webgis_execute` 代理（非 registry 工具）；native 7+1 固定面 | 新工具不进 NATIVE_TOOL_NAMES |

## WP5 视图产品模板与 evidence

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| 查询模板（参数显式） | **missing** | 无 | 3 模板 = definition 工厂（D11） |
| bounded evidence（谓词/版本/分母） | partial | layer_browse reason_codes/scope_note；aggregate 分母纪律 | 进 receipt + provenance 块 |
| legend/title 来源提示 | present（通道） | legend_spec → ThematicLegend；layer title/subtitle 进 HUD | 由实际 ref 构建 categorical legend |

## WP6 旅程与规模

| 能力 | 判定 | 证据 / 归属 | 剩余增量 |
|---|---|---|---|
| 成都 fixture | present | `tests/fixtures/gis_samples.py`（成都 bbox 点生成）；lab j1 场景 JSON | 扩展（小学点+区县面合成） |
| 服务级旅程范式 | present | `tests/integration/test_g46_service_journey.py`、`tests/acceptance/gis_agent/test_view_history_journeys.py`（真 registry+真数据面+手算 oracle） | 镜像新建 |
| 真 Pi + browser 旅程 | present（范式） | `tests/integration/test_pi_view_history_journey.py`（stub LLM+真 bridge+VERDICT；`PI_JOURNEY_E2E=1` 门）；j27 mock smoke + registry | 镜像新建 |
| 100k+ 规模/对抗 | partial | feature_pages ORDER_SCAN_LIMIT/TOTAL_EXACT_LIMIT 测试；#2296 partition bench | 新建本线规模/注入/并发用例 |
| 性能基准（同机对照） | present（范式） | `tests/benchmarks/`（-m perf 独立 lane） | 新建（首次/重复/分页/内存/扫描数） |

## 结论

本线核心（空间谓词查询定义、参数化持久视图、精确物化派生层、双入口、模板、旅程）
**均为 missing/partial**，无他线在途占用（open PR=0，并行 5 线 ownership 矩阵见任务书）。
复用面（feature_pages、selection handles、MapSpec CAS、durable jobs、artifact registry、
G46 存储范式、fabric 上游）全部接线不重写。
