# Pi Native GIS Agent Runtime Contract（G01-PI-NATIVE-RUNTIME）

> 状态：与 `zcode/goal-pi-native-gis-runtime-20261107` 分支代码同步（ADR-0286）；
> G12（ADR-0288）、G22 增补。pin 演进以 `docs/PI_UPSTREAM_COMPAT_MATRIX.md`
> 版本历史为准——当前 vendor pin **v1.7.0**（gitlink `fb0fe8235`，ADR-0307；
> 协议 floor v1.5.1；本文 §1–§12 撰写于 v1.5.2，v1.6.x/v1.7.0 两次升级均
> 零协议漂移，见矩阵 §4.5/§4.6）。
> 本文是 Pi 运行时的**行为契约**——每条声明都有测试锚点；改动契约须改本文 + 测试。

## 1. 角色与唯一事实源

| 事实 | 权威 | Pi 侧消费 |
|---|---|---|
| Agent 运行宿主 | vendored Pi v1.5.2（gitlink `b4afdddf`；G22 前为 v1.5.1/v1.5.0） | `PiBridge` spawn `rpc-entry`（`--no-builtin-tools --no-session`） |
| 工具执行入口 | GIS `ToolRegistry` / `ToolDispatchService` | `dispatch_tool` 唯一管线（capability bind 在 dispatch 内是唯一执行权威） |
| 会话/turn 台账 | `harness_kernel`（turn_journal / TurnStatus） | `begin_turn`/`end_turn`；settle coordinator 是唯一结算编排 |
| 地图事实 | MapSpec / 状态权威 | settle 效果序（`run_settle_effects`）投影 |
| 工具面投影 | `pi_native_surface`（dump + per-turn 激活面） | dump 只在 spawn 写；激活面每 turn 经 `[WEBGIS_ACTIVE_TOOLS:...]` |

**禁止**：平行工具注册中心、平行 MapSpec、平行会话持久化、第二渲染器/编排器。

## 2. Turn 生命周期（PI-01，ADR-0286 D1）

```
CREATED → STARTING → RUNNING ⇄ TOOL_WAIT
             │          │        │
             └────→ CANCELLING → SETTLING → SETTLED | FAILED（终态）
```

- 状态机：`app/services/chat/pi_turn_state.py`（`TurnPhaseTracker`：转移守卫、
  非法转移拒绝+计数、settlement 门闩恰好一次、有界转移轨迹 ≤32）。
- 两条宿主路径（`prompt` / `stream_prompt`）与旗标同点挂载；终相位映射：
  kernel `completed`/`refused` → `SETTLED`，其余（含未知词表）→ `FAILED`
  （fail-closed；细粒度取消/失败差异在 `TurnEvidence.OutcomeRecorder`）。
- **exactly-once settlement**：`_settle_turn_outcome` 的相位门闩在 bridge 边界
  拦截第二次结算（coordinator 幂等收据仍是兜底权威）。未知 kernel status →
  tracker `fail_task`（不再误结算 completed）。
- 观测：`TurnEvidence.to_summary()["turn_phase"]`（相位/轨迹/非法计数/
  settlement 尝试次数）；`task_start` SSE 携带 `runtime_mode`。
- 测试：`tests/unit/test_pi_turn_state_machine.py`（18 用例）。

## 3. 会话与 turn 归属（PI-02）

- turn_id：`turn-<uuid12>`；HMAC-SHA256 turn token 绑 `(sid,tid,iat)`，
  15min / ±30s；路由忽略 caller 路由字段，仅信签名 + live-turn（不活跃 409）。
- stale write 四层拒绝：tracker 迟到 step 丢弃、plan 证据迟到跳过、kernel
  `tool_late` 台账、surface receipt 指纹对照。
- writer lease：`pi-writer:{session_id}` 分布式锁，丢失即 policy abort；
  释放 owner-checked 幂等。
- **resume（DUP-1）**：POST 带 `Last-Event-ID` 是纯重放（同消息 + 有意义 id
  匹配唯一 buffer），绝不重发 prompt；模糊匹配 fail-safe 拒绝。
  测试：`test_sse_resume.py`、旅程 J7（零 LLM 调用）。
- **fork**：不支持（边界已文档化）——进程内 turn 状态不持久化，fork 语义
  会引入平行会话持久化（违反唯一事实源）；`new_session` 隔离是既有能力。
- **进程重启**：`--no-session` 下进行中 turn 不可续（诚实丢失）；客户端经
  SSE ring 重放恢复已缓冲事件（buffer miss → 明确 error，不伪造）。

## 4. 工具能力投影（PI-03）

- 三层：冻结 native 7（`webgis_map_intent` 等，fail-fast 缺失即 abort spawn）
  → 注册超集 dump（spawn 时写，`registry_generation` 锚定）→ per-turn 激活面
  （计划资格 + 32KB 预算 + SurfaceReceipt 指纹）。
- 长尾：**裸名直派**（ADR-0103，注册面名）或 `webgis_execute` 代理——两者同
  dispatch 管线；wrap-native（把注册面工具嵌进代理）双端拒绝。
- 参数 schema：pi 投影与 registry function schema 同源（`_pi_parameters`）；
  服务端 input gate 以共享 Pydantic args_model 二次校验（unknown-field /
  required / 结构错位；oversized 豁免与 registry #699 旁路对齐）。
- 热更新：registry 代漂移在 turn 边界检测 → 无在飞 turn 时回收 worker
  （stop+start，下一 spawn 重建 dump）——进程不重启即可见；在飞 turn 延迟。
  kill switch：`PI_SURFACE_HOT_RECYCLE=0`。
- 测试：`test_pi_dynamic_surface.py` / `test_pi_surface_refresh.py` /
  `test_pi_surface_budget.py` / 旅程 J6（wrap 拒绝）+ J6b（两段式资格 →
  `nearest_facility` 裸名真实计算）。

## 5. 事件与恢复契约（PI-04）

- RPC→SSE：`map_event_to_sse` 纯函数零状态；`agent_settled` 是唯一终判
  （`agent_end` 非终——willRetry/compaction 续跑）。
- **幂等（SSE 泵送路径，即 stream 事件循环）**：同一 `toolCallId` 的
  `tool_execution_end` turn 内首见放行、重复丢弃（metrics
  `duplicate_tool_end_dropped` + evidence warning）；重复 `agent_settled`
  只结算一次（相位门闩）。非流式 drain 循环不消费该事件类型（无去重必要）；
  无 `toolCallId` 的畸形事件不进去重集（不可区分，按原样处理）。重放/resume
  由路由层 ring buffer 承担，不经事件循环。
- 断线重连：`Last-Event-ID`（turn 内单调 id）ring 重放 + gap marker；
  过期/不存在 buffer → 明确 error 事件（`resumed:false`）。
- 披露不丢失：错误/警告/范围未验证信息跨 summary/details/stream 经
  TurnEvidence warnings + settle 披露管线 + SSE additive 字段传递。
- **纯文字任务**：`task_complete` 不含 `map_product` 键、无 `map_finalization`
  事件（负面测试锁定）。
- 测试：`test_pi_sse_idempotency.py` / `test_pi_event_mapper.py` /
  `test_sse_resume.py`。

## 6. 长耗时工具、预算与取消（PI-05）

- 预算：stall 120s（连续静默）/ 整 turn 300s（每 tick 检查）/ 心跳 8s /
  RPC 300s / 扩展工具 TOOL_TIMEOUT_S+5s（AbortController）。
- 取消链：turn CancellationToken → dispatch `use_token` → checkpoint 协作停止
  → typed `cancelled` 响应；abort 快照只点燃目标 pending ids；进程死亡立即
  cancel token。
- **durable job 撤销**：非 clean 终态（cancelled/aborted/failed/interrupted）
  settle 时撤销该 turn 名下非终态 durable job（`pi_durable_cancel`，桥接
  `DurableJobStore.request_cancel`，never-raise）；clean/refused 不撤销。
- 测试：`test_pi_cancellation_unified.py` / `test_runtime_chaos_pi.py` /
  `test_pi_durable_cancel.py`（含 100ms 级短预算边界）。

## 7. 环境治理与三态披露（PI-06）

- 词表（单一定义点 `pi_compat.classify_runtime_mode`）：
  `native`（真 Pi RPC 承载）/ `fallback`（配置 Pi 但不可用，ChatEngine 承载，
  原因码 `vendor_entry_unbuilt` / `pi_process_down`）/ `unavailable`
  （`pi_disabled` / `bridge_not_initialized`）。
- 出口：`/health.agent_runtime_mode(+reason)`、`task_start.runtime_mode`、
  `pi_doctor`（文本汇总行 + JSON `runtime_mode` 字段）。**fallback 不冒充
  native**（`agent_runtime` 徽章与 mode 一致）。
- `pi_doctor` 6 域（vendor/build/extension/surface/rpc/env）；Docker 无凭据
  启动经 `--offline` + env stub 验真（build 缺失 FAIL 而非静默绿）。
  **breaking（本 PR）**：`--json` 顶层从 list 变为
  `{"runtime_mode": {...}, "domains": [...]}`（仓内无旧格式消费方，grep
  核实；仓外消费者需按新结构解析）。
- 测试：`test_pi_runtime_mode_disclosure.py` / `test_pi_status_fail_closed.py`。

## 8. 安全边界（PI-07）

- 子进程最小权限：env 白名单（无 DATABASE_URL/JWT_SECRET_KEY）、
  `--no-builtin-tools`（无 bash/read/write）。
- 回调：HMAC 共享密钥 + 签名 turn token + live-turn 409。
- 权限：tier≥3 / effective_security_tier≥3 双拒；DESTRUCTIVE 逐出 native 面；
  requires_confirmation 名单入 receipt。
- 注入抵抗：用户文本/注入块内同形 `[WEBGIS_ACTIVE_TOOLS:...]` /
  `[WEBGIS_TURN_CONTEXT:...]` marker 中和（唯一合法携带者是 Python 签发的
  控制面）；伪造 token 经 HMAC 拒绝。
- 测试：`test_pi_tools_route_auth.py` / `test_pi_abi_adversarial.py` /
  `test_pi_extension_hardening.py` / `test_pi_durable_cancel.py`（注入段）。

## 9. 性能契约（PI-08）

- 聚合：`pi_surface_metrics.snapshot()["timings"]`（spawn_ready / ttft 的
  p50/p95，窗口 256）+ `surface_recycles` / `duplicate_tool_end_dropped`。
- 预算：激活面 32KB、per-tool schema 16KB、result envelope 4KB 收缩序、
  details 64KB、stdout 单行 16MB、事件队列 1024 带牺牲品逐出。
- 车道：`tests/benchmarks/test_pi_perf.py`（含 scripted turn 墙钟上界 2s 的
  阻塞 I/O 回归闸）；真实 vendor 绝对值由 pi_doctor rpc 域与生产 digest 观测。

## 10. 本地无凭据验证

```bash
# 单元/契约（无需 node/vendor build）
python -m pytest tests/unit/test_pi_turn_state_machine.py tests/unit/test_pi_sse_idempotency.py \
  tests/unit/test_pi_runtime_mode_disclosure.py tests/unit/test_pi_surface_refresh.py \
  tests/unit/test_pi_durable_cancel.py -q

# 真实 vendor（先构建一次）
bash scripts/build-vendor-pi.sh
python scripts/pi_doctor.py                    # 6 域 + runtime mode
python -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -q
PI_JOURNEY_E2E=1 python -m pytest tests/integration/test_pi_stub_llm_journeys.py -q   # PI-09 七段旅程
```

## 11. 已知边界（诚实披露）

- 取消旅程的跨线程 SSE 取消窗口在本 sandbox 不稳定 → 取消语义由
  `test_runtime_chaos_pi.py`（16 项确定性）+ 单元级锁定，全栈旅程不含该段。
- `PI_SURFACE_SCOPE_ENFORCE`（面成员硬校验）**默认 ON**（ADR-0288）——发现
  （tool_search）的 discovery grant 提供了注册面内直调的合法路径；kill-switch
  `PI_SURFACE_SCOPE_ENFORCE=0` 回到 G12 前放行行为。
- fork / 跨 turn sequence 不提供（§3）。

## 12. G12 运行时语义（ADR-0288，v1.5.1 pin）

- **原生发现**：`tool_search` / `codemode` 常驻激活（`PI_NATIVE_DISCOVERY=0`
  回退）。长尾超集以 `exposure:"deferred"` 注册 —— 声明面外但可发现、可
  调用；发现命中 **merge** 进 active 集（前门不丢），下一模型请求生效；
  每轮 `before_agent_start` 重置为该轮投影面（发现不跨 turn 泄漏）。
- **discovery grant**：注册超集内的直调若不在 turn selected 面，经
  `pi_bridge_surface_gate` 铸造 turn 内 grant（≤16/turn、幂等、随 turn 回收）；
  echo 对拍 registry **现编译** spec 指纹 —— 撤权/schema 漂移后旧 echo 失效。
  权限面从不因发现扩大（等价 proxy 通道；dispatch 闸序不变）。
- **嵌套调用**：`tool_execution_*` 事件携带 `parentToolCallId` → SSE 投影
  `parent_tool_call_id`（additive）；子事件 id `<parent>/<n>`；终态仍由
  `agent_settled` 唯一裁决；重复 child end 由 toolCallId 终态去重覆盖。
- **完全停止**：用户级停止 = `clear_queue` → `abort`（排队 steer/follow-up
  不再自行重启）；进程停机 = stdin EOF → `PI_GRACEFUL_STOP_TIMEOUT_S`（默认
  8s，vendor dispose 等 tool settlement/credential writes）→ 单次 SIGTERM →
  `PI_TERM_STOP_TIMEOUT_S`（2s）→ SIGKILL。最坏停机时延较 G12 前增加（换取
  vendor 有序清理），turn 内 abort 语义不变。
- **配置代际**：Pi spawn 只经 `model_config.resolve_llm_config()`（单一解析
  点）取配置并锚定 `spawn_config_generation`（不可逆短指纹）；`/config/llm`
  更新后按代漂移在 turn 边界换代 worker（在飞 turn 延迟），响应披露
  expected_generation / recycled / deferred；生产禁动态改配置不变。
