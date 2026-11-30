# ToolSurface V2 —— 统一投影 / 确定性检索 / Schema 压缩

## 投影

`app/services/tool_surface_v2.py` · `ToolSurfaceProjector(registry, catalog)`。

ToolSurface 是**投影**不是注册中心：唯一输入是 ToolRegistry 真相与既有
ToolCatalog 选择语义（tier1 恒发 / tier2 关键词∪计划域∪sticky / 24KB 预算 /
`list_available_tools` 自救 —— 全部保留），输出：

```python
proj = projector.project(SurfaceRequest(
    user_message="成都的泰森多边形分析",
    session_id=..., declared_domains=..., turn_id=..., surface=harness_surface,
    compress="none",          # none|compact|minimal
    retrieval=True, retrieval_k=6,
))
proj.schemas        # 模型可见 schema（registry 序 + 检索补强追加）
proj.reasons        # name -> [tier1|domain:*|surface_preferred|retrieval(score,matched)]
proj.dropped        # name -> lifecycle:*|budget
proj.bytes_used / proj.fingerprint
```

### 消费方

- **legacy 引擎**：`execution_engine._select_tools` 经 `_augment_tool_surface`
  additive 后处理（仅真实 ToolCatalog；subagent `_FrozenCatalog` 白名单是权威
  边界，检索绝不越权）。异常 → 既有行为不变。
- **Pi 适配层**：`native_surface_snapshot(names)` 用同一投影栈产出原生面
  schema（仍从活注册表 dump，绝不手写第二清单）。
- **评测**：`reasons`/`dropped` 是召回率/泄漏率的断言面。

### 检索补强（§13）

`app/services/chat/tool_retrieval.py` —— 零网络、零嵌入、纯确定性：

- 语料 = descriptor 的 name/domains/tags/capabilities/algorithms/description；
- CJK bigram + ASCII 词切词；名字命中 > tags > domains > capability > 描述；
- 索引按 `registry_fingerprint()` 缓存（注册表变化自动失效）；
- 只在预算空隙补工具（≤ retrieval_k），**tier-3 永不因检索进入可见面**；
- tie-break 按名升序 —— 同输入必同输出。

## Schema 压缩（§14）

`app/services/chat/schema_compression.py`：**不隐藏校验性约束**
（required/类型/enum 语义保留），压缩文本与噪音：

- `compact`（默认档）：描述 → summary（有界），参数描述有界化，长 enum 截断
  展示 + 计数提示（registry 校验仍按完整 enum —— 校验模型与展示 schema 本就分离），
  剥离 pydantic 噪音（$defs/additionalProperties/format/title）；
- `minimal`：再剥参数 default/description（subagent 等角色视图）；
- `compression_report(schemas)` 输出前后字节（观测/评测）。

引擎默认 `TOOL_SURFACE_COMPRESS=none`（回归零风险）；compact 经投影 API 或
环境变量启用。

## 基准（§36 抽样）

`tests/unit/test_tool_surface_v2.py::test_tool_selection_golden_benchmark`：
golden 用例（意图 → 必须可达 / 禁止泄漏），recall ≥ 0.99 门 + 零禁止工具泄漏 +
tier-3 零泄漏。全量语料见 [trace-replay.md](trace-replay.md)。

## V3 动态面（ADR-0103）

`app/services/chat/tool_surface_v3.py` · `DynamicToolSurface(registry)` ——
完整选择管线（V2 是既有 catalog 结果的 additive 补强；V3 从上下文出发独立
投影）：

```text
ToolSelectionContext（user_message / task_type / workflow_stage /
    active_capabilities / declared_domains / data_profile_domains /
    map_state_summary / role / k_min / k_max / byte_budget）
  → capability 检索（AlgorithmRegistry.capability_tool_map 反查直入候选
    + 词法 rank_tools，capability 命中加权）
  → contract 过滤（lifecycle 非模型可见 / tier≥3 或
    effective_security_tier≥3 / 角色副作用策略）
  → rank & select（10-30 个，DEFAULT_K_MIN/K_MAX；分数降序 tie-break 按名
    —— 同输入必同输出）
  → 压缩投影（compress_schema + byte_budget + 指纹）
```

- 核心前门 `CORE_TOOL_NAMES`（webgis_map_intent / webgis_map_product /
  webgis_cartography_status / list_available_tools）无论检索结果如何在面
  （仍过 contract 过滤）；
