# DECISIONS — GOAL-20261203-P5-PI-DECISION-STRICT

> 逐桶 fallout 与关键裁定。基线偏移见 BASELINE.md；方案见 PLAN.md。

## D1 宿主侧 classify 传输（WP1）

- **装配点**：`pi_decision_wiring.get_decision_assist()` 单例创建处（非 main.py lifespan）。理由：它是 wiring 自己的启动装配点，覆盖一切调用路径（含测试/CLI），无 lifespan 时序竞态（审计 B 指出 lifespan 前触达单例会固化 transport=None）。默认 `PI_DECISION_ASSIST` 未设 → `build_host_transport()` 返回 None → 行为与未接线逐字节一致。
- **provider**：`resolve_llm_config(ModelRole.SPATIAL)`（语义「内嵌 LLM 调用 + 结构化 JSON」，与 spatial_reasoning/prescriptive_advisor 先例同角色）；传输内收紧 `max_tokens=256`、`timeout_s=10s`（每次请求级）+ `asyncio.wait_for` 硬截止。provider 无 `response_format`（`_build_payload` 实证）→ prompt 内嵌 JSON + 剥围栏 + 首个平衡大括号截取（house 范式）。
- **egress**：走既有 `call_llm` 池化 client → allowlist hook 全覆盖，零新增出口登记（`llm_chat` 依赖已登记）。
- **model_ref 映射**：`PI_DECISION_CLASSIFIER`（形状 `provider/model`）取最后一段覆盖 `cfg.model`；provider 段仅日志语义。
- **错误分层**：超时/端点失败 → `DecisionTransportUnavailable`（meta status=unavailable，reason=no_provider）；输出不合规（解析失败/形状错/答案键错位）→ `DecisionTransportOutputInvalid`（→ rejected/provider_error）；答案越出候选闭集/低置信 → 宿主 `validate_classifier_result` typed 拒绝（unknown_choice/low_confidence）。
- **披露语义**（`decision_assist_unavailable` + `gate` 字段，additive）：
  - 尝试失败（rejected/unavailable 且 reason ≠ not_applicable）→ entry 增 `decision_assist_unavailable: <reason_code>`；
  - accepted 但闸未采纳且选择 ≠ 确定性任务（冲突）→ entry 增 `gate = {classify_choice, deterministic_task, resolved_by: "deterministic_rule"}` —— 规则优先，两路信号双记；
  - `not_applicable`（唯一胜者不出题）不标（干净 no-op，且保持既有测试精确 dict 断言不变）。
- **decision_log 落点裁定**：`decision_log.py` 的 `ToolDecisionRecord` 是工具选择专用 JSONL（execution_engine 消费），意图辅助不是工具选择，强接会伪造记录形态。双记落在 decision meta（`map_plan_tools` 写入工具回执 `summary["decision_assist"]`）+ 既有结构化 logger.info（扩展 classify_choice/task 字段）。这是「decision_log 双记」在本仓语义下的正确落点。

## D2 strict 注解收尾（WP2）

### 等价投影技术（本波核心机制）

上游谓词（vendor v1.7.0 `constrained-sampling.ts` 实证）：anyOf 含结构化变体（type 含 object/array 或带 properties/items）→ 拒；但**单节点 `type` 数组**完全合法（`isObjectSchema` 仅匹配 `type === "object"` 字面量，type 数组跳过对象闸；`items` 只约束数组实例）。因此同构 union 可用 pydantic `WithJsonSchema` 做 **schema 形状重排**（运行时 core schema 不变）：

| 别名（`app/tools/strict_schema_types.py`） | 原 union | 投影 |
|---|---|---|
| `GeoJSONArg` | `str \| Dict \| List[Dict]`（safe_parse 三栖） | `{type: [string,object,array], items: {type: object}}` |
| `PointArg` | `Dict \| List[num]`（_parse_point 合同） | `{type: [object,array], items: {type: number}}` |
| `PointListArg` | `List[Dict \| List[num]]` | `{type: array, items: {type: [object,array], items: {type: number}}}` |
| `PointLayerArg` | `Dict \| List[要素]`（FC 或列表） | 同上 + 顶层 object |
| `OptNumListArg` / `OptStrListArg` / `OptBarrierListArg` | `Optional[List[X]]` | `{type: [array,null], items: …}` |
| `LevelsArg` | `int \| List[float]` | `{type: [integer,array], items: {type: number}}` |

等价性由 `tests/unit/test_strict_projection_types.py` 对抗用例锁定（含 `[]` 空认可、混合深度、元素类型越界、lax coercion 等负例/正例）。**教训实录**：初版投影给点列表元素加了 `minItems: 1` —— 等价测试抓出原 union 对 `[]` 是空列表空认可（`List[Union[int,float]]` vacuous 通过），`minItems` 反而引入不等价 → 移除。schema 投影必须与 pydantic 运行时语义逐项对账，不能凭直觉。

### 注解波次与逐桶 fallout

**注解前基线（668 tools）**：全净 369（55.2%），违规 299 —— bare=188 / keyword=2 / other=346（additional_properties_not_false=174、structured_union=172）。
**注解后实测**：全净 **456（68.3%）**，违规 212 —— bare=71 / keyword=2 / other=335（additional=172、structured=163）。`strict_ratio` 前后值：**55.2% → 68.3%**（pi_doctor surface 域实测）。

