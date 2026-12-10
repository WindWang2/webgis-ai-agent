# DEDUP_MATRIX — GOAL-20261209-P5（基线 `b89447ec8`，2026-12-10）

并行波占用面（任务书 + `gh pr list` 实测 #2404）对照本波 30+ 文件清单。

| 并行波 | 占用面 | 本波触碰？ | 交集判定 |
|---|---|---|---|
| P1（#2404 OPEN） | 派生文件（generated-artifacts.json）、lock、`CHANGELOG.md`、`.goal-loop-ledger.md`、OpenAPI/api-docs 门禁工具 | 否（本波禁改 CHANGELOG/lock/共享 ledger；契约快照只重生成字段契约与 OpenAPI 快照既有命令，非 P1 的派生文件刷新工具面） | 零交集；合并顺序 P1 先行则本波 rebase 消化 |
| P2 | 分片 1/3/4：`app/tools/categories.py` 登记面、`index.mjs` 示例名段、运行时清单测试 | 否（`categories.py` 与 `index.mjs` 双禁区；manifest 重生成走 `pi_strict_hygiene --dump-manifest`，不触登记面） | 零交集 |
| P3 | `test_pi_extension_hardening`（可能触 `index.mjs` before_agent_start 段）、既有旅程、j30/j7 chat 组件 | 否（本波只改 `frontend/components/chat/continuation-panel*`；P3 只改 j30/j7 相关组件） | 零交集 |
| P4 | atlas 文件、`workflow_runtime/**`、`frontend/components/{atlas,workflow}/**`、`frontend/lib/i18n/messages.ts` | 否（本波 i18n 只加 `frontend/messages/{zh-CN,en-US}/chat.json` 键——messages.ts 是 namespace 注册表不是键清单，不触） | 零交集 |

## 本波文件清单（预算）

**新增**：`app/services/chat/model_runtime/fallback_signal_corpus.py`、`app/services/chat/portable_session.py`、`tests/unit/chat/test_fallback_signal_precision.py`、`tests/unit/chat/test_total_from_provider_states.py`、`tests/unit/chat/test_portable_session.py`、`tests/unit/test_pi_restore_entry_points.py`（工具动作+runtime）、`docs/adr/0337-*.md`、planning/ 7 文件、SENTINEL_REPORT.md。
**修改**：`app/tools/continuation_tools.py`、`app/api/routes/session_model_views.py`、`app/tools/strict_schema_types.py`（+深层 2 工具定义文件）、`app/extensions/webgis-tools/strict-tool-manifest.json`（生成物）、`app/services/chat/continuation_checkpoint.py`（residual 翻转）、`scripts/pi_doctor.py`、`tests/integration/test_pi_provider_fixture_gate.py`（F4 三态）、`tests/unit/test_strict_tool_manifest.py`（锚点）、`tests/unit/test_pi_continuation_restore.py`（wired 翻转）、`frontend/components/chat/continuation-panel{.tsx,.test.tsx}`、`frontend/messages/{zh-CN,en-US}/chat.json`、`docs/PI_UPSTREAM_SENTINEL.md`、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（C20 行 + §4.9）、`docs/PI_RUNTIME_CONTRACT.md`（§19）、`tests/unit/api_contract/` 快照（既有命令重生成）。

**禁区硬核对**（收尾逐条 grep）：`index.mjs`、`app/tools/categories.py`、`app/services/workflow_runtime/**`、atlas、`frontend/e2e/**`、`.github/workflows/**`、`CHANGELOG.md`、`vendor/pi` gitlink、`scripts/build-vendor-pi.sh`。
