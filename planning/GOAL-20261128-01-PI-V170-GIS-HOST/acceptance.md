# Acceptance（验收对账，逐项证据）

## 上游裁决（WP1）

- [x] 最新 stable 双源核验：`gh api releases/latest`（v1.7.0，2026-11-27T17:01:43Z，prerelease=false）+ `git ls-remote --tags`（v1.7.0 → fb0fe8235，lightweight 无 `^{}`）；v1.6.1→v1.7.0 单步，无中间正式版。
- [x] 协议四文档逐字节一致（`git diff ef4a1cfc fb0fe8235 -- docs/{json,rpc,rpc-extension-ui,rpc-commands}.md` = 空）；rpc/session/extensions/schema/agent src 包零 diff。
- [x] 矩阵 §4.6（C1–C24 保持 + C25/C26 消费 + C27–C32 记账）+ ADR 0307 + watermark 307。
- [x] gitlink fb0fe8235 mode 160000（`git ls-tree` 待最终提交时复验）；`.gitmodules` canonical URL 未动。
- [x] build manifest：pin fb0fe8235 / describe v1.7.0 / node v24.21.0 / entry_sha16 180309a8abcad75d（builder=A 0301 脚本）。
- [x] pi_doctor 六域全 PASS（2026-11-29 实跑：build/extension/surface/rpc/env PASS；surface 619 tools native 7/7 deferred 612——+90 为 #2291–#2294 集成他线工具；vendor 域 WARN=gitlink 未提交前 drift 预期，提交后消除；**rpc 域 C25 探针 modelsJsonWarning=true**，modelsJsonStderr 捕获 `Warning: models.json error: Invalid models.json schema:`）
- [x] 契约车道 19/19 PASS（16 既有全绿 + J1 broken-models-json + C26 agent-dir + 表面纯净；修一次允许集漏 webgis_cartography_status）+ golden 2/2 PASS（203s）
- [x] PI_JOURNEY_E2E=1 stub journeys PASS（133.8s，含 J2 成都小学全真旅程）
- [x] g37 session model journeys（J3 佐证）：**baseline-blocked → 逃生门下 PASS**。详见「基线失败甄别」节
- [x] ruff 全部改动文件 All checks passed
- [x] 能力快照 16 项（14 + models_json_diagnostics + agent_dir_flag）；floor v1.5.1 不动

## 基线失败甄别（g37 boot 失败，2026-11-29）

- 症状：g37 driver boot 失败 `app/bridge did not become ready`。
- 真因（driver 独立运行取证）：`app/main.py:427` lifespan 早期
  `validate_runtime_manifest_strict` 抛 `capability_id_dangling` ×14
  （webgis_scenario_*×8、webgis_diagram_symbol_*×3、webgis_*_paper_scale_generalization×4 等——
  **#2274/#2275/#2287 等他线经 #2288/#2289 集成的工具**声明了
  CapabilityRegistry 中不存在的 capability id）→ 应用启动即崩。
- 本线无关证明：① 崩点在 Pi 身份/桥接线（app/main.py:463-484）**之前**，
  本线任何代码未被执行；② `git diff --stat` 与 manifest/registry/capability
  声明面零交集（唯一 grep 命中是本线测试文件名）；③ 处置用错误信息自带的
  文档化逃生门 `GIS_MANIFEST_STRICT=0`（strict 校验的预期降级路径）。
- strict=0 下 g37 全绿（130s）：J0 模型切换读回、J3/M06 respawn 后偏好
  重应用 + usage 累计不归零全部验证 —— v1.7.0 会话/恢复语义无回归。
- **处置升级**：g40/g44 旅程早已在 driver 内 `setdefault("GIS_MANIFEST_STRICT","0")`
  （同因处置先例）；g37 写作早于该批合并故缺此行。已按同款惯例给 g37
  driver 补一行（commit 486da5a6a，注释引用根因与 runtime_manifest.py:645），
  复跑无外部 env 全绿。
