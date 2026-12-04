# DECISIONS — GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL

> 逐桶 fallout 与关键裁定。基线见 BASELINE.md；方案见 PLAN.md。

## D1 扩展侧 opt-in：constrainedSampling 的取值与语义（WP1）

- **取值裁定：`{type: "json_schema", strict: "prefer"}`，不是布尔 `true`**。
  上游 v1.7.0 `ToolDefinition.constrainedSampling` 类型是
  `false | {type:"json_schema", strict:"prefer"|"require"} | {type:"grammar", variants}`
  （vendor `coding-agent/src/core/extensions/types.ts:619`），布尔 `true` 非法。
- **prefer 而非 require 是可用性问题不是风格问题**：bundled provider 的
  models.json 用 `api: "openai-completions"` 且未设 `supportsStrictMode`，
  vendor 默认 `supportsStrictMode: false`（openai-completions.ts:1620）；
  此时 `resolveJsonSchemaStrictSampling` 对 **require** 直接 throw
  （constrained-sampling.ts:268-271）→ 每一次带工具的请求构建硬失败；
  prefer 返回 undefined = `strict:false` = 与今天行为逐字节一致。
  ADR-0318 的「任何工具 opt-in strict:"prefer" 时不再触发 #12049 静默降级」
  同口径。provider 层真正的 strict 上送取决于 provider compat（当前关闭），
  本波交付的是**扩展注册面的 opt-in 与逐工具可观测**，如实记录不夸大。
- **manifest 读取路径**：`new URL("./strict-tool-manifest.json", import.meta.url)`
  —— vendor 经 jiti 加载扩展（loader.ts:604-609），import.meta.url = 模块
  自身 file URL，与进程 cwd 无关（pi_doctor 的 node eval harness 会从任意
  cwd 启动扩展，cwd 相对方案是偶然正确）；Docker `COPY app/ ./app/` 整目录
  拷贝自动携带同目录 manifest。
- **降级语义：缺失/损坏 → 空 Set + 一行 stderr 告警，绝不 throw**。
  factory 抛错会被 vendor loader 整体丢弃扩展（loader.ts:646-650 →
  extension=null），死的是全部 GIS 注册面，远重于全部非 strict 发送；
  空 Set 语义 = 回到 opt-in 前行为，零功能回归。观测由三层兜底：
  CI 一致性测试①、pi_doctor ratio（WARN）、stderr 告警行。
- **import/register 区零改动**：`readFileSync` 已在 index.mjs:19，URL 为
  全局；改动只在 loadNativeTools 旁的新 helper（loadStrictCleanSet）、
  factory 内 1 行、循环内 3 行。P5（vendor pin 升级）预留区无冲突；
  合并顺序：本 PR 先合（v1.7.0 manifest），P5 升级 PR 拥有下一次 manifest
  再生成（其 CI 一致性测试会强制）。

## D2 manifest 生成与一致性（WP1）

- **生成命令**：`python -m app.services.chat.pi_strict_hygiene
  --dump-manifest <path>`。谓词本体就在 pi_strict_hygiene，scripts/ 再建
  gen_* 壳只会得到 10 行转发（gen_quality_manifest.py 的薄壳模式以实体在
  app/lib 为前提，此处不成立）。
- **内容**：`{name: {strict_clean, bucket}}`，排序键 + indent 2 + 尾换行、
  无时间戳（确定性重跑逐字节可复现）；668 工具全集；
  **不含 `webgis_execute`**（扩展自注册、不在 dump tools[]；其 `arguments`
  开放对象本就不参与 opt-in）。
- **bucket 优先级 keyword > bare > typed_non_strict**（多类并存取最上游
  拒绝类）：keyword = v1.5.2 既有 16 键（需 schema 重排）；bare = #12049
  增量裸节点（type 注解可修、应趋零）；typed_non_strict = 文档化真实开放
  语义（C20 禁止删约束硬凑）。审计 subagent 备选方案 bare > keyword 的
  论点（bare 是最新回归金丝雀）亦成立，但 bucket 只影响披露口径不进门闸
  （前门闸对 bare/keyword 一视同仁翻红），维持已实现并文档化的现状。
- **一致性双闸**：① `tests/unit/test_strict_tool_manifest.py` 的
  committed == `build_strict_tool_manifest()` 整 dict 相等（增/删/改任一
  条目即红，负例自证）+ 键序锁定 + `webgis_execute` 缺席契约；② 真实
  index.mjs node harness：实际声明 constrainedSampling 的注册集合 ==
  strict_clean=true 集合（重放式检查会对投影逻辑重构假 100%，只有真实
  注册通道能抓回归）。
