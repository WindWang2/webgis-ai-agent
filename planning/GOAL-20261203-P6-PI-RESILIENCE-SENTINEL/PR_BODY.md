# PR: feat(p6): Pi 运行时韧性（续作跨进程重放 + compaction typed 事实 + 面板四态测试）+ 上游版本哨兵（ADR-0319）

## 来源（issue / 文档债 / 任务书）

- **目标来源**：P6「最新 Pi 结合：续作/压缩韧性 + 上游版本哨兵」（与 P1/P4/P5 并行；`docs/adr/0319-pi-continuation-compaction-resilience-and-sentinel.md`）
- **Baseline**：任务书基线 `origin/master @ bf00e4a10`（2026-12-03）；执行末尾 `git fetch origin && git rebase origin/master` 已无冲突前移对齐至 **`ca20baee6`**（含 `#2343` / `#2344` / `#2345` / `#2346` / `#2314` / `#2316` / `#2318`），且在 `ca20baee6` 上完成终验与连续两遍全量回归；`vendor/pi` pin 维持 **`v1.7.0` (`fb0fe823539f6d04850f6e34748c01f01f212e1f`)**，协议 floor `PI_MIN_VENDOR_TAG` 维持 **`v1.5.1`**。
- **Dedup**：经 `origin/master...HEAD` 逐文件核查，与 `#2343`、`#2344`、`#2345` 及并行 P1 / P4 / P5 零路径冲突（仅 P6 自有文件与目标限定修改面）。

## 根因与证据（Problem Evidence）

1. **`app/services/chat/continuation_checkpoint.py:553-570`**：原仅靠同进程内存 fake store 单测，缺少双 Python 解释器共享持久存储重放实证；且 `revalidate_continuation` 未先失效热 `L1` 缓存（`L1_TTL_SECONDS = 2.0`），`_revalidate_ref_full` 调用不存在的 `.has(...)` 并缺失 `ref_exists` + `_ensure_connected().ping()` 在断网与真缺失间的区分。
2. **`app/services/chat/pi_event_mapper.py:624-660` & `continuation_checkpoint.py:786-820`**：`compaction_end.result` 中的 `tokensBefore` / `estimatedTokensAfter` / `firstKeptEntryId` 未落入闭合词表的 typed 事实块进入检查点与 `/chat/sessions/{id}/runtime` 的 `continuation` 块，且缺少对布尔/浮点/`inf`/空串等畸形输入的防御与 `summary` 隔离回归测试。
3. **`frontend/components/chat/continuation-panel.test.tsx:54-212`**：原单测覆盖不够完整，缺少四态明细、`+N` 截断、`title` 仅载技术 ID、`?revalidate=1` 成功更新与失败保底、三态诚实降级隐藏（`absent` / `store_unavailable` / 网络拒绝）以及会话切换清空的充分回归验证。
4. **`scripts/pi_upstream_sentinel.py` & `docs/PI_UPSTREAM_SENTINEL.md`（新建）**：此前缺乏依据 `docs/PI_UPSTREAM_COMPAT_MATRIX.md` §3 / §4.6 一键完成「协议四文档逐字节 diff + 六域变更分布 + 隔离目录构建/`pi_doctor`/两份契约测试 + 四栏裁决草稿」的独立哨兵脚本与基线扫描报告。

## 改动清单（Architecture & Files）