- 移交事项（不属本线范围）：master 集成树的 manifest/capability 注册一致性
  需由引入线或集成 owner 修复；在修复前，任何走 strict 校验的全栈 boot
  在本机均会失败（与 pin 无关）。

## J1（非法 models.json 不误执行）— 真实 v1.7.0 rpc-entry 实证（2026-11-28）

- stderr 诊断三行：`Warning: models.json error: Invalid models.json schema:` / `  - providers.webgis.models.0.contextWindow: must be number` / `File: /tmp/pi-contract-*/models.json`；随后 `Warning: No models available.`。
- get_state success=true（进程存活，model=unknown）；prompt success=false + 非空 error（"No API key found..."）；**零 agent_settled、零 tool_execution_start**。
- 契约测试：`test_v170_broken_models_json_warns_and_does_not_misexecute`；doctor rpc 域探针（能力门控）+ 宿主 typed 投影单测 + 端点级测试（见「R1-P1-1 处置」）。

## C26（--agent-dir RPC 生效）— 真实实验

- 无 PI_CODING_AGENT_DIR env、仅 `--agent-dir <tmp>`：stub-model 解析成功（get_state model.id=stub-model, provider=webgis）、全 turn settle（agent_settled aborted=false）、active surface 11 tools、零 models.json 警告。
- 契约测试：`test_v170_agent_dir_flag_resolves_profile_in_rpc_mode`；宿主 spawn 不改（env 通道为权威），上游 flag 无路径校验 → 禁止透传用户可控路径（矩阵/契约文档已记）。

## C30（图像生成不进 GIS 面）— 实证 + 契约

- 手动最小 dump（仅 webgis_map_intent）车道：toolsAdded == {webgis_map_intent, webgis_execute, tool_search, codemode}（无任何图像工具）；契约车道用 CONTRACT_DUMP（含 webgis_cartography_status）断言 toolsAdded ⊆ 5 元素允许集。codemode 工具描述提及 models 全局属文档文本。
- 契约测试：`test_v170_surface_exposes_no_image_generation_tools`（加性锁定：上游未来把图像注册成工具即红）。

## 性能对照（交错 3×2，中位数；2026-11-28 本机，stub=本地 node，同一 dump/extension/env）

| 指标 | v1.6.1（ef4a1cfc） | v1.7.0（fb0fe8235） | 裁决 |
|---|---|---|---|
| startup→first get_state response | 460 ms（446/477/460） | 443 ms（443/428/460） | 平价（噪声内） |
| prompt→first event | 6 ms | 5 ms | 平价 |
| prompt→agent_settled（1 工具往返+终文） | 98 ms（98/113/96） | 96 ms（96/97/82） | 平价 |
| 峰值 RSS（子进程 VmHWM） | 149.9 MB | 151.4 MB | 平价（+1%） |
| models.json stderr 警告 | 0 | 0（合法配置无警告） | 符合预期 |
| abort→settled 延迟 | **not_measured**：本 harness 工具对不可达 API 立即报错，窗口不可命中——取消语义由既有契约车道覆盖（test_abort_mid_tool_settles_aborted / abort_batch），不在本对照中编造数字 |

样本规模 3/臂 → 只报中位数，不声称 p95；同机负载有他线活动（load ~4-5），交错采样降漂移。

## 隔离与安全（WP2）

- [x] env 白名单负例单测（OSC7577_TOKEN/DATABASE_URL/JWT_SECRET 不出 env；PI_ENV_PASSTHROUGH 显式 opt-in 语义锁定）——新增 `tests/unit/test_pi_subprocess_env_allowlist.py`
- [x] `_isolate_vendor_session`/CONC-F1/turn lease/preference revision 复用既有权威（B findings §4）；g37 已证 respawn 后偏好重应用与 usage 累计不归零——不重造会话引擎
- [x] C27 禁入 Web 面（矩阵/契约文档显式声明 + env 剥离测试）