- **staleness 第二道闸**：`app/lib/quality/artifact_graph.py` 登记
  GeneratedEntry（generator=pi_strict_hygiene.py，inputs=谓词模块 +
  投影模块）。**inputs 故意不含 `app/tools`**：registry 数据面由 CI 内容
  等价闸以更高保真覆盖；目录级输入指纹会对每次工具注解编辑误报
  staleness（工具文件与 manifest 语义解耦：注解改动≠谓词改动）。
  `docs/quality/generated-artifacts.json` 账本已 `--update` 刷新（含其他
  以 app/tools 为输入的条目指纹随本轮工具编辑合法变化）。

## D3 长尾注解波次与逐桶 fallout（WP2）

**注解前基线（668 tools）**：全净 456（68.3%），违规 212
（bare=58 工具桶 / typed_non_strict=152 / keyword=2）。
**注解后实测（pi_doctor surface 域）**：全净 **570（85.3%）**，
违规 98。`strict_ratio` 前后值：**68.3% → 85.3%**（+114 工具翻转；
注解面 34 个工具文件，review P3-1 口径修正）。

### 本波注解面（114 工具 / 41 文件，全部「翻转 clean」）

| 投影类别 | 动作 | 代表族 |
|---|---|---|
| 同构 union 等价投影（P5 机制沿用） | `Optional[List[X]]`/`List[Dict]`/嵌套数值数组 → 既有/新增别名 | data_fabric(8)、modelops(6)、terrain(9)、rs_cube(5)、map_series(5)、feature_edit(4)+proposal(1)、project_exchange(4)、remote_sensing(6)、spatial(4)、sampling(3)、science_eval(3)、cube_window(4)、design_spec(5)、scene(3)、linked_exploration(6)、cartography(6+5)、temporal(6)、capability(2)、coord_transform(2)、templates(3)、geoai(3)、goal_repair(2)、moving_object(2)、feature_edit 系 |
| `additionalProperties: true` 删除（语义 no-op） | `Dict[str, Any]`/`dict`/`list[dict]` → `DictArg/OptDictArg/DictListArg` | payload/manifest/plan/descriptor 族（design_spec、map_series、data_join 之外的全翻族） |
| Any → 按工具体合同收窄 | GeoJSONArg（safe_parse 族）、DatasetArg（temporal 引擎 dict\|list）、StrDictArg（本地解析器 str\|dict）、NumArrayArg/NumListArg（np.asarray 合同）、AnyJsonArg（passthrough） | spatial/sampling/science_eval/coord_transform/ecology（safe_parse）；temporal/science_temporal/rs_cube（np.asarray）；linked_exploration parent_value（passthrough） |
| 约束搬运 | Field 的 min/max_items 随 WithJsonSchema 逐字段搬运（共享别名必须把约束并入 WithJsonSchema，如 cube_window `_OptStrList` 的 maxItems 4——review P1-1 抓出后修正） | cube_window（maxItems 4/16/64、minItems 2）、linked_exploration PreviewArgs（maxItems 8/16）、local_osm BboxArg（min/maxItems 4） |

**新增别名 18 个**（`app/tools/strict_schema_types.py`；等价性由
`test_strict_projection_types.py` 对抗用例锁定——24 别名（6 个 P5 + 18 个
P4）× 接受面等价 + strict-clean 双参数化，review P2-1 清偿后全覆盖）：`DictArg/OptDictArg/DictListArg/OptDictListArg/
OptIntListArg/OptNumMatrixArg/DatasetArg/StrDictArg/OptStrDictArg/
AnyJsonArg/NumListArg/NumArrayArg/OptNumArrayArg/StrOrNumListArg/
StrOrListArg/BareListArg/OptBareListArg`。
**关键机制事实**：pydantic 对 `Dict[str, Any]` 生成
`additionalProperties: true`，上游谓词把任何非 false 的该键拒绝；
JSON Schema 里键缺席 = 默认允许附加属性（RFC 6901 语义 no-op）——
**删 `additionalProperties: true` 是 no-op，删值类型才是删约束**
（P5 `OptBarrierListArg` 注释同款背书；`test_linked_exploration_tool_
annotations.py` 的 schema 契约断言已按此更新并写明原因）。

### 逐桶剩余 fallout（98 工具，不注解的理由）

