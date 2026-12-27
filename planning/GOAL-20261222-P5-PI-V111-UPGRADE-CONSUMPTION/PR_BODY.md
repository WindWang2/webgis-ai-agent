# PR: p5(GOAL-20261222-P5): vendor Pi v1.10.0 → v1.11.0 正式升级（六步）+ 哨兵复跑 + 新能力消费评估 + 模型数据键核对（ADR-0362）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P5 ｜ 完成与最新 Pi 结合：vendor Pi v1.10.0 → v1.11.0 正式升级（六步）+ 哨兵复跑 + 新能力消费评估 + 模型数据键核对」；前置 = ADR-0353（12-19 升级 v1.10.0，`directCallError` 当轮属 main 未发布面禁消费）与矩阵 §3 六步义务、SENTINEL §14「待正式 release notes 甄别」义务。
- Baseline：`origin/master @ 5b4e8b45b6aa0af691489960a773ca5c00026180`（2026-12-23 实测；与任务书快照一致，无漂移，收尾 rebase 时仍为最新）。
- Dedup：收尾复核 open PR 11 个 = 7 个 dependabot 依赖更新（#2492–#2498，均不触碰本波文件）+ 同波已开放兄弟 PR #2501（P3 StoryMap）、#2502（P2 车道与旅程）、#2504（P4 通知渠道，**后于首报开放**）——与三者文件零重叠（DEDUP_MATRIX.md 全表）；open issue 0；P1 分支未推远端未开放。`simulate_merge.py` 对全部三个已开放同波分支（P2/P3/P4）判定均 **OK（EXIT=0）**。

## 根因与证据（Problem Evidence）

1. **pin 落后一个正式版本**：gitlink `23b38e60d`（v1.10.0，ADR-0353）；上游 v1.11.0 发布于 2026-12-21T22:24:09Z（GitHub API 实测 `prerelease=false`/`draft=false`；npmmirror `pi-coding-agent@1.11.0` 发布 2026-12-21T22:22:18Z 佐证），标签提交 `968e93846beaa5c881d32ed95dd8b7be072e323f`，领先 3329 commits / 7844 files。
2. **升级前接口面**（只读 subagent×2 + 主 agent 三方复核）：协议四文档（json/rpc/rpc-commands/rpc-extension-ui，11106/9459/21688/6174 bytes）、`src/modes/rpc/`、`packages/ai/src/api/constrained-sampling.ts` 在 v1.10.0..v1.11.0 **逐字节零 diff**；`appendUsage`（types.ts:1839）/fork/get_tree/abort（session-manager 变更行不触及）/事件词表零变化；扩展 API 纯新增。
3. **上轮禁消费解禁**：`ToolDefinition.directCallError(name, loadout)` 已随 v1.11.0 正式发布（types.ts:693 + `agent.missingToolError` 会话钩子 agent-session.ts:743-771；首个非 undefined 答案获胜，回退 `Tool <name> not found`，agent-loop.ts:729）。
4. **模型数据缓存键碰撞盲区**：v1.10.0 / v1.11.0 / main 三版 `models.generated.ts` sha256[:16] 同为 `843110b7616ae3bb`，但 v1.11.0 模型数据已变（≥10 provider JSON + `.manifest.json`）——`model_catalog_drift_check.py` 的「键 vs 聚合器 digest」比较两侧同源，结构性检不出此类漂移（实测 NO DRIFT，EXIT=0）。

## 改动清单（Architecture & Files）

