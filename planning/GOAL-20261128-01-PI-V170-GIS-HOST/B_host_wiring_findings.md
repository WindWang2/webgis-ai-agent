# B_host_wiring_findings — Sub-Agent B（GOAL-20261128-01）

Worktree: `/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128`（分支 `zcode/goal-pi-v170-gis-host-20261128`；vendor/pi @ v1.7.0 `fb0fe823539f6d04850f6e34748c01f01f212e1f`）。
调查日期：2026-11-28。所有行号基于本 worktree 当前检出。

---

## Part 1 — 宿主接线调查（file:line 证据）

### 1. `app/services/chat/pi_rpc_client.py` — 子进程 spawn 链

> **行号基准说明**：本节行号来自主 Agent typed-诊断改动（WP3）插入前的检出；现工作树在旧 :256 后整体 **+56 行**、`PiStderrDiagnostics.snapshot()` 扩展后再 **+79 行**（合计）。核验后的现态关键锚点：`PI_AGENT_DIR`/`DEFAULT_SESSION_DIR` :152-153；`PI_RPC_TIMEOUT=300`/`PI_STARTUP_READY_TIMEOUT=10` :329-330；`PI_GRACEFUL_STOP_TIMEOUT=8`/`PI_TERM_STOP_TIMEOUT=2` :337-339；`_drain_and_close_stdin` :342；`PiStderrDiagnostics` :391；`start()` :623；`_spawn_process` :710（env 注入/写盘相对段内偏移不变）；argv `node … --mode rpc --no-session --no-builtin-tools` :853-862；`stop()` :886；`_read_stderr` :977；`_read_responses` :1058；`fail_pending_ids` :1190；`_readline_bounded` :1206；`request`/`issue`/`collect` :1254/:1264/:1319；`send_ui_response` :1353。

**vendor 目录与入口解析**
- `pi_rpc_client.py:71` `REPO_ROOT = Path(__file__).resolve().parents[3]`；vendor 根 = `REPO_ROOT/vendor/pi`（`vendor_pi_dir()` :83-95，`PI_VENDOR_DIR` env override :80，指向无 package.json 的目录时告警回退 canonical）。
- `pi_rpc_client.py:98-100` `pi_rpc_entry_candidates()`：优先 `packages/coding-agent/dist/bundle/rpc-entry.js`，回退 `dist/rpc-entry.js`。
- `pi_rpc_client.py:103-115` `resolve_pi_rpc_entry()`（bundle 优先）；`PI_RPC_ENTRY` 在 **import 时**求值（env override 需在进程启动前设置；测试须直接调 resolve）。
- 版本探针：`pi_rpc_client.py:118` `PI_VERSION_PROBE_TIMEOUT=10.0`；:124-140 `pi_entry_version_output()` — `node <entry> --version` 子进程，结果按 `(路径, mtime_ns)` 缓存（含失败缓存）；:143-149 `probe_pi_entry_version()` 返回 `(semver|"", provenance)`，provenance ∈ `entry_probe|unknown`。

**spawn（`_spawn_process` :631-792，整体在 `asyncio.to_thread` 内执行 :569）**
- 目录：`pi_rpc_client.py:638-639` `mkdir -p` `session_dir`（默认 `REPO_ROOT/.pi/sessions` :153）与 `PI_AGENT_DIR = REPO_ROOT/.pi/agent`（:152）。
- **env 注入**（:645-657）：
  - :645 先经 `_pi_subprocess_env()` 白名单拷贝（`_PI_ENV_ALLOW_EXACT` :304-317：PATH/HOME/代理/SSL/provider keys 等；前缀放行 `LC_*, NODE_*, NPM_CONFIG_*, PI_*, XDG_*` :318；`PI_ENV_PASSTHROUGH` 逗号名单 :326-328）。绝不继承 DATABASE_URL/JWT_SECRET。
  - :646 `PI_CODING_AGENT_DIR = <REPO_ROOT>/.pi/agent`
  - :647 `PI_SESSION_DIR = <session_dir>`
  - :648 `PI_OFFLINE=1`；:649 `PI_SKIP_VERSION_CHECK=1`（vendor 自检关闭 → 宿主版本握手唯一通道是带外 `--version` 探针，见 pi_compat.py:63-77 注释）
  - :652 `WEBGIS_BRIDGE_SECRET = get_bridge_secret()`（扩展回调 /pi-tools/execute 的共享密钥）
  - :653-657 `WEBGIS_API_BASE` 缺省 `http://127.0.0.1:<API_PORT|PORT|18000>`
  - :666-684 `resolve_llm_config()`（model_config 单一解析点）→ `OPENAI_API_KEY` 覆盖写（:680-681，解析非空且非占位才写，覆盖继承值）；同时锚定 `spawn_config_generation`（:682）。
  - :767 `WEBGIS_NATIVE_TOOLS_PATH = <dump 路径>`（native-tools.json，`dump_surface_file` :765-769；dump 缺失会 fail-fast raise :759-769）。
- **models.json / settings.json 写盘**（:686-750）：llm_base+llm_model 解析成功时，经 `_write_agent_text()`（:53-66，临时文件+fsync+os.replace 原子替换）写：
  - `PI_AGENT_DIR/models.json`（:720-741）：`providers.webgis = {baseUrl, api:"openai-completions", apiKey:"$OPENAI_API_KEY", compat:{supportsDeveloperRole:false, supportsReasoningEffort:false}, models:[...]}`；models 列表 = `session_catalog.build_catalog()` 投影（:702-710，失败退回单基础模型）逐项经 `model_catalog_entry(mid, mid, True)`（:714-716，视觉声明加性投影 G36×G37）。
  - `PI_AGENT_DIR/settings.json`（:742-750）：`{defaultProvider:"webgis", defaultModel:<llm_model>}`。
  - spawn 锚点：`spawn_model_id`/`spawn_declared_image_input`（:718-719）。
  - 无独立 schema 校验——正确性由 Pi 读取 + rpc 探针 + doctor 事后对账。