## 供应链（WP1/J6 观察项）

- [x] vendor/pi 无源码修改（B：`git status --porcelain` 仅 ?? .build-manifest.json；HEAD=fb0fe8235）
- [x] v1.7.0 构建新增外网目录源 radius.pi.dev（`--strict` 下 TLS 抖动致首跑失败，重跑成功）→ runbook §3 故障表已记；clean-clone 复跑一次成功
- [x] clean clone 端到端（J6，2026-11-29）：clone 本分支 → `git submodule update --init vendor/pi`（canonical URL）→ `build-vendor-pi.sh`（BUILD_EXIT=0）→ doctor **六域全 PASS 零 WARN**（vendor: pin ok v1.7.0-0-gfb0fe8235 / floor v1.5.1 / version 1.7.0 entry_probe / manifest consistent / capabilities 16/16）。clean-clone entry sha16 `6c59868f6d373d79` ≠ 主 worktree `180309a8abcad75d` = 已知 esbuild 非字节级可复现（矩阵 §4.5 记录的观测性 WARN 事由），pin 对账不受影响

## R1-P1-1 处置（独立审查 Round 1 唯一 P1）

- **发现**（C 实证）：`vendor_diagnostics` 原实现把 worker 级 stderr 环的原始行投影给任意 owned 会话，缺 `vendor_session_stats` 的绑定门控。
- **邻接路径取证（主 Agent）**：只加绑定门控不够——
  - `writeDiagnosticsToStderr` 把整条多行诊断交给一次 `console.error`，stderr 按行到达：块续行（`- <path>: <msg>`、`File: <path>`）无 `models.json error:` 锚点，只存在于原始环；
  - 环是 worker **进程级累计**状态，`PI_BRIDGE_POOL_SIZE` 默认 1，所有会话共用一个 worker（`agent_pi_bridge.py:4603`）；`_bound_gis_session_id` 在 isolate 时置位、保持到下一会话 isolate（`:1673`/`:1645`）→ 被绑定会话照样读到此前他会话 turn 的 provider 观测行/模型回退行/扩展文本。
- **处置**：API 只暴露 `typed_projection()` 的封闭词表结果——`window_lines`、`vendor_diagnostic_lines`（只计数）与最后一条 `models_config{category,severity,detail}`（Round 2 后块内无自由文本通道，见下节）；**原始 stderr 行不出进程**（`snapshot()` 语义不变，仅供进程内停机日志）。provider 状态码不再进该块（权威在路由健康表，GOAL 要求不重复 provider router）。
- **门控裁定**：typed 块是进程级配置诊断，与同一响应里不设门控的 `provider_health` 同属「进程级运营元数据、无用户内容」（#2290 R1-P1-1 判例：门控针对会话专属数据）；models.json 配置错误对所有会话同样生效，藏在"当前是否绑定 worker"之后只会让受影响用户看不到根因。故**不设**会话绑定门控——与 C 的字面修复建议不同，理由与负例一并提交 Round 2 复审。
- **净化**：行入环时 `redact_paths`+`sanitize_error_msg`（既有）；出投影前再过 URL 整体替换（私有 baseUrl/查询串）与仓内唯一权威秘密形态净化 `app/lib/redaction.scrub_secret_strings`（ADR-0262）。
- **测试**：`tests/unit/test_pi_stderr_diagnostics.py`（分类/块续行/截断/8 行上限/原始行不出投影/URL/秘密/路径脱敏）；`tests/unit/test_session_runtime_view.py`（端点：非绑定会话——stats 拒答而配置诊断照发、整个响应无环内原始行；绑定会话——同一 typed 块且同样无原始行；桥缺席 `bridge_unavailable`；环不可读 `diagnostics_unavailable`）。

## Round 2 处置与证据（2026-11-29，HEAD 待提交）

### WP3「区分失败类别」——六类的 typed 权威面

