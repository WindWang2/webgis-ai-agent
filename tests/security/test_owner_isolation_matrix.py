"""跨用户访问矩阵（WP3 · 信任边界收口 2026-12-19）。

12 月各波新增了大量带资源标识的端点（Python 执行、会话分叉/合并/导出导入、
评估证据、色带模板、图集模板市场与审批、工作流调度/Hook/通知/便携/恢复/对比/
模板、项目用量、年鉴批量出图与发布回滚、场景夹具只读端点等）。本矩阵把
「匿名被拒、非归属用户被拒（403 或 404）、归属用户放行」变成表驱动断言。

Tier A（漂移守卫）：
- 端点清单由路由表自动枚举（12 月各波路由模块 × 模块内全部 router）；
- 每个带资源标识的端点必须被 MATRIX 标注归属类型——新端点漏标即测试红；
- 每条标注与路由的真实接线比对：dependant 上挂的鉴权依赖 + handler 体内的
  归属谓词调用（防标注漂移、防「标了但没接」）；
- PUBLIC_MUTATING_ALLOWLIST 钉扎（零新增：集合精确相等）。

Tier B（三主体运行时）：
- 对每个归属模型选代表性端点打真路由（pdf_export_auth 式 mini-app +
  dependency_overrides + sqlite），stub 只落在领域存储（run store、场景
  服务、发布版本列表、ProjectService 写谓词、DurableJobStore 取数），
  鉴权与归属判定走真实实现。

发现记录：
- W1-low：workflow budgets 的 PUT/DELETE 路径 project_id 未参与授权（服务
  层用 row.project_id 走 get_project_for_write，非成员仍被 404 拒绝）——
  非越权，属 API hygiene（路径与实际项目不一致时静默成功），见评审记录。
"""
from __future__ import annotations

import importlib
import inspect
import re
from typing import Dict, FrozenSet, Tuple

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# ── Tier A 数据：12 月各波路由模块与其带资源标识端点的归属标注 ────────────────

DECEMBER_MODULES = (
    "python_exec",           # #2468 工作台 v2
    "session_fork_views",    # ADR-0344 会话分叉
    "session_model_views",   # ADR-0344 模型/导出/合并
    "project_exchange",      # 工程包交换（#2469 加会话守卫）
    "eval_evidence",         # #2466 评估证据
    "ramp_editor",           # ADR-0346 色带编辑器（无资源路径段，标注见 EXTRA）
    "atlas_jobs",            # 图集任务 + 模板市场
    "atlas_jobs_v5",         # 审批/订阅/升级
    "workflow_schedules",    # #2463 调度/预算/SLA
    "workflow_hooks",        # #2463 Webhook 钩子
    "workflow_notifications",  # 通知
    "workflow_portable",     # 导出导入
    "workflow_run_recovery",  # 恢复/重跑 diff
    "workflow_compare",      # 运行对比
    "workflow_templates",    # 模板/会签/订阅
    "project_usage",         # 用量汇总
    "local_yearbook",        # 年鉴批量出图与发布回滚
    "series_production",     # 系列生产
    "publications",          # 发布与分享读者面
    "map_comparison",        # 场景夹具只读端点
    "map_comparison_scene",  # 场景读写
)

# 带「会话/项目」标识或任一资源 id 的路径段即入矩阵。
RESOURCE_PARAM_RE = re.compile(
    r"\{(session_id|project_id|run_id|job_id|publication_id|notification_id|"
    r"schedule_id|hook_id|budget_id|template_id|subscription_id|delegation_id|"
    r"candidate_id|ref_id|anchor_id|scene_ref_id|import_id|package_id|"
    r"share_code|workflow_id|series_id|revision|sla_id)\}"
)

# 归属类型 → dependant 上必须出现的鉴权依赖（子集关系）。
GUARD_EXPECTED_DEPS: Dict[str, FrozenSet[str]] = {
    # require_owned_session：匿名/他人在 404 不泄漏存在性的同一道门里拒绝。
    "session": frozenset({"require_owned_session"}),
    # 服务端 get_project_for_write/with_auth 谓词；路由级 get_current_user 强制登录。
    "project_write": frozenset({"get_current_user"}),
    "project_read": frozenset({"get_current_user", "get_current_user_optional"}),
    # owner 三元组（creator_id / owner_token / job 归属谓词），路由级强制或
    # optional+owner_token，体内谓词见 body_token。
    "job_owner": frozenset({"get_current_user", "get_current_user_optional"}),
    "publication_owner": frozenset({"get_current_user_optional"}),
    "exchange_receipt": frozenset({"get_current_user"}),
    # optional-auth + 体内 verify_session_owner（无 require_owned_session 依赖的会话读面）。
    "session_body": frozenset({"get_current_user_optional", "get_current_user"}),
    # share_code 即凭证的公开读者面（设计内公开，无鉴权依赖）。
    "public_reader": frozenset(),
}

# 归属类型 → handler 源码里必须出现的归属谓词 token（任一命中即可）。
GUARD_BODY_TOKENS: Dict[str, Tuple[str, ...]] = {
    "session": (),  # 依赖级守卫，体内 token 不要求
    "project_write": (),
    "project_read": (),
    "job_owner": (
        "get_for_owner", "_owned_series_job_stmt", "_job_param_sync",
        "_approval_target", "owner_predicate", "owner", "get_template",
    ),
    "publication_owner": ("require_owned_publication",),
    "session_body": ("verify_session_owner",),
    "exchange_receipt": ("_job_param_sync", "_authorize_project", "verify_session_owner"),
    "public_reader": (),
}

