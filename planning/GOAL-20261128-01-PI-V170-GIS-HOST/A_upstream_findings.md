# A（上游协议/供应链正确性）调查结论 — pi v1.6.1(ef4a1cfcc) → v1.7.0(fb0fe8235)

调查方式：全部基于 `git -C vendor/pi diff ef4a1cfcc fb0fe8235` / `git show fb0fe8235:<path>` 真实代码阅读；所有 file:line 均为 v1.7.0 侧。协议四文档（json/rpc/rpc-extension-ui/rpc-commands.md）已由前置核实逐字节一致，本文与之交叉验证。

---

## 1. models.json 诊断修复（#12523）

**结论**：`createAgentSessionServices()` 在 `modelRuntime.refresh()` 之后读取 `modelRuntime.getError()`，把无效 models.json 作为 `{ type: "warning", message: "models.json error: <原因>" }` 追加进返回的 `diagnostics` 数组。RPC 模式下宿主通过 **stderr 诊断行**（非 stdout 事件、非 SDK-only）可见：启动时 main.ts 统一写一次，后续 session 重绑时 rpc-mode 再写一次。格式为 `Warning: models.json error: ...`。contextWindow 类型错误仍被 models.json 解析层 schema 校验拦截（该校验逻辑 v1.6.1→v1.7.0 无变化）。

**完整调用链（产生 → 转发）**：
1. 解析：`packages/coding-agent/src/core/model-config.ts:169-202` — `ModelConfig.load()`：读文件/JSON.parse/`validateModelsConfig.Check()`，任一失败把错误字符串存入 `this.error`（providers 置空）；`getError()` 在 :217-219 返回。
2. 汇聚：`packages/coding-agent/src/core/model-runtime.ts:512-520` — `getError()` 把 config 错误 + 各 provider composition 错误 + availability 刷新错误以 `\n\n` 连接。
3. 进 diagnostics：`packages/coding-agent/src/core/agent-session-services.ts:194-200`（本次新增）— refresh 后 push warning。
4. 进 runtime：`packages/coding-agent/src/core/agent-session-runtime.ts:202`（`this._diagnostics = result.diagnostics`）；`:127-132` `takeUnreportedDiagnostics()` 按 `type\0message` 去重只报一次。
5. RPC 转发（两处，均 stderr）：
   - 启动：`packages/coding-agent/src/main.ts:967-971`（startupDiagnostics = dedupe(设置诊断 + runtime.takeUnreportedDiagnostics())）→ `main.ts:1010-1012`：`appMode !== "interactive"`（含 rpc/print）时 `writeDiagnosticsToStderr(startupDiagnostics)`。
   - 重绑（new/switch/fork 后）：`packages/coding-agent/src/modes/rpc/rpc-mode.ts:318-322` — `setRebindSession` 回调内 `writeDiagnosticsToStderr(runtimeHost.takeUnreportedDiagnostics())`，源码注释明确 "stderr, never stdout: stdout carries the RPC protocol"。该文件 v1.6.1→v1.7.0 无 diff，通道本身是旧有的，新增的只是这条 warning。
6. 输出格式：`packages/coding-agent/src/modes/diagnostics-stderr.ts:6-11` — warning 前缀 `Warning: `（黄色），逐行 `console.error`。

**warning 对象精确形状**：`AgentSessionRuntimeDiagnostic { type: "info"|"warning"|"error"; message: string }`（agent-session-services.ts:27-31）。消息格式：`` `models.json error: ${modelsJsonError}` ``；schema 失败时 `modelsJsonError` 形如 `Invalid models.json schema:\n  - <路径>: <msg>\n\nFile: <绝对路径>`（model-config.ts:193-199）。warning 不会让进程退出；只有 `type:"error"` 才在 main.ts:1013-1019 `process.exit(1)`——所以宿主 spawn 不会因坏 models.json 死掉，但会在 stderr 看到 `Warning: models.json error: ...`（可能多行，因 getError 用 `\n\n` 连接多来源）。

**contextWindow 校验**：`model-config.ts:60-61`（provider.models 条目）与 `:80-81`（model override）均为 `Type.Number({ exclusiveMinimum: 0, ... })`，字符串 `"32000"` 会在 :193 schema 校验失败 → 走上面的 warning 链。model-config.ts 不在 v1.6.1→v1.7.0 的 diff 文件列表中，即校验行为与 v1.6.1 相同——变化的只是"错误被报出来"而非"错误被检出"。