- **WP1（跨进程重放 + 真实 provider 门控）**：
  - `app/services/chat/continuation_checkpoint.py`：在 `build_continuation_checkpoint` 与 `revalidate_continuation` 入口增加 `_invalidate_session_l1(session_id)` 失效会话本地 L1 缓存；`_revalidate_ref_full` 增加 `.has` → `ref_exists` + `_ensure_connected().ping()` 回退链，Redis 不可达返回 `"unknown"` 而真缺失返回 `"stale"`。
  - `tests/integration/test_continuation_cross_process.py`：用 `subprocess` 启动两个常驻 `sys.executable` 解释器共享真实 Redis 或 `fakeredis.TcpFakeServer`（两者不可用则 skip），在 `l1_warm_before is True` 热缓存期（`<2.0s` TTL）实证「A 写检查点 → B `unchanged` → A 推 MapSpec revision → B 穿透 L1 返回 `rebind_required` 且 completed 不重执行」；另覆测 `_revalidate_ref_full` 断网 vs 缺失分支。
  - `tests/integration/test_continuation_real_provider.py`：按 `PI_REAL_PROVIDER_JOURNEY=1` + 真实非占位 `LLM_API_KEY` + `node` 门控两轮对话与 `?revalidate=1`，离线默认诚实 `SKIPPED`（`not_run`）。
- **WP2（compaction 闭合词表 typed 事实）**：
  - `app/services/chat/pi_event_mapper.py`：新增 `COMPACTION_UNKNOWN` / `COMPACTION_STATUSES` / `COMPACTION_REASONS` / `COMPACTION_FACT_FIELDS`、严格整型校验 `_parse_non_negative_int_fact` 与 `build_compaction_fact_block(event)`（缺字段或畸形值落 `"unknown"`，`result.summary` 不进块，失败/中止 `context_shape_changed=False`），`_handle_compaction_end` 与 `continuation_checkpoint.extract_compaction_facts` 挂载 `compaction.typed_facts` 并进入 `/runtime` 的 `continuation` 块；`_drain_stale_events` 一字未改。
  - `tests/unit/chat/test_pi_compaction_facts.py`：覆盖全字段入块+summary 隔离、缺席/畸形值落 `unknown`、失败/中止与 mid-turn settle 向前携带、`_drain_stale_events` 原样丢弃。
- **WP3（ContinuationPanel vitest）**：
  - `frontend/components/chat/continuation-panel.test.tsx`：覆测四态、`title` 技术 ID 隔离、`?revalidate=1`、`absent`/`store_unavailable`/受控 `Promise` 拒绝三态整卡隐藏（无 `sessionId` 不发请求）及会话切换即时清空。
- **WP4（上游版本哨兵 + ADR-0319）**：
  - `scripts/pi_upstream_sentinel.py` & `.gitignore`（追加白名单 `!/scripts/pi_upstream_sentinel.py` 防止被 `/scripts/*` 忽略）：实现 `--from <tag> --to <tag|rev>` 哨兵；`--skip-build` 诚实标 `SKIPPED` 不打 `[x]`，checkout 失败短路不回退主仓 `vendor/pi`，核心源码变更时步骤 5 保留 `[ ]`。
  - `docs/PI_UPSTREAM_SENTINEL.md` & `planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/{SENTINEL_SELF_TEST,SENTINEL_REPORT}.md`：写入 `v1.7.0 → v1.7.0` 自比对（0-byte diff）与 `v1.7.0 → main` 前瞻扫描报告，pin=`v1.7.0` 与 floor=`v1.5.1` 未变。
  - `docs/adr/0319-pi-continuation-compaction-resilience-and-sentinel.md`：`Status: 已实现`。
- **新增**：`.gitignore`（加 1 行白名单）、`docs/PI_UPSTREAM_SENTINEL.md`、`docs/adr/0319-pi-continuation-compaction-resilience-and-sentinel.md`、`scripts/pi_upstream_sentinel.py`、`tests/integration/test_continuation_cross_process.py`、`tests/integration/test_continuation_real_provider.py`、`tests/unit/chat/test_pi_compaction_facts.py`、`planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/*.md`
- **修改**：`app/services/chat/continuation_checkpoint.py`、`app/services/chat/pi_event_mapper.py`、`frontend/components/chat/continuation-panel.test.tsx`、`.gitignore`（仅追加哨兵白名单行）

## 验证命令与输出摘要（Test Evidence）