- **升级提交（`cdb1a5d12`，单独承载）**：vendor/pi gitlink `23b38e60d` → `968e93846beaa5c881d32ed95dd8b7be072e323f`（v1.11.0 标签提交，**mode 160000 保持**，diff raw `:160000 160000`）；`PI_MIN_VENDOR_TAG` 不动（v1.5.1，pin/floor 解耦，diff 零触及 `pi_compat.py`）；唯一适配 = checkout gitlink 哨兵测试随 pin 推进（`test_this_checkout_is_gitlink_at_v1100` → `_at_v1110`）。能力快照不变（17 项，v1.11.0 下 17/17——无生产消费即不进快照先例）。
- **消费提交（`e3ba06890`）**：`directCallErrorForRegistry`（index.mjs）挂前门 7 个 `exposure:"direct"` 工具 + 手工注册的 `webgis_execute`（第 8 个常驻 active direct 面）——dump 内 `exposure:"deferred"` 且本轮未 `declared` → tool_search 激活指引（与 webgis_execute `native_wrap_rejected` 的 QA Case 6 r11 实测文案同源，**不指向代理路径**——代理拒绝已注册工具）；declared / 非注册面 / 空名 → `undefined`（回合中装载让位 + 上游默认文本零外溢）。strict 回落三条重注册路径字段保真（`base = {...registration}` 在挂点之后构造，review 第 3 项双确认）。
- **文档提交（`f1ea8cd25` + review 修复 `6ebab60bb`）**：ADR-0362；矩阵（头部 pin 表、§3 v1.11.0 六步执行记录、§4.17 H56–H63 四栏消费评估表、§5 版本历史行）；`PI_RUNTIME_CONTRACT.md` §26（C37–C41 记账 / 消费形状 / 键碰撞 / 预算不变量）；哨兵 §15（升级 + 发布说明四段逐条甄别表）/ §16（→main 复跑）。
- 新增：1 个 ADR、2 个测试文件、planning 目录全套（含哨兵两份报告原文、doctor/预算前后读数、release notes 原文归档）；修改：`vendor/pi` gitlink、`index.mjs`、checkout 哨兵测试、4 份文档。diff 共 22 文件，不含任何禁改文件。

## 升级前后读数（关键证据）

- `git -C vendor/pi describe --tags` → **`v1.11.0`**；gitlink = `968e93846beaa5c881d32ed95dd8b7be072e323f`；mode 160000 不变
- `bash scripts/build-vendor-pi.sh --reinstall` → **EXIT=0**（模型数据 = `@earendil-works/pi-ai@1.11.0` 官方 npm tarball `dist/providers/data` 提取 + SHA256SUMS 缓存播种 → `build:offline` 离线构建；check:model-data 校验通过；entry sha16 `fd2c14b2ff9aeb62`；v1.10.0 缓存条目完整备份 `vendor-build-cache/models-v1100-backup/`）
- `python scripts/pi_doctor.py`：升级前 EXIT=0 无 FAIL（`pi_doctor.baseline.txt`）→ 升级提交前 vendor 域 WARN gitlink drift（预期口径）→ **升级提交后无 FAIL**：`vendor PASS pin ok (v1.11.0-0-g968e93846b); floor v1.5.1; version 1.11.0 (entry_probe); manifest consistent; capabilities 17/17`；surface 686 tools / strict 640/686 / constrained_sampling_ratio=640/640 (100.0%)；rpc 活体事件词表全量（`pi_doctor.v1110.final.txt`）
- **预算字段与升级前逐字节一致**：doctor `tier2_budget=16910/18432 (headroom=1522, evicted=11)`、`surface_budget=31408/32768 (headroom=1360, dropped=8)`（前后两读逐字节相同）；预算 CLI 三 case tier2 headroom `18432/1522/1038`、dynamic headroom `1046/1360/1403`（`budget.baseline.txt` vs `budget.v1110.txt` 逐字节 diff 为空）
- 两份契约测试：**23 passed**（136.37s）；**coercion golden 零变化**（`git status`/`git diff` 无 golden 文件——无变化即无原因：constrained-sampling.ts 逐字节零 diff 的旁证）
- `PI_JOURNEY_E2E=1` stub 旅程：**1 passed**（28.78s）
- 哨兵复跑两份（隔离克隆，报告原文在 planning/）：→v1.11.0（隔离构建 PASS 12.55s + doctor 全 PASS + 契约 23 passed 136.52s）与 →main（main=`9df9d5dfa9` = v1.11.0-52，**无正式 tag → 未发布 rev 禁止升 pin**，隔离构建 PASS 13.18s + doctor 全 PASS）
- 发布守卫：`v1.11.0` = 正式 release tag（GitHub API `prerelease=false`、`draft=false`、published 2026-12-21T22:24:09Z）；零未发布 API 消费（消费的 `directCallError` 已随本正式版发布）

