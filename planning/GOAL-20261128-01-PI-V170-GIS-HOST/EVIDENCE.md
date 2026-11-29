# Findings（持续更新的证据账本）

## Phase 0 事实（2026-11-28 实测）

- origin/master = `c8d27ebb2`（fetch 后实况，与 GOAL 快照一致）；含 #2289–#2294 集成（`Reconcile the #2290-#2294 integration onto one migration head`）。
- master 树 vendor/pi = gitlink 160000 `ef4a1cfc`（v1.6.1）。root checkout `zcode/full-code-review-fixes` 中 vendor/pi 是 120000 symlink（他线实验，与本线无关，不碰）。
- 无 open PR；近期 merged：#2294/#2293/#2292/#2291/#2290（2026-11-28 集成）、#2289（会话文件管理）、#2288/#2281（集成 PR）。无在途 Pi v1.7.0 升级线 → 无重复。
- 本地并行线（worktree 实况）：pi-adaptive-execution（#2290 已合并）、pi-native-decision-governance（#2283 已合并）、pi-native-gis-host-20261125（#2276 已合并）、pi-next-gis-host-20261124（#2280 已合并）等；均已完成/合并，不占用 vendor/pi。
- 工具版本：git 2.56.1 / node v24.21.0 / Python 3.14.10（系统，超仓窗口 → 用 uv 建 3.12 .venv）/ pnpm 10.34.9 / gh 2.106.0。
- 机器：16 核 / 62G；启动时 load 4.89（他线活动）→ 重任务走 flock `/home/kevin/projects/webgis/.webgis-heavy.lock`，worker ≤4。

## 上游 v1.7.0 裁决事实（WP1 核心）

- `gh api repos/earendil-works/pi/releases/latest`：tag v1.7.0，published 2026-11-27T17:01:43Z，prerelease=false，draft=false，target main。
- `git ls-remote --tags`：`refs/tags/v1.7.0 → fb0fe823539f6d04850f6e34748c01f01f212e1f`（无 `^{}` 行 = lightweight tag 直指 commit）；v1.6.1 = `ef4a1cfc`。两源一致，无更新的正式版。
- vendor 子模块已 checkout fb0fe8235（`Release v1.7.0`，2026-11-27 17:34:59 +0100，= origin/stable）。
- diff 规模：781 commits、1400 files、+115317/-23832。分布：apps/ 900（上游新 chord app，宿主无关）、packages/chord 344、coding-agent 62、ai 54、tui 12、env 7、durable 5、telemetry 2、schema 2、mcp 2、codemode 2、agent 2。
- **协议文档零漂移**：`packages/coding-agent/docs/{json,rpc,rpc-extension-ui,rpc-commands}.md` 在 ef4a1cfc..fb0fe8235 的 diff 为空（逐字节一致，本机核实）→ C1–C16 wire/事件/disposition/加载两段/registerTool 形状等消费面无协议文本变化。
- Release notes 宿主相关项（详细证据待 A 的 findings 回填）：
  - #12523：print/JSON/RPC/SDK 模式 models.json 无效 → `createAgentSessionServices()` diagnostics warning（不再表现为 "Model not found"/"No API key"）。
  - `--agent-dir <dir>`：PI_CODING_AGENT_DIR 的 CLI 形态；OSC 7577 resume 命令携带它 + 保存 restriction/resource flags。
  - OSC 7577（terminal interactive only）；pi 从其启动的每个进程 env 中移除 OSC7577_TOKEN。
  - telemetry 移除（breaking）：`/api/report-install`、`enableInstallTelemetry` setting、`PI_TELEMETRY` env。
  - codemode `models.generateImages()`（Radius/OpenRouter，aspectRatio/size 第三参）——非 GIS 栅格能力，默认不向 GIS Agent 激活。
  - Copilot prompt cache：thinking level 切换保留缓存（Claude 5.x/GPT-6）；Claude 5.x 工具变更保留；cache warming。
  - catalog：cloudflare 默认 `@cf/zai-org/glm-5.3`；ant-ling 默认 Ling-3.1-flash + thinkingFormat "ant-ling" 别名→"deepseek"；qwen4-max 替换 preview。
  - Bedrock Kimi K3.1/GLM 5.3 thinking level 修复（#12462）；Copilot openai-completions reasoning 跨 turn 修复（#12418）。
  - Windows Ctrl+Break 有序关机（#12133）。

