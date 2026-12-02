# TESTS — 证据矩阵（GOAL-20261201-04）

环境：worktree `webgis-generated-assets-delivery-20261201T162629Z`，uv venv Python 3.12，
`requirements.txt` 全新解析 + pyarrow 26.0.1（delivery 邻接面需要，基线 venv 同有）。
命令通用前缀：`JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok ENV=development LLM_API_KEY=test-key-not-real .venv/bin/python -m pytest …`
前端：`cd frontend && pnpm exec …`

## 本线测试（全绿）

| 命令 | 结果 |
|---|---|
| `pytest tests/test_generated_files_versions.py -q --no-cov` | **12 passed**（版本锚/rotate/claim/delete/forged digest/Range/物理替换/旧 3 段票据） |
| `pytest tests/test_generated_files_producers.py -q --no-cov` | **18 passed**（上述 + R1/R2/R3 回归：外来 hint 404、展开帽、ZIP skipped、delivery 组票、pre-mint 完整性） |
| `pytest tests/test_generated_files_scale.py -q --no-cov` | **7 passed**（10/1k/10k 四源混合 + keyset 无重无漏 + 组结构 + 帽常量） |
| `pytest tests/test_generated_files_journeys.py tests/test_session_generated_files.py tests/test_generated_files_tools.py -q --no-cov` | **29 passed**（#2311 原有面零回归） |
| 合并本线六文件（最终一致化运行，R3 修复后） | **63 passed**（基线 29 → 新增 34：versions 12 + producers 18 + scale 新增 4） |

## 邻接/契约面

| 命令 | 结果 |
|---|---|
| `pytest tests/unit/api_contract/test_field_contract.py tests/quality/test_api_compatibility.py tests/unit/api_contract/test_api_v2.py` | **20 passed**（快照再生后；OpenAPI diff 0 breaking） |
| `pytest tests/quality/test_realtime_contract.py tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py tests/test_api_docs_drift.py` | **31 passed**（生成物再生成后） |
| `python scripts/check_generated_staleness.py` | **up to date**（--update 账本刷新，纯再生） |
| `pytest tests/test_api_docs_drift.py tests/test_adr_numbering_contract.py` | 5 passed + **1 failed（基线遗留：ADR 0313 撞号，master 上 batch/生成文件两线并发分配）** |
| `pytest tests/test_ownership_guard_light_525.py tests/test_session_ownership.py tests/unit/api_contract` | 79 passed + **1 failed（基线遗留：response_model 覆盖 —— print-layout/publications/cube-window 等已合并线缺 response_model；#2311 PR 同样记录 +1 基线失败）** |
| `pytest tests/test_map_export_download_auth.py tests/test_pdf_export_auth.py tests/test_temporal_journeys.py tests/delivery` | 126 passed + **2 failed（基线遗留：test_pdf_export_auth stub 缺 `constraint_layout` —— 在 #2311 worktree 同命令复现）** |

## 前端

| 命令 | 结果 |
|---|---|
| `pnpm exec vitest run components/chat/generated-files-panel.test.tsx lib/api/generated-files.test.ts lib/api/authenticated-download.test.ts --maxWorkers=1` | **45 passed**（含 2 新增组展开/诚实缺失成员用例） |
| `pnpm exec vitest run test/i18n/key-completeness.test.ts --maxWorkers=1` | **10 passed**（zh/en key 集合一致） |
| `pnpm exec eslint <本线 4 文件> --max-warnings 0` | **0 problems** |
| `pnpm exec playwright test --grep "journey-52" --workers=1` | **1 passed**（真实 chromium + mock API；组展开/版本 r2/失败成员无勾选/成员选择性收取/`file_id=batch:91:0` 铸票） |
| `pnpm run typecheck` | **基线红**：`e2e/journeys/j28-query-views.journey.ts` 缺 `mapspec`/`_cartographic_mutation_revision` 类型 —— 文件与 master 逐字一致，#2314 open PR 的 avoid-set 内；在 #2311 worktree 同命令复现 |

## 基线遗留（非本线引入，已按纪律复现，不修改）

1. `test_adr_numbers_are_unique`：0313 撞号（master 既有双文件）。
2. `test_all_json_endpoints_have_response_model`：print-layout/publications/cube-window/diagram-symbols 端点缺 response_model（已合并线）。
3. `test_pdf_export_auth_before_rendering[*-vector-pdf]`：测试 stub 缺 `constraint_layout`（已合并线 app 变更未同步该 stub；#2311 worktree 复现）。
4. 前端 typecheck j28（#2314 修复面）。
5. `requirements.lock` 与 `requirements-dev.txt` pypdf 版本冲突（#2310 后 lock 未再生）→ 本地用 requirements.txt 解析（contract.yml 注释认可）。
6. `tests/test_tool_meta_contract.py` 2 failed（Pi extension docs `index.mjs` 示例列表 / `--no-builtin-tools` 文案 —— #2311 worktree 同命令复现，Pi host 线既往变更）。
7. 仓级 ruff 25 errors 均在他人文件（lakehouse/tests 线），本线文件 0。
8. `test_import_boundaries`：`app/lib/cartography/print_layout_schema.py` 依赖
   `app.services.print_layout_authoring.pages`（#2315 制图线引入，ADR-0216 违规）。
9. `test_quality_manifest_gate`/`test_contract_drift_gate` 3 failed：描述符基线棘轮 +
   algorithm contract 悬空（moving_object/survey/network 等他人线；#2311 worktree 5 failed
   ——本线再生后报告字节一致性反而从红转绿）。
10. `test_preflight_full_pass_on_master`：ADR 0307 悬空引用（Pi 线）等基线项。

## 性能（本线）

- 10k 四源混合：过滤+分页/源 < 1.5s（实测 10k walk 20 页 ~秒级，预算沿用 #2311）。
- 大文件路径：票据 + FileResponse 流式（Range 片段重组在 versions 测试独立对账），detail 深验 ≤64MiB 预算，超预算 stat 降级。
- 组展开帽：`MAX_EXPANDED_MEMBERS=50`、`BATCH_MEMBERS_CAP=200`、`JOBS_PER_SOURCE_CAP=2000`（`truncated_sources` 披露）。
