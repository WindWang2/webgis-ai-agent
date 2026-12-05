# DEDUP_MATRIX — 并行波次文件占用面 vs 本目标改动面

核查时点：2026-12-05，open PR = 0。

| 波次 | 独占面 | 本目标触碰？ |
|---|---|---|
| P2 | `frontend/**`、`.github/workflows/**`、`docs/cartography/renderer-parity-matrix.md`、`app/lib/cartography/component_abi.py`、`tests/cartography/test_component_variants_*`、`.goal-loop-ledger.md` | **否**（WP5 的 assertless 修复不涉 `tests/cartography/test_component_variants_*`；涉 cartography 其他测试文件——goal 11 文件清单本身就含 4 个 cartography 测试，属本目标任务书面非 P2 面） |
| P3 | `app/api/routes/atlas_jobs.py`、`frontend/components/atlas/**`、`frontend/messages/*/atlasGrid.json`、`frontend/lib/i18n/messages.ts` | 否 |
| P4 | `app/services/chat/model_runtime/provider.py`、`app/tools/**`、`app/extensions/webgis-tools/strict-tool-manifest.json`、`scripts/pi_doctor.py` | **注意**：WP5 的 assertless 清单不含 app/tools/**；debt 非 assertless 类别涉 app/tools/registry.py 但按 D2 不动 |
| P5 | `app/services/chat/model_runtime/usage_ledger.py`、`pi_usage_ledger.py`、`pi_decision_assist_transport.py`、`pi_event_mapper.py`、`session_model_views.py` | **注意**：WP4 层边界修复涉及 `app/core/signing.py`（消费方在服务层的排查需确认不触 `app/services/chat/**`——若消费方在 chat 域，采用「调用方注入」方案避开）；WP3 迁移涉 `chat_session_model_prefs` 表名但迁移文件在 `migrations/versions/**`（本目标独占）|
| 本目标 | `app/api/routes/{print_layout,diagram_symbols,map_comparison,publications,cube_window,model_authoring}.py`、`tests/unit/api_contract/**`、`migrations/versions/**`、`app/core/signing.py`、`docs/quality/XFAIL_LEDGER.md`、`CHANGELOG.md`、`app/schemas/**`（新模型）、WP5 的 19 个测试文件、methodology/capability 登记面、flag_registry | 独占 |

## 冲突预判与规避

1. WP4 signing.py 消费方若在 `app/services/chat/**` → 用注入方案，服务侧零改动（见 WP4 执行时复核）。
2. WP5 涉 `tests/unit/gis/test_platform_capabilities.py` 等 GIS 测试——不在任何并行波次占用面。
3. 派生快照（`tests/quality/snapshots/openapi.json`、`docs/api-docs.md`、`tests/quality/snapshots/api_contract_fields.json`、`docs/dev/endpoint-scope-matrix.csv`、`docs/catalog/execution-catalog/*`）由生成命令刷新；P2 若先合并需 rebase 重刷（goal 收尾协议含 rebase 步骤）。