**证据摘录**（agent-session-services.ts:194-200）：
```ts
await modelRuntime.refresh({ allowNetwork: false });
// A warning, like invalid settings: the runtime keeps working without the file's models, and an error would
// make the CLI exit.
const modelsJsonError = modelRuntime.getError();
if (modelsJsonError) {
    diagnostics.push({ type: "warning", message: `models.json error: ${modelsJsonError}` });
}
```

---

## 2. `--agent-dir <dir>`

**结论**：新文件 `packages/coding-agent/src/cli/agent-dir-arg.ts`（44 行）。`main()` 入口第一件事就剥离该 flag 并**直接改写 `process.env[PI_CODING_AGENT_DIR]`**，因此优先级为 flag > env（env 仍可独立使用）；因发生在 mode 分发之前，`--mode rpc` 下同样生效。路径只做 `expandTildePath` + `resolve()`（绝对化），无存在性校验。

**实现与优先级**：
- `agent-dir-arg.ts:19-23`：`applyAgentDirArg()` 把最后一个 `--agent-dir` 的值 `resolve(expandTildePath(dir))` 写入 `process.env[ENV_AGENT_DIR]`（重复给 flag 时最后一个赢；`--` 之后的参数视为消息不解析；缺值返回 `{kind:"error"}` → main.ts:610-614 报错退出 1）。
- `main.ts:608-615`：`applyAgentDirArg(cliArgs)` 是 `main()` 的第一条业务逻辑，注释说明必须在任何模块读 agent dir、任何子命令识别之前。
- `packages/coding-agent/src/config.ts:637-643`：`getAgentDir()` 读 `PI_CODING_AGENT_DIR`（env 存在→`expandTildePath`），否则 `~/.pi/agent`；flag 生效的原理就是改写了 env。新增 `usesDefaultAgentDir()`（config.ts:645-648，`pathsEqual` 比较）。
- 帮助文本 `args.ts:364`：`--agent-dir <dir>  Config directory for settings, auth, and resources (overrides PI_CODING_AGENT_DIR)`。

**RPC 模式**：生效。链路：`applyAgentDirArg`（main.ts:610，先于一切）→ `parseArgs`（收到的 args 已剥离该 flag，不会当 unknown flag）→ mode 分发 → `main.ts:650 const agentDir = getAgentDir()`（读到 flag 值）→ `runRpcMode(runtime)`（main.ts:1044）→ `createAgentSessionServices()`（agent-session-services.ts:141-142：`options.agentDir ? resolvePath(options.agentDir) : getAgentDir()`）。宿主现有 `PI_CODING_AGENT_DIR` env 注入方式不受影响，继续可用。

**校验/规范化**：仅 tilde 展开 + `path.resolve`；不检查目录存在、不创建目录（目录由 settings/session 写入时按需创建）。注意 config.ts:628-634 的新注释：任何模块不得在模块加载期缓存 `getAgentDir()` 结果，否则 flag 失效——宿主若 fork/内嵌 SDK 需同样注意。

---

## 3. OSC 7577 program resume

**结论**：reporter **只在 interactive 模式激活**；token 的读取与移除发生在**所有模式**（含 rpc）；对 RPC headless 的唯一行为影响是 pi 把自身 env 中的 `OSC7577_TOKEN` 删除（pi 启动的子进程不再继承该 token），不写任何 OSC 序列、不影响 RPC 协议。