| 失败类别 | typed 权威面 | 本线动作 |
|---|---|---|
| 配置无效（models.json） | SSE `task_error.error_class = config_error`；`/runtime` `vendor_diagnostics.models_config.category` | 新增（category 封闭词表 + turn 级分类） |
| provider unavailable | `provider_health[].last_failure_kind` ∈ provider_unavailable / rate_limit / timeout / transport | 既有（#2290） |
| 认证失败 | `last_failure_kind = auth_failure`（401/403） | 既有词表加 typed 标签（此前 `unknown`） |
| 模型不存在 | 宿主层 `catalog_item_unavailable`；provider 层 `not_found`（404） | 既有词表加 typed 标签（404 此前 `unsupported`） |
| capability unsupported | `unsupported` / `invalid_tool_schema` / `context_too_large` + `capability_mismatch`；宿主层 `tools_unsupported` | 既有 |
| 进程启动失败 | `/health` `agent_runtime_mode=unavailable` + `RUNTIME_MODE_REASONS` | 既有 |

- [x] `models_config.category` 封闭词表（`MODELS_JSON_CATEGORIES`），表驱动单测以六类真实首行逐一锚定。
- [x] 真实 vendor stderr 字节经**真实读循环**的契约测试：schema_invalid / parse_error / load_error 三形态各出正确 typed 块（独立核实：三形态合计 2.3s，非超时空转）。
- [x] parse 形态的字面密钥片段零命中（Node JSON.parse 报错内嵌 ~20 字符源码片段——锚点行自由文本整体不出面）。
- [x] `FailureKind` + `auth_failure` / `not_found`：路由中性逐字段锁定（`test_auth_and_not_found_kinds_are_routing_neutral`）。
- [x] **SSE 误分类修复**：models.json 无效 + vendor 拒绝 prompt → `config_error`（不可重试）、文案如实；无证据（宿主侧失败 / 环无配置块 / 环不可读 / MagicMock 环）一律沿用 `pi_send_error → transport_error`。stderr 环按 spawn 代重置。
- 已知限制（如实）：配置合法但环境变量缺席时 vendor 在 prompt 阶段报 "No API key found"——无 typed 信号，仍归 `pi_send_error`；仓内先例不做报错文本匹配。

### Round 2 其余项

- [x] R2-P3-1 块内取消自由文本（`message` 字段移除，只出正则 token）。
- [x] R2-P3-2 FORCE_COLOR：投影前剥 ANSI；纯 ANSI 行不计数。
- [x] R2-P3-3 续行改按形态校验（typebox 条目 `- <path>: <msg>`；`File:` 只出常量）；负例锁定。
- [x] R2-P3-4 describe 回退测试在两个兄弟 checkout 的 override 下不再假红（有 tag → passed；无 tag → skipped）。
- [x] R2-P3-5 文档残留（矩阵 C19 / C32 行号）；计时口径：本文件与 EVIDENCE 中的旅程耗时为**带 coverage** 的早期运行，PR_BODY 表中为最终树 `--no-cov` 运行。

### 基线失败甄别（第三项，非本线引入）

- `tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event` 红：`attachment_receipt` / `model_status` / `turn_context_receipt` 未登记 `CHAT_EVENT_TYPES`。临时 worktree（detached @ c8d27ebb2）同命令同报错 → 基线既有；事件来自他线，本线未新增事件类型，不代改，移交。

## 浏览器车道与补充证据批次（2026-11-29）

