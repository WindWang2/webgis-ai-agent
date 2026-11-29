# PR Body — GOAL-20261128-01

标题：`feat(pi-gis): stable Pi upgrade and isolated GIS host capability integration (GOAL-20261128-01)`

## 用户旅程

GIS Agent 用户在 Web 上与 Pi 驱动的会话交互。本 PR 后：

1. **vendor pin 升至最新 stable v1.7.0**。协议 wire 面零漂移：四个协议文档逐字节一致，rpc / session / 扩展类型 / schema / agent 源码零 diff；既有契约车道全部保持。
2. **models.json 配置错误可定位、不再误诊**。此前它只表现为 "No API key found" / "Model not found"，而且客户端收到的是**可重试的传输错误**（`transport_error`，文案"可能已部分启动；请重试"）。现在：
   - 流式 SSE `task_error.error_class = config_error`（不可重试），文案如实："请求未能启动、重试无用、需管理员修复"，只带封闭词表 category；
   - `GET /chat/sessions/{id}/runtime` 的 `vendor_diagnostics` 给出 typed 配置诊断块 `{category, severity, detail}`，块内没有自由文本通道；
   - `pi_doctor` rpc 域探针在 v1.7.0 上实证 `modelsJsonWarning=true`。
3. **六类失败可区分**（配置无效 / provider unavailable / 认证失败 / 模型不存在 / capability unsupported / 进程启动失败），各自的 typed 权威面见 `docs/PI_RUNTIME_CONTRACT.md` §13.1。认证失败与模型不存在此前在 provider 健康词表里分别落 `unknown` / `unsupported`，本 PR 在既有词表上加 `auth_failure` / `not_found`。
4. **安全边界显式化**：原始 stderr 行与诊断锚点行自由文本都不出进程（环是 worker 进程级累计状态，所有会话共用）；OSC 7577 program resume 为 terminal-only（Web 面禁入 + host env 白名单剥离 token）；v1.7.0 codemode 图像生成不进 GIS 工具面；telemetry 移除零消费。
5. `--agent-dir`（v1.7.0 新 CLI）经真实 rpc-entry 探针证实 RPC 模式可用；宿主继续走 env 注入，不改 spawn。

## 真实基线 / pin / 上游裁决

- **基线**：origin/master `c8d27ebb2`（执行期间多次 fetch 复核无漂移）；master 上 vendor/pi 为 `ef4a1cfc`（v1.6.1，mode 160000）。
- **上游双源核验**：`gh api repos/earendil-works/pi/releases/latest` → v1.7.0，published 2026-11-27T17:01:43Z，prerelease=false，draft=false；`git ls-remote --tags` → `refs/tags/v1.7.0` = `fb0fe823539f6d04850f6e34748c01f01f212e1f`（无 `^{}` 行 = lightweight tag）。v1.6.1→v1.7.0 单步，无中间正式版。
- **不以 compare 规模冒充宿主变更**：781 commits / 1400 files 的大头是上游新 chord 产品线（apps/ 900、packages/chord 344）。逐条裁决见 `docs/PI_UPSTREAM_COMPAT_MATRIX.md` §4.6：C1–C24 保持；C25（models.json 诊断）与 C26（`--agent-dir`，compatible）消费；C27–C32 记账。ADR 0307。
- **floor 不动**（`PI_MIN_VENDOR_TAG=v1.5.1`）：v1.7.0 新增面按 feature 门控，能力快照 +2（`models_json_diagnostics` / `agent_dir_flag` @v1.7.0）。
- **vendor 只动 gitlink**：`git -C vendor/pi status` 仅未跟踪的 `.build-manifest.json`；`.gitmodules` canonical URL 未改。
- 构建注意：v1.7.0 的模型目录生成新增外网源 radius.pi.dev，`--strict` 下源瞬时失败会中止构建（首跑遇到 TLS reset，原样重跑成功）——已记入 runbook §3。

## 排重与 ownership