- **argv**（:774-779）：`node <rpc_entry> --mode rpc --no-session --no-builtin-tools [--extension <path>]...`。
- **Popen**（:784-792）：三管道全开、`text=False`（二进制管道）、`env=env`、`cwd=self._cwd`（默认 REPO_ROOT :389）。入口缺失 → `FileNotFoundError`（:754-758，fail-closed → ChatEngine…实际产品语义为 503/unavailable，见 pi_compat RUNTIME_MODES）。

**stdin/stdout 帧**
- 请求帧：`issue()` :1185-1238 — `{"id": <str计数>, "type": <command>, **data}` 扁平字段（审计 AGENT-02 :1201-1206：vendor 读扁平字段不拆 data）；`json.dumps + "\n"` 单行；`_stdin_write_lock`（:404）+ `_write_stdin_line`（:1252-1272，executor 内 write+flush）保证行原子（G29：answer/steer/abort 并发不撕裂）。
- 响应/事件复用：`_read_responses` :979-1084 — `_readline_bounded`（:1127-1173，单行上限 `MAX_STDOUT_LINE_BYTES=16MiB` :184，超限丢弃+terminate+fail pending）；JSON 解析后三分支：`type=="extension_ui_request"` → ui_request_sink（:1025-1040）；`type=="response" && id` → `_handle_response`（:1042-1043，success→set_result(data)，否则 PiRpcError :1086-1096）；有 type 无 id → 事件队列 `_enqueue_event`（:1045-1046；队列上限 `MAX_EVENT_QUEUE_SIZE=1024` :192；满时优先驱逐 `message_update/message_delta`、保 terminal 事件 :947-977，无可驱逐时翻 `process_died` fail-fast :966-973）。
- `request()` = `issue` + `collect`（:1175-1183）；`collect` 超时 `PI_RPC_TIMEOUT=300s`（:273, :1245-1250）；写失败/取消均回收 pending 表项（:1225-1237）。`send_ui_response`（:1274-1291）单向、不登记 pending。
- 就绪：`_wait_for_ready` :794-805 轮询 `get_state`，超时 `PI_STARTUP_READY_TIMEOUT=10s`（:274）；超时/失败 → `stop()` + raise（:586-589）。
- spawn 后可选 `set_model`：`PI_PROVIDER`+`PI_MODEL` env 同时设置时（:604-615，尽力而为不阻断）。

**stderr 诊断消费**
- 识别：`is_stderr_diagnostic_line` :207-219（剥 ANSI 后匹配 `Error: `/`Warning: ` 前缀，对应 vendor `writeDiagnosticsToStderr`）；裸 info 行保持 DEBUG。
- 结构化 provider 观测：`parse_provider_observation` :235-255 — `[webgis-tools][provider-obs] status=NNN retry_after=X|-`，status 限 400-599，retry_after 有界 [0,3600]，否则 None。
- **typed 诊断分类（主 Agent 在飞改动，GOAL-20261128-01 WP3 / v1.7.0 #12523）**：`classify_stderr_diagnostic()` `pi_rpc_client.py:278`（regex `_MODELS_JSON_ERROR_RE` :273）— `models.json error:` 行 → `{"kind":"models_config_invalid","severity":"warning"|"error","message":≤200}`；provider-obs 行 → `{"kind":"provider_status","severity":"info",...}`；其余 None（不发明无上游锚点的子类）。`PiStderrDiagnostics.snapshot()` :422-446 扩展 `kinds` 计数 + `models_config` 最后一条脱敏消息。
- 读循环：`_read_stderr` :898-945 — 每行进 `PiStderrDiagnostics`（:335-370，64 行×200 字符有界环，redact_paths+sanitize 后存 :352-364）；观测行 → `set_provider_observation_sink` 注入的 sink（:498-505，桥侧 `_on_provider_observation` 消费）；诊断行升 WARNING :938-939。sink 异常绝不打断读循环。
- stop 对账：`stop()` :807-831 — 先打印本代 stderr 诊断摘要（最近 5 条）。

**stop/EOF 语义（ADR-0288 W07 / vendor C14）**
- `stop()` :807-896 升序收敛：① `_drain_and_close_stdin`（:286-299）关 stdin = EOF → vendor 有序 `shutdown()`；等 `PI_GRACEFUL_STOP_TIMEOUT=8s`（:281）→ ② 单次 SIGTERM（vendor 首信号有序、第二信号强退——绝不双发），等 `PI_TERM_STOP_TIMEOUT=2s`（:283）→ ③ SIGKILL+收尸（:862-867）。finally：清 `_process`、无条件 `_fail_all_pending("Pi process stopped")`（:873-880）、取消 reader/stderr 任务（:882-896）。
- EOF 语义依据：`_drain_and_close_stdin` docstring :287-293（v1.5.1 rpc-mode `onInputEnd → shutdown()`）。
- 死亡传播：`process_died`/`process_died_event`（:526-542，start() 清残留 :554-555）；reader finally **世代钉扎**（G37）：`self._process is not proc` 的旧代 reader 不翻旗不清场（:1053-1063）；新代死亡 → fail pending + 置旗 + 清引用（:1065-1084）。`is_alive()` poll 前置检测（:507-524）。atexit 弱引用清理（:434-448, :456-482）。
- abort 支点：`fail_all_pending` :1105-1109、`fail_pending_ids`（快照作用域，CONC-F1）:1111-1121、`pending_request_ids` :1123-1125。

### 2. `app/services/chat/pi_compat.py` — vendor 身份与能力快照