- 激活模式：`ProgramResumeReporter` 仅在 `packages/coding-agent/src/modes/interactive/interactive-mode.ts:733-736` 构造（需 `options.programResumeToken`，由 main.ts:1059 传入且只有 InteractiveMode 收到）。grep 全树：`modes/rpc`、`print-mode` 无任何引用。report 时机：interactive-mode.ts:1142/2303（会话变化）、:3630（首条消息后 reportIfNone）、:4735（resume 后 reportAgain）、:4588（退出 clear）。
- token 读取/清除：`packages/tui/src/program-resume.ts:28`（env 名 `OSC7577_TOKEN`）、`:35-39` `takeProgramResumeToken()` 读取后 `delete env[OSC7577_TOKEN]`；`main.ts:616-619` 在每个模式、启动任何子进程之前调用，注释："shells, editors and extension processes it starts must not replace it or register commands that later run with the user's rights (OSC 7577)"。
- 上报内容：resume 命令由 `getProgramResumeCommand(sessionManager, resumeFlags)`（interactive-mode.ts:736、:384）拼出；`resumeFlags` 是 args.ts:81-115 的 `RESUME_FLAGS` 集合（--tools/-e/--skill/--system-prompt 等限制与资源 flag）按原样回放——防终端以更多权限恢复会话。
- RPC headless：无 OSC 输出（stdout 是 JSON 协议，代码也从未在 rpc 路径引用）；宿主 spawn pi 时宿主自身 env 不受影响（子进程 env 是副本）。

---

## 4. telemetry 移除

**结论**：彻底移除，无残留读取路径。v1.7.0 全树 grep `PI_TELEMETRY` / `isInstallTelemetryEnabled` / `enableInstallTelemetry` 仅命中 `apps/p2/docs/p2-tui-port.md`（文档）与 CHANGELOG。

删除的代码/设置/env（v1.6.1 侧原位置）：
- **整个文件删除**：`packages/coding-agent/src/core/telemetry.ts`（`isInstallTelemetryEnabled()`，读 `process.env.PI_TELEMETRY`）。
- `packages/coding-agent/src/core/settings-defaults.ts`：删 `enableInstallTelemetry: true`。
- `packages/coding-agent/src/core/settings-schema.ts`：删 `enableInstallTelemetry` schema 项。
- `packages/coding-agent/src/core/settings-manager.ts`：删 `getEnableInstallTelemetry()/setEnableInstallTelemetry()`。
- `packages/coding-agent/src/core/client-identity.ts`：`getClientIdentity()` 去掉 SettingsManager 参数，`attribution` 从"telemetry 开启才带 PI_ATTRIBUTION"改为**恒带**（:12）。
- `packages/coding-agent/src/cli/args.ts` 帮助与 `docs/environment-variables.md`：删 `PI_TELEMETRY` 行；interactive 设置 UI 的 "Install telemetry" 项删除。

**行为注意**：向 provider 的 pi attribution header 现在无条件发送（v1.6.1 在 telemetry 关闭时为 null）。CHANGELOG 将其列为 Breaking Change（`/api/report-install` 上报亦移除）。

---

## 5. codemode `models.generateImages()`

**结论**：暴露面是 **codemode 沙箱全局**（QuickJS 注入的 `spread:true` 全局函数），不是注册到 LLM 工具注册表的工具；v1.7.0 不新增任何注册工具，宿主 dump 工具面不变。v1.6.1 已有 `models.generateImages`，v1.7.0 新增第三参 `{aspectRatio?, size?}` 的严格校验与透传，以及新的 `pi-image` 图像 API（Radius 网关 catalog 现含 images/classifiers）。

- 暴露面：`packages/coding-agent/src/extensions/codemode/execute.ts:776-894` `createModelGlobals()` 返回 `{ name, spread: true, execute }` 列表注入沙箱；`:623` 每次脚本执行时构造。模型按 `provider/id` 从 modelRegistry 解析（`models.getModelOfType("image", ...)`，execute.ts:801-807），注释明确脚本传入 baseUrl/headers 拿不到凭据。codemode 扩展本身只注册一个 LLM 工具（tool.ts:425 `CODEMODE_TOOL_NAME`）。
- 第三参校验：`execute.ts:259-289` `checkImagesOptions()`——只允许键 `aspectRatio`/`size`（unknown key throw，防 apiKey 等混入）、必须非空字符串、trim；类型定义 `packages/ai/src/types.ts:380-384`（`ImagesOptions.aspectRatio/size`）。
- 配置/密钥：Radius 走 `RADIUS_API_KEY`（`packages/ai/src/env-api-keys.ts:101`）、OpenRouter 走 `OPENROUTER_API_KEY`（:102），均兼 auth.json；Radius 网关 config 新增 `images`/`decision` 字段（`packages/ai/src/providers/radius-config.ts:26-33`），catalog `packages/ai/catalog/providers/radius.ts:6-8` 暴露 `images`/`classifiers` 源。新图像 API `pi-image`（`packages/ai/src/api/pi-image.ts` 新文件，`POST <baseUrl>/image`；`types.ts:80` KnownImageApi 加入 "pi-image"）。
- 附带修复：`packages/ai/src/api/openrouter-images.ts` — 失败响应不再误报成功（`choices?.[0]` 为空→`stopReason:"error"` + `formatOpenRouterError`）。
- 工具注册表：`packages/coding-agent/src/extensions/` 的 diff 仅 execute.ts（沙箱内部）与 llama/ui.ts（4 行 UI），无 registerTool 调用新增 → **工具面 dump 不变**。