- 启动时 open PR 0；#2276 / #2280 / #2283 / #2290 均已合并；无 v1.7.0 升级在途线。
- 同批并行线（执行期间开出）：#2295 cartographic-acceptance、#2296 exact-partition-compute、#2297 contextual-view-history。与本 PR **文件交集为 0**，均未触及 vendor/pi 或任何 Pi 宿主文件，均未分配 ADR 0307（C 在 Round 3 重算确认）。
- 独占面：vendor/pi gitlink、build 脚本、doctor、pi_compat、pi_rpc_client、Pi 桥、contract 车道。未触碰 GIS 科学算法 / 制图验收 / MapSpec CAS / migrations / frontend。
- 共享文件改动：`error_taxonomy.py`（+1 `TurnErrorClass` 成员、+1 映射项，加性）；`model_runtime/provider.py`（`FailureKind` +2，路由中性）；runtime 端点 +1 加性字段。

## 实现清单（实际文件）

- `vendor/pi` — gitlink `ef4a1cfc`→`fb0fe8235`，mode 160000
- `app/services/chat/pi_compat.py` — 能力快照 +2（唯一映射点 `_CAPABILITY_MIN_VERSION`）
- `app/services/chat/pi_rpc_client.py` — `classify_stderr_diagnostic()`（封闭 category 词表）、`PiStderrDiagnostics.typed_projection()`（无自由文本通道）、`MODELS_JSON_PROMPT_BLOCKING_CATEGORIES`、`PiVendorReportedError` 抛出点、stderr 环按 spawn 代重置且读循环绑定本代环
- `app/agent_pi_bridge.py` — `PiVendorReportedError`；`_prompt_send_failure()`；流式与非流式两个 prompt 发送失败分支
- `app/services/chat/error_taxonomy.py` — `TurnErrorClass.config_error` + `pi_models_config_error` 映射（不可重试）
- `app/services/chat/model_runtime/provider.py` — `FailureKind.AUTH` / `NOT_FOUND`
- `app/schemas/session_context_views_schema.py` + `app/api/routes/session_model_views.py` — `vendor_diagnostics` 加性 typed 投影
- `scripts/pi_doctor.py` — rpc 域 models.json 警告探针（能力门控；15s 预算 + watchdog）
- 测试：`test_pi_vendor_contract.py`（+4：J1 坏 models.json / C26 agent-dir / 表面纯净 / 真实 stderr 字节投影四形态）、`test_pi_stderr_diagnostics.py`、`test_session_runtime_view.py`（+4 端点用例）、`test_pi_subprocess_env_allowlist.py`（新增）、`test_pi_vendor_capability_snapshot.py`、`test_pi_rpc_client.py`（+3）、`test_model_runtime_v2.py`（+2）、`test_error_taxonomy.py`、`test_pi_integration.py`（+5）、`test_pi_provider_fixture_gate.py`（401 断言改为 typed）、`test_pi_g37_session_model_journeys.py`（strict-manifest opt-out，见基线甄别）
- 文档：矩阵 §4.6、ADR 0307、runbook、`PI_RUNTIME_CONTRACT.md` §13 + §13.1、`model-runtime.md`、`docs/api-docs.md`（再生成）、ownership watermark 307
- 证据探针（非 CI 测试）：`planning/GOAL-20261128-01-PI-V170-GIS-HOST/tools/j2_integrated_browser_probe.py`

## 测试命令与退出码（2026-11-29 本机实跑，`--no-cov`）

门禁运行于 `4e3476f82`；其后仅有 planning 台账变化，代码树与最终提交一致。