| 工具族 | 工具数 | 违规→全净 | 注解内容 |
|---|---|---|---|
| `app/tools/spatial_stats.py` | 34 | 34→**0 违规** | `geojson: Any`×33 → `GeoJSONArg`；`h3_geojson` → `GeoJSONArg`；`levels: Any` → `LevelsArg`；`bounds/clip_bounds/distances: Optional[list]` → `OptNumListArg` |
| `app/tools/advanced_spatial.py` | 30 | 29→**0 违规** | geojson/secondary_geojson ×27 → `GeoJSONArg`；layer_a/b、left/right、network_layer、facilities、target/mask_layer、points/polygons、source/target_points → `GeoJSONArg`；`feature_ids: Optional[List[str]]` → `OptStrListArg` |
| `app/tools/network_tools.py` | 8 | 8→**0 违规** | Args 模型：`network`/`demand_layer` → `GeoJSONArg`；`origin/destination/depot` → `PointArg`；`origins/destinations/facilities/demand_points/stops` → `PointListArg`；closest_facility `incidents/facilities` → `PointLayerArg`；`barriers` → `OptBarrierListArg` |
| `app/tools/point_pattern_tools.py` | 8 | 8→**0 违规** | `geojson` ×8 → `GeoJSONArg` |
| `app/tools/chinese_maps/`（__init__ 工具面） | 16（9 违规） | 9→**1 归 typed_non_strict** | 坐标参数 → `List[float]`；`origins/destinations` → `List[List[float]]`；`rectangle/center/location: Optional[list]` → `OptNumListArg`；`polygon: Any` → **`PolygonArg`**（工具体自校验坐标点并钉定「坐标点」错误通道——`test_chinese_maps_split`；标量/内层列表环元素必须穿透校验层，混合深度不可等价投影） |
| **合计** | **89 违规工具注解**（≥80 ✓，5 族 ≥2 ✓） | **88 全净 + 1（search_poi_polygon）归 typed_non_strict（fallout）** | strict-clean 除 polygon（真实混合语义） |

### 逐桶剩余 fallout（未注解长尾，211 工具）

- **bare=71 节点**：剩余族的 `Any` 形参（chart/composition/model_authoring 之外的长尾族）。后续波次沿用本波别名即可，机制已验证。
- **keyword=2 节点**：`od_flow_edges`（flow_tools）`weight_domain.anyOf[0][prefixItems]`——tuple 前缀是真实语义；`propose_plan`（plan_mode）`steps.items[$ref]`——嵌套 pydantic 模型引用，inline 化需重排模型结构（噪音大于收益）。**保持披露，不修**。
- **additional_properties_not_false=171**：开放字典（`Dict[str, X]` 形态）——收窄成闭集 properties 会改工具语义（C20 禁止）；其中 `remote_sensing.py` 的 `bands`（red/nir 角色开集）等属语义必需。归 `typed_non_strict`。
- **structured_union=160**：`Optional[List[List[float]]]` 型嵌套数组联合（remote_sensing 主力）、混合深度坐标 union（polygon 类）——同构子集已可用别名投影（后续波次），混合深度/异构元素联合属真实语义归 `typed_non_strict`。
- **排除名单核实**：`model_authoring_tools.py`（13 tools）与 `task_data_supply_tools.py`（7 tools）实测 **0 违规**（已 strict-clean），排除不影响 strict_ratio。

### 前门 xfail 处置（query_local_poi）

- `bbox`/`subtype` 同构 union → `WithJsonSchema` 等价投影 → strict-clean（`QueryLocalPoiArgs`，运行时接受面与投影前逐项等价，description 幸存）。
- `polygon` 混合深度 5 路坐标 union（str/GeoJSON dict/4数bbox/裸环/嵌套环）→ **不可等价投影**（items 逐元素独立校验会放宽接受面，如 `[1,[2]]`）→ 保持 `typed_non_strict`（真实语义）。
- **前门测试重构**（本目标独占该文件）：摘除 `xfail(strict)`，改为「7 工具 bare/keyword 恒空 + 5 个全净工具 other 恒空 + typed_non_strict 白名单（`_TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE`：violating 路径 ⊆ 文档化集合、类 ⊆ {structured_union, additional_properties_not_false}）」——**无 xfail、纯宿主侧判定、不依赖扩展侧开关**，比整刀 xfail 更强（新增违规/挪位/换类都翻红）。
- `webgis_component_update`（`app/services/gis_harness/tools_component_update.py`）：5 个开放字典参数（placement/style/options/chart/stats）保持 `typed_non_strict`，白名单 + 测试注释 + 矩阵三处写明原因（组件样式合并语义必需）。

### constrained_sampling_enabled

- `registerTool` 未设 `constrainedSampling`（grep 实证 0 命中）→ 线上 strict:false，本波恒为 false，pi_doctor **如实显示** `constrained_sampling_enabled=false`。
- 探针实现：读扩展源码 grep `constrainedSampling`（`_probe_constrained_sampling`）——扩展侧 opt-in 落地后自动翻 true，无需改诊断。
- **扩展侧开关列为后续 PR**（矩阵 C20「后续」段）：属 `index.mjs` 变更，本目标边界禁止。

## D3 文档与边界

- 矩阵仅 C20 段更新（表行 + §6 消费小节）；ADR-0318 记录宿主传输决策 + strict 收尾范围；`PI_RUNTIME_CONTRACT.md` 决策辅助段新增传输形态/门控/kill-switch/回落语义。
- CHANGELOG 条目草稿入 PR_BODY（不改 CHANGELOG.md，归 P1）。
- 边界自查：不改 `index.mjs`/`pi_post_dispatch.py`/`continuation_checkpoint.py`/`pi_event_mapper.py`/`replay/*`/`data_fabric/*`/journey 测试环境行/`CHANGELOG.md`/`requirements*`/`pyproject.toml`；不改工具语义与执行路径（只做 type 注解与 schema 形状投影，运行时 core schema 不变）。
