# PR: p5(GOAL-20261209-P5-PI-ELIGIBILITY-PRECISION-RESTORE-ENTRY-PORTABLE-SESSION): Pi optout 工具安全化（资格 637/672）+ 回落信号精度实测 + fork/tree 恢复产品入口 + 会话导出导入 + 精确成本三态 + 哨兵复跑（ADR-0337）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261209-P5 任务书（`/goal-loop` 波次；前置 = ADR-0335 五项收尾已合并）。
- Baseline：`origin/master @ b89447ec8`（2026-12-09 快照；执行时实测无前移——开局 fetch 复核）。
- Dedup：open PR #2404（P1：lock/CHANGELOG/派生文件清零）——本波 37 文件与其占用面零交集（`planning/GOAL-20261209-P5-PI-ELIGIBILITY-PRECISION-RESTORE-ENTRY-PORTABLE-SESSION/DEDUP_MATRIX.md`）；`index.mjs`/`categories.py`/`workflow_runtime/**`/atlas/`frontend/e2e/**`/`.github/workflows/**`/`CHANGELOG.md`/`frontend/lib/i18n/messages.ts`/`vendor/pi` gitlink/`build-vendor-pi.sh` 全零触碰（收尾 grep `FORBIDDEN_HITS=0`）。

## 根因与证据（Problem Evidence）

1. **52 个 optout_transform_unsafe**（ADR-0308 §18/ADR-0335 Out of Scope 明记）：根位 `DictArg` 50 + 深层 2 的裸 `{"type":"object"}` 被 vendor `makeStrictJsonSchema` 闭合为只接受 `{}`（constrained-sampling.ts L97 字面量闸）——`strict_upload_eligible=585/672 (0.871)`。
2. **fallback_signal_precision=unavailable**：doctor 独立进程无线上 stderr 观测；nightly real-provider 未 armed（`gh secret list` 实测空）。
3. **fork/tree 恢复无产品入口**：`restore_continuation` 接缝已落但宿主零调用——residual `host_fork_unwired`（#2390 M1）。
4. **会话不可携带**：Checkpoint（Redis alias）/用量台账/决策日志（JSONL）各自持久化、无统一包。
5. **精确成本三态缺一**：F4 只有携带/未携带；vendor `appendUsage`（session-manager.ts L1283）无形状校验、按引用存储 → 畸形标志 wire 级可达宿主，行为未实证。

## 改动清单（Architecture & Files）