## 新能力消费评估表（四栏全表见矩阵 §4.17 H56–H63；ADR-0362 Decision 2）

| 项 | 裁决 | 一行理由（上游事实 → 宿主影响 → 实验） |
|---|---|---|
| a 决策/图像模型进 models.json | **不消费** | 宿主分类调用走直连传输（10s 硬截止 + typed 回落）；接通 vendor 需 ≥4 文件结构性改动（transport 通道 + 单例↔spawn 代生命周期重绑定 + models.json 写入器 + 用量入账改路）；宿主注入 chat 条目零回归实测；触发条件在案 |
| b `ToolDefinition.directCallError` | **消费（唯一落地）** | 正式面；前门 direct 工具常驻 active 代言 deferred 长尾；单元 4 用例 + 真实 rpc-entry 活体 2 lane 全绿 |
| c `ModelRuntime.dispose()` | 不消费 | vendor 内部生命周期（会话替换路径自调用，扩展 API 不暴露）；宿主 RPC spawn + 有序停机已有 settlement 等待；触发条件 = 进程内 SDK 嵌入 |
| d 变更项（@ 补全/normalizeUnicodeSpaces 移除/codemode 文本与描述/thinking 选择器等） | 不消费（逐项） | TUI-only 或宿主零命中（grep 实证）或 vendor 内置工具不加载；记账 C40 |
| e Claude 5.6 非 JSON Schema 关键字 schema 非严格重发 | 不消费（记录） | 与 constrained-sampling.ts 零耦合零 diff；宿主 strict 治理面不变；strict 清单重生成逐字节一致 |
| f models.json 覆盖项 headers 优先级 | 不消费 | 宿主注入 models.json 零 `headers` 使用（grep 实证） |

**strict 清单重生成**：`python -m app.services.chat.pi_strict_hygiene --dump-manifest <tmp>` EXIT=0，与提交版**逐字节一致**（strict 640/686 口径不变）；doctor surface/extension 域复跑零漂移。

## 模型数据键核对结果（WP5）

- `vendor/pi/.build-manifest.json`：`model_data_cache_key = 843110b7616ae3bb` = pin 提交聚合器 digest（sha256(`packages/ai/src/models.generated.ts`)[:16]）；
- `python scripts/model_catalog_drift_check.py`（本地等价命令）→ **`NO DRIFT: model_data_cache_key == baseline == 843110b7616ae3bb`**（EXIT=0）；
- **核对结论（键碰撞盲区）**：三版聚合器摘要相同而 v1.11.0 数据已变——该检查「键 vs 聚合器 digest」两侧同源，检不出聚合器不变而数据漂移的情形；本波升级构建的模型数据取官方 npm tarball（check:model-data 校验通过），改进建议（缓存键掺数据 digest）另行成 PR；
- **三新模型存在性**（只核对，不手改）：`claude-opus-5-6`、`claude-sonnet-5-6`（anthropic.json、opencode.json）、`gemini-helium`（google/google-vertex/google-ai-ultra/openrouter/github-copilot/radius/opencode）在构建树 `packages/ai/src/providers/data/` 全部在架。

## 回归命令与输出摘要（Test Evidence）

