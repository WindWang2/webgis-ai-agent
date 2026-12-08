# ADR-0326 — vendor Pi v1.8.0 升级、`pi.appendUsage()` 用量记账与构建可重复性

**Date:** 2026-12-05
**Status:** 已实现
**Branch:** `zcode/p5-pi-v180-upgrade-usage-20261204-d73b0d47`
**Baselines:** ADR-0307 · ADR-0319 · `origin/master` `d73b0d47d` · `vendor/pi` `v1.7.0` (`fb0fe8235`) → **`v1.8.0` (`867444aa6`)**

## Context

上游 v1.8.0（tag `867444aa6`，2026-12-03 发布）对宿主可见的变更面（哨兵五段流水线实测，见 `docs/PI_UPSTREAM_SENTINEL.md`「v1.7.0 → v1.8.0 正式升级记录」）：

1. **协议零漂移**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` 逐字节零 diff；`src/modes/rpc` 零变更；`engines.node >=22.19.0` 不变。
2. **新扩展 API `pi.appendUsage()`**（`49e0b0065`，#12654）：`ExtensionAPI.appendUsage(record: UsageRecord): void`，`UsageRecord = Pick<UsageEntry, "kind"|"provider"|"model"|"usage"|"note">`。vendor 写 UsageEntry 并发射既有 **`entry_appended`** 事件（rpc-mode 全量转发 RPC stdout —— 宿主唯一 per-record 通道）；无校验、无幂等、无去重。
3. **构建链风险显性化**：`packages/ai` 的 `npm run build` 首段 `generate-models --strict` 联网抓六个模型目录（models.dev / NVIDIA / OpenRouter / Vercel / Radius），裸 `fetch` 无超时无重试 —— 一次 `integrate.api.nvidia.com` 超时即整链 FAIL（哨兵 §3.3 已实证）。上游无任何跳过开关（无 env / 无 flag；`--data-only` 亦联网）。
4. **升级实证的新坑**：v1.8.0 给 `packages/durable` 新增外部依赖 `@earendil-works/pi-images@0.1.1` —— pin 变更后沿用旧 `node_modules` 安装树构建会在 `durable` 处 TS2307 失败（本波次实测）。
5. **宿主用量观测缺口**：`entry_appended` 在 `pi_event_mapper.KNOWN_UNMAPPED_EVENTS` 静默跳过；vendor cache-warmer 的 `cache_warm` 用量条目（v1.7.0 起即随事件到达）宿主不可见；`GET /chat/sessions/{id}/runtime` 无用量投影。

## Decision

### 1. WP1：升级 pin v1.7.0 → v1.8.0（矩阵 §3 六步正式执行）

- gitlink `fb0fe8235` → `867444aa6`（mode 160000 保持）；六步逐项证据落 `docs/PI_UPSTREAM_SENTINEL.md` 新节与矩阵 §3 勾选。
- **floor 决策：`PI_MIN_VENDOR_TAG` 维持 `v1.5.1` 不动**。依据：①本波次全部新增消费面（`entry_appended` usage 条目、`get_session_stats` 对账）在 v1.5.1/v1.7.0 即存在；②`appendUsage` 是唯一 v1.8.0-only 面，消费方（扩展 `usage_recorder.mjs`）按 `typeof pi.appendUsage === "function"` 能力探测降级（v1.7.0 上是普通 undefined 属性访问，不抛错），宿主侧能力快照 `EXTENSION_USAGE_API` min v1.8.0 判定 —— 即 floor 语义不受影响；③不为了上调而上调（ADR-0307 同口径）。
- **C 项记账**（v1.7.0→v1.8.0 增量，详见哨兵新节）：
  - **C33（consume）**：`pi.appendUsage()` —— 扩展侧记录管道 + 宿主用量台账（下文 WP3）；
  - **C34（compatible/记账）**：并发 prompt 入队竞态修复（#12708）—— 宿主 prompt 均为串行边界发送，无行为依赖；
  - **C35（no-consumer）**：树导航摘要修复（#12577）、自定义 session directory 保留（#12702，宿主不用自定义 session 目录）、catalog 漂移与 provider 修复（宿主 models.json 显式 pin + openai-completions 自建端点）。
- 能力快照 +1：`EXTENSION_USAGE_API`（min v1.8.0；`_CAPABILITY_MIN_VERSION` 唯一映射点），v1.8.0 下 17/17，v1.7.0 下 `unsupported`（契约测试锁定边界）。

### 2. WP2：构建可重复性（方案②：上游官方离线通道 + 仓库内缓存）

审计结论：方案①（上游跳过开关）不存在 —— `generate-models` 无 env/flag 可跳，连 `--data-only` 也要联网。但上游把「跳过联网」封装成一等公民入口：根级 **`npm run build:offline`**（与 `build` 完全同链，仅 ai 包改走 `check:model-data` + tsc），且 `packages/ai/src/providers/data/` 被**上游自身 gitignore**（预置不污染 submodule）、其 `.manifest.json` 自带每文件 sha256（`check:model-data` 强制校验，失败非零退出）。

`scripts/build-vendor-pi.sh` 实现（只动宿主脚本，不改上游一字节）：

- **缓存**：`vendor-build-cache/models/<sha256-16 of ai/src/models.generated.ts>/`（43 文件 + 宿主写 `SHA256SUMS`）。缓存键 = 聚合器摘要 —— `check:model-data` 恰以该文件校验 data/，pin 变更且 provider 集变化时旧缓存被诚实拒绝（进入 miss 分支）。
- **默认路径（缓存命中）**：sha256 校验缓存 → seed data/ → `npm run build:offline` —— model-data 段零联网（安装树过期时上文 lockfile 守卫的 `npm ci` 仍会联网——D3，属预期行为）。
- **缓存缺失**：8 秒有界探针（上游裸 fetch 无超时，探测先行防挂死）→ 可达则 `npm run build` 一次并收割缓存（sha256 落账）；不可达 → **exit 1 并打印「模型目录不可用：请联网构建一次或放置缓存」** —— 禁止静默跳过、禁止占位数据。
- **显式联网**：`--refresh-models` / `PI_VENDOR_MODEL_DATA_ONLINE=1`。
- **lockfile 过期守卫**：`package-lock.json` 比 `node_modules/.package-lock.json` 新（pin 变更的信号）→ 自动 `npm ci`（本波次 pi-images 缺包教训的结构化修复）。
- 可观测性：`.build-manifest.json` 增 `model_data_mode` / `model_data_cache_key`。
- 行为锁定：`tests/test_build_vendor_pi_script.py`（沙盒 + 桩 npm/node，7 用例：缓存命中零联网 / 缺缓存断网非零退出并打印原因 / 联网构建收割 / 坏缓存诚实失败 / 过期安装树自动 ci / 未知参数拒绝 / bash -n）。
- 已知副作用（记录）：缓存模式下模型目录冻结在缓存时刻（新模型不出现）—— 运行时 rpc-entry 不读网络目录（bundle 内联 / dist 静态 JSON），对会话行为无影响；`radius` 运行时配置为独立 lazy fetch，不受影响。

### 3. WP3：`pi.appendUsage()` 用量记账（扩展管道 + 宿主台账）

上游约定时机（types.ts:1807-1811 注释）：只记**会话自身消息不携带的用量**（扩展带外模型调用/子会话）。主对话 provider 用量 vendor 已按 assistant message 记账 —— 镜像必双计，**禁止**。宿主取回通道：`entry_appended`（`entry.type=="usage"`）事件。

- **扩展侧** `app/extensions/webgis-tools/usage_recorder.mjs`（新）：`recordUsage(pi, record)` 在用量记录点（一次带外模型调用完成后）调用 `pi.appendUsage`；`setupUsageRecorder(pi)` load 期探测一次。防御面：能力探测（旧 vendor no-op + 一行有界 stderr 诊断 `usage_recorder_unavailable`）、完整 Usage 形状校验（5 token 字段 + `cost.total` 缺一拒记 —— vendor 无校验，坏账会在 `usage-totals` 聚合处炸）、try/catch（vendor notInitialized/stale 断言会抛）、`usageKey` 幂等（重放不重复入账）。`index.mjs` 仅 import + 注册 3 行（import/register 区，不触 `registerTool` 投影区）。webgis-tools 当前无带外模型调用 —— 本波次交付的是「记录点就绪」管道（DECISIONS 记录诚实边界），活数据路径见下。
- **事件面** `pi_event_mapper`：`entry_appended` 从 `KNOWN_UNMAPPED_EVENTS` 摘出 → `_handle_entry_appended`：usage 条目 → 闭合词表 typed 事实块（纯函数 `build_usage_fact_block`）+ 有界结构化日志/诊断计数，**不入 SSE**（用量是运营事实非会话内容）；消息类高频条目静默跳过（原语义）。
- **台账** `app/services/chat/pi_usage_ledger.py`（新）：闭合状态词表 `usage_recorded`（字段齐全）/ `usage_unknown`（字段缺席记 unknown，绝不补 0）/ `usage_recorder_unavailable`（能力态）；per-session LRU（≤64）+ entry-id 幂等环（≤512）—— evidence ring 重放/断线重连不重复累计；`UsageEntry` 不携带耗时字段 —— 不编造，只记 vendor 时间戳（`recorded_at`）。
- **持久投影与单一挂点** `continuation_checkpoint.observe_usage_event`：台账入账 + `build_usage_fact_block` 事实进检查点 `usage` 块（compaction 块同款：bridge **两个** drain 循环 —— streaming/非流式 —— 共用本挂点，never-raise 刷新；review P1-1：非流式循环不经 `map_event_to_sse`，台账入账必须收口于此单缝）；刷新前比对档内 `usage.entry_id`，同 id 跳过（review P2-2：重放不漂移 sequence/fingerprint）；settle/压缩刷新向前携带；`inspect_continuation` 暴露 `usage`。
- **API 面** `GET /chat/sessions/{id}/runtime`：`continuation.last_usage` 加性字段（`SessionRuntimeResponse.continuation` 为 `Dict[str, Any]`，OpenAPI/字段契约快照零漂移，同 ADR-0319 先例）。三态诚实出口：有量 → 暴露事实块；无量 + vendor<v1.8.0 → `usage_recorder_unavailable`；无量 + 能力在 → `no_usage_observed`（能力态经 `EXTENSION_USAGE_API` 快照，进程内缓存一次探针；检查点缺席时回落进程内台账快照，绝不伪造）。
- **活数据路径**：vendor cache-warmer 的 `cache_warm` 条目自 v1.7.0 起即随 `entry_appended` 到达 —— 台账/检查点/runtime 链路本波次起即有真实流量；webgis 扩展自身用量随首个带外模型调用接入。
- 测试：`tests/unit/chat/test_pi_usage_ledger.py`（6 用例：字段齐全/缺席记 unknown/失败不写假值/幂等重放/runtime 三态/扩展能力探测 node 直驱）+ `tests/integration/test_pi_vendor_contract.py` 新增 `test_v180_extension_types_declare_append_usage`（能力探测回归）+ 能力快照边界（v1.7.0 无/v1.8.0 有）。

### 4. WP4：契约隔离修正（哨兵注 2）

`test_deployed_bundle_loads_extension_without_builder_dependencies` 改经 `_vendor_root()`（`pi_vendor_identity().vendor_dir`，即 `PI_VENDOR_DIR` override 优先、回退 `REPO_ROOT/vendor/pi`）读取部署面 `package.json` 与 `jiti` —— 哨兵隔离目录下该用例不再跨版本读主仓；未设 env 时行为不变。

## Consequences

- 升级六步全绿：构建三情形退出码正确（在线/断网缓存命中/断网缺缓存）、doctor 六域 PASS（version 1.8.0 entry_probe）、两份契约测试 23 passed、`PI_JOURNEY_E2E=1` 旅程通过、`entry_appended` 用量链路端到端有测试。
- floor/pin 解耦维持：旧 checkout 经 `PI_VENDOR_DIR` 仍可用且身份可追溯；v1.7.0 上 `last_usage` 诚实披露 `usage_recorder_unavailable`。
- 后续工作（非本波次）：webgis 扩展首个带外模型调用接入 `recordUsage`；`usage_recorder_unavailable` 的 stderr 诊断行如需 typed 投影，走 C25 同款分类器扩展（独立 PR）。
- 回退：gitlink 回 `fb0fe8235` + `build-vendor-pi.sh --reinstall` + doctor/契约复跑（floor 不动）；用量链路在 v1.7.0 上自动降级（`EXTENSION_USAGE_API` unsupported、cache_warm 条目仍入台账，扩展侧探测 no-op）。