- **floor**：`pi_compat.py:61` `PI_MIN_VENDOR_TAG = "v1.5.1"`（仅升级裁决可改，须 ADR+契约测试）；pin 事实文档头已由主 Agent 更新为 v1.7.0 / ADR-0307（:28-31）。
- **期望 pin**：`_expected_pin()` :390-405 — `git ls-tree HEAD vendor/pi`，要求 `<mode> <type=commit> <40hex>`；mode 一并返回（120000 symlink = #2169 回归形态，`GITLINK_MODE="160000"` :129）。
- **PiCapability 词表（调查时点 14 项；主 Agent 已扩至 16 项，未提交）**（现 :132-154）与 **feature→min-version 映射**（`_CAPABILITY_MIN_VERSION` 现 :158-174，唯一映射点）：
  - v1.5.0：`COMPACTION_EVENTS`, `AUTO_RETRY_EVENTS`
  - v1.5.1：`NATIVE_TOOL_DISCOVERY`, `CODEMODE_SANDBOX`, `NESTED_TOOL_EVENTS`, `ORDERED_SHUTDOWN`, `PROMPT_DISPOSITION`
  - v1.6.0：`EXTENSION_ERROR_EVENTS`, `ABORT_BATCH_TERMINAL`, `RPC_SESSION_LIFECYCLE_FIX`, `UNREPORTED_DIAGNOSTICS`
  - v1.6.1：`PROVIDER_FAILURE_EVENTS`, `DECISION_MODEL_CLASSIFY`, `RPC_LINE_SCAN_FIX`
  - **v1.7.0（新增，ADR-0307）**：`MODELS_JSON_DIAGNOSTICS`（:153，无效 models.json → stderr typed warning）、`AGENT_DIR_FLAG`（:154，`--agent-dir` CLI 先于 mode 分发改写 env，rpc 模式生效）→ 映射 :173-174。v1.7.0 pin 上 capabilities_total=16。
- **快照**：`PiCapabilitySnapshot` :200-232（`has()/supported_names()/unsupported_names()/summary_line()`；evidence 评级 `entry_probe > describe > floor_table > unknown`）；`capabilities_for_version()` :235-268（纯函数；unknown → 全 unsupported 不谎报；prerelease `1.6.1-rc.1 < 1.6.1` 严格小于 :250-257）；`pi_capability_snapshot()` :271-297（可注入 observed_version 避免 doctor 重复 spawn；探针失败回退 `git describe` 推断）。
- **诊断投影**：`vendor_capabilities()` :96-103（`_DIAGNOSTIC_CAPABILITIES` :174-179 仅 4 键：clear_queue_ordered_shutdown/prompt_disposition/nested_parent_tool_call_id/abort_batch_tool_results）；`PI_VENDOR_CAPABILITIES` :180-182。
- **pi_vendor_identity**（:523-553）→ `PiVendorIdentity`（:300-371）：head_commit/describe/expected_pin/entry(kind: bundle|dist)/node_version/vendor_dir_source/tree_mode/observed_version(entry_probe)/entry_sha256_16/manifest_state/manifest_pin/runtime_version。属性：`entry_built`、`matches_expected_pin`、`vendor_tree_not_gitlink`、`meets_floor`。
- **manifest 对账** `_manifest_facts()` :470-507，状态词表：`absent | consistent | manifest_only | pin_mismatch | entry_drift | unparsed`；`BUILD_MANIFEST_NAME=".build-manifest.json"` :125。
- **探针**：`probe_vendor_runtime_version` :106-115（同步 `node <entry> --version`，超时 10s :77）；`attach_runtime_version` :556-571。
- **启动告警链** `log_pi_vendor_identity()` :574-629（WARN：未构建 / 非 gitlink / pin 漂移 / floor 违例 / manifest pin_mismatch|unparsed / entry_drift）。
- **运行时三态**：`RUNTIME_MODES=("native","unavailable")` :636；`RUNTIME_MODE_REASONS` :639-645（""|bridge_not_initialized|vendor_entry_unbuilt|pi_process_down|probe_failed）；`classify_runtime_mode()` :648-670（/health、task_start、doctor 共用单一定义点）。

### 3. `scripts/pi_doctor.py` — 六域

域定义 `CHECKS` :587-594；`PASS/WARN/FAIL/SKIP` 词表 :58；退出码：0=无 FAIL（WARN 允许），1=有 FAIL（:667-672）。`--offline` 跳过 rpc 域（:625-627）；`ModuleNotFoundError` → SKIP 带安装指引（:630-638）。