- Pi 对话链 + 决策辅助 + 决策日志索引 + 分叉合并：`pytest tests/unit/test_pi_event_mapper*.py tests/unit/test_pi_turn_closing*.py tests/unit/test_pi_decision*.py tests/unit/test_decision_log*.py tests/unit/test_session_fork_merge.py --no-cov -q` → **207 passed**（138.21s）
- bridge 套件 + 结构门禁 + 工具说明护栏：`pytest tests/unit/test_pi_bridge_{compat,concurrency,leak,low_review,nested_no_progress,payload_budget}.py tests/quality/test_structural_perf_gates.py tests/quality/test_tool_description_guardrail.py tests/quality/test_param_description_guardrail.py --no-cov -q` → **96 passed, 1 skipped**（31.54s；结构门禁基线值零改动）
- 双验证第二遍（关键验证跑两遍）：契约 23 + 新测试 6 + ADR 编号 12 → **41 passed**（140.36s）；`pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py -q` → **12 passed**
- 预算命令行：`python scripts/pi_tool_description_budget.py --check --report --json` 与 `--report --json` 的 stdout **恒为单个 JSON 文档**、`json.loads` 解析通过（两遍，top keys `ok/violations/param_violations/report` 与 `cases/description_top/param_description_top`）
- `bash scripts/ci-local.sh --fast`：**9/10 车道 PASS**（ruff ✓、mypy ✓〔41 文件无问题〕、dependency-bounds ✓、eslint ✓、typecheck ✓、vitest ✓、contract tier ✓〔101 passed〕、import-boundaries ✓、skills-lock + source-registry ✓）；**唯一 FAIL = debt ratchet（第 3 道），master 同态继承红灯，非本波引入**——pristine master（`/tmp/wt-baseline2` @ `5b4e8b45b`）measure 与本分支**逐项完全相同**（本分支 diff 对全局债务增量 = 0：unannotated_defs 1874 vs 基线 1866、dict_str_any 9477 vs 9474、assertless_tests 59 vs 基线 57，本波新增测试 assertless = 0）。完整违规清单与归属：
  1. `assertless_tests` +2：`tests/unit/python_exec/test_runs_queued_lease_renewer.py` L164/L429（12-20 `df23f5702` python-workbench-v4 ADR-0358 合入）；
  2. `unannotated_defs` +8：`app/services/python_exec/replay.py`（+2）与 `run_compare.py`（+5）（同上 `df23f5702`）+ `app/services/workflow_runtime/notification_delivery.py:664` `_writeback`（+1，ADR-0359 通知加固合入）；
  3. `dict_str_any` +3：`app/services/python_exec/to_workflow.py:265` `preview_flow_graph` 等（同 `df23f5702`）。
  **本波不在分支内清偿的硬约束理由**：`notification_delivery.py` 命中 `app/services/workflow_runtime/notification*.py` —— P4 自己的 DEDUP_MATRIX（`GOAL-20261222-P4-.../DEDUP_MATRIX.md`）明文标注该行 **P4「唯一所有者」**（P5 列为 `—`）且 P4 开放 PR #2504 正在修改此文件（diff 在其上方 +130 行），任务书边界「不改 P4 的占用文件（越界即不合格）」禁止本波触碰；单独修改其他非占用文件无法使 `debt_ratchet.py check` 转绿（per-file `1 > 0` 独立判红），修改 `scripts/debt_ratchet_baseline.json` 抬水位 = 放宽护栏（禁止），跨目录清偿 12-20 python_exec 历史债务超出本波授权范围并增加与在飞波的冲突面。该继承红灯的清偿归质量/主干所有者（P1 占红灯清单与质量运行器），本波如实完整披露证据不掩盖、不放宽护栏。环境补齐说明：首两跑 127 为 venv 缺 ruff（装 ruff==0.17.6 同版解决）；frontend 车道经同基线 P2 worktree 的 node_modules 符号链接补齐（package.json 与 pnpm-lock 双 diff 为空后复用）。

## 派生文件漂移清单（`refresh_derived_artifacts.py --check`，只记录不重生成）

```
refresh_derived_artifacts: 1 项漂移/失败 → ['lockfile-freshness']
[FAIL] lockfile-freshness (check)
```