- k_min 是提示不是配额：检索不中不强行凑数 —— 模型保有
  `list_available_tools` 两跳通道；选择全量可解释（reasons / dropped /
  retriever / selection_trace 进 trace 与评测断言面）；
- tier-3 / destructive 永不经本管线进入模型可见面。

### 可插拔语义检索

`TOOL_RETRIEVAL_SEMANTIC="module:callable"`（签名
`(registry, query, top_k) -> Sequence[RetrievalHit]`）注入语义检索；未设置 /
加载失败 / 调用异常一律降级词法 baseline（词法永远先跑，投影绝不失败）。
实际服务方记录在 `SurfaceSelection.retriever`（`lexical` /
`semantic:<spec>`）。

### 角色副作用策略

`ROLE_SIDE_EFFECT_POLICY`：corpus_worker / doc_crosscheck /
descriptor_enrichment / static_analysis 四个高吞吐角色按白名单过滤突变类
工具（static_analysis 只留 pure / deterministic_compute；corpus_worker 另放
行 artifact_creation）。未列角色全部允许（tier-3 仍被闸拦）；命中过滤记
`role_policy:<role>:<side_effect>`。

### Pi 动态注册面

`app/services/chat/pi_native_surface.py`：

- **spawn dump v2**（`pi_surface_for_spawn` → `write_surface_file` 原子写、
  fail-fast）：`{version: 2, tools, default_active, execute_proxy}`。tools =
  注册超集（`registered_surface_names`：全部 model-visible、非 tier-3、非
  external_unavailable；native 7 保持完整 schema，长尾注册 dormant 压缩
  schema）；`default_active` 恒为冻结 native 面（Phase 1 兼容）。
- **per-turn 激活**：`bind_turn_prompt`（`app/services/chat/pi_turn_context.py`）
  经 `compute_turn_active_tools`（V3 selector；恒含 native 7、绝不含 tier-3，
  失败/关闭 → 空串不注入）在用户消息与 turn marker 之间追加
  `[WEBGIS_ACTIVE_TOOLS:[...]]` marker（必须保持最后）；扩展在
  `before_agent_start` 扫描并 `pi.setActiveTools`（vendor 语义：下个 agent
  turn 生效 —— 零 vendor 修改）。`PI_DYNAMIC_TOOL_SURFACE=0` 整体退回冻结
  7 + proxy。
- **直呼分类**：`resolve_pi_tool_call(..., registered_surface=...)` 把注册
  面上的裸名调用分类为 `execute` —— 与 `webgis_execute(inner)` 同一条
  ToolDispatchService 管线（ToolRegistry 仍是唯一执行真相，Pi 面只是投影，
  dispatch 侧 registry 存在性/tier/确认闸不变）；面外裸名照旧 reject 并指向
  `list_available_tools`。

测试锚点：`tests/unit/test_tool_surface_v3.py`、
`tests/unit/test_pi_dynamic_surface.py`。

## V1.5 加固（ADR-0253）

`harness/pi-typed-tool-surface-v1` 在不改变上述投影语义的前提下补三个生产缺口：

- **激活面字节预算**（`pi_native_surface.apply_surface_byte_budget`）：
  per-turn 名单按 `registry.schema_size`（#1062 缓存）贪心装入，默认
  32KB（`PI_SURFACE_BYTE_BUDGET`，0=off）；native 前门 + proxy 常量恒
  保留，裁剪记因 `byte_budget` 并入 disclosure / `Stage.TOOL_SURFACE`
  链发射（`surface_bytes`/`surface_budget`/`budget_dropped`）与
  `pi_surface` metrics。spawn dump 不动（dormant schema 不压缩——单一
  真相纪律）。
- **pre-dispatch 输入闸**（`app/services/chat/pi_input_gate.py`）：
  Pi 边界在 dedup/wave 排队/ref 解析**之前**做零误拒分层校验（同一归
  一化表 → unknown-field/required → 容器-标量结构错位 → 无字符串叶子
  树的 field TypeAdapter 探针/全量 `model_validate` 升级档；oversized
  与 registry 同款旁路；闸自身故障 fail-open）。拒绝返回
  `SCHEMA_VALIDATION_REJECTED`（issues + retryable），不伪装成工具业务
  失败；registry dispatch 内校验原样保留（权威兜底）。
  `ToolRegistry.args_model()` 为新增公开只读访问器（闸与 dispatch 共享
  同一模型对象）。