| 域 | 函数 | 检查内容 | FAIL 条件 | WARN 条件 |
|---|---|---|---|---|
| vendor | `check_vendor` :95-237 | `attach_runtime_version(pi_vendor_identity())` 三方对账（runtime probe vs describe vs gitlink）+ floor + manifest + 能力计数 facts（:114-131）+ `config_generation()`（:135-140） | 非 gitlink 树形态（:143-152）；manifest pin_mismatch（:164-170）；floor 违例（:171-176） | pin 漂移（:177-192）；probe-vs-describe 漂移=陈旧构建（:193-199）；已构建但探针不可用（:200-206）；无 git 且无清单（:207-213）；无 git 且清单 pin 缺失（:214-225）。PASS 措辞含 `version=<observed> (<source>); manifest <state>; capabilities n/n`（:231-237） |
| build | `check_build` :242-278 | rpc-entry 存在性 + node ≥22.19.0（:253-262，engines floor） | entry 未构建（:246-252）；node 过旧（:257-262） | manifest absent/unparsed（有 git 时）→ 重建（:269-274） |
| extension | `check_extension` :283-329 | 以 mock pi 加载 `app/extensions/webgis-tools/index.mjs`（node --input-type=module --eval :304-313），校验：加载不抛、**加载期 setActiveTools 调用数=0**（两阶段加载纪律 :320-326）、注册工具数 ≥2（dump 工具+webgis_execute :327-329） | 文件缺失 :284-285；加载失败 :314-315；loadActiveCalls>0 :320-326；registered<2 :327-328 | node 缺失 → SKIP :286-287 |
| surface | `check_surface` :334-380 | `pi_surface_for_spawn(live ToolRegistry)` dump 形态：工具非空、`NATIVE_TOOL_NAMES` 7/7 在场（:351-358）、v3 有 fingerprint（:359-362）、v4 exposure direct/deferred 计数且 deferred>0（:363-374） | 无工具 :349-350；native 缺失 :352-358；v3 无指纹 :361-362；v4 无 deferred :369-374 | registry 不可用 → SKIP :342-347 |
| rpc | `check_rpc`（现 :549-663，主 Agent 已扩） | 真握手：起本地 stub LLM（`_STUB_LLM_JS`，OpenAI SSE；一次 toolcall `webgis_map_intent` 后终文）+ `_PROBE_JS` spawn 真 rpc-entry（同款 argv/env，`WEBGIS_API_BASE=http://127.0.0.1:1` 故意不可达）→ `get_state` 握手 → prompt（带 `[WEBGIS_TURN_CONTEXT:...]` 尾标）→ 等 `agent_settled` → `abort` → SIGKILL；断言 handshake/promptAccepted/sawToolExecution/settled。**新增 C25 探针**（ADR-0307，v1.7.0 #12523）：`_probe_models_json_warning()` :491-545 — 临时 agent dir 写 schema 无效 models.json（`contextWindow:"32000"`），spawn rpc-entry（无需 stub LLM），有界收集 stderr（watchdog 8s 强杀），断言 `models.json error` typed 警告可见；**能力门控**：仅 `caps.has(MODELS_JSON_DIAGNOSTICS)`（≥v1.7.0）才断言，旧 pin 记 `skipped_by_capability`（:622-650） | probe 崩溃；输出不可读；handshake/prompt/工具事件/settled 任一缺失；C25 探针失败或探针异常（修复指引指向契约测试） | node/entry/registry 缺失 → SKIP |
| env | `check_env` :567-584 | bridge secret 可解析（:573-579）；entry 是 dist（非 bundle）时提示需保留 workspace node_modules（:580-581） | — | secret 缺失 / dist entry → WARN :582-583 |

汇总：`_runtime_mode_block()` :597-614（`classify_runtime_mode` doctor 视角：PI_AUTOSTART 未关且 entry 已构建 → native）；JSON 模式 :647-656；文本模式 :657-665。

### 4. `app/agent_pi_bridge.py` — 会话生命周期（4713 行；锚点）

- **启动接线**：`app/main.py:463-484` — lifespan 内 `PI_AUTOSTART` 真 → `log_pi_vendor_identity()`（启动身份披露）→ `chat.pi_bridge = await get_pi_bridge(extension_paths=[<repo>/app/extensions/webgis-tools/index.mjs])`（:474-475）；失败 fail-closed（pi_bridge=None，无 ChatEngine 回退 :479-482）。
- **桥池**：`get_pi_bridge` :4597-4612（`PI_BRIDGE_POOL_SIZE` 默认 1=历史单例；N>1 时 `hashlib.md5(session_id)` 稳定亲和 :4620-4647）；懒初始化锁 `_bridge_pool_init_lock` :4651-4653。

- **`_isolate_vendor_session(turn_sid)`** :1657-1680 — `prompt` 无 sessionId 字段（vendor 忽略），靠 `_bound_gis_session_id`（:1571）对账：GIS 会话变化 → `new_session` RPC + `_drain_stale_events()`（:1671-1672）；失败不更新绑定且不得发 prompt（:1662-1663）。new_session 后 `_vendor_model_state=None`、`_last_confirmed_provider/model=""`（:1674-1680，G37：vendor 模型回 settings 默认，须重应用重回读）。
- 另一换代点：`_resolve_turn_images` 内撤销图片证据 → `new_session` 重建 transcript（:1956-1982），同样复位 model state + vision 缓存（:1977-1982），并立即重放模型应用（:1985-1994，重放失败 raise）。
- 无显式 switch/fork API —— 会话"切换"即上述 isolate（new_session）；fork 语义不存在（vendor 会话一次性换代）。
- **`abort(session_id, source)`** :2541-2730：
  - V5-B 跨 worker 路由（:2588-2592）；F5 会话守卫：目标 ≠ 活动会话 → 跳过全局 RPC（:2593-2601）。
  - **CONC-F1 快照**：:2602-2619 先拍 turn 身份 + `pending_request_ids()` 快照（同会话后继 turn 不改 `_active_turn_sid`，sid 相等会误杀新 turn）。
  - **G22-P1 控制门**：`_control_gate`（:1578）内「目标 entry 对象同一性复核 → `issue("clear_queue")` → `issue("abort")`」原子段（:2621-2683；门获取 >5s wedged → 整体跳过 fail-safe :2648-2660）；ADR-0288：用户级全停 = 先 clear_queue 再 abort（:2633-2634）；clear 失败不阻断 abort（:2670-2678）。
  - 响应相位在门外 `collect`（:2684-2695）；TOCTOU 写后对账：翻转时只做**快照作用域**效果（token cancel、`record_turn_abort_source` F03、`fail_pending_ids` 快照内）:2696-2729。
  - teardown 排空在飞控制响应：`_drain_control_rpcs(timeout_s=5)` :2076-2108。
  - 断连自动 abort：`_abort_on_disconnect` :2779-2802（source="cleanup"，F03 结算 seam 不消费）。