- [x] **真实浏览器车道 g37（real 档）PASS**：`PI_JOURNEY_E2E=1 REQUIRE_BROWSER=1 GIS_MANIFEST_STRICT=0 pytest tests/integration/test_g37_browser_journey.py` → 1 passed（87.1s，PYTEST_EXIT=0）。链路：真实 Chromium → `next dev` 前端 → 生产 uvicorn（临时 sqlite，alembic upgrade head + 真实 /auth/login）→ 真实 Pi v1.7.0（stub LLM 边界）→ SSE → UI；Playwright 自身断言 `1 passed`。`GIS_MANIFEST_STRICT=0` 仅为绕过上述基线启动阻塞。前端依赖在本 worktree 按 lockfile 冻结安装（全部命中本地存储）。日志 `.scratch/browser_g37_v170.log`。
- [x] **j15 Pi MapSpec 旅程 mock 档 PASS**：`E2E_PORT=3917 playwright test e2e/journeys/j15-pi-mapspec-stub.journey.ts` → 1 passed / 1 skipped（real 档在 mock 模式按设计 skip），PW_EXIT=0；断言：对话提交后 MapSpec revision 递增、图层可见、图例存在。
- **J2「浏览器正确显示」一步的口径**：组合证据 = 后端全链（stub journeys：真实 Pi + 真实 dispatch + MapSpec via HTTP）+ 真实浏览器链（g37 real 档）+ 地图渲染链（j15 mock 档）。**工具驱动地图渲染的单次集成浏览器运行 not_run**：其 nightly 编排不在仓内脚本中（`scripts/quality_runner.py` 是后端质量车道），未为此新造 harness。
- [x] 隔离 / 取消 / 混沌 / 交互证据批次：`tests/test_runtime_chaos_pi.py` + `tests/unit/test_pi_cancellation_unified.py` + `tests/unit/test_pi_turn_state_machine.py` + `tests/unit/test_g29_runtime_interaction.py` + `tests/integration/test_cross_tenant_isolation.py` + `tests/integration/test_cross_tenant_matrix.py` → **112 passed，零 skip**（23s）。支撑 WP2 双会话/跨租户负例与 J4 单回执/取消确定性的勾选。

## J2 集成浏览器运行（2026-11-29；探针 `tools/j2_integrated_browser_probe.py`，新旧 pin A/B）

为把 J2「浏览器正确显示」从组合证据推进到单次集成运行，按 `.github/workflows/quality-e2e.yml` 的 real 档思路在本地搭了轻量装配（sqlite + `USE_REDIS=false` + `next dev`，同 g37 驱动）。探针入库于 `tools/j2_integrated_browser_probe.py`（临时 Playwright journey 运行时写入、结束即删，不入库；`pytest.ini` 的 `testpaths = tests`，裸 `pytest` 不收集）。

- **链路**：真实 Chromium → `next dev` → 生产 uvicorn（临时 sqlite、`alembic upgrade head`、真实 `/auth/login`）→ 真实 Pi → stub journeys 的脚本化 LLM（**按 Pi 面规则调用原生工具**）→ 真实 ToolDispatchService。数据 = 既有合成 POI zip + 行政边界本地目录，走真实 `ingest_gd_poi(force=True)`（48 行，GCJ→WGS + GPKG）。
- **按文档用法在两个 pin 上各实跑**（`PI_JOURNEY_E2E=1 GIS_MANIFEST_STRICT=0 .venv/bin/python -m pytest <探针> -q -rA --no-cov -p no:cacheprovider --rootdir=. -c /dev/null`）。探针自报被测 vendor：新 pin `version=1.7.0(entry_probe) head=fb0fe823539f matches_expected_pin=True`；旧 pin `version=1.6.1(entry_probe) head=ef4a1cfcca62 dir_source=env_override matches_expected_pin=False`。两个 pin 均 **`1 passed, 1 xfailed`（退出码 0）**：
  - `proven scope`（通过）：`PROBE_STEP_RESULTS=["webgis_map_intent","query_local_poi","webgis_map_product"]`、`PROBE_STEP_ERRORS=[]`；MapSpec revision ≥ 2；图层面板 2 个「分析结果: query_local_poi」、状态栏「图层 1/2」。
  - `legend gap`（期望失败——仅当运行**到达图例断言**才记 xfail；更早的失败保持红）：图例经 20s 有界轮询后计数仍为 `PROBE_LEGEND_COUNTS=[0,0,0]`（等待前后各留一张截图）。
  - `proven scope` 另断言产品外壳：地图标题「成都小学分布」与「设计方案候选」面板标题可见（Round 5 后补；两 pin 通过）。
  - 模型侧工具面含 `query_local_poi` / `get_local_admin_boundary` / `webgis_map_product` / `tool_search` / `webgis_execute` 等（stub 请求记录）——原生发现成立。