| 门禁 | 命令 | 结果（退出码） |
|---|---|---|
| 构建 | `bash scripts/build-vendor-pi.sh --reinstall` | OK；manifest pin=fb0fe8235 describe=v1.7.0 |
| doctor | `python scripts/pi_doctor.py` | 六域全 PASS 零 WARN：pin ok v1.7.0-0-gfb0fe8235 / version 1.7.0 (entry_probe) / manifest consistent / capabilities 16/16；rpc 域 C25 探针 `modelsJsonWarning=true`（退出码 0） |
| 契约 + golden + fixture gate | `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py tests/integration/test_pi_provider_fixture_gate.py` | **27 passed**（退出码 0） |
| 全真后端旅程 | `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_stub_llm_journeys.py` | 1 passed（退出码 0） |
| 会话模型旅程 | `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_g37_session_model_journeys.py` | 1 passed（退出码 0） |
| **真实浏览器车道** | `PI_JOURNEY_E2E=1 REQUIRE_BROWSER=1 GIS_MANIFEST_STRICT=0 pytest tests/integration/test_g37_browser_journey.py` | **1 passed**：真实 Chromium → `next dev` → 生产 uvicorn → 真实 Pi v1.7.0 → SSE → UI（主 Agent 与 C 各独立跑通） |
| 浏览器 MapSpec 旅程（mock 档） | `E2E_PORT=3917 playwright test e2e/journeys/j15-pi-mapspec-stub.journey.ts` | 1 passed / 1 skipped（real 档按设计 skip）：对话后 revision 递增、图层可见、图例存在 |
| J2 集成探针（证据存档，非门禁） | `PI_JOURNEY_E2E=1 GIS_MANIFEST_STRICT=0 pytest planning/GOAL-20261128-01-PI-V170-GIS-HOST/tools/j2_integrated_browser_probe.py -q -rA --no-cov -p no:cacheprovider --rootdir=. -c /dev/null` | 新旧 pin 均 **1 passed / 1 xfailed**（退出码 0）：已证明范围通过；图例缺口为显式期望失败，探针自报被测 vendor |
| Pi 单测批次 A（19 个文件） | taxonomy / 桥集成 / rpc client / model runtime / G43 回执 / 诊断 / 能力快照 / surface / SSE 契约等 | **422 passed / 1 xfailed（既有）/ 1 failed**（退出码 1）——失败的是基线项，见下 |
| 隔离 / 取消 / 混沌 / 交互批次 B | `pytest tests/test_runtime_chaos_pi.py tests/unit/test_pi_cancellation_unified.py tests/unit/test_pi_turn_state_machine.py tests/unit/test_g29_runtime_interaction.py tests/integration/test_cross_tenant_isolation.py tests/integration/test_cross_tenant_matrix.py` | **112 passed**，零 skip（退出码 0） |
| api-docs 漂移 | `pytest tests/test_api_docs_drift.py` | 3 passed（退出码 0） |
| ruff（全部改动的 Python 文件）/ 导入边界 / `git diff --check` | — | 全过（退出码 0） |
| J6 clean clone | clone → `git submodule update --init vendor/pi` → build → doctor | 六域全 PASS 零 WARN（主 Agent 与 C 各独立跑一遍） |
| 线上 CI | 未触发、未等待、未 rerun | **not_run** |

## E2E 证据

- **J1 非法 models.json 不误执行**：真实 rpc-entry 上 stderr 警告可达、进程存活、prompt 诚实失败、零 `agent_settled`、零工具执行。真实 vendor stderr 字节经宿主真实读循环后得到正确 typed 块（schema_invalid / parse_error / load_error / provider_composition 四形态）；parse 形态里紧挨语法错的字面密钥片段零命中。流式桥用例：`config_error` + 如实文案，vendor 原文不进 SSE；非流式 rt_ev 记同一细类。
- **J2 成都小学分布**：
  - 后端全链 PASS（stub journeys：真 rpc-entry / 真扩展 / 真 ToolDispatchService HTTP / MapSpec 记账）。
  - **集成浏览器运行（部分证明）**：真实 Chromium → 真实 Pi → 脚本化**原生**工具调用 → 真实 dispatch。入库探针（`planning/…/tools/j2_integrated_browser_probe.py`）按其文档用法在 v1.6.1 与 v1.7.0 上各实跑，均 `1 passed, 1 xfailed`，探针自报被测 vendor：`webgis_map_intent`、`query_local_poi`、`webgis_map_product` 按序成功、零 step_error；MapSpec revision 前进；图层面板列出结果图层；产品外壳（标题 / 比例尺 / 指北针 / 设计方案候选）在位。两个 pin 在已执行范围内读数一致。飞到成都属时序可变项，只记录不断言。
  - **未证明**：专题图本体与**图例**没有渲染——既有脚本止于产品组装（设计方案待用户选定）。探针的图例断言在两个 pin 上以相同方式失败，保留以让缺口可见。属产品流程后续阶段，移交制图验收线（#2295），不是本 PR 引入。
