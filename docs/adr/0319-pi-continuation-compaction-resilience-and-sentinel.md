# 0319. Pi 续作跨进程韧性、Compaction Typed 事实消费与上游版本哨兵

**Date:** 2026-12-03
**Status:** 已实现
**Branch:** `zcode/p6-pi-resilience-sentinel-20261203-bf00e4a1`
**Baselines:** ADR-0288 W09 · ADR-0307 · ADR-0308 · `origin/master` `bf00e4a10` · `vendor/pi` `v1.7.0` (`fb0fe8235`)

## Context

ADR-0308 建立了 `gis.continuation_checkpoint.v1` 续作检查点、`revalidate_continuation` 五态词汇、`/chat/sessions/{id}/runtime` 的 `continuation` 投影及前端 `ContinuationPanel` 四态 UI。但在代码基线（`bf00e4a10`）上仍存在四处可验证性缺口与边界风险：

1. **跨进程重放未在真实双解释器上验证且 L1 / Redis `exists` 存在两处隐患**：
   - 检查点单元测试仅在同一进程内存 fake store 中运行；真实跨 worker 场景下，进程 B 若持有热 `session_data_manager` 本地 L1 缓存，`revalidate_continuation` 会继续命中旧缓存；
   - `_revalidate_ref_full` 调用了不存在的 `session_data_manager.has(...)`（`SessionStoreProtocol` 定义的是 `ref_exists`），且异常吞吐在缺少显式探活时可能把依赖不可用误归为 `stale` 而非 `unknown`。
2. **Compaction `result` 结构化字段尚未进入闭合词表 typed 事实块**：
   - `pi_event_mapper` 仅映射两条中文 SSE 提示，未把 `compaction_end.result` 的 `tokensBefore` / `estimatedTokensAfter` / `firstKeptEntryId` 以闭合词表约束下沉到 SSE 载荷、续作检查点 `compaction` 块与 `/runtime` 的 `continuation` 块；缺字段时易在下游产生隐式 `None` 或误解析。同时必须严守 ADR-0288 W09（vendor `summary` 不进事实块）与 ADR-0308（不改动 `_drain_stale_events`、不开启 turn 外 `compact` 接缝）。
3. **`ContinuationPanel` 前端单测覆盖不完整**：
   - `frontend/components/chat/continuation-panel.test.tsx` 缺少四态完整分支（含 `unrecoverable`、`>5` 动作截断、`title` 技术 ID 展示）、用户点击重新验证后的状态刷新与失败保留，以及「缺席 / store 不可用 / 请求失败」三种诚实降级隐藏行为。
4. **缺少可复用的上游版本哨兵脚本**：
   - 矩阵 `docs/PI_UPSTREAM_COMPAT_MATRIX.md` 定义了 §3 升级评估六步与 §4.6 协议四文档逐字节比对口径，但缺少一条命令完成「协议四文档 diff → 隔离目录构建与 `pi_doctor` → 两份契约测试 → 四栏裁决草稿」的自动化哨兵脚本。

## Decision

### 1. WP1：续作检查点跨进程重放与 L1 / 存在性修复