> 以下全部于 rebase 对齐最新 `origin/master @ ca20baee6` 后串行实测（本地无 `pytest-cov` 时加 `--no-cov`；`vitest --maxWorkers=2`；`pnpm run build` 仅终验一次；不等线上 CI）：

- **P6 及全仓 Ruff**：
  - `.venv/bin/ruff check app/ tests/ scripts/ main.py manage.py` → `All checks passed!`, exit `0`
- **P6 + 相邻面核心 pytest 子集（连续两遍完全一致）**：
  - 命令：`.venv/bin/pytest tests/integration/test_continuation_cross_process.py tests/integration/test_continuation_real_provider.py tests/unit/chat/test_pi_compaction_facts.py tests/unit/test_pi_continuation_checkpoint.py tests/unit/test_pi_continuation_revalidation.py tests/unit/test_pi_compaction_continuity.py tests/unit/test_pi_event_mapper.py tests/unit/test_pi_issue2212.py tests/unit/test_pi_issue2213.py tests/unit/test_pi_gis_usability_fixes.py tests/unit/test_pi_provider_observation.py tests/unit/test_session_runtime_view.py tests/unit/test_pi_continuation_tools.py tests/unit/test_pi_composition_continuation.py tests/test_api_docs_drift.py --no-cov -q -rs`
  - **Pass 1**：`118 passed, 1 skipped, 58 warnings in 24.09s`
  - **Pass 2**：`118 passed, 1 skipped, 58 warnings in 24.82s`
  - 唯一跳过项：`tests/integration/test_continuation_real_provider.py:51`（未设置 `PI_REAL_PROVIDER_JOURNEY=1`，按要求诚实 skip）
- **Pi 运行时诊断**：
  - `.venv/bin/python scripts/pi_doctor.py` → exit `0`（`vendor/build/extension/surface/rpc/env` 六域全 `PASS`，`668 tools; native 7/7; deferred=661; runtime mode: native`）
- **OpenAPI 漂移对照**：
  - `tests/test_api_docs_drift.py` → `PASSED`；`SessionRuntimeResponse.continuation` 仍为 `Dict[str, Any]`，P6 未引起 OpenAPI 变更（`.venv` 单独跑 `tests/quality/test_api_compatibility.py::test_snapshot_matches_and_no_breaking_changes` 因 `fastapi==0.165.1` 对 `UploadFile` 生成 `format: binary` 而报告 `BREAKING 变化数：0`，属既有环境锁版本差异）。
- **前端 Vitest / ESLint / Typecheck / Build**：
  - `cd frontend && pnpm exec vitest run --maxWorkers=2 components/chat/continuation-panel.test.tsx` → `4 passed` (`1.75s`)
  - `cd frontend && pnpm exec eslint components/chat/continuation-panel.tsx components/chat/continuation-panel.test.tsx --max-warnings 0` → exit `0`
  - `cd frontend && pnpm run typecheck` → exit `2`（仅 `ca20baee6` 基线既有的 `e2e/journeys/j55-trace-to-model.journey.ts` 10 处 `@playwright/test` 报错及 `tsconfig.test.json` 7 个无关单测 11 处报错；`components/chat/continuation-panel*` **零报错**）
  - `cd frontend && pnpm run build`（单次终验）→ exit `1`：沙箱无外网环境下 `app/layout.tsx` 拉取 `JetBrains Mono` Google Font 触发 `NextFontError`（非本次代码问题，需在有字体缓存或可连网构建环境执行）。