---

## 6. Copilot prompt cache 与 usage 结构

**结论**：usage 结构**没有新增 cache read/write 字段**（`cacheRead`/`cacheWrite`/`cacheWrite1h` v1.6.1 已有）。唯一新 usage 字段是 `imageOutput`。Copilot 的"prompt cache"改动是**模型级 metadata**（`model.promptCache = { short: 300, long: 3600 }`），供 cache-warming 调度用，不进 usage 上报。

- `packages/ai/src/types.ts:490-496`：`Usage.imageOutput?: number`（新增，图像输出 token，`output` 的子集）。
- `packages/coding-agent/src/core/usage-totals.ts:43-45`：`combineUsage` 合并 imageOutput。
- `packages/ai/catalog/providers/github-copilot.ts:168`：`messagesModel.promptCache = { short: 300, long: 3600 }`（anthropic-messages 经 Copilot 的模型，实测 TTL 依据 #12316）；`Model.promptCache` 字段本身 v1.6.1 已存在（v1.6.1 types.ts:889），消费方 `packages/ai/src/cache-warming.ts:60`（未改）。
- RPC 可见性：`get_session_stats`（rpc-mode.ts:611-614）返回 `tokens{input,output,cacheRead,cacheWrite,total}` + `cost`（agent-session.ts:4402-4410），**不含 imageOutput，不含 promptCache**；`imageOutput` 只出现在 assistant 消息的 `usage` 里随 message 事件流出 RPC（agent-session.ts 未改，assistant message usage 原样序列化）；promptCache 是模型元数据，不出现在 usage 事件中。cacheRead/cacheWrite 在 get_session_stats 中可见（旧有行为）。

---

## 7. 模型目录变更

**结论**：默认模型变更集中在 `packages/coding-agent/src/core/model-resolver.ts` 的 `defaultModelPerProvider` 与 catalog provider 文件；catalog 对宿主是 **fallback 而非强约束**——引用已退役 id 不会硬失败，而是生成"以新默认模型为底、改写 id"的自定义模型 + warning。

- `model-resolver.ts:21`：`"ant-ling": "Ring-2.6-1T"` → `"Ling-3.1-flash"`；`:52-53`：`cloudflare-workers-ai` → `@cf/zai-org/glm-5.3`、`cloudflare-ai-gateway` → `workers-ai/@cf/zai-org/glm-5.3`。
- `packages/ai/catalog/providers/qwen-token-plan-individual.ts:22`：`qwen4-max-preview` → `qwen4-max`。
- `packages/ai/catalog/providers/ant-ling.ts`：硬编码模型列表改为 `modelsDevModels(ctx, "bailing", ...)`（models.dev 拉取，`skipDeprecated: true`），compat `thinkingFormat: "ant-ling"` → `"deepseek"`。
- thinkingFormat 别名：`packages/ai/src/providers/compat-schema.ts:270` 仍接受字面量 `"ant-ling"`；`packages/ai/src/api/openai-completions.ts:1663-1665` 把 `"ant-ling"` 归一化为 `"deepseek"`（commit 1e7bc7213 专门"preserve the deprecated Ant Ling thinking format"）；`packages/coding-agent/schemas/models.schema.json` 枚举新增 `const "ant-ling"`。→ **宿主 models.json 写 `thinkingFormat: "ant-ling"` 继续有效**。
- fallback 机制：`model-resolver.ts:301-313` `buildFallbackModel()`——provider 下找不到请求 id 时，取 `defaultModelPerProvider[provider]`（找不到则第一个模型）作 base，仅改写 `id/name`；`:514/:519` 返回时带 warning `Model "<id>" not found for provider "<p>". Using custom model id.`；`:589-596` 无显式模型时按默认表挑可用模型。→ 宿主若引用 `ant-ling/Ring-2.6-1T` 且 catalog 已无该 id，会得到 baseUrl/cost 来自 Ling-3.1-flash 的"改名模型"，**不报错但元数据漂移**。uncertain：ant-ling 目录改从 models.dev 动态拉取且 skipDeprecated，`Ring-2.6-1T` 是否仍在目录中取决于 models.dev 快照，未验证（需运行时 catalog）。
- models.json 自定义 provider 自足（自带 api/baseUrl/models），不依赖 catalog；引用旧默认模型只在"引用内置 provider 但未列模型清单"的用法下受影响。

