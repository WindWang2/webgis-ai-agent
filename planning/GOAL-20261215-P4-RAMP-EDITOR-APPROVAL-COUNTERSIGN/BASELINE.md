# BASELINE — GOAL-20261215-P4 色带与分级编辑器 + 审批会签与委派

- 基线：origin/master `314a441fa`（2026-12-15），开局实测未前移（`git log origin/master --first-parent -1` = 314a441fa）。
- worktree：`/home/kevin/projects/webgis/wt-20261215-p4`，分支 `zcode/p4-ramp-editor-approval-countersign-20261215-314a441f`。
- open PR：仅 P1 #2456（依赖波）；P3 PR 未开放（P3 已在本地领迁移号 **0121**，见 DEDUP_MATRIX）。
- open issue：0。
- alembic：`alembic heads` 恰 1 个 = `0120_yearbook_local_cartography`（本 worktree 无 P3 的 0121）。
- 已核对关键事实（两轮只读审计结论）：
  - 分级算法权威实现已存在：`app/lib/cartography/classify.py` `classify_values`（quantiles/equal_interval/natural_breaks/std_dev/head_tail；manual 缺位，由本波服务层补）。
  - 色带目录权威：`app/lib/cartography/palettes.py` `COLOR_PALETTES`（18 条具名）+ `app/lib/cartography/model_library.py` `PALETTE_KINDS`（sequential/diverging/qualitative/perceptual_uniform）。
  - MapSpec 写回面：`palette` = StrictStr 名字引用（1–32）；`breaks` = 2–17 条严格递增 Number；SharedExpressionConfig 另有 k∈[2,9]、len(breaks)=k+1、breaks↔domain_status 配对约束（mapspec_schema.py:1495/:1496/:1505-1522）。
  - 预览链：`compile_mapspec_to_svg_detailed`（app/services/mapspec_to_svg.py:1635）零突变纯编译。
  - 审批面：`app/services/atlas_batch/approvals.py`（draft→review→approved→published，条件 UPDATE 闭集合 + AtlasApprovalEvent 审计账）；RBAC = `app/services/workflow_runtime/approval_rbac.py`（submitter/reviewer/publisher，owner 超集，无 project_members 表——成员判定走 org/owner 谓词 + 授权行）。
  - 工作流模板审批段：RBAC 挂 `app/api/routes/workflow_templates.py`（approval-roles 面），publish/deprecate 在 `template_sharing.py`（TEMPLATE_STATUSES = draft/published/deprecated）。
  - 图集审批路由：`app/api/routes/atlas_jobs_v5.py`（prefix /atlas/jobs；四动作端点 + GET 进度；AtlasApprovalResponse 投影 + typed 错误信封）。
  - 测试惯例：服务层 fixture（tmp_path SQLite + create_all）+ 路由层双会话装配（async+sync 五件套 override）；test basename 全树唯一；pytest.mark.cartography。
  - 派生工件：`scripts/refresh_derived_artifacts.py --check`；scope 矩阵 `scripts/generate_endpoint_scope_matrix.py`（新端点 fail-loud，需 DOMAIN_RULES/显式 require_scope/OVERRIDES 覆盖）。
  - SQLite 水位：`app/core/sqlite_schema.py` `_MANAGED_WATERMARK = "0119..."`（0120 未上抬——纯加性表由 create_all 覆盖）；本波含 atlas_approvals 加列 → 必须上抬至 0122 并同步 tests/unit/test_review_migration_cutover.py 两处断言。
  - messages.ts 注册 = 1 命名空间 5 处物理行（zh import / en import / type / zh map / en map）——目标书「1 行注册」按「1 个命名空间」解释（P3 同款 5 处）。
- 本地验证环境：无 docker/Postgres；pytest 默认 SQLite lane（tests/conftest.py 钉 DATABASE_URL）；`DATABASE_URL=sqlite:///./data/webgis.db alembic upgrade head` 全链通过（round-0 实测）。venv 复用主仓 `.venv`（requirements 一致，round-0 冒烟通过）。
