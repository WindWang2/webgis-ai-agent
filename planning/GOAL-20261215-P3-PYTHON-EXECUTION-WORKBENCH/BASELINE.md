# BASELINE — GOAL-20261215-P3 Python 执行工作台

- 基线 commit：origin/master `314a441fa`（2026-12-15，与目标说明一致，实测确认未前移）
- worktree：`/home/kevin/projects/webgis/wt-20261215-p3`
- 分支：`zcode/p3-python-execution-workbench-20261215-314a441f`
- venv：复用主仓 `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（Python 3.12.15，pytest/fastapi/sqlalchemy/alembic 就绪；pytest.ini `pythonpath=.` 使 worktree 生效）
- 前端：pnpm install --frozen-lockfile 成功（2026-12-16）

## 开局三读结论（2026-12-16）

1. `git log origin/master --first-parent --oneline -10`：头=314a441fa（#2455 hotfix lock-sync）。无新提交。
2. `gh pr list --state open` / `gh issue list --state open`：均为空（0 PR / 0 issue）。
3. 相关文档已读：
   - `app/services/python_exec/runner.py`（917 行）：`run_python_in_session(session_id, code/script_path/save_as/args/input_refs/timeout_s/attach_preview_image/register_geojson_ref, limits)` 是唯一入口；内部 `session_workspace_lock` 串行化、`ensure_workspace`、配额检查、沙箱子进程（`_sandbox_entry.py`，-I -B utf8、新会话/进程组、rlimit、flood/timeout 守卫）、stdout/stderr 有界捕获、`_sanitize_public_error` 脱敏、成功路径 `collect_and_register_outputs` 产物登记。
   - `app/services/python_exec/artifacts.py`：`collect_and_register_outputs(pre_snapshot, post_snapshot, …)` → `ArtifactCollectionResult(created_files, modified_files, artifacts[ExportedArtifact], geojson_refs, result_images)`；产物经 export_storage 持久化 + `artifact_registry.register_artifact(producer_tool="execute_python")` + GeoJSON FeatureCollection 自动注册 session ref（≤5MB/≤5000 features）+ 首个 PNG/JPEG 预览（≤2MB b64）。
   - `app/services/python_exec/models.py`：`PythonExecLimits`（timeout 1..120 默认 30、code 256KiB、workspace 100MB/200 files、单产物 25MB、staged input 50MB）。
   - `app/services/python_exec/workspace.py`：`resolve_workspace_path` fail-closed（拒绝 `..`、绝对路径、盘符/UNC、NUL、`_inputs`/`__pycache__` 内部目录、symlink/junction 越界）；`list_files`/`read_text_file`/`write_text_file`/`delete_file` 均返回 `WorkspaceActionResult`；`workspace_snapshot` 差分快照。
   - `app/services/python_exec/staging.py`：`stage_inputs` 按 ref 解析会话资产（`ref:*` → session_data_manager.get；`upload:N` → UploadRecord），fail-closed（INPUT_REF_NOT_FOUND / UPLOAD_NOT_FOUND / STAGING_LIMIT_EXCEEDED），序列化入 `_inputs/`（geojson/csv/json），写 `_inputs/manifest.json`。**WP3 输入引用核心已在服务面，路由透传 input_refs 即可**。
   - `app/tools/python_tools.py`：`execute_python` 校验口径 = code/script_path 二选一、save_as 仅配 code、code 尺寸上限；错误分类 `_classify_error_type`；本目标只读复用不改动。
   - `tests/test_api_auth_required.py`：mutating 路由必须声明 AUTH_ENFORCING_DEPS（`require_owned_session` 等）；PUBLIC_MUTATING_ALLOWLIST 零新增（扫描 app/api/routes/*.py 的 POST/PUT/DELETE/PATCH）。
   - `scripts/generate_endpoint_scope_matrix.py`：域规则 `"sessions": ("session:read", "session:write")` 已存在（:159），我的路径 `/api/v1/sessions/{session_id}/python/...` 归一化后首段 `sessions` 自动推导，无需改 DOMAIN_RULES；矩阵由 `refresh_derived_artifacts.py` 再生成。
   - `scripts/refresh_derived_artifacts.py`：--check 覆盖 OpenAPI 显式闸（漂移跑 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`）、field-contract-snapshot（`API_CONTRACT_FIELDS_UPDATE=1`）、realtime-contract-snapshot、docs/api-docs.md、endpoint-scope-matrix.csv 等。
   - `migrations/.alloc.json` + `scripts/alloc_migration.py`：领号需先在 segments 登记段位再 `--alloc`。当前链 head = `0120_yearbook_local_cartography`（无子），本目标取 **0121**（段位 `zcode/p3-python-execution-workbench-20261215-314a441f`）。
   - 迁移范式：`migrations/versions/0120_yearbook_local_cartography.py`（_table_exists/_index_exists 幂等守卫、String(36) PK、Boolean server_default=sa.false()、CheckConstraint 闭词表）。
   - 模型范式：`app/models/yearbook_publication.py`（naive UTC DateTime `default=_utcnow`、`updated_at onupdate`、Index/CheckConstraint 于 __table_args__）。

## ADR 编号

- 本目标：**ADR-0345**（当前最大 0344，空闲确认）。