- **J3 双会话双模型 + 重启恢复**：g37 PASS（respawn 后偏好重应用、usage 累计不归零）。
- **J4 abort / 单回执 / 写不重复**：契约 abort 两条 + 取消统一 9 条 + 混沌 16 条 + 跨租户隔离。
- **J5 provider 不可用**：契约 429 两条（重试可观测 / 耗尽诚实失败）+ fixture gate（401 → `auth_failure`）+ 配置无效 `config_error`。
- **J6 clean clone**：见上表。

## 性能对照（交错 3×2，中位数，同机同 stub 同 dump）

| 指标 | v1.6.1（ef4a1cfc） | v1.7.0（fb0fe8235） |
|---|---|---|
| startup → first get_state response | 460 ms（446/477/460） | 443 ms（443/428/460） |
| prompt → first event | 6 ms | 5 ms |
| prompt → agent_settled（1 工具往返 + 终文） | 98 ms（98/113/96） | 96 ms（96/97/82） |
| 峰值 RSS（VmHWM） | 149.9 MB | 151.4 MB |

平价。样本 3/臂，只报中位数、不声称 p95。**abort → settled 延迟 not_measured**：本 harness 的工具对不可达 API 立即报错，窗口不可命中；取消语义由既有 abort 契约车道覆盖，不编造数字。

## 基线问题甄别（非本线引入，如实披露）

1. **集成 master 上生产 app 在默认 `GIS_MANIFEST_STRICT=1` 下无法启动**：14 条 `capability_id_dangling`，全部来自他线工具；`app/main.py:427` fail-fast，早于 Pi 接线。本线处置：g37 旅程 driver 加 `setdefault("GIS_MANIFEST_STRICT","0")`，与 master 上已有的 12 个旅程 driver 同款。**合并后若他线未先修复，线上需要同样的逃生门或会被阻断。**
2. **api-docs 漂移**：#2290/#2292/#2294 合并后未重新生成端点目录（813→831）。按 gen_api_docs.py 纪律原地刷新。
3. **`tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event` 红**（即上方单测批次 A 的 1 failed）：`attachment_receipt` / `model_status` / `turn_context_receipt` 未登记 `CHAT_EVENT_TYPES`。临时 worktree（detached @ c8d27ebb2）同命令同报错，C 另以 `git grep origin/master` 复核 → 基线既有。本 PR 未新增任何事件类型，**未代改**（涉及前端事件契约）。
4. **nightly 的 j15 real 档在两个 pin 上以相同方式失败**：确定性 stub 直接按名调用 `hotspot_analysis`，而它在 Pi 面上是 `exposure=deferred`、不在默认激活集；Pi 回未知工具错误，turn 以 `tool_calls=0`「succeeded」收尾、无图层。master 上最近一次 nightly 调度（2026-11-28T10:42Z）conclusion=failure。未代改。

## Review 记录（独立审查 C，四轮）

