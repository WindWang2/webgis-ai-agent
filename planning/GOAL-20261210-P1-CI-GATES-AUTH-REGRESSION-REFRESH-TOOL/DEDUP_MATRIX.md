# DEDUP MATRIX ｜ GOAL-20261210-P1-CI-GATES-AUTH-REGRESSION-REFRESH-TOOL

并行波占用面（12-09 口径延续）与本波实际触碰面的交叉核对。

| 文件/目录 | P2（分片收敛 B） | P3（flaky/harness） | P4（atlas/workflow 新功能） | P5（Pi） | 本波触碰 | 说明 |
|---|---|---|---|---|---|---|
| `app/api/routes/atlas_jobs.py` | — | — | 新功能所有者 | — | ✅ 仅 create/delete 2 个路由的守卫（Depends 换 `get_current_user`） | 原目标授权面；不含 P4 新功能 |
| `app/api/routes/session_model_views.py` | — | — | — | import/export 端点所有者 | ✅ 仅 import_session_endpoint 守卫 | 原目标授权面 |
| `tests/unit/atlas_batch/test_atlas_templates.py` | — | — | #2406 引入 | — | ⚠️ fixture 补 `get_current_user` override（守卫修复的必然随动，不改测试语义） | 守卫换依赖后 override 必须跟上，否则既有用例全部 401；已在 PR body 披露 |
| `tests/unit/test_portable_session.py` | — | — | — | #2405 引入 | ⚠️ fixture 补 `get_current_user` override（同上） | 同上 |
| `tests/test_atlas_template_import_auth_guards.py` | — | — | — | — | ✅ 新建（越权用例） | 本波独有 |
| `tests/test_api_auth_required.py` | — | — | — | — | ✅（本波唯一所有者；本波未改——守卫走依赖层，AST 扫描自动识别） | |
| `data/tmp_v3_tests/*_calc.tif` | ✅ 所有者 | — | — | — | ❌ 不碰 | shard 2 FileNotFoundError 归 P2 |
| `data_fabric/**`、`geocompute/**`、栅格/瓦片产品面 | ✅ | — | — | — | ❌ 不碰 | |
| `frontend/e2e/**`、`quality-e2e.yml`、`SHARD_RED_LIST.md` | — | ✅ | — | — | ❌ 不碰 | |
| `frontend/lib/map-kit/renderer.test.ts` | — | — | #2408 相关（raster/heatmap） | — | ⚠️ WP7 债务收敛：`explicit any` ×3 → 具体类型（测试文件，行为无关） | WP7 明文「12-09 波新增债务一并收敛」；PR body 披露 |
| `app/services/atlas_batch/atlas_templates.py` | — | — | #2406 引入 | — | ⚠️ WP7：`except_silent` ×1 + `unannotated_defs` ×1（注解/except 词表，行为保持） | WP7 授权；PR body 披露 |
| `app/services/chat/portable_session.py` | — | — | — | #2405 引入 | ⚠️ WP7：`except_silent` ×2（同上） | 同上 |
| `app/tools/continuation_tools.py` | — | — | — | #2405 引入 | ⚠️ WP7：`except_silent` ×1（同上） | 同上 |
| `app/agent_pi_bridge.py` | — | — | — | Pi 面所有者 | ⚠️ WP7：god_modules 收敛 −52 行（WP7 明文要求回落到 12-09 上调前值） | WP7 专项授权覆盖一般占用面；只删冗余/死代码，行为保持；PR body 披露 |
| `scripts/refresh_derived_artifacts.py` | — | — | — | — | ✅ 本波唯一所有者 | |
| `requirements.lock` | — | — | — | — | ✅ 本波唯一所有者（WP5 重编译） | |
| `scripts/debt_ratchet_baseline.json` | — | — | — | — | ✅ 本波唯一所有者（只下调） | |
| `docs/dev/endpoint-scope-matrix.csv`、`docs/api-docs.md`、`tests/quality/snapshots/**` | — | — | — | — | ✅ 本波唯一所有者（工具再生成） | |
| `docs/catalog/execution-catalog/*` | — | — | — | — | ✅（WP8 生成器再生成） | |
| `CHANGELOG.md`、`.goal-loop-ledger.md` | — | — | — | — | ✅ | |
| PR #2410（fix/local-cartography-routing） | — | — | — | — | ❌ 不碰不依赖；若先合并，rebase 后重跑刷新工具再推 | |

## 与 open PR #2410 的冲突面预判

#2410 改本地制图路由 + 端点 scope 矩阵（其分支含「按当前路由顺序刷新端点 scope 矩阵」提交）。本波也重生成 `docs/dev/endpoint-scope-matrix.csv` 与 `docs/api-docs.md`。处置：收尾 rebase 时若冲突，以「rebase 后重跑 `generate_endpoint_scope_matrix.py` / `gen_api_docs.py`」为准（派生文件永远以最终 app 状态再生成，不做手工合并）。

## 追记（WP7 dict_str_any 收敛的完整文件清单，2026-12-12 实盘）

WP7 明文授权「12-09 波合并后新增的债务一并收敛」；dict_str_any +59 的实体是 12-09 合并在函数签名/局部注解新增的 `Dict[str, Any]`。全部 126 处转换（`Dict[str, Any]`→`Dict[str, object]`，仅函数注解位，避开 pydantic 类体与 `app/schemas/**`、`app/core/**`）分布在：

`agent_swarm/specialists/cartographer.py`×15、`atlas_batch/plan_diff.py`×15、`workflow_runtime/portable.py`×13、`local_yearbook.py`×12、`tools/terrain_measurements.py`×11、`atlas_batch/atlas_templates.py`×10、`api/routes/atlas_jobs.py`×8、`tools/project_tools.py`×8、`atlas_batch/qa_report.py`×7、`lib/gis/runtime_manifest.py`×6、`chat/portable_session.py`×6、`tools/semantic_tools.py`×6、`lib/gis/tool_capability_conformance.py`×5、`gis_harness/intent_semantic.py`×4。

全部为注解位替换（运行时零行为变化；`object` 语义严于 `Any`，消费端需显式收窄）。涉及 P2 占用面的 terrain 词表语义未触碰（z_units 词表零改动）。基线联动下调见 LEDGER 第 5 轮。