- **compaction/恢复**：扩展只记账（before/failed 钩子），不注入自定义
  summary；权威重建走 typed assembly 的 `GIS_STATE_REBUILD` 块（MapSpec/
  SessionPlan 现取：图层含隐藏态、待完成能力、证据 refs；缺失不虚构）。

## 13. v1.7.0 消费面（ADR-0307，GOAL-20261128-01）

- **models.json typed 诊断（C25，上游 #12523）**：无效 models.json → vendor
  diagnostics warning（**不致命**——仅 type:error 才退出），RPC 模式经
  stderr 在 spawn 启动与 session rebind 两时机可见；整条多行诊断按行到达
  （首行带锚点，续行 `- <path>: <msg>` / `File: <path>` 无锚点）。宿主消费链：
  `classify_stderr_diagnostic()`（`pi_rpc_client.py`，纯函数，只认
  `models.json error:` 锚点）→ `PiStderrDiagnostics.typed_projection()` 从
  **已脱敏**的环内存储行派生封闭词表投影 → `GET /chat/sessions/{id}/runtime`
  的 `vendor_diagnostics` 块（不可达时 `available=false + reason`）：
  - `window_lines` / `vendor_diagnostic_lines`：只计数；
  - `models_config{category, severity, detail[, detail_truncated]}`：最后一条
    models.json 诊断。`category` 封闭词表 = `MODELS_JSON_CATEGORIES`
    （`schema_invalid` / `parse_error` / `load_error` / `provider_composition`
    / `availability_refresh` / `unknown`，逐项挂上游字面锚点：前四类均在
    真实 rpc-entry 上复现并进契约车道；`availability_refresh` 仅源码锚定
    model-runtime.ts:519）。
  **块内没有自由文本通道**：detail 只含锚点行里正则提取的 token（解析位置 /
  errno / provider id）、`schema_invalid` 块里按 `- <path>: <msg>` 形态校验的
  typebox 条目、常量 `File: <path>`；其余任何行终止块。锚点行自由文本不出面
  ——Node `JSON.parse` 报错会内嵌 ~20 字符**源码片段**（实测可带出
  models.json 字面值）。**原始 stderr 行同样不出进程**：环是 worker 进程级
  累计状态（池默认 1，所有会话共用；按 spawn 代重置），含他会话 turn 的
  provider 观测行与扩展文本；全文只留在进程内（停机日志 /
  `[PiStderrDiagnostic]` WARNING 日志）。typed 块属进程级配置诊断，与
  `provider_health` 同类，不设会话绑定门控（门控只针对会话专属数据）。
  typebox 条目入环时已经 `redact_paths` + `sanitize_error_msg`，出投影前再过
  URL 替换与 `app/lib/redaction`。
  测试锚点：`tests/unit/test_pi_stderr_diagnostics.py`（类别词表表驱动/块
  续行形态/截断/原始行与锚点文本不出投影/FORCE_COLOR/净化）；
  `tests/unit/test_session_runtime_view.py`（端点）；契约
  `test_v170_typed_projection_eats_real_vendor_stderr_bytes`（真实 vendor
  stderr 字节经真实读循环 → 投影，schema/parse/load/composition 四形态）、
  `test_v170_broken_models_json_warns_and_does_not_misexecute`（J1）；doctor
  rpc 域 `modelsJsonWarning` 探针（能力门控：<v1.7.0 自动跳过）。
- **配置无效的 turn 级分类（C25 → SSE）**：vendor 进程存活并以
  `success:false` 明确拒绝 prompt（`PiVendorReportedError`，`PiRpcError`
  子类）且本代环里有 models.json typed 配置块 → `PiBridge._prompt_send_failure`
  判 `pi_models_config_error`：SSE `task_error.error_class = config_error`
  （**不可重试**），文案如实说明"请求未能启动、重试无用、需管理员修复"，
  只带封闭词表 category。此前该情形归 `pi_send_error → transport_error`
  （可重试）且文案称"可能已部分启动；请重试"——对确定性配置失败是误导。
  **证据门只认 `MODELS_JSON_PROMPT_BLOCKING_CATEGORIES`**（schema_invalid /
  parse_error / load_error / provider_composition —— 让会话模型无法成立的
  四类）：vendor 也有瞬态的 prompt 拒绝（压缩进行中 / "Agent is already
  processing" / 扩展 input handler 抛错 / OAuth 网络不可用），环里若是
  `availability_refresh` 或 `unknown` 块，配置文件可能合法，不得判成
  "重试无用"。宿主侧传输/进程失败，或环里无配置块，同样沿用 `pi_send_error`
  （不做 vendor 报错文本匹配——仓内先例以类型/证据分类）。
  与 `pi_prompt_handled` 同款观测面拆分：rt_ev / SSE 带细类，kernel settle
  缝合面沿用 `send_failed` 派生的粗类（共享信号面不改签名）；**非流式 HTTP
  面对任何 PiRpcError 仍是 502**（与改动前、与 `pi_prompt_handled` 一致），
  细类只经流式 SSE 与 rt_ev 可达。stderr 环按 spawn 代重置，且读循环绑定
  本代环对象（lazy respawn 不先 stop 旧读循环，迟到行不进新环）。
  测试锚点：`tests/test_pi_integration.py`（流式正例 + 无证据负例 + 分类器
  契约 + 证据门排除瞬态类别 + 非流式 rt_ev 细类）、
  `tests/unit/test_error_taxonomy.py`、`tests/unit/test_pi_rpc_client.py`
  （子类 + 环按代重置 + 读循环绑定环）。

### 13.1 失败类别区分（WP3）

GOAL 要求可区分的六类失败，各自的 typed 权威面（扩既有词表，不造平行分类器）：

| 失败类别 | typed 权威面 | 备注 |
|---|---|---|
| 配置无效（models.json） | 流式 SSE `task_error.error_class = config_error`；`/runtime` `vendor_diagnostics.models_config.category` | 本线新增；v1.7.0 前只表现为 "No API key" / "Model not found"，且被归成可重试的 `transport_error`。细类仅流式 SSE 与 rt_ev 可达——非流式 HTTP 面仍为 502（与改动前一致）；证据门只认四个让会话模型无法成立的类别 |
| provider unavailable | `provider_health[<provider/model>].last_failure_kind` ∈ `provider_unavailable` / `rate_limit` / `timeout` / `transport` | `model_runtime/provider.py` `FailureKind`；turn 记录 `last_provider_failure_kind` |
| 认证失败 | `last_failure_kind = auth_failure`（401 / 403） | 本线在既有词表上加的 typed 标签（此前落 `unknown`） |
| 模型不存在 | 宿主层 `set_model` 拒因 `catalog_item_unavailable`；provider 层 `last_failure_kind = not_found`（404） | 本线把 404 从 `unsupported` 改为 typed 标签；404 无法区分"模型不存在"与"端点不存在"，故命名 `not_found` |
| capability unsupported | `last_failure_kind` ∈ `unsupported` / `invalid_tool_schema` / `context_too_large` + `capability_mismatch` 位；宿主层 `tools_unsupported` / `context_window_insufficient` | |
| 进程启动失败 | `/health` `agent_runtime_mode = unavailable` + `RUNTIME_MODE_REASONS`（`bridge_not_initialized` / `vendor_entry_unbuilt` / `pi_process_down` / `probe_failed`） | `pi_compat.classify_runtime_mode` |

`auth_failure` / `not_found` **只改标签、路由中性**：健康表对它们沿用此前
`unknown` / `unsupported` 的通用路径（计入连续失败、阈值后开冷却，不置能力
不匹配位）——`tests/unit/test_model_runtime_v2.py::
test_auth_and_not_found_kinds_are_routing_neutral` 逐字段锁定。
**已知限制**：配置合法但环境变量缺席时 vendor 在 prompt 阶段报
"No API key found"——无 typed 信号（stderr 无诊断、仓内先例不做报错文本
匹配），仍归 `pi_send_error`；会造成误诊的情形（坏 models.json 伪装成该
报错）已由 `models_config.category` 在根因侧 typed 化。
- **`--agent-dir`（C26）= compatible，不改 spawn**：host 走既有
  `PI_CODING_AGENT_DIR` env 注入（`pi_rpc_client.py` spawn 链，白名单放行
  PI_*）；契约 `test_v170_agent_dir_flag_resolves_profile_in_rpc_mode` 锁
  「flag 在 --mode rpc 生效」的上游事实。上游 flag 无路径校验 → **禁止**
  把用户可控路径传给该 flag（保持 host 固定 `.pi/agent` 目录语义）。
- **OSC 7577 program resume（C27）= no-consumer**：terminal interactive 专
  属；WebGIS RPC 面**永久禁止**嵌入终端 escape/CLI resume 命令。host env
  白名单默认剥离 `OSC7577_TOKEN`（`tests/unit/test_pi_subprocess_env_allowlist.py`
  —— vendor 侧在所有模式自删该 token，host 是第一道闸）。
- **telemetry 移除（C28）**：本仓无 `PI_TELEMETRY`/`enableInstallTelemetry`
  消费（rg 证据）；vendor 对 provider 的 attribution header 改恒发送，对
  openai-completions 自建端点无功能影响。
- **codemode `models.generateImages()`（C30）= 不向 GIS 暴露**：沙箱全局
  非注册工具——工具面负例 `test_v170_surface_exposes_no_image_generation_tools`
  锁定 toolsAdded ⊆ {webgis_map_intent, webgis_cartography_status,
  webgis_execute, tool_search, codemode}（dump 投影工具 + 宿主常驻代理 +
  vendor 内置发现扩展；以测试允许集为准）。文生图**不得**用于地理观测/边界/统计结果生成。
- **usage `imageOutput` 字段（C30）= defer**：TurnUsageCollector 只消费既有
  字段；未知字段容忍（vendor additive），缓存节省无 usage 证据 → 不报告
  （诚实 unknown，不谎报节省）。

## 14. 组合执行（Native Composition Harness，GOAL-20261201-01）

**定位**：组合执行由 vendor 原生 **codemode**（QuickJS 沙箱 + `ctx.executeTool`）
承载 —— 宿主不自造调度器、不重建循环。本节定义宿主侧**加性**层：组合资格、
子调用记账、聚合预算、typed 拒绝与证据投影（`app/services/chat/pi_composition/`）。

### 14.1 父子关系（唯一来源）

vendor 保证嵌套调用 `toolCallId = <parentToolCallId>/<n>`
（`nested-tool-calls.ts` 的 recorder 语义）；事件流显式携带
`parentToolCallId`。宿主：

- 回调入口（`_dispatch_tool_bound`）与事件泵（`_record_composition_event`）用
  `re.fullmatch(r"(.+)/(\d+)", id)` 解析父 id；父未注册时按 vendor id 约定建
  **本地 provisional 父占位**（`provisional=true`，仅本地树/预算，不读取任何
  其他会话数据、不伪造工具身份），子调用按嵌套处理 —— **fail-closed**（nested
  闸与预算对竞态窗口同样生效）。id 由 vendor 构造，模型不能指定父段；provider
  顶层 id 恰含 `/` 只会得到更保守的嵌套判定。跨会话伪造的父 id 在目标会话里
  同样只是本地占位，不跨会话读树；
- SSE 面：`step_start/step_result/step_error` 既有 `parent_tool_call_id` 之外，
  嵌套事件加性携带 `depth`（= id 中 `/` 个数；顶层缺席）；
- journal 重建：turn_journal 的 `tool_started/tool_succeeded/tool_failed` 以
  `causal_id = toolCallId` 记账 —— `pi_composition.journal_projection` 可仅凭
  现有事件重建同形摘要（崩溃恢复/跨进程诊断不需要新字段）。**journal 是
  capability/失败/ref 门控的投影**（kernel 只对命中 capability 的步骤记
  tool_started，终态仅在有 hit/failure/ref 时记）—— 顶层 vendor 内置工具
  （codemode）可能没有行：重建对 `turn_ended` 在场（settled）的 turn 不把
  未闭合占位谎报为 `incomplete`（`settled=true`），未 settled 时才按
  running 计数。

### 14.2 组合资格（descriptor 视图，非第二注册表）

`classify_tool(registry, name)` 从既有 `ToolDescriptor` 派生封闭分类：

| 分类 | 来源 | nested 资格 |
|---|---|---|
| `read` | side_effect ∈ pure / deterministic_compute / cacheable_read | 允许 |
| `output` | artifact_creation（ref 铸造是组合传递机制） | 允许 |
| `interactive` | G29 受信封套工具（封闭已知集：`webgis_user_decision`） | 允许（host 中介） |
| `mutating` | state_mutation / external_side_effect / destructive（含 unclassified 保守归入） | **拒绝**（typed `MUTATING_NESTED_REJECTED`） |
| `blocked` | tier>=3 / EXTERNAL_UNAVAILABLE / 非 model_visible / 未知 | 拒绝（既有闸序不变） |

annotations（readOnlyHint 等）是提示，**不是授权事实**；执行权威仍在
dispatch 闸序。nested `mutating` 拒绝时的合法出路：组合结束后顶层直呼 ——
既有 tier/confirm/proposal/CAS 闸照常生效。**顶层调用行为零变化。**

### 14.3 预算（只收紧，不可绕过）

| env | 默认 | 硬上限 | 语义 |
|---|---|---|---|
| `PI_COMPOSITION_MAX_DEPTH` | 3 | 8 | 嵌套深度上限（depth > 上限 → 拒绝新调用） |
| `PI_COMPOSITION_MAX_CHILDREN` | 32 | 128（≤ vendor 256） | 每 turn 嵌套子调用总数 |
| `PI_COMPOSITION_MAX_TOTAL_OUTPUT_BYTES` | 256 KiB | 1 MiB | 聚合回给模型的瘦身后 payload 字节 |
| `PI_COMPOSITION_MAX_WALL_S` | 240 | 300（≤ turn 预算） | 组合墙钟（自 turn 内首个 dispatch 起） |

- env 值 `≤0` 或超过硬上限 → **夹回硬上限**（组合预算不可用 env 关闭/放宽）；
- 超限拒**新**调用（`COMPOSITION_DEPTH_EXCEEDED` / `COMPOSITION_CHILDREN_EXCEEDED` /
  `COMPOSITION_OUTPUT_BUDGET_EXCEEDED` / `COMPOSITION_WALL_BUDGET_EXCEEDED`，
  details.error 机器码），不打断已运行分支；