- **诊断/usage 投影**：
  - provider 观测消费：`_on_provider_observation` :1755-1784（stderr 行 → `classify_status_failure` → `get_llm_provider_health().record_failure`；归属 = `_last_confirmed_model` 或 `spawn_model_id`，都缺则跳过）。
  - auto_retry 兜底：`_observe_retry_health` :1786-1801 / `_observe_retry_success` :1803-1814 / `classify_retry_error_text` :1816-1830。
  - usage 采集：stream 路径 `TurnUsageCollector` 建于 :3691-3697，`message_end` 终态 observe :4077-4085；非流式同款 :2920-2935/:3198-3204；回执落盘 `_persist_turn_runtime_receipt` :1846-1893（`usage_ledger.spawn_persist_task` fire-and-forget；attempt 链元数据 provider_retry_attempts/route_reason_codes/last_provider_failure_kind 随行）。
- **模型切换 `apply_session_model`**：
  - `_apply_session_model_for_turn` :1682-1753 — isolate 之后、prompt 字节之前；force 条件 = state 缺失/session 变化/spawn_epoch 变化（:1707-1713）；DB 不可达（仅 SQLAlchemyError）→ `degraded_inherit` 继续跑 worker 默认（:1723-1741）；成功回填 `_vendor_model_state=(sid, provider, model, epoch)` :1743-1752。
  - stream 调用点 :3777-3786（先 `_isolate_vendor_session` 再 `_apply_session_model_for_turn`，失败 → prompt 不发出）。
  - `session_model_service.apply_session_model`（model_runtime/session_model_service.py:313-482）：resolve_session_target（preference revision :339）→ inherit 健康路由 `resolve_inherit_target`（:350-361）→ capability_gate（:366-374）→ budget_admission（:377-387）→ `rpc.request("set_model", {provider, modelId})`（:397-413）→ `get_state` 回读验证（:415-471；mismatch → `REASON_READBACK_MISMATCH` 拒发 prompt :464-471）。状态词表 `applied|inherit_routed|inherit_default|degraded_*|budget_rejected|failed`（:473-482）。
- **session 恢复/持久化与 GIS 对账锚点**：
  - Harness kernel 台账：`begin_turn`（stream :3725-3736；非流式同款）/ `end_turn`（`_safe_kernel_end_turn` :2134-2150，settle 先于锁释放）/ 迟到回调 journal `_hk_record_late_callback` :1443-1472（ADR-0208 `record_late_callback`，幂等 `tool_late` 事件，绝不 raise）。
  - MapSpec revision 锚：post-dispatch `apply_post_dispatch_disclosure`（:1000-1040）——finalization 负载附 mapspec+revision（:1023-1031）；旧 revision completion → `stale mapspec generation` 警告且不入 live（:1032-1040）；状态代 = `(map_epoch, workflow_epoch)` sha256 → int（`_stable_state_epoch` :1098-1102）。
  - 无进展诊断：`_record_gis_progress` + `pi_no_progress_should_stop` hard stop（:1044-1080）。
  - 制图会话状态持久化 re-export 自 `app/services/cartography_runtime`（:1501-1519：clear/restore/persist/hydrate harness context）。
  - preference 对账锚：`preference_revision` 进 ModelApplicationResult（session_model_service.py:339）→ receipt（bridge :1871）。
  - turn 注册表：`register_active_pi_turn`（:3713-3721，跨 worker abort 路由的会话表）；turn lease `_TurnLease` :1524-1545（INV-P1..P4 owner-checked release）。

### 5. `app/services/chat/model_config.py` 与 `model_runtime/`

- **单一解析点**：`resolve_llm_config(role)` model_config.py:74-93（运行时 override > Settings；角色 PLANNER/TITLE 可换 model :81-84）；`set_runtime_override`/`clear_runtime_overrides` :44-61（`POST /api/v1/config/llm` 写入）。
- **`config_generation()`** :106-116 — `sha256(base_url\nmodel\napi_key)[:16]` 不可逆指纹；期望代（doctor facts、receipt）与 worker 生效代（`spawn_config_generation`）对账锚。
- **models.json 生成/写入**：见 §1（pi_rpc_client.py:720-750；目录 `REPO_ROOT/.pi/agent/`）。校验无独立层：目录项 id 语法在 session_catalog 侧钉（`_MODEL_ID_RE` :37）。
- **session_catalog**（model_runtime/session_catalog.py）：`build_catalog()` :104-140 — 基础模型（resolve_llm_config）+ `SESSION_MODEL_CATALOG_EXTRA`；不可用原因词表 `credential_missing|invalid_id`（:126-133）；能力透传 descriptor registry（unknown 保持 unknown）；`catalog_generation()` 指纹（文件内，消费于 apply_session_model :333）。
- **session_model_service**：`apply_session_model` :313-482（见 §4）；`ModelApplicationResult` :38；reason codes `REASON_APPLY_FAILED/BUDGET_EXCEEDED/CATALOG_MISS/CONTEXT_WINDOW/CREDENTIAL_MISSING/READBACK_MISMATCH/TOOLS_UNSUPPORTED`（:496-509）。
- **provider 失败分类与降级**：`provider.py` — `FailureKind` 10 值（:20-32）；`classify_status_failure` :51-65（408→timeout、429→rate_limit、5xx→provider_unavailable、400/413/422 按体提示分 context_too_large/invalid_tool_schema/unsupported、404→unsupported）；`classify_exception` :68-95；`sanitize_provider_error` :172-186（回注前消毒）。transport 通道纪律：llm_client 只在连接期重试、绝不在流中重试（模块头 :3-5）。**Pi 面 429/5xx 的宿主降级路径** = stderr `[provider-obs]` 行 → `_on_provider_observation` → 健康表 `record_failure`（health.py:95）→ 后续 inherit turn 经 `resolve_inherit_target`（turn_strategy.py）健康感知换模。
- **usage_ledger**：`TurnUsageCollector` :199-240（只消费 message_end；`(turn_id, call_seq)` 唯一幂等；同消息重复投递去重 :226-232）；`spawn_persist_task` :450-455（asyncio.create_task，SSE 永不被账本写阻塞；失败 → complete=False 如实 incomplete）；`session_usage_summary` :458+（DB `ChatTurnRuntime` 聚合）。金额 micro-USD 整数；价格表 env 注入，缺席 = unknown（模块头 :14-21）。
- **health**：`get_llm_provider_health()` health.py:190；`record_failure` :95。