## 宿主现状锚点（初查；完整接线细节见 `B_host_wiring_findings.md`）

- `PI_CODING_AGENT_DIR` 宿主注入点：`app/services/chat/pi_rpc_client.py:646`（env 注入；固定 PI_AGENT_DIR）。
- 仓内 `PI_TELEMETRY`/`enableInstallTelemetry` rg 零命中（-g '!vendor/**' -g '!planning/**'）→ telemetry 移除的仓内清理面初步为空，待 docs/doctor 复核。
- models.json 宿主生成：`app/services/chat/model_config.py`（+ model_runtime/session_catalog 等 8 文件消费）。
- vendor contract 测试已有 agentdir+models.json fixture：`tests/integration/test_pi_vendor_contract.py:1184-1200`。
- 关键文件规模：agent_pi_bridge.py 4713 行；pi_compat.py 670；tool_dispatch_service.py 2488；provider_health.py 430。
- tests/integration 有 40+ pi journey 契约测试；stub journey harness 由 PI_JOURNEY_E2E 门控。

## 子 Agent A 上游深查结论（2026-11-28，全部 file:line 为 v1.7.0 侧，详见 A_upstream_findings.md）

1. **models.json 诊断（#12523）= 本线唯一新增可消费协议行为**：`agent-session-services.ts:194-200` 把 `modelRuntime.getError()` 以 `{type:"warning", message:"models.json error: ..."}` 推入 diagnostics；RPC 宿主经 **stderr**（`Warning: models.json error: ...`）在启动（main.ts:1010-1012）与 session rebind（rpc-mode.ts:318-322）两个时机可见；stderr 通道机制是旧有的（diagnostics-stderr.ts:6-11），新增的只是这条 warning。warning 不致退出（type:"error" 才 exit(1)）。contextWindow 类型错误仍被 model-config.ts Type.Number schema 拦截（该文件零 diff）。消息含 `File: <绝对路径>` → **宿主投影必须脱敏绝对路径**。
2. **`--agent-dir`**：`agent-dir-arg.ts:19-23` + `main.ts:608-615`，main() 第一条业务逻辑，直接改写 `process.env[PI_CODING_AGENT_DIR]` → flag>env、rpc 模式生效、仅 tilde 展开+resolve **无存在性校验**（宿主不得透传用户可控路径）。宿主现有 env 注入不受影响。
3. **OSC 7577**：reporter 仅 interactive（interactive-mode.ts:733）；`takeProgramResumeToken`（program-resume.ts:35-39）所有模式删 `OSC7577_TOKEN`；RPC headless 无任何 OSC 输出/协议影响。
4. **telemetry 移除**：core/telemetry.ts 整删 + settings 三文件删项 + docs 删 PI_TELEMETRY；无残留读取路径。**副作用：`client-identity.ts:12` pi attribution header 对 provider 从条件发送改为恒发送**（对自建 openai-completions 无功能影响，记账）。
5. **codemode generateImages**：沙箱全局注入（execute.ts:776-894），**非注册工具，工具注册表面不变**；codemode 扩展仍只注册一个 LLM 工具（tool.ts:425）。GIS 工具面无需 gating，只需 dump 负例断言。
6. **Copilot 缓存**：无新 cache usage 字段；唯一新 usage 字段 `imageOutput`（`packages/ai/src/types.ts:495`）；get_session_stats 形状不变 → 缓存节省不可谎报，usage ledger 兼容性只需容忍未知字段。
7. **catalog**：fallback 非强约束（未知 id → 新默认 base 改名 + warning）；宿主 models.json 显式 pin 模型不受影响；thinkingFormat "ant-ling" 别名仍被 compat-schema.ts:270 接受。
8. **Bedrock/#12418**：改动隔离在 amazon-bedrock/bedrock-converse-stream/github-copilot provider 文件；对 openai-completions 自建 provider 无影响。
9. **RPC 生命周期零漂移（逐字节）**：modes/rpc、agent-session-runtime、agent-session、session-manager 全部零 diff → C1–C16/C21–C24 语义全部保持；Ctrl+Break 修复仅 interactive-mode.ts:4663-4670（win32 SIGBREAK），Linux 无连带。
10/11. **扩展 API 与 pi-schema/agent 包源码零 diff**（`core/extensions/types.ts` 逐字节零 diff；`packages/schema`、`packages/agent` 仅 CHANGELOG 与版本元数据 bump）→ registerTool/exposure/annotations/pi.events/classify/session_start/strict 谓词完全一致。
12. **快照建议**：C25 models-json-diagnostics（consume@v1.7.0）、C26 agent-dir flag（compatible/可选消费）、C27 program-resume（terminal-only 不可纳入）、C28 telemetry-removed（breaking 记账+attribution 恒发）、C29 catalog-drift（记账）、C30 imageOutput usage（defer）、C31 协议冻结（record：RPC 客户端零适配换 pin）。