---

## 8. Bedrock #12462 与 Copilot openai-completions #12418

**Bedrock（Kimi K3.1/GLM 5.3 thinking 失效）**：
- `packages/ai/catalog/providers/amazon-bedrock.ts:12` `FLAT_REASONING_EFFORT_FAMILIES = ["moonshotai.kimi-k3", "zai.glm-5.3"]` → 这两族获得由 effort 生成的 `thinkingLevelMap`（:38-40）；`:16` `NO_REASONING_REPLAY_FAMILIES = ["moonshotai.kimi-k3"]` → compat `supportsReasoningReplay: false`（:43-45）。
- `packages/ai/src/api/bedrock-converse-stream.ts:1092`：`supportsReasoningReplay === false` 时跳过 thinking 块回放（Kimi K3/K3.1 收到历史 reasoning 会 InternalServerException）；`:1325-1345` `buildAdditionalModelRequestFields()` 非 Claude/非 GPT 族改发**平铺** `reasoning_effort`（经 thinkingLevelMap 映射，off 也发送——不发会导致 K3.1 全力思考）。
- **对走 openai-completions compat 的自建 provider：无影响**（全部改动在 bedrock-converse-stream 路径与 bedrock catalog）。

**Copilot openai-completions reasoning（#12418）**：
- 新文件 `packages/ai/src/api/openai-completions-reasoning.ts`（186 行）：thinkingSignature 三种编码 `{kind:"field"|"details"|"opaque"}` 的编解码，向后兼容旧 session。
- `packages/ai/src/api/openai-completions.ts`：流式捕获 `delta.reasoning_opaque`（:538-541）存为 opaque 签名（:251-255），下轮请求回放 `assistantMsg.reasoning_opaque`（:1299）——此前 Copilot 的 openai-completions 模型跨轮丢失 reasoning 状态。
- **对自建 openai-completions provider 的普适影响**（良性、需知晓）：
  1. reasoning 字段优先序从 `["reasoning","reasoning_content","reasoning_text"]` 改为 `["reasoning_content","reasoning","reasoning_text"]`（openai-completions-reasoning.ts:6）；
  2. v1.6.1 的 `thinkingFormat === "ant-ling"` 发送 `reasoning.effort` 分支被删（openai-completions.ts v1.6.1 对应段），由归一化后的 `"deepseek"` 格式覆盖——models.json 里写 `"ant-ling"` 语义不变；
  3. 回放编解码重构，旧签名格式继续可解码。

---

## 9. RPC/会话生命周期

**结论**：零行为变化。`git diff --stat ef4a1cfcc fb0fe8235 -- packages/coding-agent/src/modes/rpc/ .../core/agent-session-runtime.ts .../core/agent-session.ts .../core/session-manager.ts` 输出为**空**（逐字节不变）。agent_settled / abort / new_session / switch_session / fork / clear_queue / prompt disposition（含 preflightResult）语义与 v1.6.1 完全一致，与四份协议文档逐字节一致相互印证。

