# DECISIONS — GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT

## D1：provider 层 strict 上送的真实杠杆（审计结论）

prompt 预设「provider.py 构造工具定义」与仓库实际不符：`provider.py` 只做
失败分类/归一化，请求构造分两通道。实测链路：

| 通道 | 工具定义来源 | strict 上送杠杆 | 本波落点 |
|---|---|---|---|
| **vendor Pi**（线上唯一通路） | 扩展 registerTool（ADR-0325 manifest 驱动） | spawn 期 models.json provider `compat.supportsStrictMode`（vendor `detectCompat` 默认 false；`openai-completions.ts:1443` 以 `compat.supportsStrictMode !== false` 决定是否随每个工具发送 `strict` 字段；RPC 无逐请求透传，改 vendor 被禁止） | `pi_rpc_client.py` compat 块合并 `strict_compat_overrides()`（声明边界外最小触碰） |
| **direct llm_client**（ChatEngine 路径） | `execution_engine._select_tools` → `registry.get_schemas()`（OpenAI function 格式，无 strict 字段） | 请求构造层注入（registry 静态 schema 不动 —— `get_schemas` 消费方含 REST /tools、capability parity 指纹） | `strict_compat.call_llm_with_strict_fallback` + `execution_engine._call_llm` 一行接线 |

400 语义通道：vendor 通道 body 不可达（auto_retry errorMessage 文本 →
`classify_retry_error_text` → 健康表，ADR-0325 既有）；direct 通道
`classify_exception` → `INVALID_TOOL_SCHEMA` → 本波单次回落。

**回落语义裁定**：单次、按工具（文本提取失败则全部 strict 工具一次去
strict，reason 留痕）、decision_log 结构化事件（tool/reason/attempt=2）、
第二次失败走既有错误通道不循环。vendor 通道不引入 turn 级循环（红线）。

## D2：strict_ratio 门槛口径漂移

事实记录 668 工具 / 570 strict；本机实测 **672 / 573**（#2354 新增 4 个
`support_transform_*`，且 `export_atlas` 因 `grid_sheeting: Optional[dict]`
回归 non-strict、manifest 未再生成 → master 基线上闸①即红、surface 域
99.5% WARN）。门槛按 `≥ ceil(0.92×672) = 619` 执行；manifest 重生成把
constrained_sampling_ratio 收拢回 100%。

## D3：剩余 39 个 fallout 逐桶清单（本波后，以重生成 manifest 为准）

（keyword=2 + typed_non_strict=37；名单 = `strict-tool-manifest.json`
`strict_clean=false` 全集。）

### 桶 A：typed 值开放字典（语义必需，C20 禁止删值类型）—— 27 个
| 工具 | 违规字段 | 值类型 |
|---|---|---|
| remote_sensing ×13（band_correlation_table / compute_spectral_index / extract_endmembers_vca / ica_transform / linear_unmixing / matched_filter / mnf_transform / rx_anomaly / segment_image / spectral_angle_mapper / spectral_information_divergence / tasseled_cap / robust_normalize） | `bands`（compute_spectral_index 另有 scale_factors；spectral_angle_mapper / spectral_information_divergence 另有 endmembers；robust_normalize 另有 reference） | `Dict[str, List[List[float]]]` 等 —— 波段角色是语义开集，删值类型=删约束 |
| detect_change_cva | t1_bands/t2_bands | `Dict[str, List[float]]` |
| survey_create_design / survey_design_preview | prior_precision | `Dict[str, float]` |
| survey_frame_preview | class_dictionary | `Dict[str, str]` |
| publication_draft / publication_prepare | field_whitelists | 开放字典（selected_layer_ids 为同构可投影但被同工具钉死） |
| field_compute_preview | field_units / scope / columns.items | 值类型字典 + 开放项 |
| topology_check_run | bindings | `Dict[str, Dict[str, Any]]` |
| webgis_compile_map_plan | layer_bindings（amendments.items 为可投影但被同工具钉死） | 图层绑定开集 |
| import_plan_configure | member_configs | 开放字典 |
| read_coverage_subset | subsets | 开放字典（bbox/bands 已随本波 materialize 同步投影） |
| prepare_dataset | role_hints | 开放字典 |
| webgis_apply/preview_scale_representation ×2 | keep_ranks | `Dict[str, List[int]]`（值类型已知，C20 保持） |

### 桶 B：P5 钉死（前门白名单 + 三处文档联动，本波不动）—— 3 个
query_local_poi（polygon 混合深度 5 路 union）、search_poi_polygon（同构）、
webgis_component_update（placement/style/options/chart/stats 5 开放字典）。

### 桶 C：所有权外（非 `app/tools/**`，需模块所有者波次）—— 5 个
gis_method_qualify / gis_method_rank（`app/services/gis_harness/knowledge_tools.py`，
profile 开放字典）、webgis_product_edit（`app/services/gis_harness/
tool_product_edit.py`，payload 开放字典）、webgis_temporal_media_plan /
webgis_temporal_media_submit（args_model 在 `app/services/temporal_media/
contracts.py`，frame_ids `Optional[List[str]]` —— 工具文件内子类覆写会复制
FieldInfo 且跨模块漂移，留待 contracts 所有者）。
strict_ratio 收敛上界 ≈ 95.9%（633+5）/672（桶 C 翻转后）。

