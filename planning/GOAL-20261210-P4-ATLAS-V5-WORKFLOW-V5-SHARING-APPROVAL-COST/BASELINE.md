# BASELINE — GOAL-20261210-P4 图集 v5 + 工作流 v5

- 基线提交:origin/master `6c8d87af5`(prompt 写的是 `19c9039c5`,但 2026-12-12 实测 origin/master 已前移到 `6c8d87af5`,含 #2408/#2409 与 ft_us 直接 push;按协议以最新 master 为基线并重新核对事实)。
- 分支:`zcode/p4-atlas-v5-workflow-v5-sharing-approval-cost-20261210-19c9039c`
- worktree:`/home/kevin/projects/webgis/wt-20261210-p4`
- venv:Python 3.12.15(uv 管理),`pip install -r requirements-dev.txt -c requirements.lock` 已装。
- 前端:`pnpm install --frozen-lockfile` 已装;node ok。

## 基线实测(2026-12-12)

- `pytest tests/test_api_auth_required.py -q`:**1 failed, 41 passed**(失败 = `TestAllMutatingRoutesAuth::test_mutating_routes_use_auth_enforcing_depends`,即 P1 PR #2411 所辖的 create/delete_atlas_template + session import 三个路由缺口;非本波引入)。→ 处置见 DECISIONS.md D-1。
- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --collect-only -q`:**216 collected**。
- `pytest tests/unit/workflow_runtime --collect-only -q`:**567 collected**。
- `alembic heads`:恰 1 个 = `0117_atlas_templates`(SQLite 本地可跑)。
- Open PR:#2411(P1 守卫回归清零,读其守卫写法)、#2410(fix/local-cartography-routing,用户自己的分支)。

## 已核对的既有形状(引用)

- 模板:`app/models/atlas_template.py`(AtlasTemplate:policy JSON + param_schema + created_by/owner_token 双列归属);迁移 `0117_atlas_templates`(幂等 additive 模板,`_table_exists` 守卫)。
- ADR-0336:图集 v4(模板单版/版本对比 diff_atlas_plans/QA 报告 atlas_qa_report.v1 8 门/交互式索引图)+ 工作流 v4(from_node 续跑 UI/misfire 落账/调度日历/portable workflow_bundle.v1,import 三策略 skip/rename/overwrite)。
- ADR-0329 成本口径:`cost_source` 四态闭合(全 provider→provider;全 estimated→estimated;掺 unknown→mixed;空→unknown 且 cost_total_micro_usd=None);session_usage_summary = 宿主 turn + 带外 + Pi 台账合流。
- v4 PR_BODY 明示披露:「P2-1(overwrite 复导入复制调度/钩子)披露为有意语义归属后续」「跨项目共享模板市场 / 模板版本化(归属后续方向)」——即本波 WP1/WP2/WP7。
