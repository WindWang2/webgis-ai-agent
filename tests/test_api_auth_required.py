"""Security: mutating API routes must require authentication.

#618-28: the old check used ``dep in source_segment`` substring matching, so a
Depends named ``get_current_user_optional`` satisfied ``get_current_user``.
Auth deps are now matched as full AST identifiers (Name / Attribute.attr).

Coverage scans every ``app/api/routes/*.py`` public POST/PUT/DELETE/PATCH that
mutates data. Intentionally public mutating endpoints live in
``PUBLIC_MUTATING_ALLOWLIST`` with a reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROUTES_DIR = Path("app/api/routes")

# Auth-enforcing Depends(...) identifiers. A route is authenticated if it
# declares any of these as a Depends default / Annotated Depends, OR if it
# pairs get_current_user_optional with an in-body ownership check.
# - get_current_user: JWT bearer (401 on missing/invalid). Exact name — does
#   NOT match get_current_user_optional.
# - get_current_user_with_version: same, plus token_version / logout.
# - require_owned_session: get_current_user_optional + owner_token + session
#   ownership; anonymous callers cannot touch a session they do not own.
# - require_admin: get_current_user_with_version + role=admin.
# - verify_bridge_secret: Pi HTTP-callback HMAC (pi_tools.py).
AUTH_ENFORCING_DEPS = frozenset(
    {
        "get_current_user",
        "get_current_user_with_version",
        "require_owned_session",
        # Dependency factory (closure): require_scope wraps
        # get_current_user_with_version + scope check (missing scope → 403).
        "require_scope",
        "require_admin",
        "verify_bridge_secret",
    }
)

# Optional auth is NOT enforcing on its own. Combined with one of these
# in-body checks it is (anonymous session owner / project ACL).
# #1441：optional 家族 —— 无 Bearer 匿名放行，须搭配体内所有权检查。
OPTIONAL_AUTH_DEPS = frozenset(
    {"get_current_user_optional", "get_current_user_optional_with_version",
     # skill_jobs.py：缺 Bearer 可凭匿名会话能力（owner-token）走体内
     # _authorize_session/_authorize_job（verify_session_owner 同源）；
     # 无效/吊销凭证绝不静默降级匿名（_session_caller 语义）。
     "_session_caller"}
)
BODY_OWNERSHIP_CHECKS = frozenset(
    {
        "verify_session_owner",
        "_require_session",  # data_preparation.py 的会话所有权 helper（upload.py 同款纪律）
        "_verify_session_owner",  # upload.py 的会话所有权 helper
        "require_owned_session",
        "_guard_body_session",
        "get_project_with_auth",
        "authorize_session_write",
        "_durable_or_404",  # jobs.py: owner-scoped fetch, 404 if not owned
        "_verify_task_owner",  # task.py: owner-scoped fetch, 404/403 if not owned
        "revoke_project_objects",  # lakehouse.py: project owner-scoped revoke
        # ── 同族 helper 收录（2026-12-06 WP2 审计：逐一核实转发
        #    verify_session_owner 或做 owner-scoped 权威解析）────────────
        "get_for_owner",  # batch_runs.py: DurableJobStore owner-scoped fetch（非属主 404）
        "_verify_owner",  # data_import.py: 转发 verify_session_owner（upload.py 同款纪律）
        "_verify_session_access",  # dataset_readiness.py: 转发 verify_session_owner
        "resolve_file_detail",  # generated_files.py: 逐文件权威解析（无权文件不返回）
        "collect_batch",  # generated_files.py: 批次逐文件授权
        "_owned_session",  # goal_repair.py: 转发 verify_session_owner
        "_visible_series_or_404",  # map_series.py: 非属主/不可见 → 404
        "require_owned_publication",  # publications.py: publication 属主守卫
        "_authorize_session",  # skill_jobs.py: 转发 verify_session_owner
        "_authorize_job",  # skill_jobs.py: job 属主守卫
        "_verify",  # temporal_media.py: 转发 verify_session_owner
    }
)

# The shared export gate accepts a live user or verifies anonymous ownership.
# Pin its complete reviewed AST: merely calling a similarly named helper grants
# no exemption. Parse both sides with the running interpreter because ast.dump
# omits empty fields on Python 3.13 but includes them on 3.12. A hash recorded on
# 3.13 rejected the identical, safe helper on our production/CI Python 3.12.
# Keep this reference independent of the route source and review security changes
# explicitly. tests/test_pdf_export_auth.py exercises the actual ownership gate.
_EXPORT_GATE_SOURCE = '''\
async def _export_principal(user: dict, session_id: Optional[str], token: Optional[str], db: AsyncSession) -> str:
    uid = user.get("user_id") if isinstance(user, dict) else None
    if uid and uid != "anonymous":
        return str(uid)
    if not isinstance(session_id, str) or not session_id:
        raise HTTPException(status_code=401, detail="An owned session is required for anonymous export")
    from app.services.auth_history_bridge import verify_session_owner
    await verify_session_owner(db, session_id, user_id=None, owner_token=token)
    return f"session:{session_id}"
'''


def _has_verified_export_gate(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    calls = [n.value for n in ast.walk(fn) if isinstance(n, ast.Await) and isinstance(n.value, ast.Call)]
    if not any(isinstance(call.func, ast.Name) and call.func.id == "_export_principal" for call in calls):
        return False
    source = getattr(fn, "_module_source", "")
    if not source:
        return False
    helper = _get_function(source, "_export_principal")
    expected = _get_function(_EXPORT_GATE_SOURCE, "_export_principal")
    return helper is not None and ast.dump(
        helper, include_attributes=False
    ) == ast.dump(expected, include_attributes=False)

MUTATING_HTTP = frozenset({"post", "put", "delete", "patch"})

# Intentionally public mutating endpoints. Keyed (filename, function_name).
PUBLIC_MUTATING_ALLOWLIST: dict[tuple[str, str], str] = {
    ("auth.py", "register"): "public registration issues the first JWT",
    # ADR-0198 GeoAI inference face: stateless compute over the input submitted by the caller
    # (GeoPrompt artifact/points → candidates/embeddings), scoped within the session; does not touch
    # owned resources/catalogs. Anonymous-capable panel scenarios and authenticated scenarios coexist.
    ("geoai.py", "prompt_segment"): (
        "stateless session-scoped inference; no owned-resource mutation"
    ),
    ("geoai.py", "embed"): (
        "stateless session-scoped embedding; no owned-resource mutation"
    ),
    ("geoai.py", "prompt_refine"): (
        "stateless session-scoped candidate refinement rerun; no owned-resource mutation"
    ),
    # 事件面外部机器 seam：per-org HMAC 验签在函数体内完成（sha256 覆盖整个
    # raw body 含 org_id 声明；无效签名 401）——与 verify_bridge_secret 同类，
    # 静态 Depends 扫描不可见，按带理由豁免收录。
    ("spatial_events.py", "webhook"): (
        "HMAC-signed machine seam; signature verified in-body (401 on mismatch)"
    ),
    ("auth.py", "login"): "public login issues JWT",
    ("auth.py", "refresh"): "public refresh-token rotation; no access JWT yet",
    # geocompute plan validation is pure-CPU over the caller-submitted DAG:
    # no catalog/data access, response carries only derived fingerprints —
    # deliberately optional-auth (contract: test_validate_stays_optional_auth).
    ("geocompute.py", "validate_execution_plan"): (
        "stateless pure-CPU plan validation; no data/catalog access"
    ),
    # data-lifecycle V9 (ADR-0140) quality surface: stateless compute over the
    # caller-submitted payload (evaluate → derived report, dry-run → plan
    # preview, profile → stats); no owned resource is touched. Persisting
    # variants (POST /reports, /autofix/apply) stay enforcing-auth.
    ("data_quality.py", "evaluate_quality"): (
        "stateless payload evaluation; persistence goes through authed /reports"
    ),
    ("data_quality.py", "autofix_dry_run"): (
        "plan preview only — never mutates input or store"
    ),
    ("data_quality.py", "unified_profile"): (
        "stateless vector/raster profiling of the submitted payload"
    ),
    # ADR-0327 atlas 网格工作台：纯函数网格预览（docstring 自述无会话数据
    # 访问 → 无属主面）；与 geocompute.validate_execution_plan 同范式。
    ("atlas_jobs.py", "preview_atlas_grid"): (
        "stateless pure-CPU grid preview; no owned-resource access"
    ),
    # ADR-0328 corridor preview is the same closed pure-function family as
    # preview-grid: caller-supplied corridor/grid inputs only, no session or
    # owned-resource lookup. Keeping the exception explicit preserves the
    # scanner's signal for every other mutating atlas route.
    ("atlas_jobs.py", "preview_atlas_corridor"): (
        "stateless pure-CPU corridor preview; no owned-resource access"
    ),
    # Workflow hook delivery is a machine seam whose HMAC digest/signature is
    # verified in-body before enqueueing; static Depends scanning cannot see it.
    ("workflow_hooks.py", "trigger_workflow_webhook"): (
        "HMAC-signed machine seam; signature verified in-body (401 on mismatch)"
    ),
    # Pi 交互机器缝：体内做 bridge-secret 常量比较 + 签名 turn token 校验
    # （无效 → 401/403）——静态 Depends 扫描不可见，与 spatial_events.webhook
    # 同范式豁免。
    ("pi_interactions.py", "resolve_interaction"): (
        "machine seam; bridge-secret + signed turn token verified in-body "
        "(401 on mismatch)"
    ),
}


def _depends_identifiers(node: ast.AST) -> list[str]:
    """Identifier names passed to Depends(...) anywhere under ``node``.

    Matches ``Depends(name)`` and ``Depends(mod.name)`` as the full identifier
    (Name.id / Attribute.attr). Does not substring-match: ``get_current_user``
    is not found inside ``get_current_user_optional``.
    """
    names: list[str] = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        func = n.func
        is_depends = (isinstance(func, ast.Name) and func.id == "Depends") or (
            isinstance(func, ast.Attribute) and func.attr == "Depends"
        )
        if not is_depends or not n.args:
            continue
        arg = n.args[0]
        if isinstance(arg, ast.Name):
            names.append(arg.id)
        elif isinstance(arg, ast.Attribute):
            names.append(arg.attr)
        elif isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name):
            # Dependency factory: Depends(require_scope("...")). Treat the factory
            # name as an identifier, and the AUTH_ENFORCING_DEPS table determines
            # whether it is an authentication facet.
            names.append(arg.func.id)
    return names


def _fn_depends(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    names: list[str] = []
    for d in list(fn.args.defaults) + list(fn.args.kw_defaults):
        if d is not None:
            names.extend(_depends_identifiers(d))
    for arg in list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs):
        if arg.annotation is not None:
            names.extend(_depends_identifiers(arg.annotation))
    return names


def _fn_body_names(fn: ast.AST) -> set[str]:
    names: set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Name):
            names.add(n.id)
        elif isinstance(n, ast.Attribute):
            names.add(n.attr)
    return names


def _awaits_export_principal(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    calls = [n.value for n in ast.walk(fn)
             if isinstance(n, ast.Await) and isinstance(n.value, ast.Call)]
    return any(
        isinstance(call.func, ast.Name) and call.func.id == "_export_principal"
        for call in calls
    )


def _has_auth_fn(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    deps = _fn_depends(fn)
    if any(d in AUTH_ENFORCING_DEPS for d in deps):
        return True
    if set(deps) & OPTIONAL_AUTH_DEPS:
        if _awaits_export_principal(fn):
            # Pin 优先：走共享导出门（_export_principal）的路由，其鉴权
            # **只**由 pinned AST 判定 —— 体内其他名字（如 fail-open 的
            # readiness 披露块里顺带出现的 verify_session_owner）不得旁路
            # pin 比对，否则七种语义变异检测形同虚设（vector_pdf 旁路）。
            return _has_verified_export_gate(fn)
        if _fn_body_names(fn) & BODY_OWNERSHIP_CHECKS:
            return True
    return False


def _get_function(source: str, function_name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            setattr(node, "_module_source", source)
            return node
    return None


def _has_auth(source: str, function_name: str) -> bool:
    """True if the endpoint declares an auth-enforcing Depends(...) default."""
    fn = _get_function(source, function_name)
    if fn is None:
        return False
    return _has_auth_fn(fn)


def _http_methods(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    methods: set[str] = set()
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Attribute) and target.attr in {
            "get",
            "post",
            "put",
            "delete",
            "patch",
        }:
            methods.add(target.attr)
    return methods


def _mutating_routes(path: Path) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _http_methods(node) & MUTATING_HTTP:
                setattr(node, "_module_source", source)
                found.append(node)
    return found


class TestAuthDepIdentifierMatch:
    """#618-28: substring matching is a false-positive for *_optional."""

    def test_optional_dep_does_not_satisfy_get_current_user(self):
        src = (
            "from fastapi import Depends\n"
            "async def add_document(user=Depends(get_current_user_optional)):\n"
            "    return None\n"
        )
        assert not _has_auth(src, "add_document")

    def test_exact_get_current_user_counts(self):
        src = (
            "from fastapi import Depends\n"
            "async def add_document(user=Depends(get_current_user)):\n"
            "    return None\n"
        )
        assert _has_auth(src, "add_document")

    def test_with_version_counts(self):
        src = (
            "from fastapi import Depends\n"
            "async def add_document(user=Depends(get_current_user_with_version)):\n"
            "    return None\n"
        )
        assert _has_auth(src, "add_document")

    def test_optional_plus_verify_session_owner_counts(self):
        src = (
            "from fastapi import Depends\n"
            "async def cancel_job(user=Depends(get_current_user_optional)):\n"
            "    await verify_session_owner(db, session_id, user_id=user['user_id'])\n"
        )
        assert _has_auth(src, "cancel_job")


