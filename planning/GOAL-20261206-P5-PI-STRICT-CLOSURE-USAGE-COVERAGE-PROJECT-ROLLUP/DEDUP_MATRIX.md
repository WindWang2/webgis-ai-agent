# DEDUP_MATRIX — GOAL-20261206-P5（12-06 波次，基线 c8b93d7b4）

| 面 | 所有者 | 本波触碰 | 合并顺序约定 |
|---|---|---|---|
| `app/services/chat/model_runtime/{provider,strict_compat,usage_ledger}.py` | **本波** | provider 只读；strict_compat（缺省启用 + vendor 记录器）；usage_ledger（unattributed 通道 + coverage 三态 + project_usage_summary） | 无冲突 |
| `app/services/chat/pi_usage_ledger.py` / `pi_strict_hygiene.py` | **本波** | coverage 词表 / 变换安全门 + strict_upload | 无冲突 |
| `app/services/chat/pi_rpc_client.py` | 共享（P2 只改 `_stub_reader` 相关签名与 settle 事件路径；**本波只改 strict 400 分类与回落路径**） | 本波新增 `_STRICT_FALLBACK_RE` / `parse_strict_fallback_line`（~L278 区）+ `_read_stderr` 内一个解析分支（provider-obs 派发之后，**不触碰 stub/settle 路径**） | 后合并者 rebase + 重跑两方测试（`tests/unit/chat/test_pi_vendor_strict_fallback.py` + P2 的 stub/settle 套件） |
| `app/extensions/webgis-tools/index.mjs` | **本波**（manifest 同目录、扩展消费端与回落注册面） | loadStrictCleanSet 消费 strict_upload；strictUploadBase/回落状态机；after_provider_response/before_agent_start 各一处 | P1 #2365 未触此文件（docstring 扫描面已核对）；P2 不占 |
| `app/extensions/webgis-tools/strict-tool-manifest.json` | **本波** | 4 翻转 + strict_upload 字段 | 无冲突 |
| `scripts/pi_doctor.py` | **本波** | surface 域 ratio 分母 + eligible/optout 披露 | 无冲突 |
| `app/main.py` | 共享（P1 #2365 已触） | +2 行（注释 + 局部 import + include_router，project 路由注册行之后） | P1 先合并则本波 rebase 解决同区 docstring/注释漂移；本波后合并则重跑 P1 的 quality 套件 |
| `app/api/routes/project_usage.py`、`app/schemas/project_usage_schema.py` | **本波** | 新文件 | 无冲突 |
| `app/services/chat/model_runtime/session_model_service.py` | **本波**（budget_admission 合流；P1 #2365 触达该文件的 docstring 面） | budget_admission 函数体 | 后合并者 rebase |
| `app/tools/**` | **本波**（P4 12-05 波次已交付完毕，12-06 波次无人认领） | spatial_reasoning.py（入账接线） | 无冲突 |
| 未认领文件（12-06 各波占用清单之外） | **本波最小触碰** | `app/services/gis_harness/{intent.py,intent_semantic.py}`、`app/services/simulation/whatif/prescriptive_advisor.py`、`app/services/temporal_media/contracts.py`、`app/services/flow_product/contracts.py`、`app/services/plan_mode.py` | P3 占 atlas 与 frontend/e2e/journeys（未触）；P4 占 workflow_runtime/migrations/frontend workflow（未触）；temporal_media contracts 是 P4 12-05 明示「留待 contracts 所有者」的文件——12-06 波无人认领，本波以权威面注解收编（不采用 P4 警示的工具文件子类覆写方案，零复制漂移） |
| `docs/PI_UPSTREAM_COMPAT_MATRIX.md` | **本波**（只改 C20 行 + 新增 §4.7） | 见 git diff | 无冲突 |
| `docs/PI_RUNTIME_CONTRACT.md` §16/§17 | **本波** | vendor 回落 / coverage / 项目级汇总 | 无冲突 |
| OpenAPI/字段契约快照、api-docs.md、endpoint-scope-matrix.csv | 共享（**P1 #2365 派生快照基线**） | 本波重生成（新端点 1 行 + atlas preview-grid 既有漂移收拢） | 后合并者以 `API_SNAPSHOT_UPDATE=1` / `API_CONTRACT_FIELDS_UPDATE=1` / `gen_api_docs.py` / `generate_endpoint_scope_matrix.py` 重生成并重跑两方契约测试 |
| `tests/quality/**`（测试代码）、`CHANGELOG.md`、`.goal-loop-ledger.md`、`.github/workflows/**` | P1（**本波零触碰**） | — | — |
| `tests/quality/snapshots/{openapi,api_contract_fields}.json` | 派生文件（P1 #2365 亦重生成） | 本波按任务书 PR 流程命令重生成（新端点 + coverage 键名变化）——验收清单禁止清单不含派生快照，测试**代码**零触碰 | 后合并者重跑 `API_SNAPSHOT_UPDATE=1`/`API_CONTRACT_FIELDS_UPDATE=1` 两闸 |
| `agent_pi_bridge.py` | P2（**本波零触碰**） | — | — |
| `app/services/workflow_runtime/**`、`migrations/**`、`frontend/**`、`frontend/lib/i18n/messages.ts` | P4（**本波零触碰**） | 本波不新增迁移（项目级汇总只聚合既有表） | — |
| atlas 文件 | P3（**本波零触碰**；scope 矩阵中 atlas preview-grid 一行为 master 既有漂移的重生成收拢，非本波新增端点） | — | — |

**vendor gitlink / `scripts/build-vendor-pi.sh`**：零触碰（pin v1.8.0 不变）。