- **上游版本哨兵实测（pin `v1.7.0` / floor `v1.5.1` 均未变）**：
  - 自比对：`.venv/bin/python scripts/pi_upstream_sentinel.py --from v1.7.0 --to v1.7.0 --output planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/SENTINEL_SELF_TEST.md` → 协议四文档 **全零逐字节 diff**，构建 `62.22s PASS`，`pi_doctor` 六域全 `PASS`，两份契约 `22 passed`（`150.21s`）；另 verify `--skip-build` 诚实标为 `SKIPPED` 且不打 `[x]`。
  - 前瞻扫描：`.venv/bin/python scripts/pi_upstream_sentinel.py --from v1.7.0 --to main --output planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/SENTINEL_REPORT.md` → `main` (`5b9dd6c95`, `v1.8.0-58-g5b9dd6c95`) 领先 1426 commits / 2346 files，协议四文档 **全零逐字节 diff**，`modes/rpc` 无变更；隔离构建 `32.83s PASS`，`pi_doctor` `vendor=WARN`（隔离 checkout 非主仓 pin）+ 其余五域 `PASS`，两份契约 `22 passed`（`140.12s`），步骤 5 诚实保留 `[ ]`。另在中间复测中实测捕捉到上游 `@earendil-works/pi-ai@1.8.0` 构建调用外网 `generate-models` (`integrate.api.nvidia.com`) 导致的偶发网络构建失败风险，已写入 `docs/PI_UPSTREAM_SENTINEL.md`。