### 6. `app/extensions/webgis-tools/index.mjs` — 工具注册

- **exposure/namespace/annotations 透传**：index.mjs:473-507 — 遍历 dump 工具 `pi.registerTool({name,label,description,promptSnippet,parameters,execute})`；v4 dump 字段 `tool.exposure`/`tool.namespace`/`tool.annotations` 存在才透传（:499-505，缺省零漂移）；`spec.fingerprint` 存 `toolFingerprints` Map（:422-426），execute 回调 echo（ADR-0224 stale-surface 检测 :320-327, :487-497）。
- **webgis_execute 代理** :509-574 — `exposure:"direct"`（:520）；wrap-reject：native 名进 execute → `native_wrap_rejected` 错误（:544-556）；promptSnippet/promptGuidelines 给 GIS 使用纪律（:521-528）。
- **execute 回调链**：`currentTurnToken(ctx)`（:282-289，从 session 最后 user entry 的 `[WEBGIS_TURN_CONTEXT:sid.turn]` 尾标取 token :23, :265-268）→ `postToBridge`（:291-405，POST `/pi-tools/execute` + `X-Pi-Bridge-Secret` :328-336；409/503/401 专文案 :354-362；AbortController 超时 `DEFAULT_TOOL_TIMEOUT_MS = (TOOL_TIMEOUT_S+5)*1000` :232-235）→ `runInteractionToolResult`（:135-183，G29：HMAC 封套校验 `verifyEnvelope` :52-67 → 真 `ctx.ui` → `/pi-tools/interaction-resolve` :110-128）。
- **session_start 激活集**：两阶段加载纪律（vendor ≥0.99 加载期禁 setActiveTools）→ 默认投影 defer 到 `pi.on("session_start")`（:582-584）；兜底首次 `before_agent_start` lazy 补（:466-471, :638-639）。`alwaysActive` 常驻集 = FALLBACK_NATIVE(8) + webgis_execute + （`PI_NATIVE_DISCOVERY!=0` 时）`tool_search`,`codemode`（:185-206, :433-437）。
- **setActiveTools 边界**：`applyActiveTools` :439-460 — API 缺席 → console.error 降级披露（全超集仍 active :443）；硬上限 `MAX_ACTIVE=48`（:451，防伪造 marker 激活全超集）；过滤到已注册名 ∪ alwaysActive（:452-454）。
- **per-turn 动态面**：`before_agent_start` :622-655 — 每 turn 先重置回 defaultActive（:638-639，缺/坏 marker 不继承上一 turn 面），再解析 `[WEBGIS_ACTIVE_TOOLS:[...]]` 尾标应用本 turn 面（:640-651）；systemPrompt 注入/替换 GIS persona（`GIS_IDENTITY` :213-214；vendor preamble 开场白替换 :221-224, :623-630）。
- **provider-obs stderr 行**：`after_provider_response` :609-620 — 仅 status≥400 时 `console.error("[webgis-tools][provider-obs] status=NNN retry_after=X|-")`；只取 `retry-after` header 数字，不透传其他 header。
- **compaction 钩子**：`session_before_compact` 记账不注入 summary（:591-594）；`session_compact_failed` 记录（:595-600）。
- dump 读取：`loadNativeTools()` :237-260（`WEBGIS_NATIVE_TOOLS_PATH`；v2 对象形 `{version,tools,default_active,execute_proxy}` 或裸数组；坏内容 console.error + 空面）。

### 7. 契约测试清单

**tests/integration/test_pi_vendor_contract.py**（真实 vendored rpc-entry；LLM=本地确定性 stub；门控 `pytest.mark.heavy` + node + `_needs_build()` 未构建显式 skip :429-441；用固定 CONTRACT_DUMP v3 :47-83 钉 wire 协议非工具库存）：

| 用例 | 一句话 |
|---|---|
| test_handshake_and_prompt_acceptance (:633) | get_state 握手 + prompt 接受成功 |
| test_deployed_bundle_loads_extension_without_builder_dependencies (:645) | bundle 产物在无构建依赖目录下可加载扩展 |
| test_full_turn_event_sequence_and_sole_terminal (:677) | 完整 turn 事件序列 + agent_settled 唯一终判 |
| test_abort_mid_tool_settles_aborted (:716) | 工具执行中 abort → settled(aborted=true) |
| test_abort_batch_gives_every_toolcall_a_terminal_end (:728) | 批量工具 abort 时每个 toolcall 都有终态 |
| test_new_session_keeps_tool_surface_alive (:783) | new_session 后工具面仍存活可调 |
| test_unicode_line_separators_do_not_break_framing (:816) | U+2028/U+2029 不破坏行分帧 |
| test_no_builtin_coding_tools_reachable (:829) | --no-builtin-tools 下 bash/read/write/edit 不可达 |
| test_persona_injected_and_turn_token_recovered (:844) | GIS persona 注入 + turn token 从尾标恢复 |
| test_tool_search_discovers_deferred_gis_tool (:912) | tool_search 发现 deferred 工具并入激活面 |
| test_tool_search_no_match_is_honest (:976) | tool_search 无命中时诚实返回空 |
| test_codemode_nested_calls_carry_parent_tool_call_id (:1008) | codemode 嵌套调用带 parentToolCallId |
| test_manual_compaction_contract_and_post_compaction_usability (:1068) | 手动 compaction 契约 + 压缩后可用性 |
| test_provider_429_retry_observability (现:1164) | 429 → auto_retry 事件可观测（stub 返回 429） |
| test_provider_429_exhaustion_fails_honestly (现:1191) | 429 重试耗尽 → 诚实失败终态 |
| **test_v170_broken_models_json_warns_and_does_not_misexecute (现:1215，主 Agent 新增)** | 非法 models.json → stderr `models.json error:` typed 警告（C25）且不误执行 |
| **test_v170_agent_dir_flag_resolves_profile_in_rpc_mode (现:1251，主 Agent 新增)** | `--agent-dir` argv 在 rpc 模式与 PI_CODING_AGENT_DIR env 等效（C26；车道不设 env） |
| **test_v170_surface_exposes_no_image_generation_tools (现:1280，主 Agent 新增)** | spawn 面暴露无图像生成工具 |
| test_graceful_stdin_eof_shutdown_and_adjacent_sigterm (现:1320) | stdin EOF 有序停机 + 相邻 SIGTERM 语义 |

