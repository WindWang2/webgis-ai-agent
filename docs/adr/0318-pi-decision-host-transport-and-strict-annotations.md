# 0318. Pi 决策辅助生产接线（宿主侧 classify 传输）与 schema strict 注解收尾（等价投影）

**Date:** 2026-12-04
**Status:** 已实现
**Branch:** `zcode/p5-pi-decision-strict-20261203-bf00e4a1`
**Baselines:** ADR-0282 · ADR-0301（决策能力 C22 消费裁定）· ADR-0305（C20 schema 卫生）· ADR-0307（v1.7.0 pin）· origin/master `ca20baee6`

## Context

两条「注入点已留、生产未接通」的 Pi 能力在本波收尾：

1. **决策辅助（C22）**：`app/services/chat/pi_decision.py` 已有闭集出题/
   严格验证/宿主闸全套（`PI_DECISION_ASSIST=1` 门控、`no_provider` 诚实
   回落），但 `set_decision_assist_transport` 注入点无人调用——生产
   classify 传输未接线（矩阵 §6 C22 原记载「如实披露」）。上游 v1.6.1 起
   codemode 提供 `models.classify()`，但宿主主流程内扩展被占用（C22 裁定
   不在 dispatch 内做同步 classify 往返），且 `index.mjs` 有并行占用——
   传输必须落在宿主侧。
2. **schema strict（C20）**：native 前门 2 例 xfail(strict)
   （`query_local_poi`/`webgis_component_update`），长尾按上游完整拒绝
   谓词 299/668 违规（bare=188 为 #12049 最重桶）。扩展 `registerTool`
   未设 `constrainedSampling` → 线上 `strict:false`，车道为预接入卫生。

## Decision

### 一、宿主侧 classify 传输（新增 `app/services/chat/pi_decision_assist_transport.py`）

- **provider 复用**：`resolve_llm_config(ModelRole.SPATIAL)`（与
  spatial_reasoning/prescriptive_advisor 同角色——「内嵌 LLM 调用 + 结构化
  JSON」语义），同一端点三元组、同一 `call_llm` 池化 client、同一 egress
  allowlist hook——**零新增网络出口登记**。provider 无 `response_format`
  通道（`_build_payload` 实证）→ prompt 内嵌 JSON 约定 + 剥围栏 + 首个
  平衡大括号截取（house 范式）+ 严格形状校验。
- **资源收紧**：classify 是短闭集问答——`max_tokens=256`、
  `timeout_s=10s`（每次请求级）+ `asyncio.wait_for` 硬截止（仓内先例
  `pi_rpc_client`）。单次调用无重试：慢/挂诚实不可用，回落确定性规则。