## WP4 fault-injection 裁决（2026-11-29）

goal 列举的 RPC 故障面在既有车道已覆盖，不重复造：
- EOF/有序停机 → contract `test_graceful_stdin_eof_shutdown_and_adjacent_sigterm` + `PiRpcClient.stop` 阶梯（EOF→SIGTERM→SIGKILL，W07 单测）。
- 异常帧 → `test_unicode_line_separators_do_not_break_framing`（U+2028/2029）+ `_readline_bounded`（16MiB 上限，超限丢弃+terminate+fail pending）+ `test_pi_rpc_client.py` bounded read 用例。
- 超大 payload → 同上（MAX_STDOUT_LINE_BYTES 车道）。
- extension_error → v1.6.0 C19 事件词表复核 + doctor rpc 域 live eventVocabulary。
- abort 幂等/批量终态 → `test_abort_mid_tool_settles_aborted` + `test_abort_batch_gives_every_toolcall_a_terminal_end`（CONC-F1 快照）。
- respawn/进程死亡 → `test_start_can_respawn_after_natural_death` + g37 respawn 旅程。
净新增只有 v1.7.0 特有面：C25 诊断探针（doctor+契约）、表面纯净负例、env 白名单（此前零测试）。

## WP5 goal 旅程 → 本仓权威车道映射

| goal J | 权威车道 | v1.7.0 实跑结果（2026-11-29） |
|---|---|---|
| J1 非法 models.json 不误执行 | 本线新增 contract J1 + doctor 探针 + typed 投影单测 + 端点级测试 | contract PASS；doctor `modelsJsonWarning=true`；单测/端点测试 PASS |
| J2 成都小学分布→原生发现→GIS tool→MapSpec→浏览器 | `PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py` journey J1（全真边界：真 rpc-entry/真扩展/真 dispatch HTTP） | PASS（133.8s） |
| J3 双会话双模型+重启恢复 | g37 journeys（M06 respawn 偏好重应用）+ 本线 C26 车道 | g37 PASS（124.3s；driver 内 strict-manifest opt-out，见 acceptance 基线甄别）；C26 contract PASS |
| J4 队列 abort 单回执写不重复 | contract abort 车道（mid-tool/batch）+ `test_pi_cancellation_unified.py` + chaos SSE | contract abort 两条 PASS（19/19 内） |
| J5 provider 不可用诚实降级 | contract 429 两条 + `provider.py` FailureKind + 健康表（#2290 权威） | contract 429 两条 PASS（19/19 内） |
| J6 clean clone + build + doctor | runbook §5 | clone→submodule→build→doctor 六域全 PASS 零 WARN |

## 基线（新 pin v1.7.0）

- build/manifest：`build-vendor-pi.sh --reinstall` OK；pin fb0fe8235 / describe v1.7.0 / node v24.21.0 / entry_sha16 180309a8abcad75d（主 worktree）。首跑在 packages/ai generate-models 因 radius.pi.dev TLS 抖动失败，重跑成功。
- pi_doctor 六域：PASS（rpc 域 C25 探针 modelsJsonWarning=true；surface 619 tools）。
- vendor contract + golden：19/19 + 2/2 PASS。
- stub journeys：PASS；g37 journeys：PASS（strict-manifest opt-out 后）。