- 嵌套节点总数硬封顶 512（即使 env 放宽，内存有界）；**顶层调用永不因节点帽
  被拒**（满时逐出最老终态节点；无可逐出时顶层仍放行 —— 上限由该 turn 的实际
  工具调用数自然界定，嵌套面始终 ≤512）；
- 取消沿用既有 turn cancellation token / abort 扇出；settle 时仍 running 的
  节点诚实标 `cancelled`（不伪造成功）。

### 14.4 证据投影（三面，全部有界加性）

1. **resultAbi.composition**（`details.resultAbi.composition`，返回给 vendor）：
   `{depth, parent_tool_call_id?, children?: {total, ok, failed, cancelled}}`；
   只在**嵌套调用**或**有直接子调用的父行**上出现 —— 顶层叶子调用不产生该键
   （非嵌套路径与 master 逐字节兼容）。envelope 超 4 KiB 时先裁 `children`、
   再整键裁 `composition` —— status/refs/error 恒保留（与
   `pi_result_abi._fit_envelope` 同纪律）。
2. **task_complete.composition_summary**（SSE）：`{parents, parents_cancelled,
   nested_calls, nested_ok, nested_failed, nested_cancelled, nested_rejected,
   unknown_completions, output_bytes, wall_ms, incomplete, incomplete_reason?}`
   —— 封闭字段白名单；无组合活动的 turn 键缺席。
3. **journal 重建**：`composition_summary_from_events(events)` 输出同键摘要
   （`source="journal"`；budget/output_bytes 等进程内事实诚实缺省 0）。

语义区分：`incomplete` = 组合未跑完（仍有 running / 预算拒绝过新调用）；
`nested_failed`/`nested_cancelled` = 部分子步骤失败/取消（脚本可 catch 继续，
宿主不替它判定整体成败）。

### 14.5 边界与不做

- 无 per-nested-call abort：vendor 未发布该能力 —— UI 不提供「停止单个子任务」
  按钮（只能停整个 turn）；轨迹中如实记录 cancelled 状态。
- 嵌套结果**不持久化**（vendor 语义）：宿主证据只含 refs/计数/状态；子结果
  内容经既有 ref 与 dispatch cache 传递，不复制进第二账本。
- 同参失败重试合法（dispatch dedup 对失败释放占位）；成功后同参重试被
  `repeated` 短路。组合内「补做失败子步骤」= 脚本/模型重新调用该工具。
- `PI_RESULT_ABI=0` 时亦不单独挂 composition（保持 master 行为）。

## 15. 决策辅助宿主侧传输（goal P5，ADR-0318）

> 消费 C22（v1.6.1 `models.classify` 能力语义）：闭集出题/严格验证/宿主闸
> 在 `pi_decision.py`（既有，ADR-0301 期落地）；本节只记**生产传输接线**
> 的形态、门控与回落语义。

### 15.1 传输形态

- `app/services/chat/pi_decision_assist_transport.py` 的
  `HostDecisionTransport` 实现 `DecisionTransport` Protocol——用既有
  `resolve_llm_config(ModelRole.SPATIAL)` 的 OpenAI 兼容端点做结构化
  classify。同一端点三元组、同一 `call_llm` 池化 client；出站同时受
  provider origin pinning（ADR-0355 §25.2，恒启用）与部署级 egress
  allowlist hook（allowlist 模式叠加）约束，零新增网络出口登记。
- provider 无 `response_format` 通道 → prompt 内嵌 JSON 约定 + 剥围栏 +
  首个平衡大括号截取 + 严格形状校验（`parse_llm_answer`）。
- 资源收紧：`max_tokens=256`、`timeout_s=10s`（请求级 +
  `asyncio.wait_for` 硬截止）、单次调用无重试——决策辅助是尽力而为
  信号，慢/挂一律诚实不可用。
- `PI_DECISION_CLASSIFIER`（`provider/model`）取最后一段覆盖
  `cfg.model`（同一端点上配小分类器）；provider 维度由
  `resolve_llm_config` 决定。

### 15.2 门控与 kill-switch

| 条件 | 语义 |
|---|---|
| `PI_DECISION_ASSIST` 未设（**缺省，ADR-0353 WP5 起启用**） | `get_decision_assist()` 装配宿主传输（若非 kill-switch）；classifier 未配置时仍 `no_provider` 诚实回落（不触网、零成本） |
| `PI_DECISION_ASSIST=0` / `false` / `off`（大小写不敏感） | 强制关闭：传输不装配、零网络、零行为差（与未接线逐字节一致；12-03 接线以来的旧缺省语义保留为显式关闭开关） |
| `PI_DECISION_ASSIST=1` / `true` / `on` | 显式启用 |
| `PI_DECISION_ASSIST` 其他取值 | 保守按关闭（不猜） |
| `PI_DECISION_ASSIST_TRANSPORT=none` | kill-switch：工厂返回 None，强制确定性回落（即使门控开） |
| `PI_DECISION_CLASSIFIER` 为空 | 宿主闸 `no_provider` 诚实拒绝（不触网） |

`set_decision_assist_transport` 保持显式注入口（测试/特殊部署可用），
工厂装配只影响默认单例。门控/kill-switch/classifier 引用在**单例首次
创建时一次性读 env**（与既有 enabled/model_ref 行为一致）；运行时改
env 需进程重启或测试 reset（`reset_decision_assist`）后重建单例。

**真实调用成本边界（ADR-0355 §25.1）**：缺省启用不等于每查询都分类。
只有 `(specificity, span)` 前两元最高键由至少两个不同任务并列持有时
才出题；span/specificity 已分胜负、唯一候选、零候选与标题生成等非
决策查询均零真实调用。相同完整出题上下文命中有界 LRU 结果缓存；
每回合真实 classify 默认至多 1 次，可由
`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN` 配置（0 = 禁止真实调用；非法
值保守回 1），超限以 `budget_exceeded` typed 回落并披露。缓存命中与
`no_provider` 短路不消耗预算。

### 15.2.1 缺省值评估（ADR-0353 WP5，2026-12-19）

缺省由「未设即关」（12-03 接线以来）改为「未设即启用」的依据——离线
对照（`tests/unit/chat/test_pi_decision_assist_default_eval.py`，两臂 =
关闭传输 vs 启用传输 + 行为化 stub，数据快照
`planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/decision_assist_eval.json`）：

| 指标 | 预设阈值 | 实测 | 判定 |
|---|---|---|---|
| 规则回归（开传输后最终任务违反确定性裁决序） | 0 | **0** | 达标 |
| 朴素任务一致率（两臂最终任务逐案相同） | 不低于关闭传输 | **1.0**（15/15） | 达标 |
| 健康回落率（`decision_assist_unavailable`/出题数） | ≤ 0.20 | **0.0**（0/4） | 达标 |
| 失败注入回落率（malformed/exception/unavailable/低置信） | = 1.0（诚实通道） | **1.0**（4/4） | 达标 |
| 额外耗时 p95（出题案例，stub 30ms 延迟） | ≤ 200 ms | **30.91 ms**（max 30.91，提交快照值） | 达标 |

语料：15 条真实查询（4 条出题 / 11 条唯一胜者或零候选 not_applicable）+
3 条合成全平级（真实规则表刻意特异、无全平级，只能合成构造）+ 4 条失败
注入。**已知事实（随数据记录）**：当前规则表下真实查询零采纳翻转——
`apply_task_choice` 闸只在 ``(specificity, span)`` 全平级时采纳，而规则表
按设计特异分离；合成全平级桶的采纳路径 1/1 正常工作。即缺省启用在现网
的真实收益要等规则表出现全平级（或澄清默认项联动）才兑现；此前代价 =
出题查询的一次有界 classify 尝试（10s 硬截止、单次无重试、失败/超时/
不合规一律回落并披露）。

### 15.3 回落与披露语义

- 不可用/超时/输出不合规/越出候选闭集/低置信 → 一律回落确定性规则
  （调用方语义不变）；decision meta 的 assist entry 增
  `decision_assist_unavailable: <reason_code>`（键名义为「辅助不可用」，
  取值域 = pi_decision 封闭 reason 词表全量：除传输层不可用/超时
  （no_provider）外，还含答案不可采信类拒绝（unknown_choice/
  low_confidence/malformed_result/provider_error 等）——凡回落即标；
  `not_applicable`（唯一胜者未出题的干净 no-op）不标）。
- classify 答案合法但与确定性裁决冲突（特异性/span 闸已分胜负）→
  **规则优先**，entry 增 `gate = {classify_choice, deterministic_task,
  resolved_by: "deterministic_rule"}` 双记两路信号（随 `map_plan_tools`
  `summary["decision_assist"]` 进回执面）。与 gis-harness「agent 只建议」
  口径一致：决策永不越过确定性闸。
- `decision_log.py`（`ToolDecisionRecord`）是工具选择专用 JSONL，不在
  本通道强接——意图辅助的审计面是 decision meta + 结构化日志。

## 16. 扩展用量记账（`pi.appendUsage`，ADR-0326，v1.8.0 pin）

**通道事实**（上游 `49e0b0065`/#12654，Phase 0 审计）：v1.8.0 起 `ExtensionAPI`
新增 `pi.appendUsage(record: UsageRecord)` —— 约定只记**会话自身消息不携带**
的模型用量（扩展带外调用/子会话）；vendor 写 UsageEntry（kind/provider/
model/usage/note/id/parentId/timestamp）并发射**既有 `entry_appended` 事件**
（rpc-mode 全量转发 RPC stdout —— 宿主唯一 per-record 通道；`get_session_stats`
只有聚合值，承担总额对账）。主对话 provider 用量 vendor 已按 assistant
message 记账 —— 镜像必双计，**禁止**。

**宿主消费链**（全部闭合词表、失败不写假值）：

- 扩展 `app/extensions/webgis-tools/usage_recorder.mjs`：`recordUsage()` 在
  带外模型调用完成后记账；能力探测（旧 vendor no-op + stderr 一行
  `usage_recorder_unavailable` 诊断）、完整 Usage 形状校验（缺
  `cost.total` 拒记 —— vendor 无校验，坏账会炸 `usage-totals` 聚合）、
  `usageKey` 幂等。
- mapper `build_usage_fact_block`（纯函数）：`entry_appended`（type=usage）
  → 闭合词表事实块（status ∈ `usage_recorded`/`usage_unknown`；字段缺席记
  `unknown` 绝不补 0；UsageEntry 无耗时字段 —— 只记 `recorded_at` 时间戳，
  不编造耗时）；usage 条目**不入 SSE**（运营事实非会话内容）。
- 台账 `pi_usage_ledger`：per-session LRU + entry-id 幂等环 —— evidence
  ring 重放不重复累计；`vendor_usage_api_state()` 按 `EXTENSION_USAGE_API`
  能力位（min v1.8.0）给 available/unavailable/unknown（进程缓存一次探针）。
- 持久投影：检查点 `usage` 块（compaction 块同款向前携带；刷新前比对档内
  `entry_id`，同 id 跳过 —— evidence ring 重放不漂移 sequence/fingerprint）→
  `GET /chat/sessions/{id}/runtime` 的 `continuation.last_usage` **加性
  字段**（`continuation` 为 `Dict[str, Any]`，OpenAPI/字段契约快照零漂移）。
  出口共五种（诚实枚举）：有量 → 事实块；无量+vendor<v1.8.0 →
  `usage_recorder_unavailable`；无量+能力在 → `no_usage_observed`；
  能力态未知 → 检查点位置态词（absent/blocked/…）；投影异常 →
  `ledger_unavailable` 兜底（检查点缺席回落进程内台账快照，绝不伪造）。
  **单一宿主挂点**：`continuation_checkpoint.observe_usage_event`（台账入账
  + 检查点刷新）由 bridge streaming/非流式两个 drain 循环共用 —— 非流式
  循环不经 `map_event_to_sse`（mapper 侧仅存 SSE 抑制 + 有界日志/诊断）。
- **活数据路径**：vendor cache-warmer 的 `cache_warm` 条目自 v1.7.0 起即随
  `entry_appended` 到达并自本节起入账；webgis 扩展自身用量随首个带外模型
  调用接入 `recordUsage`。

**合流与 cost_source（ADR-0329，goal P5 2026-12-05 波次）**：会话级「用量 →
成本 → 来源」闭环 —— `model_runtime/usage_ledger.session_usage_summary` 把
三个来源合为单一汇总：

- **宿主带外记录**（`host_out_of_band`）：宿主进程绕过 vendor/Pi 主循环直连
  provider 的模型调用（decision_assist classify / planner / title_generator；
  caller 细分见 `out_of_band` 披露块）—— 只落 `chat_usage_records`（合成
  `turn_id="oob:<caller>:<hash(event_id)>"` + `call_seq=0` 唯一约束即幂等键，
  同事件重放不重复累计），**不写 `chat_turn_runtime`**（其 status 有 DB 级
  闭词表约束；且会污染预算 admission 与最近 turn 回执面 —— admission 权威
  g37 保持只看真实 turn）。回落路径（解析/验题失败）同样有账；无 usage /
  无会话归属 → 诚实不记（不写假值行）。
- **Pi 扩展台账**（本节 appendUsage 事实）：经 `session_usage_projection`
  并入 totals；cost 按 **vendor 目录价口径记 `estimated`**（UsageEntry 不携带
  `totalFromProvider` —— 与 message 路径上同一厂商目录价的既有宿主口径一致；
  mapper 已加性提取该标志，未来条目携带 `true` 时如实升级 provider）。
- **cost_source 闭合四态**：贡献来源标签集上全 provider → `provider`；全
  estimated → `estimated`；掺 unknown 或多源 → `mixed`；空/全未知 →
  `unknown` 且 `cost_total_micro_usd=None`（绝不把缺价显示成 estimated $0）。
  分项披露：`out_of_band`（calls/cost/cost_entries/tokens 窗口与
  `tokens_truncated`）/ `pi_side`（events/cost/cost_entries）加性块 +
  `coverage` 更新；`budget` 块保持 host-only（admission 权威不变）。
- **可见面**：`GET /sessions/{id}/usage` 返回合流结果（typed 字段值变化、
  类型不变；披露键走 extra="allow"）；`GET /sessions/{id}/runtime` 的
  `continuation` 增加性字段 `usage_summary`（合流 totals/cost/cost_source +
  两披露块）—— OpenAPI/字段契约快照零漂移。