- **typed 值开放字典（≈27 工具，语义必需）**：remote_sensing 13
  （bands×14 节点/endmembers/scale_factors——`Dict[str, List[List[float]]]`
  角色**开集**，删 additionalProperties 等于从公告契约抹掉值类型 = 真
  「删约束」（C20 禁止）；工具体自校验（`_bands_to_arrays` 角色显式
  命名）不改错误通道）+ detect_change_cva(t1/t2_bands)、survey_sampling
  ×3（prior_precision `Dict[str,float]`、class_dictionary `Dict[str,str]`）、
  publication×2（field_whitelists）、scale_profile×2（keep_ranks）、
  topology_check_run（bindings `Dict[str,Dict]`）、import_plan_configure
  （member_configs）、read_coverage_subset（subsets）、prepare_dataset
  （role_hints）、field_compute_preview（field_units）、
  webgis_compile_map_plan（layer_bindings）等。
- **P5 已钉 5（不动，避免三处文档翻搅）**：od_flow_edges（prefixItems
  真元组）、propose_plan（$ref 嵌套模型）、query_local_poi / polygon
  混合深度（P5 白名单）、webgis_component_update（5 开放字典，P5 白名单
  + 矩阵三处文档）。
- **混合深度/异构联合（真实语义）**：publication、ogc_service、paper_scale、
  map_comparison、scale_profile、temporal_media、label_authoring、
  scene3d orchestrator（fly_camera/run_3d_analysis）、gis_method_qualify/
  rank（gis_harness 知识面）等——同构子集未来波次可沿用本波机制。
- **未触达的预留族（本波预算内未开工，机制已验证）**：scenario_harness、
  bivariate_reliability、diagram_symbol、cartogram、thematic_authoring、
  data_join_authoring、geocompute、data_import、data_delivery、
  skill_library/skill_job、ingest、frame_product、field_contracts、
  change_detection、raster_*、print_layout、coordinate_operations、
  data_fusion_authoring、survey_sampling、topology_workbench、
  user_decision、acceptance、georeferencing、composition、
  scale_portrayal、spatial_decision、gis_action、map_operations、
  map_plan、subagent、spatial_semantics 余量等 1-2 工具小族。
  全部沿「源文件分桶 → args 类/签名双面注解 → 谓词复扫」流程可复制。

### 工具面双声明形态（本波实操教训，写入流程）

约半数工具用**显式 `args_model=` 类**（schema 权威），另一半用**签名
推导**。注解必须改对声明面；签名注解对 args_model 工具是纯文档。
`from __future__ import annotations` 的签名推导文件里注解是字符串，
经 `registry._generate_model` 的 `get_type_hints(func, include_extras=True)`
解析（本波新增，include_extras 保留 WithJsonSchema 元数据；解析失败回退
Any 不阻断注册）。带约束的 Field（min/max_items）必须逐字段 inline
投影搬运约束（P5 minItems 教训的反向：漏搬 = 公告契约被放宽；
`test_linked_exploration_tool_annotations.py` 抓出后已修正）。

## D4 pi_doctor 逐工具统计（WP3）

- **启用数唯一诚实来源 = 真实注册通道**：extension 域 node harness 的
  mock pi 捕获 `registration.constrainedSampling`（surface 域新增
  `_collect_constrained_names(surface)`：生产 dump → node --eval 加载真
  扩展 → 收集启用名集合）。Python 重放投影逻辑只会复读 manifest
  （回归不可见）；文件级 grep `_probe_constrained_sampling` 保留为
  **回退**（node 缺席/加载失败时只证明声明在场，ratio 如实标
  unavailable，不产假 100%）。
- **ratio = 启用数 / strict_clean 数（live scan 现算）**；≠100% → WARN +
  「重跑生成命令」remediation（manifest 与 live 谓词/注册面漂移的哪个
  方向都抓得住：名单漏新工具 / 谓词收紧未再生成）。goal 口径 <100% 为
  WARN 不 FAIL（诊断不阻塞）。
- **--json**：surface 域 facts 含 `strict_ratio/strict_clean/strict_total/
  constrained_sampling_enabled/constrained_sampling_names_count/
  constrained_sampling_ratio` 六字段。
- **漂移负例实测**：篡改 manifest 一条（strict_clean true→false）→
  surface WARN `ratio=455/456 (99.8%)` + remediation 行（复测后已还原）。
- extension 域顺带显示 `constrained_sampling=1`（单工具 dump 的 opt-in
  活性证明）。

## D5 chaos/provider 用例（WP4）