# 每条端点的归属谓词调用（handler 源码必须出现其一；空=仅依赖级守卫）。
MATRIX: Dict[Tuple[str, str, str], Tuple[str, Tuple[str, ...]]] = {
    # ── python_exec（#2468）：会话域，require_owned_session ──────────────
    ("python_exec", "POST", "/sessions/{session_id}/python/runs"): ("session", ()),
    ("python_exec", "GET", "/sessions/{session_id}/python/runs"): ("session", ()),
    ("python_exec", "GET", "/sessions/{session_id}/python/runs/{run_id}"): ("session", ()),
    ("python_exec", "GET", "/sessions/{session_id}/python/runs/{run_id}/state"): ("session", ()),
    ("python_exec", "GET", "/sessions/{session_id}/python/runs/{run_id}/outputs"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/runs/{run_id}/cancel"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/notebook/import"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/notebook/export"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/workflow"): ("session", ()),
    ("python_exec", "GET", "/sessions/{session_id}/python/workspace"): ("session", ()),
    # ADR-0354 WP5 产物直接出版（#2484 合并时漏标 —— P3 收口 2026-12-20 按真实
    # 接线补注：require_owned_session 依赖级守卫，体内无额外归属谓词）。
    ("python_exec", "POST", "/sessions/{session_id}/python/runs/{run_id}/publish"): ("session", ()),
    # ADR-0358 Python 工作台 v4 四端点（#2490 合并时漏标 —— 五路集成 2026-12-22 按
    # 真实接线补注：全部挂 require_owned_session 依赖级守卫；run_id / other_run_id
    # 经 run_store.get_run_row(db, session_id, …) 会话域守卫（compare 两次读取同门），
    # 体内无额外归属谓词——与上方 python_exec 各行同款标注）。
    ("python_exec", "GET", "/sessions/{session_id}/python/runs/{run_id}/compare/{other_run_id}"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/runs/{run_id}/env-lock"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/runs/{run_id}/replay"): ("session", ()),
    ("python_exec", "POST", "/sessions/{session_id}/python/workflow/preview"): ("session", ()),
    # ── 会话分叉/模型/导出导入（ADR-0344 + #2465）────────────────────────
    ("session_fork_views", "GET", "/chat/sessions/{session_id}/fork-tree"): ("session", ()),
    ("session_model_views", "GET", "/sessions/{session_id}/model"): ("session", ()),
    ("session_model_views", "PUT", "/sessions/{session_id}/model"): ("session", ()),
    ("session_model_views", "GET", "/sessions/{session_id}/usage"): ("session", ()),
    ("session_model_views", "GET", "/sessions/{session_id}/export"): ("session", ()),
    ("session_model_views", "POST", "/sessions/{session_id}/fork"): ("session", ("fork_session_from_turn",)),
    ("session_model_views", "GET", "/sessions/{session_id}/fork-compare"): ("session", ()),
    ("session_model_views", "POST", "/sessions/{session_id}/fork-merge"): ("session", ("merge_fork_sessions",)),
    ("session_model_views", "GET", "/sessions/{session_id}/runtime"): ("session", ()),
    ("session_model_views", "GET", "/sessions/{session_id}/pi-observability"): ("session", ()),
    # ── 工程包交换回执（#2469：任务中心同款归属谓词）────────────────────
    ("project_exchange", "GET", "/project-exchange/exports/{package_id}/receipt"): ("exchange_receipt", ("_authorize_project",)),
    ("project_exchange", "GET", "/project-exchange/jobs/{job_id}/export-receipt"): ("exchange_receipt", ("_job_param_sync",)),
    ("project_exchange", "GET", "/project-exchange/jobs/{job_id}/import-receipt"): ("exchange_receipt", ("_job_param_sync",)),
    ("project_exchange", "GET", "/project-exchange/imports/{import_id}/receipt"): ("exchange_receipt", ("_authorize_project",)),
    # ── 评估证据（#2466）────────────────────────────────────────────────
    ("eval_evidence", "GET", "/sessions/{session_id}/eval-evidence"): ("session", ()),
    ("eval_evidence", "GET", "/sessions/{session_id}/eval-evidence/visual/{product_ref}"): ("session", ()),
    # ── 图集任务（owner 三元组）──────────────────────────────────────────
    ("atlas_jobs", "POST", "/atlas/jobs/{job_id}/index-map"): ("job_owner", ("get_for_owner",)),
    ("atlas_jobs", "GET", "/atlas/jobs/{job_id}"): ("job_owner", ("get_for_owner",)),
    ("atlas_jobs", "GET", "/atlas/templates/{template_id}"): ("job_owner", ("get_template",)),
    ("atlas_jobs", "GET", "/atlas/templates/{template_id}/versions"): ("job_owner", ("lineage_versions", "get_template")),
    ("atlas_jobs", "DELETE", "/atlas/templates/{template_id}"): ("job_owner", ("delete_template", "get_template")),
    ("atlas_jobs_v5", "GET", "/atlas/jobs/{job_id}/plan-diff"): ("job_owner", ("get_for_owner",)),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/qa-report"): ("job_owner", ("get_for_owner",)),
    ("atlas_jobs_v5", "GET", "/atlas/jobs/{job_id}/qa-report-diff"): ("job_owner", ("get_for_owner",)),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/approvals/submit"): ("job_owner", ("submit_for_review", "_approval_target")),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/approvals/approve"): ("job_owner", ("do_approve", "_approval_target")),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/approvals/reject"): ("job_owner", ("do_reject", "_approval_target")),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/approvals/publish"): ("job_owner", ("do_publish", "_approval_target")),
    ("atlas_jobs_v5", "GET", "/atlas/jobs/{job_id}/approvals"): ("job_owner", ("_approval_target", "get_for_owner")),
    ("atlas_jobs_v5", "GET", "/atlas/jobs/{job_id}/approvals/countersign"): ("job_owner", ("_approval_target", "get_for_owner", "countersign_progress")),
    ("atlas_jobs_v5", "POST", "/atlas/jobs/{job_id}/approvals/delegations"): ("job_owner", ("_approval_target", "get_for_owner", "create_delegation")),
    ("atlas_jobs_v5", "DELETE", "/atlas/jobs/{job_id}/approvals/delegations/{delegation_id}"): ("job_owner", ("_approval_target", "get_for_owner", "withdraw_delegation")),
    ("atlas_jobs_v5", "POST", "/atlas/templates/{template_id}/versions"): ("job_owner", ("create_template_version",)),
    ("atlas_jobs_v5", "POST", "/atlas/templates/{template_id}/publish"): ("job_owner", ("publish_template",)),
    ("atlas_jobs_v5", "POST", "/atlas/templates/{template_id}/deprecate"): ("job_owner", ("deprecate_template",)),
    ("atlas_jobs_v5", "POST", "/atlas/templates/{template_id}/subscribe"): ("job_owner", ("subscribe_template",)),
    ("atlas_jobs_v5", "POST", "/atlas/templates/{template_id}/apply"): ("job_owner", ("owner_predicate",)),
    ("atlas_jobs_v5", "PUT", "/atlas/templates/subscriptions/{subscription_id}"): ("job_owner", ("update_subscription",)),
    ("atlas_jobs_v5", "POST", "/atlas/templates/subscriptions/{subscription_id}/upgrade"): ("job_owner", ("upgrade_subscription",)),
    # ── 工作流调度/预算/SLA（#2463；服务端 get_project_for_write/with_auth）──
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/{workflow_id}/schedules"): ("project_write", ("create_schedule",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/{workflow_id}/schedules"): ("project_read", ("list_schedules",)),
    ("workflow_schedules", "PUT", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}"): ("project_write", ("update_schedule",)),
    ("workflow_schedules", "DELETE", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}"): ("project_write", ("delete_schedule",)),
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/pause"): ("project_write", ("pause_schedule",)),
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/resume"): ("project_write", ("resume_schedule",)),
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/run-now"): ("project_write", ("run_now",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/runs"): ("project_read", ("list_schedule_runs", "runs_for_schedule")),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/{workflow_id}/schedules/{schedule_id}/preview"): ("project_read", ("preview_next",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/{workflow_id}/metrics"): ("project_read", ("workflow_metrics", "metrics")),
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/budgets"): ("project_write", ("create_budget",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/budgets"): ("project_read", ("list_budgets",)),
    ("workflow_schedules", "PUT", "/projects/{project_id}/workflows/budgets/{budget_id}"): ("project_write", ("update_budget",)),
    ("workflow_schedules", "DELETE", "/projects/{project_id}/workflows/budgets/{budget_id}"): ("project_write", ("delete_budget",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/budget-events"): ("project_read", ("list_events",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/{workflow_id}/costs"): ("project_read", ("costs", "cost_breakdown")),
    ("workflow_schedules", "POST", "/projects/{project_id}/workflows/workflow-slas"): ("project_write", ("create_sla", "upsert_sla")),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/workflow-slas"): ("project_read", ("list_slas",)),
    ("workflow_schedules", "PUT", "/projects/{project_id}/workflows/workflow-slas/{sla_id}"): ("project_write", ("update_sla",)),
    ("workflow_schedules", "DELETE", "/projects/{project_id}/workflows/workflow-slas/{sla_id}"): ("project_write", ("delete_sla",)),
    ("workflow_schedules", "GET", "/projects/{project_id}/workflows/workflow-sla-compliance"): ("project_read", ("sla_compliance", "compliance")),
    # ── 工作流 Hook（#2463；get_hook_for_admin）──────────────────────────
    ("workflow_hooks", "POST", "/projects/{project_id}/workflows/{workflow_id}/hooks"): ("project_write", ("create_hook",)),
    ("workflow_hooks", "GET", "/projects/{project_id}/workflows/{workflow_id}/hooks"): ("project_read", ("list_hooks", "get_hook_for_admin")),
    ("workflow_hooks", "POST", "/projects/{project_id}/workflows/{workflow_id}/hooks/{hook_id}/rotate"): ("project_write", ("rotate_hook", "get_hook_for_admin")),
    ("workflow_hooks", "DELETE", "/projects/{project_id}/workflows/{workflow_id}/hooks/{hook_id}"): ("project_write", ("delete_hook", "get_hook_for_admin")),
    # ── 工作流通知/便携/恢复/对比/模板 ───────────────────────────────────
    ("workflow_notifications", "GET", "/projects/{project_id}/workflow-notifications"): ("project_read", ("list_notifications",)),
    ("workflow_notifications", "POST", "/projects/{project_id}/workflow-notifications/{notification_id}/read"): ("project_write", ("mark_notification_read",)),
    ("workflow_portable", "GET", "/projects/{project_id}/workflows/export"): ("project_read", ("export_workflow", "get_project_with_auth")),
    ("workflow_portable", "POST", "/projects/{project_id}/workflows/import"): ("project_write", ("import_workflow", "get_project_for_write")),
    ("workflow_run_recovery", "POST", "/projects/{project_id}/runs/{run_id}/resume"): ("project_write", ("validate_resume_from_node_offloaded", "_require_run_in_project", "resume")),
    ("workflow_run_recovery", "POST", "/projects/{project_id}/runs/{run_id}/rerun-diff"): ("project_write", ("_require_run_in_project", "rerun_diff", "build_rerun_diff")),
    ("workflow_compare", "GET", "/projects/{project_id}/workflows/{workflow_id}/runs/compare"): ("project_read", ("get_project_with_auth", "diff_runs")),
    ("workflow_templates", "POST", "/projects/{project_id}/workflows/{workflow_id}/templates"): ("project_write", ("save_template", "save_as_template")),
    ("workflow_templates", "GET", "/projects/{project_id}/workflow-templates"): ("project_read", ("list_templates",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/instantiate"): ("project_write", ("instantiate_template",)),
    ("workflow_templates", "GET", "/projects/{project_id}/workflow-template-market"): ("project_read", ("workflow_template_market",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/publish"): ("project_write", ("publish_template", "publish_gate")),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/countersign-config"): ("project_write", ("ensure_config",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/countersign"): ("project_write", ("record_approval",)),
    ("workflow_templates", "GET", "/projects/{project_id}/workflow-templates/{template_id}/countersign"): ("project_read", ("countersign_progress",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/countersign/delegations"): ("project_write", ("create_delegation",)),
    ("workflow_templates", "DELETE", "/projects/{project_id}/workflow-templates/{template_id}/countersign/delegations/{delegation_id}"): ("project_write", ("withdraw_delegation",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/deprecate"): ("project_write", ("deprecate_template",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflow-templates/{template_id}/subscribe"): ("project_write", ("subscribe_template",)),
    ("workflow_templates", "POST", "/projects/{project_id}/workflows/{workflow_id}/revisions"): ("project_write", ("get_project_for_write", "update_workflow")),
    ("workflow_templates", "GET", "/projects/{project_id}/template-subscriptions"): ("project_read", ("list_subscriptions",)),
    ("workflow_templates", "PUT", "/projects/{project_id}/template-subscriptions/{subscription_id}"): ("project_write", ("update_subscription",)),
    ("workflow_templates", "POST", "/projects/{project_id}/template-subscriptions/{subscription_id}/upgrade"): ("project_write", ("upgrade_subscription",)),
    ("workflow_templates", "GET", "/projects/{project_id}/approval-roles"): ("project_read", ("approval_roles", "list_roles")),
    ("workflow_templates", "PUT", "/projects/{project_id}/approval-roles"): ("project_write", ("set_approval_roles", "update_roles")),
    # ── 项目用量（读守卫 get_project_with_auth）──────────────────────────
    ("project_usage", "GET", "/projects/{project_id}/usage-summary"): ("project_read", ("get_project_with_auth", "usage_summary")),
    # ── 年鉴批量出图与发布回滚（durable job / publication owner 三元组）────
    ("local_yearbook", "GET", "/yearbook/batch/{job_id}"): ("job_owner", ("get_for_owner",)),
    ("local_yearbook", "POST", "/yearbook/batch/{job_id}/publish"): ("job_owner", ("get_for_owner", "publish_from_batch")),
    ("local_yearbook", "GET", "/yearbook/publications/{publication_id}"): ("job_owner", ("_publication_for_owner", "get_for_owner")),
    ("local_yearbook", "POST", "/yearbook/publications/{publication_id}/rollback"): ("job_owner", ("_publication_for_owner", "rollback_publication")),
    # ── 系列生产（creator 谓词，#2469 强化）──────────────────────────────
    # 注：POST /series-production/submit 无资源路径段（series 在 body），
    # creator 归属在 JobOrigin 落库时由服务端写入，不入本矩阵（由
    # tests/test_api_auth_required.py 的 mutating 扫描背书其鉴权依赖）。
    ("series_production", "GET", "/series-production/jobs/{job_id}"): ("job_owner", ("_owned_series_job_stmt",)),
    # ── 发布（require_owned_publication）与分享读者面（设计内公开）─────────
    ("publications", "POST", "/publications/{publication_id}/publish"): ("publication_owner", ("require_owned_publication",)),
    ("publications", "POST", "/publications/{publication_id}/link"): ("publication_owner", ("require_owned_publication",)),
    ("publications", "DELETE", "/publications/{publication_id}/link"): ("publication_owner", ("require_owned_publication",)),
    ("publications", "POST", "/publications/{publication_id}/revoke"): ("publication_owner", ("require_owned_publication",)),
    ("publications", "GET", "/publications/{publication_id}"): ("publication_owner", ("require_owned_publication",)),
    ("publications", "GET", "/publications/sessions/{session_id}"): ("session_body", ("verify_session_owner",)),
    ("publications", "GET", "/publications/shared/{share_code}"): ("public_reader", ()),
    ("publications", "GET", "/publications/shared/{share_code}/map"): ("public_reader", ()),
    ("publications", "GET", "/publications/shared/{share_code}/layers/{layer_id}/data"): ("public_reader", ()),
    ("publications", "GET", "/publications/shared/{share_code}/layers/{layer_id}/features"): ("public_reader", ()),
    ("publications", "GET", "/publications/shared/{share_code}/summary"): ("public_reader", ()),
    # ── 场景夹具只读端点（require_owned_session）────────────────────────
    ("map_comparison", "GET", "/chat/sessions/{session_id}/map-comparison/candidates/{candidate_id}/preview"): ("session", ()),
    ("map_comparison", "GET", "/chat/sessions/{session_id}/map-comparison/candidates/{candidate_id}/refs/{ref_id}"): ("session", ()),
    ("map_comparison_scene", "PUT", "/chat/sessions/{session_id}/map-comparison/scene"): ("session", ()),
    ("map_comparison_scene", "DELETE", "/chat/sessions/{session_id}/map-comparison/scene"): ("session", ()),
    ("map_comparison_scene", "POST", "/chat/sessions/{session_id}/map-comparison/scenes"): ("session", ()),
    ("map_comparison_scene", "GET", "/chat/sessions/{session_id}/map-comparison/scenes"): ("session", ()),
    ("map_comparison_scene", "POST", "/chat/sessions/{session_id}/map-comparison/scenes/{scene_ref_id}/restore"): ("session", ()),
    ("map_comparison_scene", "GET", "/chat/sessions/{session_id}/map-comparison/checkpoints/{revision}/spec"): ("session", ()),
    ("map_comparison_scene", "GET", "/chat/sessions/{session_id}/map-comparison/anchors/{anchor_id}"): ("session", ()),
}


def _module_routers(module_name: str):
    mod = importlib.import_module(f"app.api.routes.{module_name}")
    return [(a, getattr(mod, a)) for a in dir(mod) if a.endswith("router")]


def _route_dep_names(route) -> set:
    names: set = set()

    def walk(dependant):
        for dep in dependant.dependencies:
            call = getattr(dep.call, "__name__", None)
            if call:
                names.add(call)
            walk(dep)

    walk(route.dependant)
    return names


def _enumerated_december_endpoints():
    found = {}
    for module_name in DECEMBER_MODULES:
        for _attr, router in _module_routers(module_name):
            for route in router.routes:
                if not hasattr(route, "methods"):
                    continue
                if not RESOURCE_PARAM_RE.search(route.path):
                    continue
                for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                    found[(module_name, method, route.path)] = route
    return found


def test_matrix_covers_every_resource_endpoint():
    """漂移守卫：12 月域的带资源标识端点全部被矩阵标注（新端点漏标即红）。"""
    enumerated = _enumerated_december_endpoints()
    unannotated = sorted(set(enumerated) - set(MATRIX))
    stale = sorted(set(MATRIX) - set(enumerated))
    assert not unannotated, (
        "以下端点带资源标识但未标注归属类型——请在 MATRIX 补条目或给出豁免理由："
        + ", ".join(f"{m} {p} ({f})" for f, m, p in unannotated)
    )
    assert not stale, "矩阵条目在路由表中已不存在（陈旧标注）：" + repr(stale)


def test_matrix_annotations_match_route_wiring():
    """每条标注与真实接线比对：鉴权依赖在 dependant 上、归属谓词在 handler 内。"""
    enumerated = _enumerated_december_endpoints()
    problems = []
    for key, (guard, tokens) in MATRIX.items():
        route = enumerated.get(key)
        if route is None:
            problems.append(f"{key}: 路由不存在")
            continue
        deps = _route_dep_names(route)
        expected = GUARD_EXPECTED_DEPS[guard]
        if expected and not expected & deps:
            problems.append(f"{key}: 依赖缺 {sorted(expected)}，实挂 {sorted(deps)}")
        source = inspect.getsource(route.endpoint)
        if tokens and not any(t in source for t in tokens):
            problems.append(f"{key}: handler 未调用归属谓词 {tokens}")
    assert not problems, "矩阵标注漂移：\n" + "\n".join(problems)


def test_public_mutating_allowlist_pinned_zero_growth():
    """PUBLIC_MUTATING_ALLOWLIST 零新增：集合精确钉扎（新增条目必须过审改此测试）。"""
    from tests.test_api_auth_required import PUBLIC_MUTATING_ALLOWLIST

    pinned = {
        ("auth.py", "register"), ("auth.py", "login"), ("auth.py", "refresh"),
        ("geoai.py", "prompt_segment"), ("geoai.py", "embed"), ("geoai.py", "prompt_refine"),
        ("spatial_events.py", "webhook"), ("geocompute.py", "validate_execution_plan"),
        ("workflow_hooks.py", "trigger_workflow_webhook"),
        ("pi_interactions.py", "resolve_interaction"),
        # 无状态评估/预览（无 owned 资源写面）
        ("atlas_jobs.py", "preview_atlas_grid"), ("atlas_jobs.py", "preview_atlas_corridor"),
        ("data_quality.py", "evaluate_quality"), ("data_quality.py", "autofix_dry_run"),
        ("data_quality.py", "unified_profile"),
    }
    actual = set(PUBLIC_MUTATING_ALLOWLIST)
    assert actual == pinned, (
        "PUBLIC_MUTATING_ALLOWLIST 变化："
        f"新增={sorted(actual - pinned)} 移除={sorted(pinned - actual)}"
    )


# ── Tier B：三主体运行时矩阵（mini-app + dependency_overrides + sqlite）──────
# 原则：鉴权与归属判定走真实实现（require_owned_session / verify_session_owner /
# require_owned_publication / 服务端写谓词），stub 只落在领域存储或外部服务。

OWNER_TOKEN_A = "capability-token-a"
OWNER_TOKEN_B = "capability-token-b"


def _auth_user(user_id: str | None) -> dict | None:
    return {"user_id": user_id, "org_id": None} if user_id else None


class _Principal:
    """mini-app 的主体状态（每个用例自建，不跨用例泄漏）。"""

    def __init__(self, user_id: str | None = None, token: str | None = None):
        self.user_id = user_id
        self.token = token


def _mount_principal_overrides(app: FastAPI, holder: _Principal) -> None:
    """把 optional-auth 依赖钉到 holder；强制登录依赖按 Bearer 语义模拟。"""
    from app.core.auth import (
        get_current_user_optional,
        get_current_user_optional_with_version,
    )

    async def override_optional():
        if holder.user_id is None and holder.token is None:
            return None
        return _auth_user(holder.user_id or "anonymous")

    app.dependency_overrides[get_current_user_optional] = override_optional
    app.dependency_overrides[get_current_user_optional_with_version] = override_optional


def _mount_forced_auth_overrides(app: FastAPI, holder: _Principal) -> None:
    """get_current_user：匿名（holder 无 user）→ 401，与真实 Bearer 语义一致。"""
    from app.core.auth import get_current_user

    async def override_forced():
        if holder.user_id is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return _auth_user(holder.user_id)

    app.dependency_overrides[get_current_user] = override_forced


def _headers_for(token: str | None) -> dict:
    return {"X-Session-Token": token} if token else {}


def _names(response) -> list:
    body = response.json()
    items = body if isinstance(body, list) else next(
        (v for v in body.values() if isinstance(v, list)), [])
    return [t["name"] for t in items if isinstance(t, dict)]


async def _mount_session_db(app: FastAPI):
    """sqlite Conversation 表 + get_async_db 覆盖（sess-a/sess-b/sess-anon）。"""
    from app.core.database import get_async_db
    from app.models.db_model import Conversation

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Conversation.__table__.create)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with maker() as session:
            async with session.begin():
                session.add_all([
                    Conversation(id="sess-a", user_id="user-a", owner_token=OWNER_TOKEN_A),
                    Conversation(id="sess-b", user_id="user-b", owner_token=OWNER_TOKEN_B),
                    Conversation(id="sess-anon", user_id=None, owner_token=OWNER_TOKEN_A),
                ])

    async def override_db():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_async_db] = override_db
    return engine, seed


def _session_client(app: FastAPI):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_python_exec_matrix_owner_isolation(monkeypatch):
    """python 执行面：匿名/他人 404（不泄漏存在性）、归属与 owner_token 链放行。"""
    from app.api.routes import python_exec
    from app.services.python_exec import runs as run_store

    app = FastAPI()
    app.include_router(python_exec.router, prefix="/api/v1")
    holder = _Principal()
    _mount_principal_overrides(app, holder)
    engine, _seed = await _mount_session_db(app)
    await _seed()

    cancel_calls = []

    async def fake_cancel(db, session_id, run_id):
        cancel_calls.append((session_id, run_id))
        return True, "cancelled"

    monkeypatch.setattr(run_store, "cancel_run", fake_cancel)

    async with _session_client(app) as client:
        # 匿名（无凭证无 token）
        holder.user_id, holder.token = None, None
        r = await client.post("/api/v1/sessions/sess-a/python/runs/run-1/cancel")
        assert r.status_code == 404, r.text
        r = await client.get("/api/v1/sessions/sess-a/python/workspace")
        assert r.status_code == 404, r.text
        # 非归属用户（自己也是合法登录用户，但会话不是他的）
        holder.user_id, holder.token = "user-b", None
        r = await client.post("/api/v1/sessions/sess-a/python/runs/run-1/cancel")
        assert r.status_code == 404, r.text
        r = await client.get("/api/v1/sessions/sess-a/python/workspace")
        assert r.status_code == 404, r.text
        # 归属用户（creator 链）
        holder.user_id, holder.token = "user-a", None
        r = await client.post("/api/v1/sessions/sess-a/python/runs/run-1/cancel")
        assert r.status_code == 200, r.text
        r = await client.get("/api/v1/sessions/sess-a/python/workspace")
        assert r.status_code == 200, r.text
        # 匿名会话凭 owner_token 链放行；错 token 拒
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/sessions/sess-anon/python/workspace",
                             headers=_headers_for(OWNER_TOKEN_A))
        assert r.status_code == 200, r.text
        r = await client.get("/api/v1/sessions/sess-anon/python/workspace",
                             headers=_headers_for("wrong-token"))
        assert r.status_code == 404, r.text
    assert cancel_calls == [("sess-a", "run-1")]
    await engine.dispose()


@pytest.mark.asyncio
async def test_publication_owner_matrix(monkeypatch):
    """发布作者面：require_owned_publication 三元组——404（不存在）/403（非归属）/200。"""
    import app.services.publication.service as pub_service
    from app.api.routes import publications

    app = FastAPI()
    app.include_router(publications.router, prefix="/api/v1")
    holder = _Principal()
    _mount_principal_overrides(app, holder)

    from types import SimpleNamespace as _NS

    def _row(pid, creator, token):
        import hashlib as _hashlib

        return _NS(
            id=pid, creator_id=creator,
            owner_token=_hashlib.sha256(token.encode()).hexdigest() if token else token,
            product_id="prod-1",
            status="draft", title="t", session_id=None, access="private",
            access_policy=None, contract=None, materialized=None, projection=None,
            published_at=None, revoked_at=None, service=None, share_code=None,
            share_expires_at=None, snapshot=None, spec_fingerprint=None,
            spec_revision=None, tasks=None, created_at=None, version=1,
        )

    async def fake_get_publication(db, publication_id):
        return {
            "pub-a": _row("pub-a", "user-a", None),
            "pub-anon": _row("pub-anon", None, OWNER_TOKEN_A),
        }.get(publication_id)

    async def fake_list_versions(db, product_id):
        return []

    monkeypatch.setattr(pub_service.pub_store, "get_publication", fake_get_publication)
    monkeypatch.setattr(pub_service.pub_store, "list_product_versions", fake_list_versions)

    async with _session_client(app) as client:
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/publications/pub-a")
        assert r.status_code == 403, r.text  # 存在但匿名 → 403
        r = await client.get("/api/v1/publications/pub-missing")
        assert r.status_code == 404, r.text  # 不存在 → 404
        holder.user_id, holder.token = "user-b", None
        r = await client.get("/api/v1/publications/pub-a")
        assert r.status_code == 403, r.text  # 非归属用户 → 403
        holder.user_id, holder.token = "user-a", None
        r = await client.get("/api/v1/publications/pub-a")
        assert r.status_code == 200, r.text  # 归属用户
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/publications/pub-anon",
                             headers=_headers_for(OWNER_TOKEN_A))
        assert r.status_code == 200, r.text  # 匿名 owner_token 链
        r = await client.get("/api/v1/publications/pub-anon",
                             headers=_headers_for(OWNER_TOKEN_B))
        assert r.status_code == 403, r.text  # 行存在、token 不匹配 → access_denied 403


@pytest.mark.asyncio
async def test_ramp_editor_templates_owner_matrix(tmp_path):
    """色带模板：created_by OR owner_token 归属域——他人不可见、匿名 fail-closed 空表。"""
    from app.api.routes import ramp_editor
    from app.models.ramp_editor import CartographyRampTemplate

    app = FastAPI()
    app.include_router(ramp_editor.router, prefix="/api/v1")
    holder = _Principal()
    _mount_principal_overrides(app, holder)
    _mount_forced_auth_overrides(app, holder)

    engine = create_engine(f"sqlite:///{tmp_path}/ramp.db")
    from app.models.db_model import Base as _Base

    _Base.metadata.create_all(engine, tables=[CartographyRampTemplate.__table__])

    from app.core.database import get_db
    from sqlalchemy.orm import sessionmaker as _sync_sessionmaker

    sync_maker = _sync_sessionmaker(bind=engine, expire_on_commit=False)

    async def seed():
        with sync_maker() as session:
            with session.begin():
                session.add_all([
                    CartographyRampTemplate(id="tpl-a1", created_by="user-a",
                                            owner_token=None, name="A1", method="quantile",
                                            class_count=5, breaks=[0, 1, 2, 3, 4, 5]),
                    CartographyRampTemplate(id="tpl-anon", created_by=None,
                                            owner_token=OWNER_TOKEN_A, name="ANON",
                                            method="quantile", class_count=5,
                                            breaks=[0, 1, 2, 3, 4, 5]),
                    CartographyRampTemplate(id="tpl-b1", created_by="user-b",
                                            owner_token=None, name="B1", method="quantile",
                                            class_count=5, breaks=[0, 1, 2, 3, 4, 5]),
                ])

    def override_sync_db():
        with sync_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_sync_db
    await seed()

    async with _session_client(app) as client:
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/cartography/ramp-editor/templates")
        assert r.status_code == 401, r.text  # 匿名（强制登录面）→ 401
        holder.user_id, holder.token = "user-b", None
        r = await client.get("/api/v1/cartography/ramp-editor/templates")
        assert _names(r) == ["B1"], r.text  # 只见自己的
        holder.user_id, holder.token = "user-a", None
        r = await client.get("/api/v1/cartography/ramp-editor/templates")
        assert _names(r) == ["A1"], r.text  # 未携带 token：只见 created_by 域
        r = await client.get("/api/v1/cartography/ramp-editor/templates",
                             headers=_headers_for(OWNER_TOKEN_A))
        assert sorted(_names(r)) == ["A1", "ANON"], r.text  # 双域命中
    engine.dispose()


@pytest.mark.asyncio
async def test_series_production_job_owner_matrix(tmp_path):
    """系列生产 job：durable 归属谓词（AnalysisTask.creator_id）——他人 404 不泄漏、匿名 401。"""
    from app.api.routes import series_production
    from app.models.db_model import AnalysisTask

    app = FastAPI()
    app.include_router(series_production.router, prefix="/api/v1")
    holder = _Principal()
    _mount_principal_overrides(app, holder)
    _mount_forced_auth_overrides(app, holder)

    engine = create_engine(f"sqlite:///{tmp_path}/series.db")

    def session_local_override():
        from sqlalchemy.orm import sessionmaker

        return sessionmaker(bind=engine, expire_on_commit=False)()

    from app.core import database as database_mod

    original_local = database_mod.SessionLocal
    database_mod.SessionLocal = session_local_override
    try:
        from app.models.db_model import Base

        Base.metadata.create_all(engine, tables=[AnalysisTask.__table__])
        with session_local_override() as s:
            s.add_all([
                AnalysisTask(id=101, creator_id="user-a", status="completed",
                             task_type="series_production", parameters={}),
                AnalysisTask(id=102, creator_id="user-b", status="completed",
                             task_type="series_production", parameters={}),
            ])
            s.commit()

        async with _session_client(app) as client:
            holder.user_id, holder.token = "user-a", None
            r = await client.get("/api/v1/series-production/jobs/101")
            assert r.status_code == 200 and r.json()["job"]["id"] == 101, r.text
            r = await client.get("/api/v1/series-production/jobs/102")
            assert r.status_code == 404, r.text  # 他人 job → 404 不泄漏
            holder.user_id, holder.token = None, None
            r = await client.get("/api/v1/series-production/jobs/101")
            assert r.status_code == 401, r.text  # 强制登录面匿名 → 401
    finally:
        database_mod.SessionLocal = original_local
        engine.dispose()


@pytest.mark.asyncio
async def test_yearbook_batch_job_owner_matrix(monkeypatch, tmp_path):
    """年鉴批量出图：DurableJobStore.get_for_owner 二元组——他人 404、匿名 401。"""
    from app.api.routes import local_yearbook
    from app.core.database import get_async_db, get_db
    from app.services.jobs import JobNotFound

    app = FastAPI()
    app.include_router(local_yearbook.router, prefix="/api/v1")
    holder = _Principal()
    _mount_principal_overrides(app, holder)
    _mount_forced_auth_overrides(app, holder)

    class _Job:
        id = "101"
        task_type = "yearbook_batch"
        status = "completed"
        result = {}
        result_summary = {}
        parameters = {}
        display_name = "年鉴批量"
        progress = 100
        created_at = None
        completed_at = None

    async def fake_get_for_owner(db, job_id, *, owner_id, owner_token):
        if (owner_id, owner_token) in {("user-a", None), ("anonymous", OWNER_TOKEN_A)}:
            return _Job()
        raise JobNotFound(job_id)

    monkeypatch.setattr(local_yearbook.DurableJobStore, "get_for_owner", fake_get_for_owner)

    from app.models.yearbook_publication import YearbookPublication

    pub_engine = create_engine(f"sqlite:///{tmp_path}/ybpub.db")
    from app.models.db_model import Base as _Base

    _Base.metadata.create_all(pub_engine, tables=[YearbookPublication.__table__])
    from sqlalchemy.orm import sessionmaker

    pub_maker = sessionmaker(bind=pub_engine, expire_on_commit=False)

    async def override_async_db():
        yield None

    def override_sync_db():
        with pub_maker() as session:
            yield session

    app.dependency_overrides[get_async_db] = override_async_db
    app.dependency_overrides[get_db] = override_sync_db
    # 审批投影（非矩阵主体）：空表无审批行
    import app.services.atlas_batch.approvals as approvals_mod

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(approvals_mod, "get_approval", lambda *a, **k: None)
    monkeypatch.setattr(approvals_mod, "list_events", lambda *a, **k: [])

    async with _session_client(app) as client:
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/yearbook/batch/job-1")
        assert r.status_code == 401, r.text  # 强制登录面匿名 → 401
        holder.user_id, holder.token = "user-b", None
        r = await client.get("/api/v1/yearbook/batch/job-1")
        assert r.status_code == 404, r.text  # 他人 job → 404 不泄漏
        holder.user_id, holder.token = "user-a", None
        r = await client.get("/api/v1/yearbook/batch/job-1")
        assert r.status_code == 200, r.text
        # 强制登录面：匿名即使携带 owner_token 也 401（get_current_user 先拒）
        holder.user_id, holder.token = None, None
        r = await client.get("/api/v1/yearbook/batch/job-1",
                             headers=_headers_for(OWNER_TOKEN_A))
        assert r.status_code == 401, r.text


@pytest.mark.asyncio
async def test_workflow_budget_owner_predicate_matrix():
    """预算更新谓词：服务端按 row.project_id 走 get_project_for_write。

    三主体：user-a 放行、user-b 与匿名 → PROJECT_NOT_WRITABLE（路由映射 404）。
    W1-low（非越权，记录项）：路径 project_id 未参与授权——与预算实际项目
    不一致时归属用户仍成功；授权语义以 row.project_id 为准，不产生跨项目
    写能力（写的就是该 budget 所属的项目对象）。
    """
    from types import SimpleNamespace

    from app.services.workflow_runtime import budgets as budgets_svc

    writable = {"user-a"}

    def fake_for_write(db, project_id, user_id, org_id):
        return user_id in writable

    import app.services.project_service as project_service_mod

    original = project_service_mod.ProjectService.get_project_for_write
    project_service_mod.ProjectService.get_project_for_write = staticmethod(fake_for_write)
    try:
        row = SimpleNamespace(
            id="bud-1", project_id="proj-real", threshold_micro_usd=100,
            pause_scheduling=False, enabled=True, usage_scope="scheduling",
            scope="project", workflow_id=None, updated_at=None,
        )

        class _DB:
            def get(self, model, key):
                return row if key == "bud-1" else None

            def commit(self):
                return None

            def refresh(self, obj):
                return None

        db = _DB()
        assert budgets_svc.update_budget(
            db, "bud-1", threshold_micro_usd=200, user_id="user-a",
            org_id=None).threshold_micro_usd == 200
        from app.services.workflow_runtime.budgets import BudgetError

        with pytest.raises(BudgetError) as exc_b:
            budgets_svc.update_budget(db, "bud-1", user_id="user-b", org_id=None)
        assert exc_b.value.code == "PROJECT_NOT_WRITABLE"  # 路由映射 → 404
        with pytest.raises(BudgetError) as exc_anon:
            budgets_svc.update_budget(db, "bud-1", user_id=None, org_id=None)
        assert exc_anon.value.code == "PROJECT_NOT_WRITABLE"
        # W1-low：路径 project_id 与预算实际项目不一致时，归属用户仍成功。
        assert budgets_svc.update_budget(db, "bud-1", user_id="user-a", org_id=None)
    finally:
        project_service_mod.ProjectService.get_project_for_write = original