### 桶 D：其他开放语义（规则体/裁决开放字典）—— 4 个
topology_ruleset_configure（rules.items 开放 dict 规则体）、
topology_repair_preview（ownership_choice 开放字典）、
od_flow_edges（weight_domain prefixItems 真元组 + category_values/palette
联合，keyword 桶）、propose_plan（steps.items `$ref` 嵌套，keyword 桶）。

## D4：边界外触碰申报（配合 DEDUP_MATRIX）

- `pi_rpc_client.py`：compat dict 加 `**_strict_compat_overrides()` 一处 +
  15 行 `_strict_compat_overrides()` 辅助函数（延迟 import、异常降级空
  dict，绝不阻断 spawn）。
- `execution_engine.py`：`_call_llm` 内 `call_llm` →
  `call_llm_with_strict_fallback(call_llm, ...)` 一行 + 6 行注释。
- `.env.example`：`PI_PROVIDER_STRICT_TOOLS` 登记一行。
- 均不在 P1（app/api、migrations、CHANGELOG）/ P2（frontend、workflows）/
  P3（atlas_jobs、atlas 前端）/ P5（usage_ledger 族、pi_event_mapper 等）
  占用清单。

## D5：与本波注解相关的机制裁定

- `Field(min_length/max_length)` 是 pydantic **运行时**列表校验 —— 投影
  时保留 Field 原参数不动，`maxItems/minItems` 手抄进 `WithJsonSchema`
  dict（防「替换丢约束」；raster_expression describe/probe、moving_object
  entity_filter/palette 实操）。
- coordinate_operations 的 `Field(json_schema_extra={"ref_cursor": True})`
  被 WithJsonSchema 整体替换 → ref_cursor 手抄进投影 dict
  （`{"type": "object", "ref_cursor": True}`）。
- 新别名 `OptAnyListArg`（`Optional[List[Any]]` → `["array","null"]` 单
  节点）入 `strict_schema_types.py` 并同步
  `test_strict_projection_types.py::_CASES`（接受面等价 7 例）。
- goal_repair 的签名面 ADR-0325 已投影但 args_model 是 schema 权威 ——
  本波补齐模型面（教训：**注解必须落权威面**，签名投影是纯文档）。

## D6：独立 review P0 与任务书前提修正（本波最重要的裁定）

对抗 review（只读 subagent + 实证）发现：vendor 在 strict 解析通过后，
请求发送的不是原 schema，而是 `makeStrictJsonSchema` **变换后**的 schema
——对象分支末尾无条件 `required=propertyNames; additionalProperties=false`
（vendor 源码亲手复核 + 实证）。后果：无 `properties` 的裸
`{"type":"object"}` 节点（本波与既往波次的开放字典投影 DictArg/DictListArg
族、items:{"type":"object"}）被闭合为 wire 面只接受 `{}`。全链路（manifest
谓词、ADR、测试、golden）此前只验证过**拒绝语义**（`pi_strict_hygiene`
自述「不移植 nullability 自动改写等变换」）——「clean」从未蕴含「变换后
接受面不缩水」。

任务书 Oracle「默认对声明支持的 provider 启用」+「provider_strict_upload=
enabled」隐含了「启用即安全」，该前提被证伪。**裁定：安全优先，缺省改
显式 opt-in**：

- `PI_PROVIDER_STRICT_TOOLS` 未设 = 关（models.json compat 合并空 dict，
  字节面同 master；请求体零 `strict` 键——与 ADR-0325 以来「上送惰性」
  的生产行为完全一致，P0 引信拔除）；
- `=1` 且家族在能力表内 → 显式启用（运维对真实后端验证开放字典参数
  语义保持之后的动作；`provider_strict_upload=enabled` 状态可由此达到
  并已在验证中演示）；
- `=0` → kill-switch（原语义不变）。
- `strict_ratio` 指标语义不变（= 谓词 clean 卫生度量，与 ADR-0325 口径
  一致），94.2% 不受影响；strict-safe（变换不缩水）是启用前的独立验证
  维度，不属于本指标。

连带清偿：direct 通道回落改整请求剥全部 strict（P1-1：原始 schema 上
per-tool 剥离会级联 400）；WithJsonSchema 声明面 maxItems 内联补齐
（P2-1）；pi_doctor 台账读取前置（P2-3）；decision_log 后台写（P2-4）；
`list[dict]` 键型收窄披露（P2-2）。

## D7：manifest 翻转计数口径

基线 manifest（陈旧，668 工具/570 clean）→ 重生成（672/633）：严格
false→true 翻转 59 处 + 新注册 4 工具（`support_transform_*`，全部
clean）= 633；本波注解编辑触达 60 个工具（export_atlas 为 clean→false
→clean 回归修复，计入 59）。PR/ADR 的「60 工具注解」指编辑触达数。