- **Round 1**：PASS-with-fixes，P0=0 / P1=1 / P2=1 / P3=6。P1 = `vendor_diagnostics` 把 worker 级 stderr 环的原始行投影给任意会话。P2 = J6 clean clone 未跑。
- **Round 2**：PASS-with-fixes，P0=0 / P1=0 / P2=1 / P3=6。Round 1 的 P1 以 typed-only 投影关闭，C 裁定"强于其 Round 1 的字面修复建议"；J6 由 C 独立重跑全链关闭。新 P2 = GOAL WP3「区分失败类别」未 typed 落地。
- **Round 3**：**PASS**，P0=0 / P1=0 / P2=0 / P3=5。两处范围扩大（`FailureKind` 扩展、`config_error`）均裁定接受；C 用真实 vendor 端到端探针证实证据链。5 条 P3 全部修复（证据门收窄到四个确定性类别、读循环绑定本代环、composition 形态进契约、非流式正例、J2 集成运行）。
- **Round 4**：PASS-with-fixes，P0=0 / P1=0 / P2=1 / P3=3。Round 3 的 5 条 P3 全部关闭；四个阻断类别（含 `provider_composition`）经 C 确认满足「重试无用」门槛；J2 披露被裁定为诚实。P2 = 我入库的证据探针不可执行、且不是产生证据的那份代码（批量替换误伤了子进程代码串；硬编码 worktree 路径）。已重写并按文档用法在两个 pin 上重跑。
- **Round 5**：**PASS**，P0=0 / P1=0 / P2=0 / P3=3（均为可选）。C 在两个 pin 上按文档用法原样实跑入库探针（各 `1 passed / 1 xfailed`），Round 4 的 P2 与 P3 全部关闭，裁定「可以推送并创建 PR」。三条可选 P3 已处理（图例改 20s 有界轮询后判定；`proven scope` 补产品外壳断言；读数 nit），处理后再次在两个 pin 上重跑，结果不变。
- **Round 6**：**PASS**，P0=0 / P1=0 / P2=0 / P3=0。Round 5 的三条可选 P3 全部关闭；C 再次在两个 pin 上按文档用法实跑探针（各 `1 passed / 1 xfailed`，轮询后图例计数仍为 `[0,0,0]`，产品外壳断言通过），裁定「可以推送并创建 PR」。

处置细节见 `planning/GOAL-20261128-01-PI-V170-GIS-HOST/{review,LEDGER,acceptance}.md`。

## 迁移 / 回退 / 兼容

- 无数据迁移、无 schema 迁移。
- **回退**：gitlink 回 `ef4a1cfc` + `build-vendor-pi.sh --reinstall` + doctor / 契约复跑；floor 不动。v1.6.1 下 C25/C26 能力判 unsupported，分类器对无锚点行返回 None，`config_error` 分支不触发，行为回旧态。
- **兼容**：`vendor_diagnostics` 为加性字段；`PiVendorReportedError` 是 `PiRpcError` 子类，既有 `except PiRpcError` 不变；`FailureKind` 新成员只改标签（逐字段测试锁定）；`TurnErrorClass.config_error` 不在可重试集合内，不认识它的客户端按不可重试处理。

## 已知限制

- **`config_error` 细类只经流式 SSE 与 rt_ev 可达**；非流式 HTTP 面对任何 PiRpcError 仍是 502（与改动前一致）。
- 配置合法但环境变量缺席时，vendor 在 prompt 阶段报 "No API key found"——无 typed 信号（stderr 无诊断；仓内先例不做报错文本匹配），仍归 `pi_send_error`。
- `availability_refresh` 类别仅源码锚定，未在真实 vendor 上复现；其余四类均已复现并进契约车道。
- 诊断块的 typebox 条目按**形态**校验（`- <path>: <msg>`），不是来源认证。
- **J2 的"专题图 + 图例正确显示"未被证明**（见 E2E 证据）。
- usage 新字段 `imageOutput` 仅容忍不消费；缓存节省无 usage 字段证据，不报告。
- v1.7.0 起 pi 对 provider 的 attribution header 恒发送（telemetry 移除的副作用），对自建 openai-completions 端点无功能影响。
- esbuild 产物非字节级可复现：三次独立构建的 entry sha16 互不相同，lockfile 指纹稳定。

## 线上 CI 未等待声明

本 PR 全部门禁为本机实跑；未触发、未等待、未 rerun 远端 CI，也未修改任何 workflow。