- 说明（2026-12-23 二次复核根因）：本波 diff **零 requirements 变更**（`git diff --stat origin/master...HEAD -- requirements.txt requirements.lock` 为空），两个文件与 master 逐字节一致。按 `LOCKFILE_CHECK_ARGS` 等价命令只读重编译到 `/tmp/requirements.lock.fresh`（EXIT=0）后 `diff` 仅两行上游补丁版差异：`-cuda-pathfinder==1.10.1 / +cuda-pathfinder==1.10.2` 与 `-pygments==2.21.0 / +pygments==2.21.1` —— 即脚本头注明示的「**上游 PyPI 发版即红的时间耦合闸**」在锁定后新发了补丁版，属 master 同态继承，与本波无关。首跑曾因 venv 缺 `uv` 模块报 `No module named uv`，装 `uv==0.13.1`（UV_PIN 同版）后检查真实运行并输出上列结果；按任务书口径**不重生成派生文件、不改 `requirements.lock`**，其余全部检查全 PASS（openapi-snapshot/field-contract/realtime-contract/api-docs/scope-matrix/execution-catalog/mypy-ratchet/QUALITY_MANIFEST/CONTRACT_DRIFT_REPORT/QUALITY_REPORT/SECURITY_CONTROLS/CANCELLATION_COVERAGE/CHAOS_FAULT_REGISTRY/DETERMINISM/frontend-behavior/generated-artifacts/RELEASE_READINESS）。

## 同波合并模拟

> 收尾时点已开放的同波分支 = 恰三个（P2/P3/P4，P1 未推远端未开放）；以下三条均实跑 `EXIT=0`、`ok: true`。

- P2（`origin/zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45` @ `2e721fcf7`）：`python scripts/simulate_merge.py --branches zcode/p5-pi-v111-upgrade-consumption-20261222-5b4e8b45,origin/zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45 --stdout` → **EXIT=0（OK）**
- P3（`origin/zcode/p3-storymap-tour-editor-20261222-5b4e8b45` @ `e6cb858d5`）：`python scripts/simulate_merge.py --branches zcode/p5-pi-v111-upgrade-consumption-20261222-5b4e8b45,origin/zcode/p3-storymap-tour-editor-20261222-5b4e8b45 --stdout` → **EXIT=0（OK）**
- P4（`origin/zcode/p4-notification-channels-im-email-20261222-5b4e8b45` @ `00a645c49`）：`python scripts/simulate_merge.py --branches zcode/p5-pi-v111-upgrade-consumption-20261222-5b4e8b45,origin/zcode/p4-notification-channels-im-email-20261222-5b4e8b45 --stdout` → **EXIT=0（OK，`ok: true`）**
- `python scripts/check_integration_preflight.py` → **EXIT=0**（复跑仍 EXIT=0；ownership/parity/migration_heads/adr_watermark/generated 全 ok）

## Independent Review

独立对抗 review（只读 subagent，2026-12-23）：**无 P0、无 P1**；P2 ×5 全部当场清偿（`6ebab60bb`）：

| # | 发现 | 处置 |
|---|---|---|
| P2-a | 活体探针 mkdtemp 不清理 + DCE_RESULT 死断言通道 | 已修：rmSync 清理 + 删死通道 |
| P2-b | 单元 fixture 占用生产保留名 webgis_execute（生产 dump 不含该条目） | 已修：替身名 `fixture_only_tail` |
| P2-c | release notes 原文未归档 | 已修：`release-notes-v1.11.0.md` 逐字归档 planning/ |
| P2-d | dispose() 行号引用差一行 | 已修：ADR + 矩阵 H58 校准为 675-678 |
| P2-e | webgis_execute（第 8 个常驻 active direct 面）未挂 directCallError | 已修：补挂 + 契约 §26.2 措辞同步；6 测试复跑全绿 |
| 通过项 | gitlink/mode/floor/提交切分；消费语义与 vendor 契约逐条对照；strict 回落字段保真；测试诚实性；文档数字抽查 7 处与读数文件一致；边界零越界；LEDGER/DECISIONS 与实际动作一致 | 无发现 |