- **stub 形态**：OpenAI strict 400 两类文本（schema 声明违规 "In strict
  mode, ..." / 参数越界 "does not match the JSON schema"）→
  `classify_status_failure` 归 `INVALID_TOOL_SCHEMA`（结构化原因码）。
  为此 `_SCHEMA_HINTS` 增补 `"strict"`/`"json schema"` 提示词——此前
  strict 拒绝文本落 UNSUPPORTED（会进冷却退避，对不自愈类失败是无意义
  等待）。对照负例：普通 400（UNSUPPORTED）、context 双关文本
  （CONTEXT_TOO_LARGE 优先）不变。
- **宿主记录结构化原因**：健康表 `record_failure(kind="invalid_tool_schema")`
  → capability_mismatch 置位 + **不开冷却**（等再久不自愈）+ 快照
  last_failure_kind 留痕；一次成功即证伪清位（R1 语义）。
- **回落通道**：路由 degraded 链 + `health_deprioritize:<model>:mismatch`
  结构化披露（排后 ≠ 剔除）；主模型不匹配未冷却 → 保持主模型
  （operator 权威；失败证据在健康快照，路由不越权换模型）；冷却后
  `fallback_first_capable` 结构化回落。全链路**无静默降级面**。

## D6 文档与矩阵（WP4）

- 矩阵仅改 C20 行与 ：308「后续」措辞（diff 已核）；ADR-0325 新增
  （opt-in 机制 / manifest 生成与一致性 / prefer 裁定 / 启用口径 /
  剩余长尾）；`PI_RUNTIME_CONTRACT.md` 未涉及（schema strict 段在矩阵
  C20 与 ADR，无独立段落需改——开局三读核实该文件无 strict 消费面）。
- goal 事实清单勘误：`test_pi_native_surface.py:309` 的 `xfail(strict)`
  在 P5（#2350）已摘除并重构为白名单硬闸——本波**无 xfail 可摘**；
  `test_strict_hygiene_longtail_disclosure` 的 `any(bare)` 断言在本波后
  仍然成立（剩余族仍有 bare 节点，非全注解态），无需改动。
- golden（`test_pi_schema_coercion_golden.py`）零变化：活体比对 22 用例
  全过——本波只重排 schema 声明形状，运行时校验/强制转换语义不变
  （WithJsonSchema 不改 core schema）。
- CHANGELOG 条目草稿入 PR_BODY（不改 CHANGELOG.md，归 P1）。

### review 清偿补录（P1-2 / P1-3）

- **P1-2（local_osm bbox）**：初版把无注解的 `bbox` 收窄为 `NumListArg`，
  砍掉了服务层 `_parse_bbox` 的**数字字符串 bbox 合法输入**（`_BBOX_RE`，
  tests 有该形态）。清偿：新增 `BboxArg`（`str | List[float]`，schema
  `["string","array"]` + items:number + min/maxItems 4），dispatch 实测
  字符串/列表双形态都到达工具体（业务级错误而非 VALIDATION_ERROR）；
  `test_strict_projection_types.py` 补 BboxArg 用例（含字符串正例）。
- **P1-3（vendor 通道语义可达性）**：strict 工具线上唯一通路是 vendor
  RPC——上游 400 的 body 不可达（provider-obs 只有 {status, retry_after}）。
  初版 `_SCHEMA_HINTS` 只接通了 httpx 直连通道；清偿：
  `agent_pi_bridge.classify_retry_error_text`（auto_retry 事件
  errorMessage 文本可达宿主）词表对齐增加 strict/json schema/tool schema
  → `invalid_tool_schema`（健康表免冷却 + 能力不匹配标记），chaos 用例
  补 vendor 通道分类断言（非 strict 词表行为零变化对照）。

## D7 边界自查

- 不改 vendor gitlink/构建脚本/sentinel/矩阵 §3/pin 表；不改
  pi_event_mapper.py/continuation_checkpoint.py/index.mjs import 区。
- 不改 #2354 的 39 文件（`app/tools/__init__.py`、
  `support_transform_tools.py`、`algorithms/interpolation.py`、
  `method_references.py` 均未触碰）；不改 workflow_runtime/**、
  frontend/**、atlas_batch/**、CHANGELOG.md、README.md、既有 ADR。
- 不改工具执行路径与语义：全部改动为 schema 声明形状（WithJsonSchema
  重排）与类型注解；注册面唯一行为变更是受控的 constrainedSampling
  opt-in（prefer，schema 不过谓词时静默回 strict:false）。
- `git diff --check` 干净；worktree 保留（vendor 已构建）。