- **typed 投影**：usage-recorder 的 stderr 诊断行经
  `classify_usage_recorder_diagnostic`（C25 同款纯分类）进
  `vendor_diagnostics.usage_recorder` 块：`count` + `status`（闭合三值词）+
  `reason_code`（append_usage_missing / append_usage_rejected /
  incomplete_usage_refused / unknown）+ `last_observed_at`（宿主接收时刻，
  stderr 行无 vendor 事件时间）；自由文本与原始行不出进程。

**测试锚点**：`tests/unit/chat/test_pi_usage_ledger.py`（字段齐全/缺席记
unknown/失败不写假值/幂等重放/runtime 三态/扩展能力探测）；
`tests/unit/chat/test_usage_cost_closure.py`（带外入账与幂等重放/回落路径
入账/两套账本合流 totals/cost/cost_source 四态/价格表缺项/runtime
usage_summary/typed 投影）；
`tests/integration/test_pi_vendor_contract.py::test_v180_extension_types_declare_append_usage`。

**用量全覆盖与项目级汇总（GOAL-20261206-P5 WP4/WP5，ADR-0332）**：

- **带外 caller 扩容**：`intent_slot_extraction`（GIS 意图 LLM 槽位抽取，
  归属经 `bind_out_of_band_scope` ContextVar 在
  `resolve_intent_adaptive` 的 use_llm 分支绑定；记录在其同步调用线程——
  私有线程事件循环不复制 ContextVar，入账在外层作用域读取）、
  `whatif_narrative`（prescriptive advisor 的 LLM 叙述层；归属同一
  ContextVar，由未来工具链调用方绑定）、`spatial_reasoning`（工具面真实
  LLM 调用；归属经可信 `RuntimeContext`——`ToolRegistry.dispatch` 执行期
  绑定）。caller 词 ≤27 字符（合成 turn_id 列宽上界）；记录先于解析
  （解析失败也有账）。
- **无归属通道（不编造归属）**：`record_out_of_band_call`/
  `persist_out_of_band_record` 新增 `unattributed_ok`——True 且无会话归属
  时仍入账：行落 `session_id=""` + `status=usage_unknown` +
  `usage_json.coverage="unattributed"`；**不进任何会话投影**（session_id
  不匹配），项目级汇总以 `unattributed_calls` 单列披露。缺省 False 保持
  既有「无归属诚实跳过」语义（存量 3 caller 零行为变化）。
- **coverage 闭合词表**（`pi_usage_ledger.COVERAGE_*`，与会话摘要
  `coverage` 投影共用）：`recorded`（有归属已入账）/ `unattributed`（已
  尽力入账但无归属）/ `not_included`（未接入：compaction、legacy 主循环）。
  session_usage_summary 的 `coverage` 字典从 `included`/`not_included`
  两键改为三态键；三类新 caller 从 `not_included` 的
  `deferred_auxiliary_calls` 移入 `recorded` 的 host_out_of_band 清单。
- **项目级汇总**：`GET /api/v1/projects/{project_id}/usage-summary
  ?window_days=&group_by=session|model|caller`（scope `projects:read`
  由域规则派生；守卫沿用 `ProjectService.get_project_with_auth`——非本人/
  非同 org → 404 不泄露存在性）。聚合 = 会话集合经
  `session_source_policies.project_id`（主键 session_id 桥，**不新增
  表**）→ 宿主 turn（列聚合全量）+ 带外行（成本/计数列聚合，token 分项
  有界窗口行求和，超窗 `tokens_truncated` 如实）+ Pi 进程内台账投影
  （best-effort：仅 LRU 快照在场会话，`pi_side_available_sessions`
  披露）。响应 `response_model=ProjectUsageSummaryResponse`（token 分项
  `input/output/cache_read/cache_write/total_tokens` + cost
  micro-USD + cost_source 闭合四态 + groups[]）。
- **预算 admission 合流口径（g37 权威升级）**：`budget_admission` 的
  `cumulative` = 真实 turn + 同会话带外行（usage_json total，有界窗口
  500 行，超窗在 reason_detail 附注——只低估不高估的保守方向）+ Pi 台账
  投影（best-effort）；`history_context`/`last_input` 语义不变（只看真实
  turn）；合流分量 additive 披露键 `cumulative_turns` /
  `cumulative_out_of_band` / `cumulative_pi_side`（存量消费方零漂移；
  ADR-0329 D5 的「budget 只算真实 turn」口径由本条替代）。
- **测试锚点**：`tests/unit/chat/test_usage_coverage_closure.py`（三类
  caller × 有归属/无归属/幂等重放 + coverage 词表 + turn_runtime 零合成
  行红线）；`tests/unit/chat/test_project_usage_summary.py`（聚合三维/
  空项目零值/cost_source 四态/无主行披露/admission 合流 + 旧口径等价）；
  `tests/unit/test_project_usage_routes.py`（守卫/形状/422）。

## 17. Provider 层 schema strict 上送与回落（GOAL-20261205-P4，ADR-0328；ADR-0332 修订）

扩展侧 `constrainedSampling` opt-in（ADR-0325）之上，provider 层真实
strict 上送由 `app/services/chat/model_runtime/strict_compat.py` 统一供给
（两通道同一事实源）。**ADR-0332（GOAL-20261206-P5）修订**：缺省改为
按能力表启用，闭合风险由 manifest `strict_upload` 变换安全门结构性收窄，
vendor 通道补齐 400 单次回落：

- **能力表 + 缺省开关（ADR-0332）**：`PROVIDER_STRICT_SUPPORT =
  {"openai-completions": true}`（宿主现存唯一 transport；未知家族保守
  False）。环境键 `PI_PROVIDER_STRICT_TOOLS`：`=0/false/off` 全局
  kill-switch（压过一切，两通道回退请求体零 `strict` 字段）；`=1/true/on`
  对能力表内家族显式启用；**未设 = 按能力表缺省**（openai-completions →
  enabled）。闭合风险（裸 `{"type":"object"}` 被 vendor
  `makeStrictJsonSchema` 闭合成 `additionalProperties:false` 只接受
  `{}`，ADR-0328 D6）不再依赖运维验证把关：manifest 新增
  **`strict_upload = strict_clean ∧ 变换安全`**
  （`pi_strict_hygiene.transform_unsafe_nodes` 收集裸 object 节点——只
  披露、不移植变换；`type` 数组单节点不受变换影响），扩展 opt-in 名单从
  `strict_clean` 收窄为 `strict_upload`（637 clean → 458 eligible，
  179 个变换不安全工具留在 strict 之外，接受面零缩水）。`strict_clean`
  语义不变（拒绝谓词卫生度量 = strict_ratio 分子）。
- **vendor 通道**（strict 工具线上唯一通路）：spawn 期 `models.json`
  provider `compat` 块合并 `{"supportsStrictMode": true}`（`pi_rpc_client`
  写盘处；kill-switch 时合并空 dict，文件字节面不变）。vendor
  openai-completions 请求构建期随之为每个**opt-in 工具**解析 `strict`
  字段：谓词过且变换安全 → `true`；其余 → 无字段。
- **direct 通道**（ChatEngine 路径）：`call_llm_with_strict_fallback` 为
  统一发送入口（`execution_engine._call_llm` 接线）——strict_clean 工具
  注入 `function.strict=true`（registry 静态 schema 不动；direct 通道发
  原始 schema、无客户端变换，被强制执行 strict 的上游拒绝 → 下方单次
  整剥回落）。
- **400 单次回落（direct 通道，ADR-0328）**：上游 400 且失败分类为
  `invalid_tool_schema` 时，**整请求剥除全部 strict 旗标**重试**恰好
  一次**（direct 通道发送原始 schema，per-tool 剥离会在多 strict 工具
  请求上级联 400；被拒工具名仍从文本提取记入事件归因）；成功记
  `strict_fallback_applied` 进 decision_log（结构化：tool / reason /
  attempt=2 / **channel=direct**，`recovery_action=
  strict_fallback_non_strict_retry`）；回落仍失败记
  `strict_fallback_exhausted` 并按既有错误通道原样上抛。**不循环、
  不静默**；非 strict 语义失败不触发回落。
- **400 单次回落（vendor 通道，ADR-0332 WP1）**：扩展在
  `after_provider_response` 观测到 turn 内**首个 400**时，对当前活跃的
  strict_upload 工具**一次性整剥** constrainedSampling（loader
  `registerTool` = Map.set 重注册替换 + refreshTools；事件只有
  `{status, headers}` 无 body/tool 名——整剥是与 direct 通道 P1-1 同款
  的唯一单次可靠回落语义），进程内即焚。**条件句**（review P2-6 措辞
  对齐 D1：vendor `retry.ts` 重试词表无 400）：错误文本命中重试词表
  （网关包裹文如 "provider returned an error"）时，auto_retry 的第二次
  尝试即无 strict 负载 → 同 turn 内成功；纯 strict 400 vendor 不重试 →
  本 turn 仍按既有路径失败，剥除态保证**下一 turn** 不复现。剥离动作经
  stderr 行
  `[webgis-tools][strict-fallback] tools=<逗号名单>` 上报，宿主
  `pi_rpc_client.parse_strict_fallback_line`（行尾锚定 + 名字面白名单）
  解析后经 `strict_compat.record_vendor_strict_fallback` 落 decision_log
  （`channel="vendor"`、attempt=2——语义为「剥除后的下一次请求构建即
  非 strict」，无 vendor 重试时即指下一 turn）；**同一 turn 的第二个
  400 不再回落**
  ——回落仍失败按既有 auto_retry 文本分类 → 健康表
  （capability_mismatch，不开冷却）→ 路由降级。宿主不重发 turn（prompt
  命令在 bridge；引入宿主重试会破坏 attempt 链记账）。
- **可观测**：pi_doctor surface 域 `provider_strict_upload`
  （enabled / disabled / unavailable——node 或 provider 配置缺席时如实
  unavailable，不产假值）、`strict_fallbacks_observed`（direct + vendor
  两通道回落事件计数）、`strict_upload_eligible` /
  `strict_upload_optout_transform_unsafe`（变换安全门暴露面披露）；
  `constrained_sampling_ratio` 分母 = 变换安全资格集（458/458=100%，
  漂移检测语义不变）；`--json` facts 携带。
- **边界**：不对未声明支持的家族默认启用；不做多次回落重试；不为凑
  strict 删除 schema 约束（C20 纪律）；vendor gitlink / build 脚本不动。

## 18. 回落信号精化 / fork-tree 恢复接缝 / provider 精确成本（ADR-0335，pin 不变 v1.8.0）

> 本节为 ADR-0335 的三面收尾记录（上游零 diff，gitlink `867444aa6` 不动）；
> §16/§17 语义在其基础上精化，冲突处以本节为准。

### 18.1 回落信号精化（§17 vendor 通道修订）

- **分类归因**：400 的响应体经 vendor `formatProviderError` 拼进
  `AssistantMessage.errorMessage`，`message_end` 扩展事件携带完整消息
  ——剥除决策从 `after_provider_response`（仅 {status, headers}）延迟到
  `message_end`。分类词表与 direct 通道（`provider.py`
  `_CONTEXT_HINTS`/`_SCHEMA_HINTS`）单源：strict / json schema / tool
  schema 文本命中才降级；`context_length` 类与 `other` **不降级**，扩展
  打 typed `[webgis-tools][strict-observed] reason=<code>` 观测行（宿主
  `parse_strict_observation` → `record_vendor_strict_observation` 只计数，
  绝不剥除）。
- **按工具粒度**：strict 命中时从错误文本提取被拒工具名
  （`schema of tool 'x'` / `Tool 'x' declares strict` / `tools[N]…'x'`
  三正则，与 direct 通道同表），只重注册该工具的无 constrainedSampling
  底稿（`suppressedStrict` =「该工具下一次调用起关闭 strict 且保持」，
  provider 进程重启恢复）；已剥除工具再被拒 → 升级整剥剩余活跃 strict
  集（收敛 ≤2 turn）；提取不到工具名 → 退回整剥回退闸（向后兼容）；
  被拒工具不在 strict 上送集 → 不剥除（typed 观测
  `non_strict_tool_rejected`）。ADR-0332 的 turn 内一次性闸退役为整剥
  回退路径专用。
- **上报行**：`[webgis-tools][strict-fallback][ reason=<code>] tools=<名单>`；
  字符上限 `PI_STRICT_FALLBACK_LINE_CAP`（默认 600，扩展侧截断与宿主
  `parse_strict_fallback_line` 同键同界；调高即解除「12 名单 × 600 字
  符」耦合）。reason 随 `record_vendor_strict_fallback` 进 decision_log。
- **可观测**：pi_doctor surface 域新增 `strict_upload_eligible_ratio` 与
  `fallback_signal_precision`（诊断进程无线上数据时诚实 `unavailable`，
  绝不产假 0；口径披露：precision 分子跨 direct+vendor 通道合计、分母
  观测仅来自 vendor `[strict-observed]` 行——direct 通道无 stderr 观测面）。
- **入账边界披露（review P2-1）**：非流式主循环轮的 usage 在截断判定
  **前**入账（被截断轮已记账）；**流式截断/异常轮不入账**（provider 流在
  done 帧前终止，usage 帧不到达——master 既有丢失面，非本波引入）。
  §16 coverage「`not_included` 只剩 compaction」的表述限于**正常完成轮**。
- **分类词表为「对齐」而非字节级同源（review P2-2）**：扩展侧缺
  `invalid tools` hint、裸 `strict` 换限定形、分类顺序与宿主相反——残余
  分歧方向保守（未命中只观测不回落），共享样例由
  `test_pi_vendor_strict_fallback.py` 钉住。

### 18.2 fork/tree 恢复加载 Checkpoint 接缝

CONTEXT.md「A future Pi fork/tree restore loads a Checkpoint」的宿主侧
接缝 = `continuation_checkpoint.restore_continuation(target, source)`
（只读，typed 词表 `resumed / requires_replan / absent / blocked`）：

- source 检查点在册 → `revalidate_continuation(source)`：unchanged →
  `resumed`（`plan.resumable` 即续作建议）；map/ref 漂移 →
  `requires_replan`（逐项 verdict 披露）；stale 按既有口径（revoked 保留
  词无生产者）；store 故障/未知版本 → `blocked` + reason_code 透传
  （`store_unavailable` / `unknown_checkpoint_version`）；缺席 →
  `absent`（恢复照走、如实空位）。
