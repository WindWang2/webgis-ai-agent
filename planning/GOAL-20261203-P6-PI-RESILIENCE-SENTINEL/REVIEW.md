# 独立对抗 Review 账本（P6 / ADR-0319）

- **Reviewer**：`Adversarial P6 Reviewer`（只读 `research` subagent，conversationId: [`f1fb171b-4679-48db-8677-6e5bf865a6e0`](conversation://f1fb171b-4679-48db-8677-6e5bf865a6e0)，完全独立于实现过程）
- **基线与工作树**：`/home/kevin/projects/webgis/wt-p6`（`origin/master` `bf00e4a10`）
- **初步裁决**：`FIX-FIRST` → 全部 P0/P1 清偿后转为 `ACCEPT-AFTER-FIXES`
- **计数**：`P0 × 0` / `P1 × 4` / `P2 × 3`

## 边界核对（Verified Clean）

- 无越界改动：`docs/PI_UPSTREAM_COMPAT_MATRIX.md`、`app/extensions/webgis-tools/index.mjs`、`app/services/chat/pi_post_dispatch.py`、`frontend/e2e/helpers/registry.ts`、`CHANGELOG.md`、`vendor/pi` pin（`fb0fe823539f6d04850f6e34748c01f01f212e1f`）、`PI_MIN_VENDOR_TAG`（`v1.5.1`）、`_drain_stale_events`、`continuation-panel.tsx` 及所有 Playwright 旅程文件均零修改。
- WP2 闭合词表、`result.summary` 严格不入块、`context_shape_changed=False` 诚实降级、WP3 与组件四态匹配、WP4 diff 与元数据数值经实测核验无误。

## 逐条清偿记录

### P1 Findings（4 / 4 已清偿）

1. **`P1-1` [`tests/integration/test_continuation_real_provider.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_continuation_real_provider.py) — SSE 事件头解析与模块导入期环境变量污染**
   - **意见**：原实现仅解析 `data:` 行且要求 `payload.get("event") == "task_complete"`，忽略 `app/utils/sse.py` 发出的 `event: task_complete` 帧头；模块顶层直接写 `os.environ["PI_AUTOSTART"] = "true"`；docstring 写两轮对话但只发了一轮且 `session_id` 硬编码。
   - **修复**：移除顶层 `os.environ` 写入，改为测试函数内部 `monkeypatch.setenv("PI_AUTOSTART", "true")`；按标准 SSE 解析 `event:` 头行与空行复位；补齐两轮真实对话并采用唯一 `session_id`（带 `owner_token`）；保持 `PI_REAL_PROVIDER_JOURNEY=1` 门控在离线环境 `SKIPPED`。

2. **`P1-2` [`frontend/components/chat/continuation-panel.test.tsx`](file:///home/kevin/projects/webgis/wt-p6/frontend/components/chat/continuation-panel.test.tsx) — `mockImplementationOnce` 队列残留与错误态 tick-0 `null` 假通过**
   - **意见**：`mount(FULL, null)` 因 `sessionId={null}` 提前 return 未消费 `mockImplementationOnce`，导致后续 `mount(new Error('network down'))` 实则收到 `FULL`，且 `waitFor(...).toBeNull()` 在异步 settle 前已通过。
   - **修复**：`sessionId === null` 时不再入队 `mockImplementationOnce` 并断言 `apiFetch` 未被调用；使用受控 deferred Promise（待 `apiFetch` 调用并显式 `reject` + `act` flush 后断言整卡隐藏），并覆盖「已可见面板切至失败会话后 reject 清空」与会话切换即时清空场景；`vitest` 4 passed + `eslint --max-warnings 0` 退出码 0。

3. **`P1-3` [`tests/integration/test_continuation_cross_process.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_continuation_cross_process.py) — 冷启进程 A 耗尽 2.0s L1 TTL 与 `_revalidate_ref_full` 分支未覆盖**
   - **意见**：进程 A 第二次冷启导包耗时约 `2.79s > L1_TTL_SECONDS (2.0s)`，致使进程 B 调用时 L1 已自然过期，无法证明 `_invalidate_session_l1` 在热 L1 内的必要性；且未覆盖 `ref_exists` + `_ensure_connected().ping()` 在无 `.has` 时区分 `stale` / `unknown` 的分支。
   - **修复**：将进程 A 改造为常驻子进程（同 `subprocess` 长链接收 `seed` / `advance_mapspec`），进程 B 在调用 `revalidate_continuation` 前断言 `l1_warm_before is True`（实测证明 <2.0s 内穿透热 L1 捕获 `rebind_required`）；新增 `test_revalidate_ref_full_uses_ref_exists_and_redis_ping_probe` 显式验证 `ref_exists=False` 配合健康 Redis 返回 `stale`、Redis 不可达抛异常返回 `unknown`。

4. **`P1-4` [`scripts/pi_upstream_sentinel.py`](file:///home/kevin/projects/webgis/wt-p6/scripts/pi_upstream_sentinel.py) — 哨兵掩盖 skipped / checkout 失败 / 未复核状态**
   - **意见**：`--skip-build` 伪装为 `ok=True / PASS / [x]`；isolated checkout 失败后仍跑 `pi_doctor.py` 并触发 `pi_compat.py` 回退主仓 `vendor/pi` 报 `PASS`；契约测试有 `skipped` 时 `ok` 仍可为 `True`；协议四文档全零 diff 即对步 5 打 `[x]`，掩盖 `coding_agent_core_ext` 源码变更。
   - **修复**：为 `StepOutcome` 增加 `skipped` 与 `partial` 状态显示（`SKIPPED` / `PARTIAL` / `PASS` / `FAIL`），`--skip-build` 下步骤 1–3 与 6 保持 `[ ]` 且政策栏诚实报未完成隔离验证；checkout 失败直接短路不再回退主仓 `vendor/pi`；契约测试仅当 `passed` 且无 `skipped` 时记 `PASS`；步骤 5 仅在协议四文档全零 diff 且 `coding_agent_core_ext` / `watch_files` 均零变更时勾选 `[x]`（`v1.7.0 → main` 诚实保持 `[ ]`）。

### P2 Findings（2 已清偿，1 诚实记录范围外限制）

1. **`P2-1` [`app/services/chat/pi_event_mapper.py`](file:///home/kevin/projects/webgis/wt-p6/app/services/chat/pi_event_mapper.py) — 极端数值与非字符串 `firstKeptEntryId` 边界**：`PASS`（已修复 `_parse_non_negative_int_fact` 拒绝 `bool`/`float`/无穷大并捕获 `OverflowError`，`firstKeptEntryId` 强制 `isinstance(..., str)` 并剥离控制字符；已在 `test_pi_compaction_facts.py` 补测 `float("inf")`、`12.9`、`123`、`True`）。
2. **`P2-2` [`docs/PI_UPSTREAM_SENTINEL.md`](file:///home/kevin/projects/webgis/wt-p6/docs/PI_UPSTREAM_SENTINEL.md) — `agent-session.ts` 提交归因与 6 域分类表述**：已在哨兵文档修正（`402b2134e` 归属 `crash-log.ts` / `interactive-mode.ts` 所属 `coding_agent_other`，区分 `agent-session.ts` 实际提交 `c0b022eb1` / `49e0b0065` / `12a7ca7ee`，澄清 6 域规则与本次命中 4 域）。
3. **`P2-3`（范围外既有契约测试限制）[`tests/integration/test_pi_vendor_contract.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_pi_vendor_contract.py#L696-L700)**：`test_deployed_bundle_loads_extension_without_builder_dependencies` 仍直接读取 `REPO_ROOT / "vendor/pi/packages/coding-agent/package.json"` 与 `node_modules/jiti`（未读取 `PI_VENDOR_DIR`）。因既有契约测试不属本次目标修改范围，已在 `docs/PI_UPSTREAM_SENTINEL.md` 如实披露此部分隔离限制，留待后续独立 PR 收口。