任务要求覆盖面核对（按 handoff 时点工作树）：models.json 错误 → **test_v170_broken_models_json_warns_and_does_not_misexecute（现:1215）+ doctor C25 探针**（主 Agent 本次新增）✓；agent-dir → **test_v170_agent_dir_flag_resolves_profile_in_rpc_mode（现:1251）** ✓；abort 批量 (现:733 附近) ✓；new_session 工具面存活 (现:788 附近) ✓；compaction (现:1107) ✓；429 重试可观测 (现:1164) ✓。（注：旧文件行号 :728/:783/:1068/:1125 为本轮主 Agent 插入新用例前的位置。）

**tests/integration/test_pi_schema_coercion_golden.py**（2 用例）：
- test_golden_structure_selfcheck (:166) — 无 vendor 也可跑：golden JSON 结构/字段完备性自检。
- test_coercion_matrix_matches_golden (:198) — 活体比对：真实 rpc-entry + 打点扩展逐例执行 golden corpus（tests/fixtures/pi_schema_coercion_golden.json），参数归一化/拒绝行为逐例对账；未构建显式 skip :195-197。pytestmark = heavy + node（:40）。

### 8. `tests/integration/test_pi_stub_llm_journeys.py` — journey harness

- 结构：pytest 用例只做门控与裁决（`test_a5_journeys_on_real_pi_bridge` :934 唯一用例）；五段旅程由内嵌 `_DRIVER_SOURCE` 子进程执行：boot stub LLM(node) → uvicorn 线程承载生产同构 app（lifespan 拉起真实 vendor/pi bridge）→ 真实 HTTP 端口跑旅程 → 机器可判 JSON（模块头 :6-13）。子进程隔离防 conftest 预导入污染 app 单例（:11-13）。
- 旅程：J1 成都小学分布（真实 GIS dispatch）、J2 换色不重算、J3 北京跨会话不污染、J5 纯文本不伪装地图成功；J4（取消）不由本车道驱动，由 chaos + 契约 abort 用例覆盖（:15-19）。
- 全真边界：真 rpc-entry、真 webgis-tools 扩展、真 ToolDispatchService HTTP 回调、真 SSE/取消 seam；GIS 证据内联 FeatureCollection（:14-15）。
- **PI_JOURNEY_E2E 门控**：`pytestmark = heavy + requires_node + skipif(env PI_JOURNEY_E2E != "1")` :54-61 — 默认 skip（信息给出 `PI_JOURNEY_E2E=1` 显式开启），绝不静默绿。另需 node + 已构建 vendor（`_vendor_entry()`）。

---

## Part 2 — 构建与新 pin（v1.7.0）基线

### 构建过程（flock `/home/kevin/projects/webgis/.webgis-heavy.lock`）

- 第 1 次 `bash scripts/build-vendor-pi.sh --reinstall`（15:1x）：`npm ci` 成功（337 packages, 13s；EBADENGINE 警告 `@earendil-works/p3` 要求 node≥26.3.1，本机 v24.21.0 —— 仅警告非失败）；`npm run build` 链走到 `packages/ai` 的 `generate-models`（`catalog/generate.ts --strict`）时 **radius.pi.dev TLS ECONNRESET**（`--strict` 下任一源失败即中止 generation，vendor/pi/packages/ai/catalog/sources/index.ts:81-94）。前序源 models.dev/NVIDIA/OpenRouter/Vercel 正常。BUILD_EXIT=1。
- curl 复测 radius.pi.dev → 200（1.6s）→ 判定瞬时抖动。
- 第 2 次 `--reinstall` 重试：**成功**。bundle+dist 双入口生成，manifest 写入。BUILD_EXIT=0。
- 日志：`.scratch/build_v170.log`（失败）、`.scratch/build_v170_retry.log`（成功）。

### 构建后验证