- **vendor tree 恢复 = 事实披露**：RPC 协议有 `fork/get_tree` 命令面，但
  宿主 worker 以 `--no-session` spawn（`pi_rpc_client.VENDOR_RPC_BASE_FLAGS`
  单一事实源）→ vendor 侧无可恢复会话态。`vendor_tree.supported` 由
  `vendor_persisted_sessions_enabled()` 探针判定，当前恒 false +
  `reason_code=tree_restore_unsupported`——**typed 披露而非伪造恢复**；
  未来 spawn 携带 session 文件时旗标变更即自动翻转，届时按 ADR-0308 契约
  补宿主恢复入口路由。
- **宿主 fork 入口 residual（#2390 M1）**：生产侧尚无 fork/clone 路由调用
  `restore_continuation`。返回体与
  `continuation_restore_residuals()` / `pi_doctor` 均披露
  `host_fork_entry.wired=false` + `residual=host_fork_unwired`——**接缝已落
  ≠ 产品恢复闭环**；不得读成「#2382 已接通恢复」。有安全宿主入口后再接线，
  不伪造 vendor tree 能力。
- **所有权纪律**：target 不静默继承 source 的 checkpoint alias
  （`alias_inherited=false` + `alias_note` 披露）——首次 settle 由
  `refresh_after_settle` 以 sequence=1 重建（「恢复不重获既有续作态」，
  recovery_ledger 同款先例）。

### 18.3 provider 精确成本（`totalFromProvider`）

vendor `Usage.cost.totalFromProvider: boolean`（types.ts:513；OpenRouter
计费上报时 true，缺席 = 目录价估算）的宿主解析链路（§16）经 fixture 闸
F4 端到端实证：真实 rpc-entry + 探针扩展 `pi.appendUsage` 记 billed/
catalog 两形态 → vendor `appendUsage` 按引用存储 usage → 序列化原样保留
→ entry_appended → 宿主 `build_usage_fact_block.cost_from_provider`
（True/None）→ 台账 `cost_entries` provider/estimated 分桶 +
`cost_total_micro_usd` 精确累计。**未携带时维持目录价 estimated，绝不
写假值**（M29：$0 仅在 provider 报价时为「确认为零」）。

## 19. 恢复产品入口 / 会话可携带包 / 精度实测 / 资格清零（ADR-0337，pin 不变 v1.8.0）

> 本节为 ADR-0337 的收尾记录（上游零 diff，gitlink `867444aa6` 不动）；
> §16–§18 语义在其基础上精化，冲突处以本节为准。

### 19.1 optout 清零（§18 资格面收尾）

根位 `DictArg` 与深层 `PlanStep.args` 与 ADR-0308 §18 同款单元素 type 数组
投影（§6.1.1 语义全等、vendor 对象闸字面量全等不命中 → 透传）——52 工具 /
60 裸节点全翻，17 处编辑；`strict_upload_eligible 585 → 637/672 (0.948)`，
`optout_transform_unsafe=0`，`strict_ratio=637/672 (94.8%)` 不降，
`constrained_sampling_ratio=637/637 (100.0%)`。锚点测试守卫意图改合成裸
schema 直钉门逻辑（活体面「含裸节点」前提被合法清零推翻）；root 位纯单元素
数组为新 wire 形态，与 37 个既有 eligible 先例同风险类（ADR-0328 单次去
strict 回落兜底）。

### 19.2 回落信号精度实测（§18.1 观测面收尾）

`fallback_signal_corpus.py`：五类真实上游 400 文本形态（strict /
json_schema / tool_schema / context_length / other）各 3 例，经宿主单源分类
器 `classify_status_failure` 混淆矩阵，`precision = 命中数 / 400 总数`
（实测 15/15 = 1.0）。pi_doctor surface 域：线上台账非空 →
`sample_source=live` 优先；空（doctor 独立进程恒空）→ chaos 实测填充 +
`sample_source=chaos` 显式披露——不与线上样本混装、不产假值。词表对齐非同
源（§18.1 review P2-2 口径不变）。

### 19.3 fork/tree 恢复产品入口（§18.2 接缝的产品化）

ADR-0335 的服务层接缝由三入口消费（`host_fork_unwired` residual 清偿，
`HOST_FORK_ENTRIES` 单一事实源，`restore_seam=supported`）：

- **工具动作**：`webgis_continuation_inspect` `action="restore"` +
  `source_session_id`——工具层以 target 已证归属为身份过生产授权谓词
  （`AsyncHistoryService.get_session_meta`/`_authorize`），越权/缺席统一
  typed `cross_owner_restore_refused`（与 404 同方向，不泄漏存在性）；
- **runtime**：`GET /chat/sessions/{id}/runtime?restore=1&source=`——source
  经 `verify_session_owner`（统一 404），结果为 `continuation.restore`
  加性键（Dict 零漂移）；
- **面板**：`ContinuationPanel` `restoreSourceSessionId` prop +
  「从检查点恢复」按钮 + typed 四态文案（resumed / requires_replan /
  absent / blocked；宿主不知道 fork 来源时无此入口——面板不发明 source）。

恢复仍是**只读披露**（load + revalidate；不写 target 检查点、
`alias_inherited=false`）；vendor tree 能力仍由 `--no-session` 探针判定
（事实披露，不伪造）。

### 19.4 portable session 会话包（新增面）

`app/services/chat/portable_session.py`：`export_session`（checkpoint
payload 原样携带 + 用量聚合白名单投影 + 决策日志尾窗 ≤16 + 版本号；
出包净化确定性幂等：用户标识零携带 / 秘密键 `[REDACTED]` / 内网地址
`<intranet>` / 绝对路径 `<path>`；`bundle_fingerprint` = checkpoint 去挥发
键 `content_fingerprint`）与 `import_session`（format/version/schema 三闸
→ 422；冲突策略 skip / rename〔新 id `portable-<uuid12>` + 立即落 caller
Conversation 行，杜绝「首个发言者认领」窗口〕/ overwrite〔越权 404，只覆
写检查点 alias〕）。端点 `GET /chat/sessions/{id}/export`（scope
session:read）+ `POST /chat/sessions/import`（scope session:write；2 MiB
闸 → 413）。导入的检查点是 as-of-export 投影（identity 保留），revalidate
按 target 世界状态裁决（漂移 → `requires_replan`）——**不是状态迁移**。
往返：export → import → 再 export 指纹逐字节一致；doctor continuation 域
`export_import_check=ok/mismatch`。

### 19.5 totalFromProvider 三态（§18.3 收尾）

vendor `appendUsage`（session-manager.ts L1283）**无形状校验、按引用存储**
——畸形标志 wire 级可达宿主。宿主双通道（entry_appended /
`build_usage_fact_block`；message_end / `extract_usage_fact`）严判
`isinstance(..., bool)`：`true` → provider 桶（精确成本）；显式 `false` =
vendor 明示目录价；缺席 / 非布尔（如 `"true"` 字符串）→ None → estimated
桶（绝不把非布尔真值当供应商报价）。`cost_source` 词表不变（provider /
estimated / mixed / unknown）。F4 fixture 闸三形态（携带 / 未携带 / 畸形）
wire 端到端实证。

## 20. 可观测面板 / cache 指标 / 故障切换披露 / 模型目录刷新（ADR-0339，pin 不变 v1.8.0）

### 20.1 Pi 运行时可观测端点与面板

`GET /chat/sessions/{id}/pi-observability`（`session_model_views.py`，
`require_owned_session` 同源守卫，越权/缺席统一 404；只读零写入）聚合五
块既有权威的有界投影：provider 健康表白名单（与 `GET .../runtime` 同一字
段集）、strict 回落计数（`strict_compat` 进程台账 + 信号统计透传）、
provider 切换披露（会话过滤 `session_events` ≤16 + `session_count` +
全局 `total`）、用量摘要（合流口径 + WP3 `cache_hit_rate` 加性视图）、
续作检查点四态（`inspect_continuation`）。块不可用 → `available=false +
reason` typed 降级（不伪造空值）。前端 `PiObservabilityPanel`（原生 SVG
状态徽标/命中率条形、真实 button 键盘可达、chat.json 两语种；拉取失败
整卡隐藏）。响应 schema `PiObservabilityResponse`（`extra="allow"`，
OpenAPI 加性零漂移）。

### 20.2 prompt cache 命中率

`cache_hit_rate_view(totals)`（`usage_ledger.py`，纯函数双键面）：
`rate = cache_read / (input + cache_read)`；**分母 0 → `rate=None` +
`state="unknown"`（不写假值）**。进 `session_usage_summary`（三账本合流
totals 口径）与 `project_usage_summary`（顶层 + 每组）的加性视图；
pi_doctor surface 域显示 `cache_hit_rate`（用量台账 DB 全量实测；DB
不可达 → `unavailable`，不产 0 冒充）与 `cache_hit_rate_turns` /
`cache_hit_rate_sample` 佐证事实。

### 20.3 provider 故障切换披露

`routing.record_provider_switch`：`direction ∈ {fallback, failback}` ×
`trigger ∈ {cooldown, capability, rate_limit, recovery, health}` 闭合词
表。挂点 = `ModelRouter.route()` 选择定稿后的**变更检测**（覆盖
resolve_config 与 turn_strategy 等一切 route() 直调方；比较基准 =
prefer 调整后的 primary）。fallback：健康驱动理由码在场才记、持续故障
期间重复选择不刷屏（operator `prefer_model` 常规换型不披露）；failback
三闸：`from_model` = 该角色自己的 fallback 落点、本次理由码无主模型
降级痕迹（`primary_cooldown:*`/`no_capable_fallback` 在场即非恢复）、
`session_id=` 不归属观察会话（进程级恢复事实）。台账变更持进程级锁。双面同源：进程台账
（`provider_switch_stats()` → 面板/端点）+ decision_log 结构化事件
（`recovery_action=provider_switched`、`tool_args.provider_switch` 负载；
pi_doctor `provider_switch_count` 跨进程 JSONL 扫描）。kill-switch
（`MODEL_ROUTER_ENABLED=0`）下 decision=None → 零切换零披露（「无
decision 无观测」既有契约的切换面延伸）；capability_mismatch 不开冷却
不切换（ADR-0328）。不静默：任何切换事件必带非空 reason_codes。

### 20.4 模型目录漂移监视（只报告）

`model-catalog-refresh.yml`（周调度周一 03:17 UTC + workflow_dispatch）：
隔离 checkout（pin gitlink 永不改动）→ `build-vendor-pi.sh
--refresh-models`（在线重建可能重写 vendor 内
`packages/ai/src/models.generated.ts`）→ `model_catalog_drift_check.py`
比较 manifest `model_data_cache_key`（= 聚合器 sha256-16）与 pin 提交
digest：漂移 → 开 issue（只报告；升 pin 须矩阵 §3 六步证据）。本地等
价命令：`python scripts/model_catalog_drift_check.py`（exit 0 无漂移 /
2 漂移 / 3 无法判定）。上游事实（2026-12-12）：v1.9.x 聚合器 digest
`843110b7616ae3bb` ≠ pin 的 `3f775249b6724b8b`；本仓 pin 内目录未变
（NO DRIFT）。

## 21. 会话分叉 / 分叉对比 / 切换归属 / 自适应 tier2（ADR-0342，pin 不变 v1.8.0）

> 12-12 ADR-0339 之后的宿主语义扩展。pin/gitlink `867444aa6` 不变；本节
> 全部为宿主编排面（上游无对应协议面），扩展纪律与 §19/§20 同：闭合词
> 表、typed 降级、不建第二事实源、不产假值。

### 21.1 provider 切换事件会话归属（WP1）

`record_provider_switch` 的 session 归属链（闭合，逐级回退）：
**显式参数 > RuntimeContext（HTTP 入口/chat_stream 已绑）>
`bind_out_of_band_scope` 带外作用域（工具直调 / runtime / 调度等非
HTTP 通道；读取器 = 用量台账 `current_out_of_band_session` 单一实现）>
空串（无法归属 —— 绝不编造）**。台账三桶计数：`attributed` /
`unattributed` / `unattributed_by_design`（failback 进程级恢复事实，
`attribute_session=False` 既有语义，**不进归属率分母**）；
`attributed_ratio = attributed/(attributed+unattributed)`，分母 0 →
`None`（不写假值）。消费面：pi-observability 端点 provider_switch 块
加性键、前端面板（unknown 态明示）、pi_doctor surface 域
`provider_switch_attributed_ratio`（decision_log JSONL 跨进程同口径三
桶扫描；无事件 → `unavailable`）。

### 21.2 决策摘要分页全量 / 去截断（WP2）

`export_session` 的 `decision_log_summary`：`pages` 游标链（页
`DECISION_SUMMARY_PAGE_SIZE=256` 条，页数不限；页游标 `p0` 连续递增；
尾页 `next_cursor=null` 收口；`sum(page.count) == len(decisions) ==
total_decisions`）+ `decisions` 平面全量（v1 兼容面）+ `recent`（尾窗
≤16，语义不变）。**`truncated` 仅在显式 `max_entries` 限制时出现**并带
`truncation_reason=explicit_limit`（保尾携带最新段）。导入侧
`validate_bundle` 游标完整性校验：缺页/断链/尾页未收口/计数矛盾 →
`ValueError`（端点 422）；旧 v1 包（无 `pages` 键）向后兼容。

### 21.3 会话分叉（WP3）

`POST /chat/sessions/{id}/fork {turn_id}`（`require_owned_session` +
`get_current_user`；匿名在依赖层 401）。语义：

- **新会话**：`fork-<uuid12>`，Conversation 行立即落库、归属调用者
  （匿名 caller 必须带 owner_token —— SEC-08，与 portable import
  同款）；
- **检查点继承**：latest 检查点 `task.turn_id` 匹配（历史序列被
  `save_continuation_checkpoint` 原地覆写不保留 —— 非 latest turn 分叉
  → `restore=absent + checkpoint_absent_for_turn` 如实空位，不伪造恢复
  点）；继承载荷按 target 身份重算（sequence=1 / checkpoint_id /
  fingerprint）+ 加性 `fork` 事实键（source/turn/inherited）；
