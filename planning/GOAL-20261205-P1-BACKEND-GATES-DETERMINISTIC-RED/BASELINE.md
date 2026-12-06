# BASELINE — P1 后端门禁确定性红灯清零

- 日期：2026-12-05 ｜ 基线：origin/master `fdb208fb4`（merge #2354）
- worktree：`/home/kevin/projects/webgis/wt-20261205-p1`，分支 `zcode/p1-backend-gates-deterministic-red-20261205-fdb208fb`
- venv：复制自 `wt-20261204-p1`（Python 3.12.15；requirements-dev.txt 与 requirements.lock 与基线逐字节一致，diff 为空），无 editable 安装残留，import 验证通过
- open PR（核查时）：0 ✓；contract run 47531752689（`fdb208fb`）= failure（第一道闸 OpenAPI 快照字节一致）；CI/CD Pipeline run 47531752645 = pending；d73b0d47d 完整 run 47507562442 已读（Code Quality Check 失败日志取证）

## 环境事实（本地验证口径）

- 本机无 docker、无 postgres server（仅 psql 客户端）。CI DB Migration Gate（PostGIS）的测试本体 `tests/test_deploy_migration_wiring.py` 用 SQLite 跑迁移链 drift check（`monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/fresh.db")`），`alembic upgrade head` 本地以 SQLite 验证；真实 PostGIS 由 CI lane 负责（记 DECISIONS D2）。
- pytest 统一 env（对齐 CI Backend lane）：`JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok / ENV=development / LLM_API_KEY=test-key-not-real / ADS_FORCE_OFFLINE=1`（写入 worktree `.env`，gitignored）。

## 红灯基线（本地复现，2026-12-05）

| 红灯 | 本地复现 | 备注 |
|---|---|---|
| contract 闸1 OpenAPI 快照 | 待复现（CI 已证） | `tests/quality/test_api_compatibility.py::test_snapshot_matches_and_no_breaking_changes` 字节一致闸 |
| response_model ×22 | 待复现 | `test_response_model_coverage.py:22` |
| xfail 台账 9≠10 | 待复现 | 两 job 口径互异；reason 含「WP2」 |
| 迁移缺 2 表 + 1 索引 | 待复现 | `test_deploy_migration_wiring.py:545`、`test_sqlite_fk_noop_contract.py`、`test_pi_model_builder_journey.py` |
| 层边界 signing.py:125 | 待复现 | 唯一违例 |
| 热路径 GIS_* flag 未登记 | 待复现 | |
| debt_ratchet assertless | **已复现**：`check` exit 1，assertless_tests 19 文件超基线（goal 列的 11 文件 + 12-04 五合并 PR 新增 8 文件），总量 133 > 110 | 其余类别（frontend/except/god/unannotated/dict_str_any）在 d73b0d47d 的 CI 已红（380 条，全类别），属跨波陈债，见 DECISIONS D3 |
| methodology event_table 悬空 | 待复现 | `tests/unit/gis/methodology/test_graph.py` 4 ERROR |
| raster_sampling KeyError 'seen' | 待复现 | |
| project_runtime_routes 403≠404 ×5 | 待复现 | INSUFFICIENT_SCOPE |

## 关键审计输入（只读 subagent A，已回收）

- 22 端点**无一为 StreamingResponse/FileResponse/二进制**：print_layout 2 + diagram_symbols 3 = 直接 dict；publications 作者面 8 = `ApiResponse.ok(...)` 实例；publications 读者面 5 + map_comparison ref + cube open/compare = 直接构造 `Response`/`JSONResponse`（response_model 挂上后 docs-only，不参与序列化）。
- 豁免判定：`(method, full_path) in EXCLUSIONS` + status_code ∈ (204,304)；`test_exclusions_ledger_only_non_json` 要求理由非空。
- 范式：`ApiResponse`（`app/models/api_response.py:9-43`，code/success/message/data）；`print_layout_schema.py` 全 `extra="allow"` 逐字段镜像；model_authoring.py 路由文件内 route-local `extra="forbid"`。
