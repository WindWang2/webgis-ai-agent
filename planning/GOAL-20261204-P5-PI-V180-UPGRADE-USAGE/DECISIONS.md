# DECISIONS — GOAL-20261204-P5-PI-V180-UPGRADE-USAGE

> 全部决策以 Phase 0 只读审计 + 本机实测证据为据；ADR-0326 为正式决策记录，本文件是执行层台账。

## D1：floor `PI_MIN_VENDOR_TAG` 维持 `v1.5.1` 不上调

- 依据 ①：本波次全部宿主消费面里，唯一 v1.8.0-only 的是 `pi.appendUsage` API 本身 —— 消费方已按 feature 门控（扩展 `typeof pi.appendUsage === "function"` 能力探测 + 宿主 `EXTENSION_USAGE_API` min v1.8.0 能力位），floor 语义（已消费协议的最低下限）不因 pin 上移而变化；其余消费面（`entry_appended` 事件透传、`get_session_stats`、协议四文档）在 v1.5.1/v1.7.0 即存在。
- 依据 ②：协议四文档 v1.7.0→v1.8.0 逐字节零 diff（哨兵流水线复跑），wire 层无任何「v1.8.0 才有」的协议面。
- 结论：不为了上调而上调（ADR-0307 同口径）。回退到 v1.7.0/v1.6.x 时 floor 依旧满足，用量链路自动降级。

## D2：构建可重复性取方案②（官方 `build:offline` + 仓库缓存），方案①不存在

- 审计证据：上游 `catalog/generate.ts` 无 env/CLI 跳过开关（`git grep process.env` 于 catalog/ 与 scripts/ 为空）；`--data-only` 也无条件联网；裸 fetch 无超时无重试 —— 「受控 env 跳过」无处可挂。
- 但上游把「跳过联网」做成了一等入口：根级 `npm run build:offline`（与 `build` 同链，仅 ai 包以 `check:model-data` 替代联网生成，sha256 校验失败非零退出）；`packages/ai/src/providers/data/` 上游自身 gitignore（预置零污染）；`.manifest.json` 自带逐文件 sha256。
- 实现：缓存键 = `ai/src/models.generated.ts` 的 sha256-16（恰为 `check:model-data` 的校验期望源 —— pin 变更 provider 集变化 → 旧缓存诚实作废走 miss）；联网路径前 8s 有界探针（防上游裸 fetch 挂死）；断网缺缓存 exit 1 并打印「模型目录不可用：请联网构建一次或放置缓存」。
- 副作用（接受并记录）：缓存模式下模型目录冻结在缓存时刻；运行时 rpc-entry 不读网络目录（bundle 内联/dist 静态 JSON），无会话行为影响。

## D3：lockfile 过期守卫（计划外新增，升级实证驱动）

- 首次 v1.8.0 构建在 `packages/durable` TS2307 失败：v1.8.0 新增外部依赖 `@earendil-works/pi-images@0.1.1`，而 worktree `node_modules` 仍是 v1.7.0 lockfile 的安装树（脚本原语义「node_modules 存在即跳过安装」在 pin 变更后成为过期陷阱，且报错形态完全不指向根因）。
- 处置：`package-lock.json` mtime > `node_modules/.package-lock.json` mtime（npm 安装标记）→ 自动 `npm ci`；行为测试锁定（含第二遍不重复安装）。这是 WP2「构建可重复性」的组成部分。

## D4：usage_recorder.mjs 的诚实范围（记录点就绪管道，非伪造调用点）

- Phase 0 审计结论：`after_provider_response` 事件只有 `{status, headers}`，**不携带用量**；webgis-tools 当前**没有**不经 agent loop 的模型调用 —— 不存在现成的「合法记录点」。
- 因此：本波次交付 `recordUsage()`/`setupUsageRecorder()` 管道（能力探测/形状校验/幂等/永不抛错），供首个带外模型调用接入；**活数据路径** = vendor cache-warmer 的 `cache_warm` 条目（v1.7.0 起即随 `entry_appended` 到达）经宿主台账/检查点/runtime 全链入账 —— 管道非死代码。
- 明确不做：在 `after_provider_response`/`message_end` 镜像主对话用量（双计，audit Q5 实证）；伪造「耗时」字段（UsageEntry 无该字段）。

## D5：用量事件消费缝的位置（review P1-1 修订）

- **单一宿主挂点**：`continuation_checkpoint.observe_usage_event`（台账入账 + 检查点刷新），由 bridge **两个** drain 循环（streaming / 非流式）共同调用。初版把台账入账放在 mapper 观测面并断言「drain 循环对每事件必经 `map_event_to_sse`」—— 独立 review 实证该断言对**非流式 drain 为假**（非流式循环不调 mapper），已收口为单缝（bridge 两处挂点 → 同一 `observe_usage_event`）；mapper 的 `_handle_entry_appended` 保留 SSE 抑制 + 有界日志/诊断计数（仅 streaming 循环到达，纯观测）。
- 幂等双层：台账按 entry id（进程环 ≤512）；检查点刷新前比对当前档 `usage.entry_id`，同 id 跳过（review P2-2：evidence ring 重放不漂移 sequence/checkpoint_id/fingerprint）。
- `continuation.last_usage` 在检查点缺席/受阻时回落进程内台账快照 —— 出口共五种（事实块 / `usage_recorder_unavailable` / `no_usage_observed` / 检查点位置态 / `ledger_unavailable` 兜底），两级权威都缺席才给闭词表 reason，绝不伪造空用量。

## D6：`continuation.last_usage` 不触发 OpenAPI/契约快照重生成

- `SessionRuntimeResponse.continuation` 为 `Dict[str, Any]`（extra=allow），ADR-0319 先例原文：「无需修改 OpenAPI 契约与快照」。字段契约闸（`test_field_contract.py`）只看顶层字段 + 一层 $ref，加性 dict 键零漂移 —— `API_CONTRACT_FIELDS_UPDATE=1` 复跑验证无 diff，不触碰 #2354 占用的 `tests/quality/snapshots/*`、`docs/api-docs.md`、`endpoint-scope-matrix.csv`。

## D7：能力快照 +1（`EXTENSION_USAGE_API` min v1.8.0）

- 遵循 C20 纪律「feature→min-version 唯一映射点，消费方查 `caps.has()` 禁止散落版本比较」：runtime 的能力态判定不走版本字符串比较，走快照位。
- v1.7.0 边界：`unsupported_names()` 增 `extension_usage_api`（契约测试同步）。

## D8：契约测试 +1 的放置

- `test_v180_extension_types_declare_append_usage` 放 `tests/integration/test_pi_vendor_contract.py`（goal 指定），静态断言 v1.8.0 `extensions/types.ts` 含 `appendUsage(record: UsageRecord): void` 与 `export type UsageRecord`；经 `_vendor_root()`（WP4 同款 `PI_VENDOR_DIR` 口径）解析。