- **revalidate**（对 **source** 世界状态核验 —— fork target 是全新
  会话，对 target 核验的 unchanged 是无证据断言，review P1-1）：恢复接
  缝词表（`resumed`（计划可续作）/ `requires_replan`（漂移，逐项
  verdict 披露）/ `absent` / `blocked` 透传）；`verdict` 从证据派生：
  `unchanged` 仅在 map_verdict 证据在场且相等时成立，证据缺席 →
  `unknown` 如实披露（restore 仍可 resumed），漂移 → `rebind_required`
  —— alias 不继承（首次 settle 以 sequence=1 重建，既有纪律）；
- **用量起点清零**：新 session_id 三本账（turn runtime / 带外行 / Pi
  台账）天然无行；source 分叉时刻用量仅作 `usage_baseline.source_at_fork`
  披露，`cost_not_inherited: true`；
- **决策日志**：`recovery_action=session_forked`，`tool_args.fork` 携带
  source/turn/fork_session_id/restore（分叉点与来源会话单一事实）；
- **幂等**：同 (source, turn) 重复分叉 → 返回既有分叉会话
  （`idempotent=true`），零重复行；元数据 `session-fork:meta`
  （fork 侧）/ `session-fork:index`（source 侧，≤16 条有界）；
- **typed 拒绝**：`turn_not_found` → 404（存在性不泄漏）；匿名无凭证
  → 422。分叉后两会话独立演进（各自治账、各自检查点 alias）。

### 21.4 分叉对比（WP4）

`GET /chat/sessions/{id}/fork-compare?other=`（只读）。守卫：路径会话
`require_owned_session`；`other` 经 `verify_session_owner`（越权/缺席
统一 404，存在性不泄漏）。族判定：`fork_family_root`（有 fork meta →
其 source；否则自身）相等才可比，否则 422 `fork_family_mismatch`
（workflow compare RUN_WORKFLOW_MISMATCH 同款）。差异投影（有界、确
定、不建第二事实源）：各侧 `total_decisions` / `decisions_after_fork`
/ `recent_after_fork`（≤64 尾窗；fork 侧自身全部条目 —— 诞生即分叉点；
族根侧取 ts ≥ 对侧 fork created_at 的秒截断下界）、`usage`（totals +
cost）+ `cost_delta_micro_usd`（other − self；双侧整数才计）、
`checkpoint` 状态（inspect 四态压缩投影）。

### 21.5 tier2 饱和轮自适应（WP5）

`tool_catalog._tier2_schema_budget_bytes(n_relevant) = base +
min(max(n_relevant-1, 0) × 2KB, +6KB)`（base = `_TIER2_SCHEMA_BUDGET_
BYTES` 18KB；n_relevant = 本轮 fresh ∪ declared 域数）。装入次序与
tie-break 不变（显式标识符 → 域 → 前门 → 名字）；tier1 + surface
preferred 必发不截。**canonical 单相关域轮预算 = base（逐字节零漂移）**
；multi_domain 结构基线显式重锚（36210→39459 chars；count 55 在旧
基线 +3 slack 内）。回退开关：`TOOL_SCHEMA_TIER2_ADAPTIVE=0` → 固定
预算；显式 `TOOL_SCHEMA_TIER2_BUDGET_KB` → 固定预算（语义不变）。

### 21.6 线上精度采样管道（WP6）

armed（`PI_REAL_PROVIDER_JOURNEY=1` + 真实 `LLM_API_KEY`）nightly 经
`test_fallback_signal_live_sample_capture` 把线上台账
（`strict_compat.fallback_signal_stats`）的 `fallback_signal_precision`
样本落盘 `planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md`（附读取
说明；台账空 → `none_observed` 空态，不写假值）。读取方式见
`PI_UPSTREAM_SENTINEL.md` §9；chaos 兜底口径（`sample_source=chaos`，
五类 ×≥10）由 pi_doctor 承担，不与线上样本混装。

## 22. 会话分叉族 v2（ADR-0344，pin 不变 v1.8.0）

> §21 之后的宿主语义扩展。pin/gitlink `867444aa6` 不变；本节全部为宿主
> 编排面（上游无对应协议面），闭合词表、typed 降级、不建第二事实源、
> 不产假值的纪律与 §19–§21 同。

### 22.1 逐 turn 检查点保留（WP1）

§21.3 的「历史序列被原地覆写不保留」残余清偿：`continuation-checkpoint:latest`
最新指针语义**不变**（现有恢复路径零影响）；turn 结算写入点
（`save_continuation_checkpoint`，生产 seam = `refresh_after_settle`）
把同一载荷另落**独立新 ref** + 逐 turn 别名
**`continuation-checkpoint:<turn_id>`**。保留索引
`continuation-checkpoint:index` 按写入顺序记账，每会话保留最近 **8** 个
（`MAX_RETAINED_TURN_CHECKPOINTS`）；写入第 9 个时从最旧端清理（
`delete_ref`：删 ref 连带删指向它的全部别名）。别名保留字守卫：turn_id
为空或命中 `latest` / `index` 不落逐 turn 别名。存储既有事实（LRU 淘汰 /
Redis TTL / 悬空 alias 自愈）下保留数 < 8 时如实降级（读面 typed
absent，不冒充）；全链 never-raise（增值投影，绝不阻断结算）。已披露的
有界降级（review P3-9）：保留索引为读-改-写无锁 —— 并发结算不同 turn
可丢索引条目（只朝超量保留方向，读路径走别名不受影响）；同 turn 重存
会遗留孤儿 ref（无别名指向，由既有 LRU/TTL 兜底）；后端缺 `delete_ref`
（旧替身）时保留数可超 8（方向是超量保留非假缺席）。

### 22.2 任意 turn 分叉的真实恢复点（WP2）

`load_continuation_checkpoint_at_turn`：先查逐 turn 别名 → 命中返回该
turn 结算时刻的真实恢复点；缺席回落「latest `task.turn_id` 匹配」（功能
上线前既有会话兼容面）；两路缺席 → `None`。分叉响应恢复结果词表不变
（`RESTORE_OUTCOMES = resumed / requires_replan / absent / blocked`）：
保留期内 turn → `resumed`（计划可续作）或 `requires_replan`（漂移）；
超出保留窗口 / 早于功能上线 → `absent + checkpoint_absent_for_turn`；
unavailable / unknown_version → `blocked`（两态不变）。
**revalidate 语义修正**：`revalidate_continuation` 新增可选
`checkpoint` 参数 —— 分叉核验**分叉点时刻的检查点**（§21.3 核验的是
source 的 latest；source 在分叉 turn 后继续演进时 latest 与分叉点漂移）。
分叉响应形状不变（本节为语义修正 + 加性，无 breaking）。

### 22.3 分叉族树读面（WP3）

`GET /api/v1/chat/sessions/{id}/fork-tree`（只读；独立路由文件
`app/api/routes/session_fork_views.py`，`require_owned_session` +
`get_current_user` auth-enforcing 守卫）。族判定沿 fork meta 链上行到
无 meta 的会话（环防护 + 链深上限 32），自族根向下按 fork index BFS；
响应：`{family_root, members: [{session_id, parent_session_id,
forked_from_turn, created_at, restore, checkpoint_found, depth}],
truncated}`。恢复结果为**创建时快照**披露（fork meta 单一事实源，不重算
revalidate）；成员可见性 = 行存在且归属调用者（缺席/越权如实跳过，
存在性不泄漏）；成员触界 64 → `truncated=true`（不静默丢）。前端
`fork-tree-panel.tsx`（零新依赖）：非分叉族（单族根）/拉取失败整卡
隐藏；节点点击走宿主注入 `onOpenSession`（page `selectSession` 链路）；
分叉入口补全 —— ContinuationPanel 在宿主未传 `forkTurnId` 时从同一
runtime 投影的 `turn_id` 派生（服务器事实，面板不发明 turn），分叉成功
广播 `webgis:fork-tree-changed` 驱动族树即时重拉。

### 22.4 #2428 / #2429 清偿（WP4）

**#2428**：桥接三类跳过路径（错会话 / 控制门超时 / 目标 turn 已交接）
返回显式 `{"skipped": True, "reason_code": abort_skip_wrong_session |
abort_skip_gate_timeout | abort_skip_turn_handed_over}`（空字典不再
冒充 aborted）；取消接缝区分「已发送取消 RPC 并确认」（非 skipped →
`aborted=True`）与「桥接跳过」（→ `aborted=False` + `skipped=True` +
`reason_code`），调用方据此重试或上报。**#2429**：
`_pending_end_turns` 硬顶 `_PENDING_END_TURNS_MAX = 256`（与收据缓存 /
turn 锁同量级）；超限拒绝新的挂起（取消本次 end_turn 任务 + 失败收据
`pending_end_turns_saturated`），已挂起的 Future 一律不驱逐
（`complete_settlement` 仍等待）；同键重试不触发拒绝。

## 23. 上下文预算治理 / 分叉族合并（ADR-0347，pin 不变 v1.8.0）

> §22 之后的宿主治理面扩展。pin/gitlink `867444aa6` 不变；预算治理全部为
> 宿主编排面（上游无对应协议面），不产假值、typed 拒绝、不建第二事实源
> 的纪律与 §19–§22 同。

### 23.1 装入保留带（WP2：把临界余量变成可维护预算）

两道 schema 预算（tier-2 `_TIER2_SCHEMA_BUDGET_BYTES` 18KB 自适应、动态面
`_DEFAULT_SURFACE_BYTE_BUDGET` 32KB）自 #2446 起贴边运行（历史口径余量
11/24 字符）。按序贪心装入会把预算填到「最小未装入候选 schema」以内 ——
单纯压缩说明释放的空间立刻被贪心回填（#2446 已知：变短也会放进新的），
临界不可由压缩本身解除。**装入保留带**：贪心在 `预算 − reserve` 收口
（tier-2 `TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB`、动态面
`PI_SURFACE_HEADROOM_RESERVE_KB`，默认 1KB，`=0` 精确回滚既有行为），
装入结果按构造满足 `预算 − 实际占用 ≥ 1KB`：任何单件说明变长 ≤1KB 不挤
掉已装入工具，说明漂移在保留带内被吸收，不再逐波重锚基线。代价如实
披露：密集候选面尾部 1-2 件 tier-2 不进首轮投影（list_available_tools
自救与 tool_search 发现通道不变；ADR-0339 WP4 的「预算下调落到 face」
为同方向先例）。多域饱和轮 tier-2 门保持 count 55 不涨（保留带吸收的
正是会触发回填的空隙）。

### 23.2 工具说明长度护栏与压缩（WP2）

说明（description）长度按层级封顶：tier-1 ≤ 512 字符（必发面 33 件，
上限 = 现存最大者 ~1.2 倍）、tier-2 ≤ 640 字符（≈ 预算 3.5%）。护栏
测试 `tests/quality/test_tool_description_guardrail.py` + 脚本
`scripts/pi_tool_description_budget.py --check|--report [--json]`，测量
单一来源 `pi_surface_budget_report`（与 pi_doctor surface 域 budget
facts、pi-observability `tool_budget` 块、前端预算区同源防漂移）。超限
输出给「截断到多少、canonical 面当前被挤出谁」的可读提示。ADR-0355
起 `--json` 模式的 stdout 恒为**单个 JSON 文档**；护栏违例与状态等
人类可读信息不混入 stdout，统一走 stderr（非 JSON 形态不变）。ADR-0347
压缩三件历史违例（不改语义，字段描述/summary 承载细节）：
`webgis_component_update` 1307→615、`spawn_subagent` 1009→压缩（role
预算清单移入 role 参数描述）、`vector_change_proposal_create` 804→压缩
（中英去重，检索词句保留）。structural gate 三 case 字节随保留带回落
回绿，基线文件零改动（`tests/quality/structural_baselines.json` 未动）。

### 23.3 预算报告与装入顺序稳定性（WP3/WP4）

pi_doctor surface 域新增 budget facts（`tier2_budget_chars` /
`tier2_used_chars` / `tier2_headroom_chars` / `tier2_evicted[:16]` /
`surface_*` 同构；观测查询 = canonical 单域代表，--json 可被前端直接
读取）；`GET /chat/sessions/{id}/pi-observability` 加性 `tool_budget`
块（registry 缺席 → `available=false` typed 降级），前端
PiObservabilityPanel 预算区（原生 SVG 双条 + 挤出名单，键盘可达，
chat.json 两语种）。装入顺序稳定性：tier-2 rank
`(-显式标识符命中, min(域排名), front_door, name)` 与 V3 动态面
`(-score, name)` 均为全序（name 兜底，与 registry 插入顺序无关）——
同一代码树的独立目录实例对同一 query 产出逐位一致的装入序
（`test_pack_order_stable_across_catalog_instances` 钉住）。

### 23.4 分叉族合并（WP5/WP6）

`POST /chat/sessions/{id}/fork-merge {source_session_ids}`（1..8 个，
保序去重；`require_owned_session` + `get_current_user` auth-enforcing
守卫）：把一个或多个同族分叉会话在分叉点之后产生的决策日志条目、用量
与成本台账、登记的产物血缘合并回本会话（fork 会话账自诞生即分叉点，
三面以来源会话自身账为「分叉后」全量）。冲突策略：

- **决策日志按时间追加并标注来源**：来源条目按 ts 升序跨来源归并追加，
  `tool_args.fork_merge = {source_session_id, original_ts}`；幂等 =
  per-source「内容+扫描序位置」sha256 指纹记账（`session-fork:merge-index`
  alias，存 target 侧，有界 512/来源）—— 同秒同工具真实重复不被误吞；
- **产物以来源登记为准**：`artifact_registry.merge_session_artifacts`
  把来源条目原样落入 target 账本（status / replaces / created_at /
  inputs 全保留，session_id 改写），血缘边随落地在 target 图中重建；
  同 artifact_id 幂等跳过；
- **用量与成本行复制**：`ChatTurnRuntime.turn_id` 是全局唯一列，来源行
  复制时 turn_id 改写为确定性派生 id `mg-<sha256(target|turn)[:16]>`
  （**掺入 target**：同一来源行合并进不同 target 得到不同 id —— 全局
  唯一约束下跨 target 二次合并不再撞键；同 (target, 来源行) 重复合并得
  同一 id —— 幂等；`(turn_id, call_seq)` 明细随 turn 同批改写）。
  **`mg-` 前缀行不作为来源事实再传播**：链式合并（S→F→T）中 F 账本里
  既往并入的副本不复制进 T，同一用量事实不逐级翻倍（事实的原始行仍在
  原会话）。source 行只读不删；合并成本合计在报告中披露；
