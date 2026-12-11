# PLAN ｜ GOAL-20261210-P1-CI-GATES-AUTH-REGRESSION-REFRESH-TOOL

九个工作包顺序推进（WP1 最高优先），每轮：读 LEDGER → 评估差距 → 单一改动 → 亲自验证 → 记账。

## WP1 鉴权回归（安全，最高优先）
- `create_atlas_template` / `delete_atlas_template`：`get_current_user_optional` → **`get_current_user`**（依赖层 401；owner-scoped 谓词不变）。理由：apply/submit 同文件先例均要求已认证用户（apply 匿名→401 typed；submit「产物下载走属主通道」）；模板无 session_id，`require_owned_session`/`verify_session_owner` 不适用；测试与 frontend 均无「匿名+owner_token 建模板」路径。`_template_owner` 内的 401 分支保留为 fail-closed 双保险。
- `import_session_endpoint`：`get_current_user_optional` → **`get_current_user`**（目标明文「必须经 get_current_user 并绑定导入者归属，不得匿名可写」）。`owner_token` 参数保留（OpenAPI 只加性）。服务层 #1109/SEC-08 的 owner_token 纪律保留给内部调用面。
- 测试 fixture 随动：`tests/unit/atlas_batch/test_atlas_templates.py`（tpl_env）、`tests/unit/test_portable_session.py`（_client）补 `get_current_user` override。
- 新建 `tests/test_atlas_template_import_auth_guards.py`：匿名 401 ×3、他人删模板 404、他人 overwrite 导入 404。PUBLIC_MUTATING_ALLOWLIST 零新增。

## WP2 scope 矩阵
`python scripts/generate_endpoint_scope_matrix.py` 重生成 CSV；`--check` + `pytest tests/test_endpoint_scope_matrix.py -q` 双绿。

## WP3 刷新工具覆盖 contract 全步骤
`scripts/refresh_derived_artifacts.py` STEPS 增加：
- auth-flags 检查（contract.yml #1417 步骤的 `pytest tests/test_endpoint_scope_matrix.py`——scope 矩阵步已含 `--check`）；
- Mypy 棘轮等价命令（production.yml「Mypy Check (allowlist ratchet)」：mypy==2.3.1 + 钉版依赖 + `python -m mypy`）；
- Lockfile Freshness 等价命令（production.yml：uv==0.13.1 从不存在临时目标重编译 + `diff -I '^#' -q`）；refresh 模式提供 `--lock` 子命令固化重编译口径。
- 更新 docs/quality/README.md 提示。

## WP4 OpenAPI / api-docs / 字段契约
`refresh_derived_artifacts.py --check` 全绿；OpenAPI 快照为显式闸，漂移时按 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py` 人工刷新；api-docs / 字段契约用工具刷新，diff 只加性。

## WP5 Lockfile 新鲜度根因
CI 命令 `uv pip compile requirements.txt -o /tmp/requirements.lock.fresh`（无 `--python-version`）vs lock 头注 `--python-version 3.12`（12-09 D7 口径）。待 subagent 审计 + 本地复现定根因；固化进 `--lock` 子命令；根因写 DECISIONS.md。

## WP6 Mypy 棘轮
等价命令（钉版依赖 + `python -m mypy`）本地复现；逐条修复新增错误；`[tool.mypy] files` 只增不减（新增干净模块）。

## WP7 Debt Ratchet 回调
- `agent_pi_bridge.py` god_modules 5216 → 回落到 ≤5164+50（理想 ≤5164），基线下调到收敛值；
- 12-09 新增债务收敛（当前实测 7 项：frontend_explicit_any +3、except_silent +4（atlas_templates/portable_session/continuation_tools）、unannotated_defs +2（atlas_jobs L876 / atlas_templates L63）、dict_str_any +59）；
- 行为保持的最小修复；`python scripts/debt_ratchet.py baseline` 只在收敛后下调。

## WP8 capabilities 富化缺口
按 execution-catalog 生成器规则补齐 143 项缺口；重生成 `docs/catalog/execution-catalog/*`；conformance + 漂移测试绿；manifest fatal 0。

## WP9 CHANGELOG 0.1.11 + 台账
- `## [0.1.11] - 2026-12-12`：条目数 = `git log --merges --first-parent b89447ec8..origin/master | wc -l`（当前 6：#2404–#2409）；沿用 0.1.10 分组格式。
- `.goal-loop-ledger.md` 为无记录 GOAL 目录补完结行（只追加）。
- PR body 披露：real-provider nightly 未 armed（`gh secret list` 空，缺 `LLM_API_KEY`，需仓库管理员设置）。

## 收尾
独立 review（subagent 只读）→ 修复 P0/P1 → `git rebase origin/master` + 重跑 refresh --check → push → `gh pr create`（不合并、不等 CI）。