## 兼容性（Compatibility）

- 协议层：零变化（四文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff 自证）。
- schema/API/DB：无 schema 变更、无迁移、无新依赖（requirements/package.json/pnpm-lock 零触碰）。
- 行为变更面：模型直呼未装载 deferred 工具时的报错文本由 `Tool X not found` 变为 tool_search 激活指引（仅当任意前门 direct 工具 active——生产恒真；非宿主注册面名字仍为上游默认文本）。
- 回滚开关：revert 升级提交 `cdb1a5d12` + `bash scripts/build-vendor-pi.sh --reinstall`（v1.10.0 缓存条目从 `models-v1100-backup/` 换回）+ doctor/契约复跑（floor v1.5.1 不动，回退后仍满足下限）；消费项 revert `e3ba06890`（加性字段，无配置开关）。
- 残余风险：①模型数据缓存键碰撞盲区（WP5 记录，改进另行成 PR）；②本机网络路径下 `earendil-works/pi` git 端点陈旧镜像现象（DECISIONS D4——vendor 对象按显式 URL 走 `badlogic/pi-mono` 真身取数，不改 `.gitmodules`，不影响仓库工件；后续升级若复现按同口径处理）。

## 环境说明（本波特殊性）

- 执行前期本机 github.com git 端点对 `earendil-works/pi` 返回陈旧镜像数据（main 停在 2026-12-01、无 v1.11.0 tag、按 SHA fetch 报 "not our ref"），`badlogic/pi-mono` git 端点为真身（tag/commit 与 release 页、GitHub API、npm 元数据四方一致）——已按 D4 处置并在哨兵 §15.1 记录。
- npm ci 走 `registry.npmmirror.com` 镜像（锁定文件 integrity 校验照常）；模型数据走 pi-ai@1.11.0 官方 tarball 提取（build 脚本头注明示的官方离线通道）；v1.10.0 基线构建复用同键种子缓存（键碰撞处置见 D5）。

## CHANGELOG 条目（草稿——本波不改 `CHANGELOG.md`：该文件为并行 P1 波所有权〔任务书边界〕，草稿随合并交所有者落卷）

- `feat(pi)`: vendor Pi 升级 v1.10.0 → v1.11.0（六步正式记录，ADR-0362）；协议面零漂移（四文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff）；预算字段与升级前逐字节一致。
- `feat(pi-tools)`: 消费 v1.11.0 正式面 `ToolDefinition.directCallError`——前门 direct 工具为未装载 deferred 工具给出 tool_search 激活指引（替代 `Tool X not found`；非注册面名字保持上游默认文本）。
- `docs(pi)`: 哨兵 §15/§16（发布说明四段逐条甄别）+ 运行时契约 §26（C37–C41 记账）+ 矩阵 §4.17 消费评估表；模型数据缓存键碰撞盲区核对记录（三新模型存在性在架）。

## Out of Scope

- 不消费决策模型进生产分类调用（H56 触发条件在案，另立 goal）；不消费 ModelRuntime.dispose（C38）；不动 floor、不动能力快照（17 项）。
- 不改 `requirements*`、`frontend/package.json`、`pnpm-lock.yaml`、`.github/workflows/**`、`CHANGELOG.md`、P1–P4 占用文件；不新增迁移与旅程；`.gitmodules` 的 URL 迁移议题不在本波。
- 不缓存键改进（掺数据 digest）落地（另行成 PR）；不继续升到 main（未发布 rev 纪律）。
- 不合并 PR、不使用 CI（验收全部来自本地命令）。

## 验收声明

**未使用 CI，验收全部来自本地命令**（任务书硬规则：不读取任何 CI 运行结果或 PR 检查状态；PR 创建后不在本回合回读其检查状态）。