- **两阶段纪律**：全部来源的存在性/归属/分叉/族根校验先于任何 mutation
  与指纹记账 —— 中途拒绝不留下「已记账未落账」的指纹（重试不静默丢决
  策条目）；
- **族判定 = 真族根**：meta 链上行到无 meta 会话（fork-tree 同口径，
  环防护 + 链深 32）—— depth ≥2 的分叉可合并回族根（fork-compare 的
  单跳口径不变）；
- **决策幂等双保险**：一级 = merge-index「内容+扫描序位置」指纹；二级
  = target 日志里已并条目的现场键（原始 ts + 工具 + 结果 + 恢复动作）
  兜底 index 裁界（16 来源 / 512 指纹 FIFO）与读失败场景 —— 重复合并
  不重复追加；
- **续作检查点不合并**：target 保持自己的检查点（§18.2/§21.3 契约禁止
  静默继承 —— 每会话单一 latest 别名 + 单调 sequence）；对来源检查点给
  只读 `revalidate_continuation` 披露，报告显式携带
  `checkpoint_merged=false`；
- **合并事件入账**：target 决策日志追加 `recovery_action=session_merged`
  结构化条目（session_forked 同款先例）。

typed 拒绝：来源不存在 / 非本人 → `verify_session_owner` 统一 404
（存在性不泄漏）；非同族（来源无 fork meta 或真族根不等）、来源=自身、
剥离空白后为空 → `SessionForkRefused(fork_family_mismatch)` → 422
（schema 条目级 1..255 约束 + 服务层兜底）。前端 fork-tree-panel
在「当前会话 = 族根」时分叉节点呈现「合并回主会话」动作 + 结果摘要
（合并计数 + 幂等披露 + 检查点披露），i18n 两语种。测试面
`tests/unit/test_session_fork_merge.py` 21 用例（同族三面合并、按时间
归并与来源标注、血缘重建、终态保留、检查点披露、幂等、指纹防误吞、
四类 typed 拒绝、多来源 ts 归并、端点契约与空来源 422，+ 独立 review
回归五件：校验前置不丢决策 / 跨 target 二次合并 / depth≥2 深族根 /
mg 行不传播 / 全空白 422）。

## 24. 参数描述护栏 / 尾部按需激活 / 决策日志索引 / 合并失败分型（ADR-0351，pin 不变 v1.8.0）

> §23 未清偿项的收口。pin/gitlink `867444aa6` 不变；本节全部是宿主编排
> 与可观测性面，上游 wire/事件词表零变化。

### 24.1 参数描述长度护栏（WP1）

工具说明护栏不再留有参数描述旁路：schema 顶层每个 LLM-facing 参数的
description 按该工具参数个数分级封顶 —— ≤5 参数 240 字符、6–10 参数
200 字符、>10 参数 160 字符（依据：高 arity 工具的描述总量随参数数线性
增长，单参数必须更严；上限写在 `pi_surface_budget_report` 常量旁）。测量
只看最终注册 schema，手写 parameters / pydantic Field / param_descriptions
三条通道同一口径。`scripts/pi_tool_description_budget.py --check` 超限即
失败，提示精确到 `tool.param`、当前长度、上限与超出字符数；压缩不得改
语义。当前注册面超限项为 0。

### 24.2 密集面尾部工具按需激活（WP2）

§23.1 保留带使密集候选面尾部 1–2 件 tier-2 不进首轮投影。新增的按需
激活通道只允许**强当前需求信号**触发：（a）回合 declared domain 命中
该工具域，或（b）查询 token 精确命中工具名本身。裸 fresh-keyword、
sticky/surface continuity、工具描述中的泛用英文词不触发 —— 否则
canonical 密集面会确定性地耗尽保留带。激活按原贪心序在硬预算内重试
装入，只允许消耗 reserve、不允许突破硬预算；
装得下则在首轮投影激活并记录 `{tool, reason, bytes, reserve_consumed_chars}`，
装不下则不激活并逐项披露 `missing_chars/budget_chars/required_bytes`。
未命中时尾部候选保持不进首轮；注册面、list_available_tools 与 tool_search
自救通道不变。

### 24.3 决策日志只读索引（WP3）

`logs/tool_decisions.jsonl` 仍是唯一事实源，写入格式不变。派生索引
`tool_decisions.index.sqlite` 按 `(session_id, round)` 建键，另按
`(session_id, fork_merge_source)` 辅助 fork-merge 二级幂等键查询（消费
方实际走该辅助索引）；索引只携带白名单投影（ts/round/tool/result/
failure/subset/total 计数与 fork_merge 来源标注），自由文本与完整
tool_args 不进索引。源日志 append-only。ADR-0355 起索引有效性指纹为
``(size, mtime_ns, sha256)``：命中入口仍用 ``(size, mtime_ns)`` 做廉价
预检，SQLite 投影完整物化后在返回前最后一步做含内容摘要的强复核；
追加、同字节重写、mtime 被还原/对齐都会失配并当场重建。缺席、损坏或
落后即全量重建并在同目录原子替换。fork-merge 与 portable session export
改走索引命中路径；索引可删除重建，重建后与源日志逐条一致。索引不是
第二事实源：任何不一致都以源 JSONL 重建结果为准。无锁读无法承诺复核
之后外部世界静止；契约方向是把残余窗压缩到返回动作本身并保守失配，
绝不返回已检测落后的命中投影。

### 24.4 fork-merge 产物失败分型（WP4）

产物血缘重建失败独立分型、逐件披露，不混入决策条目失败：

- `source_artifact_missing`：血缘输入在 source 与 target 账本都不存在，
  边没有可落地端点；产物登记本身仍按来源事实复制，缺失边如实披露；
- `target_registration_conflict`：target 已有同 artifact_id 但登记事实
  （status/replaces/created_at/inputs/metadata 等）不一致；target 登记胜出，
  source 条目不覆写；
- `lineage_edge_duplicate`：source 登记的 inputs 中同一血缘边重复；
- `artifact_merge_diagnostic_failed`（ADR-0355）：登记复制/保存已经成功
  后，血缘诊断自身抛错。该失败只影响诊断字段，**不得**把已落账的
  `artifacts_merged`/totals/merge-index 计数打回 0；报告同时携带
  `lineage_diagnostics={available:false, reason_code}`。

合并报告的 `artifacts_failed[]` 逐件携带 artifact_id/input/reason_code/detail，
`artifacts_failure_counts` 按原因码聚合计数；`decisions_merged` 与
`decision_log_scan` 不携带产物失败。target 同 id 且登记逐字段一致仍是
幂等 `skipped_existing`，不是失败。

### 24.5 预算探测流量与生产指标隔离（WP5）

`pi-doctor`、`pi-observability`、`budget-report`、`budget-cli` 是预算探测
保留会话标识（封闭名单，精确匹配；生产会话即使含 `probe` 字样也不被误
排除）。这些会话产生的 surface projection 不进入生产
`last_surface_projection` last-wins 口径；`pi_surface_metrics.snapshot()`
单列 `probe_surface_samples` 与 `last_probe_surface_projection`。pi_doctor
surface 域 budget facts 单列 `budget_probe_samples`，文本输出携带
`probe_samples=N`；metrics 关闭或样本缺席时如实为 0/unavailable，不产假值。

## 25. 决策辅助成本边界 / 模型运行时出站强制化 / 索引强复核 / 合并诊断解耦（ADR-0355，pin 不变 v1.10.0）

> 本节是 ADR-0353 缺省启用与残余收口之后的成本与正确性边界。vendor
> pin（v1.10.0 / gitlink `23b38e60d`）与协议 floor（v1.5.1）均不变；
> 不改变决策辅助缺省启用、严格模式或回落语义。

### 25.1 决策辅助真实分类调用成本边界（WP1）

真实 classify 只在规则无法实质裁决的决策点发生：`build_task_identification_request`
先把候选按任务取 `(specificity, span)` 最高键，只有至少两个不同任务并列
最高键时才构造闭集问题；裁决序前两元已分胜负时不出题。候选数 ≥2 本身
不再是充分条件，标题生成等非决策查询本就不经过该出题入口。结果缓存键 =
`(session scope, request_id, canonical 出题上下文 sha256)`，LRU 有界；
缓存命中零新增传输、零预算消耗。`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN`
控制每回合真实调用数（未设/非法 = 1；0 = 全部 typed 回落；负数保守回 1）；
计数键为 ``session\x1fturn``，非 turn 上下文保守落 ``session\x1fno-turn``。
超限返回 `budget_exceeded`，调用方按既有 rejected 语义回落确定性规则并
在 decision meta 披露。传输异常不是可缓存结果；真实返回即使因低置信/畸形
被 typed 拒绝，也可缓存以避免同上下文重复成本。

ADR-0355 离线对照（`planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/decision_assist_eval.json`）：
真实语料 15 条 `asked=0 / real_classification_calls=0`（当前规则表无
全平级，成本边界的预期结果）；规则回归 0、一致率 1.0；合成全平级健康
桶回落率 0/2，失败注入回落率 4/4；合成出题额外耗时 p95 30.78ms。
合成全平级采纳路径仍有覆盖（`applied_changes_synthetic_tie` 非空）；
真实语料零调用不得解读为决策辅助失效，而是规则已能裁决时按设计不花钱。

### 25.2 模型运行时 provider origin 出站强制化（WP2）

模型运行时的 HTTP 出站目标 origin 只能来自运维配置的 provider `base_url`。
`model_runtime/egress_gate.py` 在池化 `httpx.AsyncClient` 创建时把
`base_url` 规范化成 `(scheme, host, port)`（默认端口显式化），并给该
client 挂请求 hook；每个请求在 transport/连接前必须逐字落在同一 origin。
路径、绝对 URL 或重定向改写 host、scheme 或端口都以
`ProviderEgressPinningError(provider_host_mismatch)` typed 拒绝；该错误映射为
`FailureKind.PROVIDER_UNAVAILABLE`，不伪装成普通网络事故。client 显式
`follow_redirects=False`；即使调用方逐请求要求 follow，跨 origin 重定向
请求仍会被 hook 拒绝。

运维配置（含运行时管理员 override 解析结果）视为受信来源，私网/回环
自托管 provider 保持可用。唯一例外是云元数据端点：`169.254.169.254`、
`metadata.google.internal`（含子域）及 egress 同清单变体——含 NAT64 /
IPv4-mapped 等 IP 字面量折叠形态——永不构成合法 provider 基址，即使
误配也在 client 创建前 fail-closed。非 http(s) 或缺 host 的 base_url
同样 typed 拒绝。该 pinning 在 unrestricted/cloud 模式也恒启用；
ADR-0197 的全局 allowlist hook 在 allowlist 模式继续叠加，两层防线回答
不同问题（provider 配置内约束 vs 部署级出网策略），不修改
`app/core/network.py` 或 data-fabric 出站策略。

覆盖范围是**全部模型出站客户端**：池化 client 之外，ad-hoc 视觉评审
客户端（`visual_judge` 的 OpenAI 兼容/Gemini 双通道与 legacy
`visual_evaluator`）经 `guarded_async_client` 的 event_hooks 组合接入
同一 `provider_pinning_hook`，无未 pinning 的模型出站路径。口径说明：
pinning 约束请求 authority（scheme+host+port）；部署显式配置的
`HTTP(S)_PROXY` 环境代理属于运维配置面，转发目标 authority 不变，
TCP 首跳为代理不在本契约威胁模型内。

### 25.3 决策日志索引返回前强复核（WP3）

索引版本升入 v2。重建时把源文件 `(size, mtime_ns, sha256)` 写入 meta；
命中路径先用 `(size, mtime_ns)` stat 做廉价预检，查询并完整物化 SQLite
投影后，把强 freshness 复核作为返回前最后一个文件系统读取动作。强复核
流式重算源文件 sha256 并比对同一 meta 快照的三元组；两次读取之间的追加、
同字节重写、mtime 还原都会失配并走当场重建，返回包含新事实的完整结果。
缺少 sha256 的 v1 索引一律视为陈旧并重建。无锁读不能承诺返回值被调用方
消费前外部世界不再变化；本契约消除的是「已检测落后仍返回」的命中路径，
残余窗压缩到返回动作本身。

### 25.4 fork-merge 产物计数与血缘诊断解耦（WP4）

`artifact_registry.merge_session_artifacts` 先完成可复制登记落地与
`merged/skipped` 计数，再独立执行血缘诊断。诊断异常不再进入整合并兜底
把报告伪造成 `merged=0`；已保存事实计数、fork-merge totals 与 merge-index
`last_artifacts_merged` 保持准确。诊断失败以
`artifact_merge_diagnostic_failed`（stage=`lineage_diagnostic`）进入
`artifacts_failed/failure_counts`，并在报告与 fork-merge source report 中
披露 `lineage_diagnostics={available:false, reason_code}`；血缘缺失/冲突/
重复边的既有三原因码不变。

### 25.5 预算命令行单一模式输出（WP5）

`scripts/pi_tool_description_budget.py` 在 `--json` 模式下的 stdout 恒为
单个 JSON 文档：`--check --json` 是 guardrail 文档，`--report --json` 是
report 文档，二者同时启用时仍是既有合并形状
`{ok, violations, param_violations, report}`（前端与脚本消费形状不变）。
护栏违例行与 `description guardrail: ...` 状态等人类可读信息一律写 stderr；
非 JSON 输出形态不变。

### 25.6 上游哨兵复跑（WP6）

`scripts/pi_upstream_sentinel.py --from v1.10.0 --to main` 复跑结果写入
`docs/PI_UPSTREAM_SENTINEL.md` 新节。`--to main` 解析语义修正为优先
`origin/main`：上游哨兵评估的是远端主干，本地陈旧 `main` 不得抢先解析。
pin 与 floor不因哨兵改变；若上游出现比 v1.10.0 更新的正式发布，只按矩阵
六步另出评估报告，本波不继续升级。