- **WP1 optout 全翻（17 处编辑 → 52 工具 / 60 裸节点）**：`DictArg` 别名 1 行（`strict_schema_types.py`，39 工具）+ coordop 内联 3（`coordinate_operations_tools.py`）+ 手写 `parameters` 字面量 12（`project_tools.py` 4 / `semantic_tools.py` 8）+ `PlanStep.args` 1（`plan_mode.py`，`_plan_step_projection` 现算自动传播）。单元素 type 数组投影（§6.1.1 语义全等；vendor 对象闸字面量全等不命中 → 透传）；运行时校验零变化（WithJsonSchema 只重排生成 schema；ref_cursor 解引用读 pydantic 字段 extra）。manifest 重生成（`637 clean ∧ upload`）；锚点测试改合成裸 schema 直钉门逻辑（活体面自证前提合法清零，12-07 D10 同款）。
- **WP2 精度实测**：新增 `app/services/chat/model_runtime/fallback_signal_corpus.py`（五类真实 400 形态 ×3 例 + `measure_fallback_signal_precision()` 混淆矩阵）+ `pi_doctor.py` surface 域接线（`sample_source` live 优先 / chaos 显式披露，不混装不假值）。
- **WP3 restore 三入口**（只读语义不变；residual 清偿）：① 工具动作 `webgis_continuation_inspect action="restore"` + `source_session_id`（工具层以 target 已证归属过 `_authorize`，越权/缺席统一 typed `cross_owner_restore_refused`）；② runtime `?restore=1&source=`（`verify_session_owner` 同源 404；`continuation.restore` 加性键 Dict 零漂移）；③ `ContinuationPanel` `restoreSourceSessionId` prop + 四态文案（i18n 两语种 7 键，不动 messages.ts 注册）。`continuation_checkpoint.py` residual 翻转 wired + `HOST_FORK_ENTRIES` 单一事实源；pi_doctor `restore_seam=supported`。
- **WP4 portable session**：新增 `app/services/chat/portable_session.py`（export 脱敏〔用户标识零携带 / 秘密 `[REDACTED]` / 内网 `<intranet>` / 路径 `<path>`，确定性幂等〕+ 决策尾窗 ≤16 自由文本零携带 + `bundle_fingerprint`=checkpoint 去挥发键 `content_fingerprint`；import format/version/schema 三闸 + 冲突策略 skip/rename〔立即落 caller Conversation 行〕/overwrite〔越权 404〕+ 匿名无 identity 拒绝〔#1109 NULL/NULL 陷阱前置〕）；端点 `GET /chat/sessions/{id}/export`（session:read）+ `POST /chat/sessions/import`（session:write，2 MiB→413）；schema 3 模型。
- **WP5 totalFromProvider 三态**：F4 wire 探针第三形态（畸形 `"true"`）——vendor 原样保留 → 宿主双通道 `isinstance(bool)` 严判 → estimated；显式 false=vendor 明示目录价；`cost_source` 词表不变。
- **WP6 哨兵**：`--from v1.8.0 --to main` exit 0（main=`1d72819de`=v1.8.0-1513 未发布；四文档零 diff；隔离三步全 PASS）；`docs/PI_UPSTREAM_SENTINEL.md` §6；**无 v1.9.0**（tag 实测）→ 无 §3 六步义务；**pin `867444aa6` 与 floor `v1.5.1` 未动**。
- **WP7 doctor/文档**：pi_doctor continuation 域 `restore_seam`（supported/unavailable）+ `export_import_check`（ok/mismatch，活体探针）；矩阵只改 C20 行 + 新增 §4.9（H9–H14）；`docs/PI_RUNTIME_CONTRACT.md` §19（恢复入口/会话包/精度实测/资格清零/三态）；`docs/adr/0337-…md`（Status: 已实现）。
- **契约**：`docs/dev/endpoint-scope-matrix.csv` +2 行（export session:read / import session:write，生成命令重跑）；`tests/quality/snapshots/api_contract_fields.json` +2 模型（`API_CONTRACT_FIELDS_UPDATE=1`）；`tests/quality/snapshots/openapi.json` additive 刷新（**BREAKING=0**，字节一致闸显式刷新）。

## 验证命令与输出摘要（Test Evidence）

- `python scripts/pi_doctor.py --offline`（EXIT=0，六域 PASS）：
  `surface … strict_ratio=637/672 (94.8%); strict_upload_eligible=637 optout_transform_unsafe=0; strict_upload_eligible_ratio=0.948; constrained_sampling_ratio=637/637 (100.0%); provider_strict_upload=enabled; fallback_signal_precision=1.0 (chaos 15/15; sample_source=chaos)`
  `continuation PASS restore seam supported (entries: 3); export_import_check=ok`
  （基线 `585/672 (0.871)`、optout 52、precision unavailable、host_fork_unwired → 前后值齐备）
- WP1：`pytest tests/unit/test_strict_tool_manifest.py tests/unit/test_strict_projection_types.py tests/unit/test_pi_native_surface.py --no-cov -q` → **72 passed**；活体扫描 eligible 637 / optout 0。
- WP2：`pytest tests/unit/chat/test_fallback_signal_precision.py --no-cov -q` → **10 passed**（混淆矩阵全命中 + 漂移检测 + 双关文本对抗）。
- WP3：`pytest tests/unit/test_pi_restore_entry_points.py tests/unit/test_pi_continuation_restore.py tests/unit/test_pi_continuation_tools.py --no-cov -q` → **22 passed**（工具 5 + runtime 3 + 既有 14 含 wired 翻转）；面板 vitest → **7 passed**（新 3：无 source 诚实缺省 / `?restore=1&source=` URL 契约 + ownerToken / 四态文案）。
- WP4：`pytest tests/unit/test_portable_session.py --no-cov -q` → **12 passed**（脱敏幂等 / 三闸 / skip / rename 落归属 / overwrite + 越权拒绝 / 无 identity 拒绝 / 往返指纹逐字节一致 / 413 / 422）。
- WP5：`pytest tests/unit/chat/test_total_from_provider_states.py --no-cov -q` → **15 passed**；F4 wire 三态 → 1 passed（provider 1 / estimated 2 / 10000 micro-USD 精确）。
- 契约：`pytest tests/unit/api_contract -q --ignore=…/test_schemathesis.py` → **62 passed**；`tests/test_endpoint_scope_matrix.py tests/quality/test_api_compatibility.py` → **30 passed**（OpenAPI additive 刷新后 **BREAKING=0**）；`pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` → **23 passed**。
- 关键 Oracle 两遍一致：新增/受波子集（12 文件）→ **151 passed × 2 遍**（124.7s / 194.8s）。
- 边界：`git diff --cached --name-only | grep -E "index\.mjs|categories\.py|workflow_runtime|atlas|frontend/e2e|\.github/workflows|CHANGELOG\.md|messages\.ts"` → **零命中**；`git diff --cached --check` 干净。
- 回归披露：`test_tool_registry_rationalization.py::test_every_tool_is_classified` 为 **master 既有红**（40 工具未登记 `categories.py`——P2 占用面；基线 `b89447ec8` pristine worktree 实测复现），本波不碰不修。