- 在 [`app/services/chat/continuation_checkpoint.py`](file:///home/kevin/projects/webgis/wt-p6/app/services/chat/continuation_checkpoint.py) 中：
  - 新增 `_invalidate_session_l1(session_id)`，在 `build_continuation_checkpoint` 与 `revalidate_continuation` 读取前主动刷新该会话本地 L1 缓存，确保进程 A 推进 MapSpec revision 或写入检查点后，进程 B 不会因热 L1 缓存误判为 `unchanged`；
  - 修复 `_revalidate_ref_full`：优先调用既有 `has`（若适配器提供），否则回退到协议方法 `ref_exists(session_id, ref)`；若返回 `False` 且后端存在 `_ensure_connected`（Redis 客户端），进一步通过 `_ensure_connected().ping()` 区分真缺失（`stale`）与后端不可达（`unknown`），避免触发 `info("cluster")` 在非集群 Redis / `fakeredis` 上抛错。
- 新增跨进程集成测试 [`tests/integration/test_continuation_cross_process.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_continuation_cross_process.py)：使用 `subprocess` 启动两个常驻独立 `sys.executable` 解释器，共享同一 Redis（优先真实可达 Redis，否则 `fakeredis.TcpFakeServer`，两者皆不可用则显式 `pytest.skip`）与 `MAPSPEC_STORAGE_DIR`，验证：
  - 进程 A 写入 `gis.continuation_checkpoint.v1` 后，进程 B `revalidate_continuation` 返回 `map_verdict == "unchanged"` 并预热 L1 缓存；
  - 进程 A 在 L1 `TTL=2.0s` 过期前迅速推进 MapSpec revision 后，进程 B 断言 `l1_warm_before is True` 并再次调用 `revalidate_continuation`，必须穿透热 L1 返回 `map_verdict == "rebind_required"`，仅 pending 步骤进入 `requires_replan` 而 completed 步骤保持不重执行；
  - 同文件另附 `test_revalidate_ref_full_uses_ref_exists_and_redis_ping_probe` 覆盖 `ref_exists` + `_ensure_connected().ping()` 在健康 Redis（`stale`）与不可达异常（`unknown`）下的双分支。
- 新增凭据门控测试 [`tests/integration/test_continuation_real_provider.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_continuation_real_provider.py)：仅当 `PI_REAL_PROVIDER_JOURNEY=1` 且存在真实非占位 `LLM_API_KEY` 时运行，否则显式 `pytest.skip`（实测保持 `not_run` 诚实披露）。

### 2. WP2：Compaction 闭合词表 Typed 事实块

- 在 [`app/services/chat/pi_event_mapper.py`](file:///home/kevin/projects/webgis/wt-p6/app/services/chat/pi_event_mapper.py) 定义闭合词表与构造器 `build_compaction_fact_block(event)`（导出常量 `COMPACTION_UNKNOWN`、`COMPACTION_STATUSES`、`COMPACTION_REASONS`、`COMPACTION_FACT_FIELDS`）：
  - 字段集合严格闭合为 `COMPACTION_FACT_FIELDS`（`status` / `reason` / `tokens_before` / `estimated_tokens_after` / `first_kept_entry_id` / `context_shape_changed`）；
  - `compaction_end.result` 中的 `tokensBefore`、`estimatedTokensAfter`（经非负严格整型校验 `_parse_non_negative_int_fact`，拒绝 `bool`、`float`（含 `inf`/非整数浮点）与负值）与 `firstKeptEntryId`（强制 `isinstance(..., str)` 并剥离控制字符）缺席或非法时统一落 `"unknown"`，绝不编造估值；
  - vendor `result.summary` **绝不进入** `typed_facts`、SSE 载荷或检查点 `compaction` 块（ADR-0288 W09）；
  - 压缩失败或中止时 `status` honest 落失败/中止词表且 `context_shape_changed=False`，mid-turn 完成记录在 settle 刷新时按 ADR-0308 语义向前携带。
- [`continuation_checkpoint.extract_compaction_facts`](file:///home/kevin/projects/webgis/wt-p6/app/services/chat/continuation_checkpoint.py) 委托 `build_compaction_fact_block` 生成并挂载 `typed_facts` 子块（同时保留原有顶层兼容字段以免破坏既有回归）；`GET /chat/sessions/{id}/runtime` 的 `SessionRuntimeResponse.continuation` 为 `Dict[str, Any]`，无需修改 OpenAPI 契约与快照。
- **显式不变量**：`_drain_stale_events` 守卫逻辑与既有单测一字未改；不添加 turn 外 `compact` RPC 命令接缝。
- 新增单测 [`tests/unit/chat/test_pi_compaction_facts.py`](file:///home/kevin/projects/webgis/wt-p6/tests/unit/chat/test_pi_compaction_facts.py) 覆盖：字段齐全全链路入块且 `summary` 隔离、缺席/非法字段落 `"unknown"`、失败/中止与 mid-turn 向前携带、`_drain_stale_events` 原样丢弃。

### 3. WP3：`ContinuationPanel` Vitest 四态与诚实降级验证

- 扩展 [`frontend/components/chat/continuation-panel.test.tsx`](file:///home/kevin/projects/webgis/wt-p6/frontend/components/chat/continuation-panel.test.tsx)：覆盖 `clean` / `needs_rebind` / `stale` / `unrecoverable` 四态渲染（含 `>5` 截断 `+N` 与 `title` 技术 ID）、点击重新验证发起 `?revalidate=1` 请求并更新/失败保留原视图、三种诚实降级整卡隐藏（`continuation` 缺席、`store_unavailable` / 空 `sessionId`、网络失败），以及会话切换状态重置。不新增 Playwright 旅程、不修改 `frontend/e2e/helpers/registry.ts`。

### 4. WP4：上游版本哨兵工具与前瞻扫描落盘

- 新增 [`scripts/pi_upstream_sentinel.py`](file:///home/kevin/projects/webgis/wt-p6/scripts/pi_upstream_sentinel.py)（CLI：`--from <tag> --to <tag|rev>`，已通过 `.gitignore` 白名单纳入版本控制）并在隔离临时目录内串行完成：协议四文档逐字节 diff、六域变更分布统计、`build-vendor-pi.sh`、`pi_doctor.py --json`、`test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py`、四栏裁决草稿与矩阵 §3 六步勾选（`--skip-build` 标为 `SKIPPED` 且不勾选；核心源码有 diff 时步骤 5 诚实保留 `[ ]`）。
- 完成 `v1.7.0 → v1.7.0` 自比对（四文档全零 diff）与 `v1.7.0 → main`（`5b9dd6c95`）前瞻扫描，结论写入独立新文档 [`docs/PI_UPSTREAM_SENTINEL.md`](file:///home/kevin/projects/webgis/wt-p6/docs/PI_UPSTREAM_SENTINEL.md)。
- **不改兼容性矩阵**（[`docs/PI_UPSTREAM_COMPAT_MATRIX.md`](file:///home/kevin/projects/webgis/wt-p6/docs/PI_UPSTREAM_COMPAT_MATRIX.md) 归属并行 P5）、**不改 `vendor/pi` pin（`v1.7.0`）**、**不改 `PI_MIN_VENDOR_TAG`（`v1.5.1`）**。

## Consequences

- **正面收益**：
  - 真实跨进程重放消除了 L1 缓存陈旧与 `ref_exists` 属性缺失导致的隐性错误；
  - 压缩前后 token / boundary 事实具备稳定的闭合词表结构，支持后续策略与可观测面板消费而无 summary 注入风险；
  - 上游跟踪可由单一命令按固定协议复现，不再依赖手工多步操作或凭 compare commits 规模误判破坏性。
- **诚实局限与后续（Not-Run / 延后）**：
  - `tests/integration/test_continuation_real_provider.py` 在无 `PI_REAL_PROVIDER_JOURNEY=1` 与真实 provider 凭据的环境中保持 `skip`（`not_run`）；
  - 本次未新增或执行真实浏览器 Playwright E2E（按任务边界维持）；
  - 前瞻扫描中矩阵 §3 第 4 步（`PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`）未纳入哨兵默认路径，后续针对 `v1.8.0` 或更新正式 tag 开启升级 PR 时需补跑。