- **Not-Run 诚实披露**：
  - `tests/integration/test_continuation_real_provider.py`（未配置 `PI_REAL_PROVIDER_JOURNEY=1` 与真实凭据，`not_run`）；
  - 矩阵 §3 第 4 步 `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（哨兵默认不执行，`[ ]` 保留待正式升级 PR 补跑）；
  - 未新增/执行真实浏览器 Playwright E2E（按任务边界维持）。

## Review 意见与清偿（Independent Review）

- **Reviewer**：只读 `research` subagent（`Adversarial P6 Reviewer`, conversationId `f1fb171b-4679-48db-8677-6e5bf865a6e0`），独立审计 `/home/kevin/projects/webgis/wt-p6` 全部变更。
- **结论**：`ACCEPT-AFTER-FIXES`；**计数**：`P0 ×0 / P1 ×4 / P2 ×3`。
- **逐条清偿**（详见 `planning/GOAL-20261203-P6-PI-RESILIENCE-SENTINEL/REVIEW.md`）：
  - `P1-1` `test_continuation_real_provider.py` 仅解析 `data:` 忽略 `event:` 帧头及模块导入期污染 `os.environ` → 改为 `monkeypatch.setenv`、解析 `event:` 头行并补全两轮唯一会话流程；
  - `P1-2` `continuation-panel.test.tsx` `sessionId={null}` 残留 `mockImplementationOnce` 且错误降级在 tick-0 `null` 假通过 → 空 `sessionId` 不再入队 mock，错误态改用受控 `Promise` reject + `act` flush 与可见态切换失败测试，Vitest `4 passed`；
  - `P1-3` `test_continuation_cross_process.py` 进程 A 第二次冷启耗时超 `2.0s` L1 TTL 且未覆测 `ref_exists`+`ping()` → 进程 A 改为常驻子进程并断言 `l1_warm_before is True`，新增 `test_revalidate_ref_full_uses_ref_exists_and_redis_ping_probe` 覆盖 `stale`/`unknown`；
  - `P1-4` `scripts/pi_upstream_sentinel.py` `--skip-build`/checkout 失败/契约跳过/`coding_agent_core_ext` 未复核掩盖为 `PASS`/`[x]` → 增加 `SKIPPED`/`PARTIAL` 与 checkout 短路，步骤 5 仅核心源码零 diff 才勾 `[x]`（已重跑自比对与 `main` 前瞻扫描证实）；
  - `P2-1` `pi_event_mapper.py` `float("inf")` `OverflowError`、非整数浮点强转与非字符串 `firstKeptEntryId` → 拒绝 `float`/`bool`、捕获 `OverflowError`、限制 `isinstance(..., str)` 与控制字符并补测；
  - `P2-2` `docs/PI_UPSTREAM_SENTINEL.md` 修正 `agent-session.ts` commit 归因与 6 域分类表述。
  - **未清偿项（范围外限制）**：`P2-3` 既有 `tests/integration/test_pi_vendor_contract.py:696,700` 直接读取主仓 `vendor/pi` 的 `package.json`/`node_modules/jiti` 而非 `PI_VENDOR_DIR`（属 P6 范围外既有契约测试，已在 `docs/PI_UPSTREAM_SENTINEL.md` 如实说明）。

## 风险与回滚（Compatibility & Rollback）

- **兼容性**：全为加性或测试/哨兵资产：`SessionRuntimeResponse.continuation` 仍为 `Dict[str, Any]`，checkpoint `compaction.typed_facts` 为加性子块且字段缺席/非法均严格落闭合词 `"unknown"`。
- **回滚方式**：无需开关，单 commit revert 即可完整回滚；`vendor/pi` pin（`v1.7.0`）与 floor（`v1.5.1`）均未改。
- **残余风险**：上游 `v1.8.0+` `pi-ai` 构建存在外网 `generate-models` 依赖；无网环境下 `next/font/google` 阻塞 `pnpm run build`；真实 provider 两轮端到端需在线上/含凭据环境复跑。

## Out of Scope

- 不修改 `docs/PI_UPSTREAM_COMPAT_MATRIX.md`（归 P5）、`app/services/chat/pi_post_dispatch.py`（#2344，已合并基线）、`app/extensions/webgis-tools/index.mjs`、`frontend/e2e/helpers/registry.ts`（P4）、`CHANGELOG.md`（P1）；
- 不新增 Playwright 浏览器旅程；不消费上游未发布 API；不调整 `vendor/pi` pin 与 `PI_MIN_VENDOR_TAG`；不改动 `_drain_stale_events` 与既有测试；不开启 turn 外 `compact` RPC 命令接缝。

## 字段核对清单

- [x] 标题含 `<type>(<goal-id>)` 与 ADR 编号（`ADR-0319`）
- [x] 来源：任务书来源、baseline sha（`bf00e4a10` → rebase `ca20baee6`）+ 比对结论、Dedup 结论
- [x] 根因与证据：≥1 条 `file:line` 级证据
- [x] 改动清单：新增/修改文件齐全，关键契约与 `docs/PI_UPSTREAM_SENTINEL.md` / `ADR-0319` 成文
- [x] 验证命令：可原样复制复跑，含输出摘要与两遍连续一致结论（`118 passed, 1 skipped`）
- [x] Review 意见与清偿：P0/P1 全清偿或范围外局限明确标注，逐条可追溯
- [x] 风险与回滚：兼容性结论 + 单 commit revert 回滚方式
- [x] Out of Scope：边界成文

---

## CHANGELOG 条目草稿（不直接修改 CHANGELOG.md，供 P1 汇总使用）

- **feat(chat/pi)**: 补齐 Pi 续作检查点跨进程重放韧性（刷新热 L1 缓存与 `ref_exists` / Redis `ping` 探测，补全双解释器集成测试与凭据门控真实 provider 旅程测试）（ADR-0319）。
- **feat(chat/pi)**: 为 `compaction_end` 增加闭合词表 `typed_facts` 事实投影（`tokens_before` / `estimated_tokens_after` / `first_kept_entry_id` 缺席或畸形落 `"unknown"`，严守 `summary` 不入块与 `_drain_stale_events` 不变量），贯穿 SSE、续作检查点与 `/chat/sessions/{id}/runtime`。
- **test(frontend/chat)**: 扩展 `ContinuationPanel` Vitest，完整覆盖四态渲染、`?revalidate=1` 刷新与失败保留、三态诚实降级与会话切换清理。
- **chore(pi/sentinel)**: 新增 `scripts/pi_upstream_sentinel.py` 自动化哨兵与 `docs/PI_UPSTREAM_SENTINEL.md`，完成 `v1.7.0 → v1.7.0` 全零 diff 自比对及 `v1.7.0 → main` 前瞻扫描（保持 pin `v1.7.0` 与 floor `v1.5.1` 不变）。