class TestKnowledgeAuth:
    """Knowledge CRUD endpoints must require authentication."""

    @pytest.fixture
    def source(self):
        with open("app/api/routes/knowledge.py") as f:
            return f.read()

    def test_add_document_requires_auth(self, source):
        assert _has_auth(source, "add_document"), "add_document has no auth dependency"

    def test_list_documents_requires_auth(self, source):
        assert _has_auth(source, "list_documents"), "list_documents has no auth dependency"

    def test_semantic_search_requires_auth(self, source):
        assert _has_auth(source, "semantic_search"), "semantic_search has no auth dependency"

    def test_delete_document_requires_auth(self, source):
        assert _has_auth(source, "delete_document"), (
            "delete_document has no auth dependency - any anonymous user can delete docs"
        )

    def test_retrieve_context_requires_auth(self, source):
        assert _has_auth(source, "retrieve_context"), "retrieve_context has no auth dependency"

    def test_imports_auth_dependency(self, source):
        """Module must import an auth-enforcing dependency (exact identifier)."""
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.name)
        assert imported & AUTH_ENFORCING_DEPS, (
            "knowledge.py does not import an auth-enforcing dependency"
        )


class TestTaskAuth:
    """Task endpoints must require authentication."""

    @pytest.fixture
    def source(self):
        with open("app/api/routes/task.py") as f:
            return f.read()

    def test_get_task_requires_auth(self, source):
        assert _has_auth(source, "get_task"), (
            "get_task has no auth - any user can inspect any task"
        )

    def test_list_tasks_requires_auth(self, source):
        # list_tasks is guarded by require_owned_session, which composes
        # get_current_user_optional + session-ownership verification: an
        # anonymous caller cannot list another session's tasks (audit S33).
        assert _has_auth(source, "list_tasks"), (
            "list_tasks has no auth - returns all tasks across sessions"
        )

    def test_cancel_task_requires_auth(self, source):
        assert _has_auth(source, "cancel_task"), (
            "cancel_task has no auth - any user can cancel any task"
        )

    def test_imports_auth_dependency(self, source):
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.name)
        assert imported & AUTH_ENFORCING_DEPS, (
            "task.py does not import an auth-enforcing dependency"
        )


