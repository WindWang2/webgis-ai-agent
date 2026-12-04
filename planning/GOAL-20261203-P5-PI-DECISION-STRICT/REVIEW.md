# REVIEW — GOAL-20261203-P5-PI-DECISION-STRICT

- Reviewer：独立对抗 review subagent（只读，独立上下文；审到实现者中途 commit 3 提交后对最终 HEAD 8f72c7fc1 重新验证全部结论，并以 wt-p3-baseline = origin/master `ca20baee6` 做基线对照）
- 结论：**FIX-FIRST → 修复后全清**（P0 ×1、P1 ×1 全清偿；P2 ×3 全清偿；P3 ×7 清偿 6、披露 1）

## 逐条清偿

### P0-1 注解收窄运行时合法输入（`search_poi_polygon`）→ 已修复
- 发现：`polygon: GeoJSONArg`（str|dict|List[Dict]）拒绝工具体明确支持且 param_descriptions 明文承诺的两种主要形态——4 元素 bbox `[w,s,e,n]` 与裸坐标环 `[[lng,lat],...]`；2 个既有测试红（`test_chinese_maps_split::test_search_poi_polygon_rejects_malformed_points`、`test_local_first_routing::test_search_poi_and_admin_tools_stay_local`）。
- 修复：专用别名 `PolygonArg = Union[str, Dict, List[Union[int,float,str, List[Union[int,float,str]]]]]`（`strict_schema_types.py`）——环元素容忍标量/内层列表，**点级合法性校验住工具体**（「坐标点」typed 错误通道被 `test_chinese_maps_split` 钉定，必须保持）；smart union 下 `"39.0"` 保持 str 不强转，与注解前行为一致。混合深度不可等价投影 → 该工具归 `typed_non_strict`（与 `query_local_poi.polygon` 同桶）。
- 证据：两个红测转绿 + 探针用例（`test_strict_annotation_dispatch_probes`）锁定 bbox/坐标环/GeoJSON 文本/dict 四形态 + 畸形点直达工具体。strict_ratio 457→456（68.4%→68.3%），DECISIONS/矩阵/ADR 三处数字同步。

### P1-1 `network_accessibility.demand_layer` 同类收窄 → 已修复
- 发现：引擎 `_layer_items`/`_parse_point` 接受裸坐标对列表，`GeoJSONArg`（全 dict 元素）静默收窄（无测试覆盖故未红）。
- 修复：一行改 `PointLayerArg`（与 closest_facility 同位参数同合同）。证据：探针 `test_demand_layer_coordinate_pairs_pass` 等 2 用例。

### P2-1 PointArg 描述文本仍称 address string → 已修复
- 修复：`NetworkShortestPathArgs` origin/destination description 改为与运行时合同一致（`[lng, lat] array or GeoJSON point/Feature dict`）。

### P2-2 等价性测试近乎恒真 → 已补强
- 修复：新增 `tests/unit/test_strict_annotation_dispatch_probes.py`（registry 校验层探针，14 用例）——每个吃坐标列表的注解点（search_poi_polygon 四形态+畸形点直达、demand_layer 两形态、od_matrix/shortest_path/closest_facility、spatial_stats geojson/levels/bounds、advanced_spatial layers/points）出工具体合同正例。P0-1/P1-1 的缝隙类（注解 vs 运行时合同）今后由本层拦截。

### P2-3 传输解析同义词放宽未披露 → 已收紧
- 修复：删除 `answer` 同义键（choice 必须是 `choice`）；choice 置信保留 `confidence`/`probability` 双键（与宿主验题闸 `pi_decision._answer_confidence` 的容差**逐键对齐**并注释注明）；bool 域只认 `probability`（与 vendor 验题闸同合同）。

### P3 清偿
- P3-1（decision_assist_unavailable 键名 vs 值域）：键名为 goal Oracle 指定，保留；契约 §15.3 补「取值域 = reason 词表全量，凡回落即标」披露。
- P3-2（ADR/DECISIONS「零改动通过」被证伪）：ADR Consequences 改写为两层等价锁定声明并如实记录 P0-1 修正史；DECISIONS 数字与「88 全净 + 1 typed_non_strict」同步。
- P3-3（注入 config 原地改）：`_resolve_config` 注入路径改浅拷贝后再覆盖。
- P3-4（「无重试」与 call_llm 固有重试不一致）：模块 docstring 改为「无应用层重试（连接相位退避与 CONTEXT_TOO_LARGE 单次确定性重裁除外，均有界）」。
- P3-5（env 一次性读）：契约 §15.2 补「单例首次创建时一次性读 env；运行时改需重启/reset」。
- P3-6（strict_class 不切冒号）：`pi_strict_hygiene.strict_class` 加 `.split(":",1)[0]`，与长尾披露分桶口径一致（front-door 白名单类名无冒号，不受影响）。
- P3-7（config 解析在 try 外）：移入 try —— resolve 失败现在 typed `unavailable`（provider 不可用语义）而非 `provider_error`。

### 未清偿项（披露即闭环）
- 无 P0/P1 残留。P3-7 之外的分层语义偏好、长尾 212 工具存量债（typed_non_strict 为主）、keyword=2 节点（prefixItems/$ref）维持披露，归后续波次。

## 修复后验证（全绿）

- 新增子集 + 两个红测 + 探针：**157 passed ×2**（两遍一致）
- 族行为回归 12 文件：**129 passed**
- `ruff check app/ tests/ main.py manage.py` → 退出 0
- pi_doctor 六域 PASS：`strict_ratio=456/668 (68.3%); constrained_sampling_enabled=false`
- 全局扫描：456/668 clean（68.3%），bare=71 / keyword=2 / additional=172 / structured=163