- **装配点**：`pi_decision_wiring.get_decision_assist()` 单例创建处经
  `build_host_transport()` 工厂接入——覆盖一切调用路径、无 lifespan 时序
  竞态。门控三条件：`PI_DECISION_ASSIST=1`（默认关，行为与未接线逐字节
  一致）、kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` 强制回落、
  `PI_DECISION_CLASSIFIER` 非空（否则宿主闸 `no_provider`）。
- **model_ref 语义**：`PI_DECISION_CLASSIFIER`（`provider/model`）取最后
  一段覆盖 `cfg.model`——同一 OpenAI 兼容端点上可为分类器配更便宜的小
  模型；provider 维度由 `resolve_llm_config` 决定，传输侧不引入第二套
  凭据。
- **错误分层与披露**：超时/端点失败 → `DecisionTransportUnavailable`
  （status=unavailable）；输出不合规 → `DecisionTransportOutputInvalid`
  （rejected/provider_error）；越出候选闭集/低置信 → 宿主验题闸 typed
  拒绝。wiring meta additive 披露：尝试失败记
  `decision_assist_unavailable: <reason_code>`；classify 与规则冲突时
  **规则优先**且双记 `gate = {classify_choice, deterministic_task,
  resolved_by: "deterministic_rule"}`（随 `map_plan_tools`
  `summary["decision_assist"]` 进回执面）。`decision_log.py` 的
  `ToolDecisionRecord` 是工具选择专用语义，不强接（避免伪造工具选择
  记录）——双记落 decision meta + 结构化 logger。

### 二、schema strict 注解收尾（等价投影机制）

- **机制裁定**：上游谓词拒 anyOf 内结构化变体，但**单节点 `type` 数组合法**
  （`isObjectSchema` 仅匹配 `type === "object"` 字面量）。同构 union 可用
  pydantic `WithJsonSchema` 做**等价投影**——只重排声明 schema 形状，
  运行时 core schema 不变（输入面语义零变更）。别名住
  `app/tools/strict_schema_types.py`（`GeoJSONArg`/`PointArg`/
  `PointListArg`/`PointLayerArg`/`OptNumListArg`/`OptStrListArg`/
  `OptBarrierListArg`/`LevelsArg`），等价性由
  `tests/unit/test_strict_projection_types.py` 对抗用例锁定（含空数组
  空认可、混合深度、元素越界、lax coercion 负例——初版投影的
  `minItems` 不等价正是被该测试抓出后移除）。
- **注解波次**：`spatial_stats`(34)/`advanced_spatial`(30)/
  `network_tools`(8)/`point_pattern_tools`(8)/`chinese_maps`(9) 共
  **89 个违规工具** type 注解（≥2 族/≥80 工具达标）：88 个全净，
  `search_poi_polygon` 归 `typed_non_strict`（工具体自校验坐标点合法性
  并钉定 typed「坐标点」错误通道——`test_chinese_maps_split`——环元素
  必须容忍标量/缺分量点，混合深度 union 不可等价投影）；`strict_ratio`
  369/668（55.2%）→ **456/668（68.3%）**。
- **前门 xfail 摘除**：`query_local_poi` 的 `bbox`/`subtype` 投影后
  strict-clean；`polygon` 混合深度 5 路坐标 union **不可等价投影**（items
  逐元素独立校验会放宽接受面）→ 保持 `typed_non_strict`。
  `webgis_component_update` 5 个开放字典参数保持 `typed_non_strict`
  （组件样式合并语义必需）。前门测试重构为「bare/keyword 恒空 + 全净
  工具 other 恒空 + typed_non_strict 精确白名单（路径与类都锁定）」——
  **无 xfail、纯宿主侧判定、不依赖扩展侧开关**，比整刀 xfail 更强。
- **谓词上移**：移植从测试文件上移 `app/services/chat/pi_strict_hygiene.py`
  （`scan_surface_strict` 聚合）——pi_doctor `strict_ratio` 与前门闸共享
  同一实现防漂移；测试文件薄再导出。
- **可观测**：pi_doctor surface 域新增 `strict_ratio`（全净/已注册）与
  `constrained_sampling_enabled`（扩展源码文件级探针，本波如实显示
  false）。
- **不做**：不升 pin、不改 floor；不动 `index.mjs`、不启用扩展侧
  `constrainedSampling`（后续 PR，落地后探针自动翻 true）；剩余长尾
  （211 工具：开放字典 171 + 结构化联合 160 节点为主）逐桶 fallout 记
  planning DECISIONS.md，属后续波次。

## Consequences

- 决策辅助在 `PI_DECISION_ASSIST=1` + `PI_DECISION_CLASSIFIER` 配置后
  全链路可用（classify → 宿主验题 → 平级闸采纳/冲突规则优先双记）；
  默认关闭零行为差。provider 需支持 OpenAI 兼容 chat completions（既有
  LLM_BASE_URL 三元组）。
- 89 工具 schema strict-clean 后，任何工具 opt-in `strict:"prefer"` 时
  不再触发 #12049 静默降级；Anthropic 侧 #12067 额外参数禁令同样受益。
- 新增行为面（传输/披露字段/前门白名单）全部 additive；决策辅助既有
  测试（含精确 dict 断言）零改动通过。工具注解波次的输入面等价性由
  两层锁定：pydantic 投影等价（`test_strict_projection_types.py`）+
  运行时合同探针（`test_strict_annotation_dispatch_probes.py`，对每个
  坐标列表注解点出工具体文档化形态正例——独立 review P0-1（初版
  `search_poi_polygon` 误用 GeoJSONArg 收窄 bbox/坐标环输入）即由该类
  探针定位后修正）。