class TestReportAuth:
    """Report endpoints must require authentication (except shared view)."""

    @pytest.fixture
    def source(self):
        with open("app/api/routes/report.py") as f:
            return f.read()

    def test_create_report_requires_auth(self, source):
        assert _has_auth(source, "create_report"), "create_report has no auth"

    def test_list_reports_requires_auth(self, source):
        assert _has_auth(source, "list_reports"), (
            "list_reports has no auth - any user can list all reports"
        )

    def test_get_report_requires_auth(self, source):
        assert _has_auth(source, "get_report"), "get_report has no auth"

    def test_download_report_requires_auth(self, source):
        assert _has_auth(source, "download_report"), "download_report has no auth"

    def test_create_share_link_requires_auth(self, source):
        assert _has_auth(source, "create_share_link"), (
            "create_share_link has no auth - any user can share any report"
        )

    def test_imports_auth_dependency(self, source):
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.name)
        assert imported & AUTH_ENFORCING_DEPS, (
            "report.py does not import an auth-enforcing dependency"
        )


class TestAllMutatingRoutesAuth:
    """Every mutating route in app/api/routes/*.py is auth-enforcing or allowlisted."""

    def test_mutating_routes_use_auth_enforcing_depends(self):
        missing: list[str] = []
        allowlisted_seen: set[tuple[str, str]] = set()
        scanned = 0
        for path in sorted(ROUTES_DIR.glob("*.py")):
            if path.name == "__init__.py":
                continue
            for fn in _mutating_routes(path):
                scanned += 1
                key = (path.name, fn.name)
                if key in PUBLIC_MUTATING_ALLOWLIST:
                    allowlisted_seen.add(key)
                    continue
                if not _has_auth_fn(fn):
                    missing.append(f"{path.name}:{fn.name}")
        assert scanned > 0, "scanner found no mutating routes — AST walk broke"
        unused = set(PUBLIC_MUTATING_ALLOWLIST) - allowlisted_seen
        assert not unused, f"allowlist entries do not match a mutating route: {sorted(unused)}"
        assert not missing, (
            "mutating POST/PUT/DELETE/PATCH without an auth-enforcing Depends "
            f"(get_current_user / require_owned_session / require_admin / "
            f"verify_bridge_secret, or get_current_user_optional + ownership "
            f"check). Allowlist with a reason if intentionally public: {missing}"
        )

    def test_allowlist_reasons_are_nonempty(self):
        for key, reason in PUBLIC_MUTATING_ALLOWLIST.items():
            assert reason.strip(), f"{key} allowlist reason is empty"