- **时序可变项（非 pin 决定，探针只记录、不断言）**：是否飞到成都（`LNG 104.04256 LAT 30.60251 ZOOM 12.0`、比例尺 `1:62,300`）与读到 revision 2 还是 3，取决于抓取时刻的沉降。两个 pin 的多次运行里两个取值都出现过（同一 pin 内两个用例的读数也会不同）；C 的 5 次独立重跑样本：飞到成都 NEW 2/2、OLD 2/3（抓取时刻）。
- **A/B 的覆盖面**：只对已执行范围负责（工具链、零 step_error、MapSpec revision 前进、结果图层、产品外壳）；图例阶段两个 pin 都未到达。「图例未渲染与本 PR 无关」的依据是本 PR 的 diff 未触及前端与产品流程代码，而不是 A/B。
- **未达成（如实）**：**图例在 20s 有界等待内未渲染**。脚本止于产品组装（设计方案候选待用户选定，「告诉 Agent『就用某个方案』即可固化」），专题图本体与图例没有出现。因此 **J2「→ MapSpec → 浏览器正确显示」只证明了 Pi 宿主段（原生发现 → 真实 GIS 工具 → MapSpec → 结果图层与产品外壳显示），「专题图 + 图例正确显示」未被证明**；它属于产品流程的后续阶段（设计方案应用/渲染），不在本线排他边界内，移交制图验收线（#2295）。
- 过程记录：首次集成运行里 `query_local_poi` 报 `step_error`「本地 POI 库未生成（gd_pois.gpkg 缺失）」——是我这套装配漏了既有驱动在进程内执行的真实 ingest，补上后消失；新旧 pin 在此之前也一致。
- Round 4 更正（C R4-P2-1 / R4-P3-1 / R4-P3-2）：此前入库的探针不可执行（批量替换把 ingest 子进程代码串里的 `print` 也换成了仅父进程存在的 `_LOG`），且不是产生证据的那份代码，并硬编码了本 worktree 路径；台账曾把「飞到成都 / 点位渲染」写成两个 pin 逐项一致，超出留存证据。已重写探针（`REPO_ROOT` 由 `__file__` 推导、读数与截图随产物留存、通过用例 + 显式 xfail）并按文档用法在两个 pin 上重跑，以上为重跑后的读数。留存：`.scratch/j2_{NEW,OLD}/{readings.log,proven-scope.png,legend-gap.png}`、`.scratch/j2_probe_{NEW,OLD}.log`。

### 附带发现的基线问题（A/B 证实与 pin 无关，移交）

- **j15 real 档**（`frontend/e2e/journeys/j15-pi-mapspec-stub.journey.ts` 的 real 用例，nightly 专用车道）在 v1.6.1 与 v1.7.0 上以相同方式失败：nightly 的确定性 stub（`frontend/e2e/tools/llm-stub.mjs`）直接按名调用 `hotspot_analysis`，而它在 Pi spawn 面上是 `exposure=deferred`、不在默认激活集（默认激活 7 个），Pi 把它当未知工具回错误结果，turn 以 `tool_calls=0`「succeeded」收尾、无图层。master 上最近一次 nightly 调度（2026-11-28T10:42Z，`schedule`）conclusion=failure。属 nightly stub 与 Pi 面（长尾即 deferred，G12/ADR-0288）的既有不匹配，本 PR 未新增任何事件/工具面变化，未代改。