## Review 意见与清偿（Independent Review）

- Reviewer：subagent C（独立对抗 review，只读；边界/投影无损性/三入口语义/DB 会话纪律/契约面/测试有效性等 9 维实证）。结论：**ACCEPT-AFTER-FIXES**；计数 **P0 ×0 / P1 ×1 / P2 ×2 / P3 ×6**；全文与逐条清偿见 `planning/GOAL-20261209-P5-PI-ELIGIBILITY-PRECISION-RESTORE-ENTRY-PORTABLE-SESSION/REVIEW.md`。
- P1（匿名导入造 NULL/NULL 行，#1109 陷阱）→ `_effective_user` 前置闸 + 无 identity 拒绝（422）+ 新用例；P2（doctor 布尔 precedence / docstring 残留旧口径）→ 显式早退重构 + wired 口径改写；P3 六项中五项即清（决策日志解码异常面 / source_session_id 闸 / verify stub 身份断言 / db 生成器清理纪律 / `_same_owner_source` 直测缺口）。
- **直测捕获真 bug（超出 review staged 清单）**：`_same_owner_source` 把已加载 `OwnerTokenDigest` 传给生产谓词的 raw-token 位（`owner_token_matches` 对 digest presented 恒 False）→ 匿名 owner 的工具层 restore 恒 refused——重写为与 `_authorize` 逐条对齐的元数据对位比较（user 相等 / 匿名双 token 常量时间 digest 相等 / NULL-NULL fail-closed），9 断言直测全绿。
- 清偿后复验：入口+continuation 工具 14 passed；portable 12 passed；ruff 全绿；pi_doctor 六域 PASS 不变。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全为 additive/等价投影——schema 投影语义逐项全等（不删不宽任何约束）；runtime 加性键（continuation.restore / usage_summary）快照零漂移；恢复三入口全部只读（不写 target 检查点、alias 不继承）；portable 端点为新 path（无既有消费方）。
- 回滚开关：`PI_PROVIDER_STRICT_TOOLS=0`（strict 上送整体退役）；投影回滚 = revert 单 commit + manifest 重生成；restore 三入口/portable 端点 revert 即消失（服务层 restore_continuation 为只读面，无状态迁移）；precision chaos 语料独立模块，revert 不影响 live 台账通道。
- 残余风险：① root 位纯单元素 type 数组为新 wire 形态（与 37 个既有 eligible 先例同风险类 + 单次去 strict 回落兜底）；② chaos precision 是合成语料度量（`sample_source=chaos`），线上精度待 nightly real-provider armed 后以 live 承载；③ 导入的检查点是 as-of-export 投影（identity 保留），不是状态迁移（revalidate 裁决如实披露）；④ 决策摘要为 JSONL 尾窗扫描（无索引、有界 ≤16）。

## Out of Scope

- 升 pin / 动 floor（上游无 v1.9.0；main=未发布 rev）；宿主 turn 重发；`categories.py` 登记面（P2）；`index.mjs`（P2/P3）；合并本 PR、等待线上 CI。
- 36 个谓词违规类工具（typed_non_strict/keyword，裸节点在 anyOf 变体内或与 additionalProperties 共存）——本就不达资格线，属诚实收敛上界（≈94.8% 语义不变）。
- RPC per-tool strict 开关（vendor 协议无此面）。