def test_export_helper_name_alone_cannot_authorize_a_route():
    source = "async def export(user=Depends(get_current_user_optional_with_version)):\n    return await _export_principal(user, sid, token, db)\n"
    assert not _has_auth(source, "export")


@pytest.mark.parametrize("route", ["export_map_as_pdf", "export_map_as_vector_pdf"])
def test_export_helper_security_body_is_pinned(route):
    source = (ROUTES_DIR / "map.py").read_text()
    assert _has_auth(source, route)


@pytest.mark.parametrize("route", ["export_map_as_pdf", "export_map_as_vector_pdf"])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('if uid and uid != "anonymous":', 'if uid:'),
        ('if uid and uid != "anonymous":', 'if True:'),
        ('if not isinstance(session_id, str) or not session_id:', 'if False:'),
        (
            'await verify_session_owner(db, session_id, user_id=None, owner_token=token)',
            'await ignored_probe(db)',
        ),
        (
            'await verify_session_owner(db, session_id, user_id=None, owner_token=token)',
            'verify_session_owner(db, session_id, user_id=None, owner_token=token)',
        ),
        ('user_id=None, owner_token=token)', 'user_id="other-user", owner_token=token)'),
        ('user_id=None, owner_token=token)', 'user_id=None, owner_token=None)'),
        (
            'from app.services.auth_history_bridge import verify_session_owner',
            'return "unchecked"\n    from app.services.auth_history_bridge import verify_session_owner',
        ),
    ],
    ids=[
        "anonymous-is-not-a-user", "unconditional-user", "missing-session",
        "missing-check", "unawaited-check", "wrong-user", "missing-token", "early-return",
    ],
)
def test_export_helper_security_mutations_fail_closed(route, before, after):
    source = (ROUTES_DIR / "map.py").read_text()
    assert before in source, "mutation must change the production helper"
    tampered = source.replace(before, after, 1)
    assert not _has_auth(tampered, route)


def test_export_helper_pin_ignores_formatting_only():
    source = (ROUTES_DIR / "map.py").read_text()
    formatted = source.replace(
        '    uid = user.get("user_id")',
        '    # Formatting is not an auth change.\n    uid = user.get( "user_id" )', 1,
    )
    assert formatted != source
    assert _has_auth(formatted, "export_map_as_pdf")