## 26. vendor Pi v1.11.0 升级与 directCallError 消费 / 模型数据键碰撞（ADR-0362，pin v1.10.0 → v1.11.0）

> 本节记录 ADR-0353 之后的下一次正式升级。vendor pin（gitlink
> `23b38e60d` → `968e93846`，v1.11.0 标签提交，published
> 2026-12-21T22:24:09Z，prerelease/draft 均 false）与协议 floor
> （v1.5.1）——floor 不变，pin/floor 解耦。协议四文档、`src/modes/rpc/`、
> `packages/ai/src/api/constrained-sampling.ts` 在 v1.10.0..v1.11.0
> **逐字节零 diff**（哨兵两跑自证，SENTINEL §15/§16）；宿主 RPC 消费面
> （wire 分帧、事件词表 `agent_settled` 唯一终判、`disposition`、
> abort/clear_queue 快照语义、发现 merge、嵌套事件形状、扩展两段加载）
> 零漂移，由既有 23 条契约测试 + doctor 七域活体绿自证。

### 26.1 增量记账 C37–C41（v1.11.0）

- **C37（消费）**：`ToolDefinition.directCallError(name, loadout)`（正式
  面，types.ts:693）+ `agent.missingToolError` 会话钩子
  （agent-session.ts:743-771）。语义：模型直呼本轮未装载的工具时，vendor
  询问 **active** 工具的 `directCallError`，首个非 undefined 答案作为工具
  结果回传 LLM；全部 undefined → 上游默认 `Tool <name> not found`；回合中
  被 tool_search 装载的工具已在 `loadout.declared` → 按契约答 undefined。
  宿主消费（§26.2）。
- **C38（no-consumer）**：`ModelRuntime.dispose()` / `settleCredentialWrites()`
  （#11692）——abort lifetime + 等 credential 写入结束，由
  AgentSessionRuntime 会话替换路径内部调用；SDK 导出但扩展 API 不暴露。
  宿主经 RPC spawn + `PiRpcClient.stop` 有序停机（settlement 等待已有），
  无进程内实例可触达。
- **C39（no-consumer）**：models.json classifier/image 条目 schema
  （`"type":"classifier"|"image"`、`classifierModelOverrides`、
  `imageModelOverrides`、`Provider.chatApis/classifierApis/imageApis`）。
  宿主注入的单 provider chat 条目在 v1.11.0 宽松壳 + 逐条目校验下零回归
  （doctor rpc 域 models.json 诊断绿）；决策辅助直连传输不动（触发条件
  见矩阵 §4.17 H56）。
- **C40（不触及）**：文件工具 as-written 路径语义 + `readCandidates`
  变体查找；`normalizeUnicodeSpaces`/`stripAtPrefix` 移除。宿主代码零
  命中，vendor 内置文件工具在 `--no-builtin-tools` 下不加载。
- **C41（不触及）**：Claude Opus/Sonnet 5.6 非 JSON Schema 关键字工具
  schema 非严格发送 + 重试、`schema_enforcement_failed` 可重试——与
  constrained-sampling.ts 零耦合（该文件零 diff）；宿主 strict 治理面
  不变，strict-tool-manifest 重生成逐字节一致。

### 26.2 directCallError 宿主消费形状（WP4 落地）

前门 7 个 `exposure:"direct"` 工具与手工注册的 `webgis_execute`（第 8 个
常驻 active 的 direct 面，review P2-e 补挂不留死槽）注册时携带
`directCallErrorForRegistry`（index.mjs）：dump 内 `exposure:"deferred"`
且本轮未 `declared` 的工具名 → 指引文本「先 `tool_search {"query": <名>}`
激活，装载后按名直呼」（与 webgis_execute `native_wrap_rejected` 的
QA Case 6 r11 实测文案同源——代理拒绝已注册工具，指引不指向代理）；
declared / 非宿主注册面 / 空名 → `undefined`（让位与零外溢）。测试：
`tests/unit/chat/test_pi_v1110_direct_call_error.py`（4 用例，真实
index.mjs harness）+ `tests/integration/test_pi_v1110_direct_call_journey.py`
（真实 rpc-entry 活体 2 lane：指引回传 LLM / 默认文本对照）。

### 26.3 模型数据缓存键碰撞核对（WP5）

`vendor/pi/.build-manifest.json` 的 `model_data_cache_key` = pin 提交
聚合器 digest（sha256(`packages/ai/src/models.generated.ts`)[:16]）；
v1.10.0 / v1.11.0 / main 三版同为 `843110b7616ae3bb`，而 v1.11.0 模型
数据相对 v1.10.0 已变（≥10 个 provider JSON + `.manifest.json`）——
`python scripts/model_catalog_drift_check.py` 的「键 vs 聚合器 digest」
比较两侧同源，报 NO DRIFT（EXIT=0，如实记录）：该检查结构性检不出聚合器
不变而数据漂移的情形。本波升级构建的模型数据取 `@earendil-works/pi-ai@1.11.0`
官方 npm tarball（check:model-data 校验通过）；v1.10.0 缓存条目备份于
`vendor-build-cache/models-v1100-backup/`。改进建议（另行成 PR）：缓存键
命名空间掺入数据 digest。三个新模型存在性核对（只核对，不手改）：
`claude-opus-5-6`、`claude-sonnet-5-6`（anthropic.json、opencode.json）、
`gemini-helium`（google/google-vertex/google-ai-ultra/openrouter/
github-copilot/radius/opencode）在构建树数据目录全部在架。

### 26.4 升级读数与预算不变量

预算字段与升级前逐字节一致（host commit 同为基线，唯一变量是 vendor
pin）：doctor `tier2_budget=16910/18432 (headroom=1522, evicted=11)`、
`surface_budget=31408/32768 (headroom=1360, dropped=8)`；预算 CLI 三 case
tier2 headroom 18432/1522/1038、dynamic headroom 1046/1360/1403 前后两读
逐字节相同；`--check --report --json` stdout 恒单 JSON 文档（可
`json.loads`）。vendor 域：`pin ok (v1.11.0-0-g968e93846b); floor v1.5.1;
version 1.11.0 (entry_probe); manifest consistent; capabilities 17/17`。

## 27. Pi v1.12.0 升级、回合预算分层与决策辅助消费深化（ADR-0366，GOAL-20261230-P，pin v1.11.0 → v1.12.0）

> 本节记账三件事：vendor Pi v1.12.0 正式六步升级（A 组）、回合预算分层
> 与 catalog 自愈可观测（B 组）、决策辅助采样账本 / 缓存键来源绑定 /
> egress 对齐（C 组）。上游事实与逐条甄别 = SENTINEL §17/§18 与兼容矩阵
> §3 `v1.12.0` 小节、§4.18（H64–H67）；预算字段与升级前逐字节一致
> （14 项 facts 全等：tier2 16910/18432 headroom=1522 / surface
> 31473/32768 headroom=1295；surface 31408→31473 的 65 字符漂移发生在
> P5 之后的宿主演进，与 vendor pin 无关——升级前后同读数即不变量）。

### 27.1 增量记账 C42–C44 与消费三栏表

C42（preferred provider 排序迁 `packages/ai/src/providers/preferred.ts`，
消费方仅上游 TUI 交互模式，RPC/扩展面零消费——no-consumer）；C43（bash
工具超时计时起点修复 #11613，消息词形不变，宿主错误分类泛子串匹配零
触及——no-consumer）；C44（Google AI Ultra 登录文案 + Radius MCP 安装
描述，上游 TUI/OAuth 文案，宿主零消费——no-consumer）。semver 7.8.6
ReDoS 修复随 vendor 锁生效（宿主零改动）。

| 上游能力 | 状态 | 触发条件 / 证据 |
|---|---|---|
| `ToolDefinition.directCallError` + `agent.missingToolError`（C37，v1.11.0 消费） | **已消费** | 前门 7 direct + `webgis_execute` 8 面常驻；v1.12.0 下 `tests/unit/chat/test_pi_v1110_direct_call_error.py` + 活体旅程 6 passed |
| `ModelRuntime.dispose()`（C38） | 未消费 | vendor 内部生命周期；触发 = 宿主改进程内 SDK 嵌入 |
| models.json classifier/image 条目 schema（C39） | 未消费（宿主直连传输） | 触发 = 决策分类需与对话模型同域路由；宿主 classify 走 pinned pool client |
| preferred provider 排序（C42） | 未消费 | 仅上游 TUI；RPC 零命中 |
| bash 计时起点修复（C43） | 被动受益 | vendor 内部修正；宿主零改动 |
| 回合预算分层（宿主面，本波新增） | **已消费（宿主自建）** | `pi_turn_tool_ledger` + typed 进展（§27.2） |

### 27.2 回合预算分层：工具期限账本与 typed 进展（B 组）

QA-25 横断「空响应/预算暴毙」的宿主修复面：

- **工具级期限账本**：`app/services/chat/pi_turn_tool_ledger.py`
  （`TurnToolLedger`，never-raise、有界 64 条）在两条 turn 路径观察
  `tool_execution_start/end` 开账/销账记时长；
- **进展保活**：有在途工具时 SSE keepalive 注释行携带
  `tool=<names> running=<seconds>s`（注释行不进气泡/历史）；
- **typed 预算耗尽**：整轮硬预算（`PI_TURN_TOTAL_TIMEOUT` 每心跳迭代
  检查，既有）耗尽 → `error`/`task_error` 事件携带 `tool_progress`
  （executed/open 明细 + 时长）+ `budget_s`/`elapsed_s` + 可操作提示；
  stall 同款。流式/非流式同构（非流式在异常消息携带进展摘要）；
- **空响应禁令**：vendor 空正文 settle 且账本有活动 → task_error 升级为
  `error_class=pi_turn_budget`（映射 `turn_timeout`）+ `tool_progress`，
  禁止 generic「模型返回了空响应」；零工具活动的快速空 settle 保留
  generic empty_result（边界不误报）；
- **审计**：预算耗尽/停滞/空正文带进展 settle 落
  `pi_runtime_audit_events`（迁移 0134，kind 封闭词表；`pi_runtime_audit`
  fire-and-forget 独立短事务，表缺席诚实降级，detail 凭据形键丢弃 +
  绝对路径红划）。
- 回归：`tests/unit/test_pi_turn_tool_ledger.py`（6）、
  `tests/unit/test_pi_bridge_budget_progress.py`（4：修复前对照 =
  planning `b1-repro-before.log`，修复后 = `b1-repro-after.log`）、
  `tests/unit/test_pi_turn_terminal_interleaving.py`（4：willRetry 窗口
  断开 / 预算打断自动重试 / settled 竞态 aclose / F314 桥面不变量，
  每例零 active_turn 残留 + 预算钟已 pop）。

### 27.3 catalog 自愈可观测（B 组）

PR #2568 的 `_heal_catalog_poisoned_worker` 四分支（触发 / 120s 冷却
跳过 / respawn 成功 / 失败）补双面观测：进程内
`pi_surface_metrics.record_catalog_heal`（计数 + 有界样本 +
`catalog_heal_stats()`）与持久化审计（`catalog_heal_worker_missing /
cooldown_skip / respawn / failed` 四 kind）。冷却纪律与失败诚实拒绝
不变量不变（`tests/unit/test_pi_catalog_heal_observability.py`，5 例）。

### 27.4 决策辅助采样账本与缓存键来源绑定（C 组）

- **采样账本**：`pi_decision_observations`（有界 256 ring）在
  `assist_map_request_intent` 逐观测记账（类别/候选集/触发原因码/状态/
  置信/采纳/延迟/token）；评估入口
  `scripts/pi_decision_assist_eval.py`（语料复用缺省评估测试，38 案两臂
  → 19 观测：not_applicable×15 阴性对照、accepted×2、low_confidence×1、
  unknown_choice×1，p95 30ms；**口径写死：本地回放精度，无线上采样**；
  成本列 = 价格表本地估算，缺价 None）。观测面暴露于 pi-observability
  端点 `decision_assist` 块（会话过滤）与面板（§27.5）。
- **缓存键来源绑定（D5 碰撞根因修复）**：缓存命名空间升级为
  `<agg16>-p<pin12>` 复合键 + 条目内 `SOURCE` 四元指纹
  （pin/aggregator/lockfile/来源）；命中前校验 SOURCE 与当前 pin 实算
  三元组，**键同来源异一律拒绝**；遗留 `<agg16>` 条目仅在 SOURCE pin
  与当前 pin 一致时迁移复用，无 SOURCE 拒绝并给 typed 理由。manifest 新增
  `model_data_source_pin` + `model_data_aggregator_sha256`。
  `model_catalog_drift_check.py` 同步对账（复合键 pin 段 / source_pin
  与 manifest pin 三方一致）。哨兵播种按目标 pin 复合键取数，跨 pin
  一律 skip。回归：`tests/test_build_vendor_pi_script.py` 11 例（含
  legacy 拒绝 / 匹配迁移 / 键同 pin 异拒绝 / 聚合器漂移拒绝）+
  `tests/unit/test_model_catalog_drift_check.py` 11 例。
  v1.10/v1.11/v1.12 三 pin 聚合器同键（`843110b7616ae3bb`）的碰撞自此
  结构性闭合。
- **egress 对齐（C4）**：v1.12.0 模型数据与 v1.11.0 全同（零新增条目）；
  classifier/image 宿主消费面 pinning 覆盖不变量锁定
  （`tests/unit/chat/test_pi_egress_model_catalog_alignment.py`，5 例：
  池化 client 恒挂 pinning、决策传输 resolve 原点闭环、visual_judge
  双通道 + legacy 通道挂点、聚合器 digest 全同断言）。

### 27.5 观测面（C5）

`GET /sessions/{id}/pi-observability` 新增三只读块（typed 降级，
不产假值）：`decision_assist`（触发原因码/候选集/置信/采纳 + 进程合计
+ 延迟分位；成本引用 usage_summary 的带外入账，不重复计价）、
`direct_call_surface`（deferred 直呼的宿主可见代理/拒绝/直调计数；note
如实标注 vendor directCallError 应答不经宿主遥测）、`catalog_selfheal`
（四分支计数 + 最近样本 + 会话过滤审计事件）。面板
`pi-observability-panel.tsx` 同步渲染（有事实才出现；
journey j101/j102 锁 UI 契约）。strict 清单按命令重生成
（698 tools，constrained_sampling 644/644 = 100%）。