- `git -C vendor/pi status --porcelain` → 仅 `?? .build-manifest.json`（node_modules/dist 在子模块 gitignore 内不可见）；**无任何已跟踪文件被改**。
- HEAD = `fb0fe823539f6d04850f6e34748c01f01f212e1f`，`git describe --tags` = `v1.7.0`。
- **超项目 gitlink 状态（升级裁决关键）**：超项目 HEAD 记录的 vendor/pi gitlink 仍是旧 pin `ef4a1cfcca62b77ad3558337ff3e1c7f6beeadfe`（`git diff vendor/pi` = `-ef4a1cfcc +fb0fe8235`）——升级未提交前的预期形态。因此 `pi_compat._expected_pin()` 返回 `ef4a1cfcc` → `matches_expected_pin=False` → **doctor vendor 域将 WARN "working tree drifted off recorded gitlink"**（非 FAIL；floor v1.7.0≥v1.5.1 通过、manifest pin=fb0fe8235 与子模块 checkout 一致 → manifest_state=consistent）。gitlink 随升级 commit 落库后 WARN 消除。
- **主 Agent 在飞宿主改动（本次调查的"当前态"）**：`app/services/chat/pi_rpc_client.py`（+typed 诊断分类/snapshot buckets）、`app/services/chat/pi_compat.py`（+2 v1.7.0 能力）、`scripts/pi_doctor.py`（+C25 探针）、`tests/integration/test_pi_vendor_contract.py`（+3 v1.7.0 用例）、`tests/unit/test_pi_stderr_diagnostics.py`、`tests/unit/test_pi_vendor_capability_snapshot.py`、新文件 `tests/unit/test_pi_subprocess_env_allowlist.py`、`docs/adr/0307-pi-v170-stable-upgrade-host-consumption.md` 等——均为未提交工作树状态；上表行号以 handoff 时点为准。
- `.build-manifest.json`：
  ```json
  {
    "pin": "fb0fe823539f6d04850f6e34748c01f01f212e1f",
    "describe": "v1.7.0",
    "node_version": "v24.21.0",
    "lockfile_sha256_16": "2a2523fdeacf04cc",
    "entry": "packages/coding-agent/dist/bundle/rpc-entry.js",
    "entry_sha256_16": "180309a8abcad75d",
    "built_at": "2026-11-28T15:27:20Z",
    "builder": "scripts/build-vendor-pi.sh (ADR-0301)"
  }
  ```

### pi_doctor v1.7.0 基线

**not_run**（主 Agent 指示，2026-11-28 24:45 前后）：宿主 `.venv` 依赖安装未就绪（首轮 `uv pip install -r requirements-dev.txt` 半途中止 + 磁盘 ENOSPC；纠正后的 `uv pip install -c requirements.lock -r requirements-dev.txt` 仍在后台下载）。doctor 与 contract pytest 基线由主 Agent 在依赖就绪后补跑。构建产物已就绪、manifest 已验证（见上），补跑条件已满足。

### contract + golden pytest 基线

**not_run**（同上原因；补跑命令按任务书：`.venv/bin/python -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -x -q --timeout=600`，pytest.ini 已设 `timeout=180/thread`，pytest-timeout 在 dev 依赖内）。用例清单与预期覆盖面见 §7。

### 旧 pin 对照

不做（按任务分工：旧 pin 基线由主 Agent 负责）。

---

## 基线结果回填（最终状态）

- **构建**：完成（重试成功）。bundle+dist 双入口、manifest pin=`fb0fe8235…` / describe=`v1.7.0` / entry sha16=`180309a8abcad75d` / node v24.21.0 / built_at 2026-11-28T15:27:20Z。
- **vendor/pi 工作树**：干净（仅未跟踪 `.build-manifest.json`；HEAD `fb0fe823539f6d04850f6e34748c01f01f212e1f`）。
- **doctor**：not_run（venv 依赖未就绪；主 Agent 补跑）。期望 vendor 域 `version=1.7.0 (entry_probe)`、manifest=consistent、capabilities 14/14。
- **contract+golden pytest**：not_run（同上；门控已满足：node 在 PATH、entry 已构建 → 不应出现 skip）。
- **构建异常记录**：首轮 `--reinstall` 在 `packages/ai generate-models`（`catalog/generate.ts --strict`）因 `radius.pi.dev` TLS ECONNRESET 失败（`--strict` 任一上游源失败即中止；vendor/pi/packages/ai/catalog/sources/index.ts:81-94）；curl 复测 200 → 判定瞬时；重试成功。关键日志摘录：

```
# 首轮失败（.scratch/build_v170.log）
[build-vendor-pi] npm ci (root lockfile present; reproducible)
added 337 packages in 13s
[build-vendor-pi] npm run build (tui→ai→…→coding-agent chain)
> @earendil-works/pi-ai@1.7.0 generate-models
> node catalog/generate.ts --strict
Fetching models.dev catalog... / decision models / NVIDIA NIM / OpenRouter / Vercel AI Gateway 均通过
Fetching Radius models...
Failed to fetch Radius models: [TypeError: fetch failed] {
  [cause]: Error: Client network socket disconnected before secure TLS connection was established
    code: 'ECONNRESET', host: 'radius.pi.dev', port: 443 }
npm error Lifecycle script `generate-models` failed … workspace @earendil-works/pi-ai@1.7.0
npm error command sh -c npm run generate-models && npm run build:offline
BUILD_EXIT=1

# 重试成功（.scratch/build_v170_retry.log）
[build-vendor-pi] OK bundle: …/vendor/pi/packages/coding-agent/dist/bundle/rpc-entry.js
[build-vendor-pi] OK dist:   …/vendor/pi/packages/coding-agent/dist/rpc-entry.js
[build-vendor-pi] manifest: …/vendor/pi/.build-manifest.json (pin fb0fe8235, entry sha16 180309a8abcad75d)
[build-vendor-pi] done (pin fb0fe8235). Verify with: python scripts/pi_doctor.py
BUILD_EXIT=0
```

- 附注（升级裁决相关事实）：v1.7.0 构建链新增对 `radius.pi.dev` 的强依赖（`generate-models --strict`），离线/弱网环境会卡构建；`build:offline` 变体需要先 `hydrate-model-data`（同样要网），仓内 v1.7.0 未提交生成数据（`packages/ai/src/providers/data/` 不存在、未跟踪）。npm 警告 `@earendil-works/p3` engines 要求 node ≥26.3.1（本机 v24.21.0）——仅警告，不影响 rpc-entry 构建。