- Windows Ctrl+Break 修复：`packages/coding-agent/src/modes/interactive/interactive-mode.ts:4663-4670` — `registerSignalHandlers()` 在 `win32` 时向信号集追加 `"SIGBREAK"`（否则 console Ctrl+Break 不经 JavaScript 直接杀进程，留下 alternate screen/#12133）；回归测试 `packages/coding-agent/test/suite/regressions/12133-sigbreak-shutdown.test.ts`（新）。
- 对 Linux SIGTERM 无连带变化：rpc-mode.ts:377 信号集仍为 `["SIGTERM", "SIGHUP"]`（文件未改），interactive 的 SIGTERM/SIGHUP 处理逻辑亦未改，仅追加 win32 分支。
- 顺带的行为变化（不在 RPC 协议层）：`packages/coding-agent/src/core/compaction/compaction.ts:335-338` — `bashExecution` 带 `excludeFromContext`（`!!` 命令）时 token 估算记 0（#12513，影响 compaction 触发时机，不影响 RPC 消息形状）。

---

## 10. extension API 面

**结论**：与 v1.6.1 **逐字节一致**。`git diff --name-only ef4a1cfcc fb0fe8235 -- packages/coding-agent/src/core/extensions/ packages/agent` 仅返回 `packages/agent/{CHANGELOG.md,package.json}`（版本号 1.6.1→1.7.0）。宿主扩展（经 `--extension` 加载）面向的 API 无任何签名/语义变化。

逐项（行号为 v1.7.0，文件未改）：
- `registerTool`：`core/extensions/types.ts:1725-1729`，签名 `registerTool<TParams extends TSchema, TDetails, TState>(tool: ToolDefinition<...>): void` 不变；`ToolDefinition`（:604 起）的 `exposure`/`namespace`/`reachesTools`/`annotations`/`constrainedSampling`/`outputSchema`/`renderShell`/`prepareArguments` 字段全部不变。
- `pi.events`：types.ts:1974 `events: EventBus` 不变。
- `ctx.modelRegistry`：types.ts:363 不变（`classify` 所属 `ModelRegistry` 类型未改）。
- `session_start` 语义：core/extensions 全目录零 diff，语义不变。
- `src/extensions/`（内置扩展实现）diff 仅两文件：codemode/execute.ts（见 Q5，沙箱内部）、llama/ui.ts（4 行，/llama 下载选中项修复 #12465）。

---

## 11. pi-schema 参数校验与 strict 谓词

**结论**：完全一致。`packages/schema/src` 零 diff（仅 CHANGELOG.md 与 package.json 版本 bump）。strict 谓词（constrained-sampling 相关）无任何变化。同理 `packages/agent`（pi-agent-core）、`packages/codemode`、`packages/mcp`、`packages/telemetry` 的 src 也零 diff，仅版本号变更（依赖互锁 1.6.1→1.7.0，如 `packages/agent/package.json` 的 `pi-ai`/`pi-schema` 从 1.6.1 → 1.7.0）。参数校验唯一相关的 schema 变化在 coding-agent 侧：`schemas/models.schema.json`（cost.imageOutput + thinkingFormat "ant-ling" 别名，见 Q7）——models.json 校验语义为纯增项，向后兼容。

---

## 12. 「新增 feature 可写入宿主能力快照」判定

当前快照 14 项（至 v1.6.1）。v1.7.0 候选逐项判定：

| 候选 | 判定 | 上游实现位置（纳入依据） |
|---|---|---|
| models-json-diagnostics | **可纳入**（宿主可达：stderr 诊断行） | `agent-session-services.ts:194-200`（产生）；`main.ts:1010-1012` + `rpc-mode.ts:318-322` + `diagnostics-stderr.ts:6-11`（RPC 通道 `Warning: models.json error: ...`） |
| --agent-dir flag | **可纳入**（宿主可达；但宿主现有 env 方式不受影响，属可选消费） | `cli/agent-dir-arg.ts:19-23`；`main.ts:608-615`；`config.ts:637-648`；rpc 生效链 `main.ts:650→1044` |
| program-resume (OSC 7577) | **不可纳入** rpc 宿主快照：reporter 仅 interactive（`interactive-mode.ts:733-736`），rpc 零引用；唯一 rpc 侧事实 = pi 删除自身 env 的 `OSC7577_TOKEN`（`tui/src/program-resume.ts:35-39` + `main.ts:616-619`），属 terminal-interactive 能力 | 同左 |
| telemetry 移除 | **可纳入**（breaking：若快照记录了 telemetry/PI_TELEMETRY 能力需标 removed） | `core/telemetry.ts` 删除；settings-manager.ts/settings-schema.ts/settings-defaults.ts 删项；client-identity.ts:12 attribution 恒发 |
| usage.imageOutput | **可纳入**（弱：仅 message 事件 usage 出现，get_session_stats 无） | `ai/src/types.ts:490-496`；`usage-totals.ts:43-45` |
| pi-image API / codemode 图像 options | **暂不纳入**：工具注册表面不变，宿主不经 codemode 不受影响 | `ai/src/api/pi-image.ts`；codemode/execute.ts:259-289 |
| RPC 生命周期 | 无新项：modes/rpc、agent-session-runtime、agent-session、session-manager 逐字节不变 | `git diff --stat` 为空（Q9） |