- **面指标**（`app/services/chat/pi_surface_metrics.py`）：invalid
  tool-name / schema-validation-rejected / proxy-fallback / direct 计数
  + 最近面投影快照；`/api/v1/metrics/digest` 增 additive `pi_surface`
  段。回归门：`tests/unit/test_pi_surface_metrics.py`（golden 面质量 +
  gate 有界时延）、`tests/unit/test_pi_surface_parity.py`（gate 与
  registry 校验双向 parity、裸名/proxy 入口等价、tier 双路不可达）。

测试锚点（新增）：`tests/unit/test_pi_surface_budget.py`、
`tests/unit/test_pi_input_gate.py`、`tests/unit/test_pi_surface_metrics.py`、
`tests/unit/test_pi_surface_parity.py`。

## 能力代际治理（GOAL-20261130-01，2026-11-30）

**事实源**：工具面代际 = runtime manifest fingerprint（`pi_tool_spec.
current_registry_generation`，v5 投影含每工具 descriptor 全契约摘要）；
模型配置代际 = `model_config.config_generation()`。worker 侧 spawn 锚定
字段在 rpc client（`spawn_surface_generation` / `spawn_config_generation`）。
状态投影（闭词表 `up_to_date / stale / pending / blocked / unknown /
unavailable`）在 `app/services/chat/pi_capability_epoch.py` —— 只读，
不是第二权威。

**生效语义（新增/升级/撤销工具与技能）**

1. 动态注册（技能上传 `POST /config/skills/upload`、`POST /config/skills/refresh`、
   `refresh_skill_surface` 工具、扩展投影变化）会重算权威 manifest
   （anchored refresh；`PI_CAPABILITY_EPOCH_REFRESH=0` 可关闭回到旧行为）；
2. generation 变化后，**下一 turn 边界**既有回收路径自动 stop+start 该
   worker（`PI_SURFACE_HOT_RECYCLE` 默认 ON；在飞 turn 一律延迟，绝不
   杀活回合）；
3. 换代前旧 dump 上的调用：未注册工具在执行真相处 typed
   `UNKNOWN_TOOL`；schema/权限漂移的 echo 对拍 typed
   `SURFACE_FINGERPRINT_MISMATCH`（fail-closed）—— 撤销即生效，不依赖
   worker 重启；
4. 模型包弃用：`webgis_model_builder_deprecate`（published → deprecated，
   幂等标注、不可逆）；弃用版本 `resolve(require_published)` typed
   `MODEL_NOT_PUBLISHED`，同 id 新版本发布即可绕行。

**可见性**

- 用户级：`GET /chat/sessions/{id}/runtime` 的 `capability_epoch` 块
  （只两个状态词，无指纹）；`refresh_skill_surface` 的
  `native_schema_layer.mode` 如实回答"何时对模型可见"；
- 运维级：`GET /api/v1/metrics/digest` 的 `pi_capability_epoch` 段
  （每 worker surface/config 状态 + 有界变更历史 ring，容量 ≤32、
  digest 只出最近 16 条；指纹只出
  前缀）；前端「系统健康 → Pi 能力代际」卡消费同源。

**监控阈值（同环境基线，越界即排查）**

| 指标 | 预算 | 依据 |
|---|---|---|
| 1k descriptors anchored 重编译 | p95 ≤ 2.5s | `tests/benchmarks/test_pi_capability_epoch_perf.py` |
| 编译期间 generation 读 | p95 ≤ 50ms（旧代快照，不阻塞） | 同上（缓存命中无锁直读；编译期间非阻塞旧代快照） |
| 同代重复回收 | 0 次（同 generation 不 recycle） | `tests/unit/test_pi_surface_refresh.py` |
| surface_recycles | 仅随真实代变化 +1（按 reason 可归因） | digest `pi_surface.surface_recycles` |

**未知代际应对**：任一侧无代事实（v2 dump / `PI_TOOL_ABI=0` / manifest
不可用）→ 状态 `unknown`，回收 fail-open 不触发、观测面不谎报 —— 按住
`pi_doctor --json` 的 surface/vendor 域与 digest 段对账后再操作。

**回滚**：`PI_CAPABILITY_EPOCH_REFRESH=0`（停止 anchored 重算）+
`PI_SURFACE_HOT_RECYCLE=0`（停止自动换代）恢复 master 行为；
`PI_TOOL_ABI=0` 为整面回退（v2 dump）。测试锚点：
`tests/unit/test_pi_capability_epoch*.py`、
`tests/integration/test_pi_capability_epoch_journey.py`（PI_JOURNEY_E2E=1）。