---

## 矩阵新 C 项建议（C25+）

- **C25 models-json-diagnostics（consume）**：v1.7.0 起 RPC 模式在启动与会话重绑时向 stderr 写 `Warning: models.json error: ...`（多行可能，`\n\n` 连接）。宿主应捕获 stderr 该前缀行并归入健康诊断；不得将其误当协议错误。依据：agent-session-services.ts:194-200、rpc-mode.ts:318-322、diagnostics-stderr.ts:6-11。
- **C26 agent-dir flag（consume，可选）**：`--agent-dir <dir>` 优先级高于 `PI_CODING_AGENT_DIR` env；宿主现有 env 注入继续有效。若宿主未来在命令行透传该 flag，注意其值会被 resolve 为绝对路径且无存在性校验。依据：agent-dir-arg.ts:19-23、config.ts:637-648。
- **C27 program-resume OSC 7577（defer / 不纳入宿主快照）**：terminal-interactive 专属；rpc headless 无可达面。唯一需记录的事实：pi 进程会删除自身 env 中的 `OSC7577_TOKEN`。依据：interactive-mode.ts:733、program-resume.ts:35-39、main.ts:616-619。
- **C28 telemetry-removal（consume，breaking 记账）**：`PI_TELEMETRY`、`enableInstallTelemetry` 设置、`isInstallTelemetryEnabled` 均消失；pi 对 provider 的 attribution header 由条件发送改为恒发送。若快照含 telemetry 项 → 标 removed@v1.7.0。依据：core/telemetry.ts（删）、client-identity.ts:12。
- **C29 catalog-drift（consume）**：ant-ling 默认 Ring-2.6-1T→Ling-3.1-flash、cloudflare 两 provider 默认→`@cf/zai-org/glm-5.3`、qwen4-max-preview→qwen4-max、ant-ling 目录改 models.dev 动态源。缓解：宿主 models.json 对所用模型**显式 pin provider/id 与元数据**，不依赖 defaultModelPerProvider；`thinkingFormat:"ant-ling"` 仍合法（归一化 deepseek）。依据：model-resolver.ts:21,52-53、qwen-token-plan-individual.ts:22、ant-ling.ts、compat-schema.ts:270、openai-completions.ts:1663-1665。
- **C30 usage-imageOutput（defer/observe）**：`Usage.imageOutput` 新可选字段随 assistant 消息 usage 出现在 RPC message 事件中；`get_session_stats` 形状不变。宿主 JSON 解析向后兼容，无需动作；仅当做成本核算时可读取。依据：types.ts:490-496、agent-session.ts:4402-4410。
- **C31 protocol-freeze 确认（record）**：四份 RPC 协议文档 + modes/rpc + agent-session-runtime + agent-session + session-manager + core/extensions + packages/schema + packages/agent src 逐字节不变——宿主 RPC 客户端与扩展加载器**无需任何协议适配**即可安全换 pin v1.7.0。依据：`git diff --stat` 为空（Q9/Q10/Q11）。

## 残留 uncertainty 清单

1. ant-ling 现为 models.dev 动态目录（skipDeprecated:true），`Ring-2.6-1T` 是否仍可解析取决于运行时 models.dev 快照（Q7）。
2. models.json 对**内置** provider 的 model 覆盖合并细节（registerProvider 合并语义 model-runtime.ts:970-990）只读到注册层，未逐分支验证"已知 provider + models.json 自带 models 数组"时 catalog 是否完全不参与——宿主若只自定义整个 provider（含 baseUrl/models），则确定不依赖 catalog。
3. Radius images 模型的实际可用清单来自网关运行时下发（radius-config sanitize 后），静态代码无法确认具体模型 id。
