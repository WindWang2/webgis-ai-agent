"""端点 scope 矩阵 CI 校验（ADR-0139 P3 门禁）。

三重保证：

1. **100% 覆盖**：``app.main.app`` 的每个 (method, path) 都必须出现在
   ``docs/dev/endpoint-scope-matrix.csv``——新增端点不带矩阵行 = 红；
2. **词汇表封闭**：矩阵中的 scope 必须在 ``app/core/scopes.SCOPES``；
3. **无陈旧行**：矩阵中的路由必须真实存在于 app——删除端点不清矩阵 = 红。
4. **写 scope 已接线**：矩阵声明的 ``ENFORCED_WRITE_SCOPES`` 必须出现在
   对应路由的依赖树中（F-SEC-01）。

重新生成：``python scripts/generate_endpoint_scope_matrix.py``（推导歧义
项用 OVERRIDES 钉住；矩阵的 diff 即权限面变更的评审面）。
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

REPO = Path(__file__).resolve().parents[1]
MATRIX = REPO / "docs" / "dev" / "endpoint-scope-matrix.csv"


def _iter_api_routes(routes, prefix=""):
    """递归展开（FastAPI 0.140+ 的 _IncludedRouter 不再平铺进 app.routes）。"""
    for route in routes:
        if isinstance(route, APIRoute):
            if route.methods:  # websocket 等无 methods 的路由跳过
                yield route, prefix + route.path
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            ctx = getattr(route, "include_context", None)
            sub_prefix = prefix + (getattr(ctx, "prefix", "") or "")
            yield from _iter_api_routes(original.routes, sub_prefix)
            continue
        sub = getattr(route, "routes", None)
        if sub is not None:
            yield from _iter_api_routes(sub, prefix + (getattr(route, "path", "") or ""))


def _app_routes() -> set[tuple[str, str]]:
    from app.main import app

    out = set()
    for route, path in _iter_api_routes(app.routes):
        for method in route.methods:
            if method == "HEAD":
                continue
            out.add((method, path))
    return out


def _matrix_rows() -> dict[tuple[str, str], str]:
    with MATRIX.open(newline="", encoding="utf-8") as f:
        return {
            (r["method"], r["path"]): r["scope"]
            for r in csv.DictReader(f)
        }


def test_matrix_file_exists():
    assert MATRIX.exists(), (
        "docs/dev/endpoint-scope-matrix.csv 缺失 —— 用 "
        "scripts/generate_endpoint_scope_matrix.py 重新生成"
    )


def test_every_route_is_in_matrix():
    routes = _app_routes()
    matrix = _matrix_rows()
    missing = sorted(routes - set(matrix))
    assert not missing, (
        f"{len(missing)} 个端点未进 scope 矩阵（新增端点必须标注 scope）：\n"
        + "\n".join(f"  {m} {p}" for m, p in missing[:20])
    )


def test_matrix_scopes_are_in_vocabulary():
    from app.core.scopes import SCOPES

    matrix = _matrix_rows()
    unknown = {p: s for (m, p), s in matrix.items() if s not in SCOPES}
    assert not unknown, (
        f"矩阵含词汇表外 scope（封闭词表见 app/core/scopes.py）：{unknown}"
    )


def test_matrix_has_no_stale_rows():
    routes = _app_routes()
    matrix = _matrix_rows()
    stale = sorted(set(matrix) - routes)
    assert not stale, (
        f"{len(stale)} 个矩阵行在 app 中已不存在（陈旧矩阵误导评审）：\n"
        + "\n".join(f"  {m} {p}" for m, p in stale[:20])
    )


def test_admin_flagged_rows_use_admin_scopes():
    """auth_admin=Y 的行 scope 必须是 admin:* 或 geocompute:admin
    （require_admin 面与矩阵标注一致性；防止推导漂移）。"""
    with MATRIX.open(newline="", encoding="utf-8") as f:
        bad = [
            (r["method"], r["path"], r["scope"])
            for r in csv.DictReader(f)
            if r["auth_admin"] == "Y"
            and not r["scope"].startswith("admin:")
            and r["scope"] != "geocompute:admin"
        ]
    assert not bad, f"require_admin 端点未标 admin scope: {bad[:10]}"


def test_require_scope_dependency_rejects_unknown_scope():
    """require_scope 对词汇表外 scope 是编程错误（fail-loud）。"""
    from app.core.scopes import require_scope

    with pytest.raises(ValueError):
        require_scope("not:a-scope")



def test_auth_user_flag_matches_get_current_user_dependency():
    """#1417: auth_user=Y iff route directly Depends(get_current_user*)."""
    from app.main import app
    from app.core import auth as auth_mod
    from app.api.routes.cockpit import _user_with_db_role

    auth_callables = {
        getattr(auth_mod, name)
        for name in (
            "get_current_user",
            "get_current_user_optional",
            "get_current_user_with_version",
            "get_current_user_optional_with_version",
        )
        if callable(getattr(auth_mod, name, None))
    }
    # cockpit 的 _user_with_db_role 直接包 Depends(get_current_user) 并叠加
    # admin claim 的 DB role 复核（深度评审：降级即时生效）——对调用方而言
    # 与 get_current_user 同强度的 bearer 依赖，auth_user 照记 Y。
    auth_callables.add(_user_with_db_role)
    route_auth: dict[tuple[str, str], bool] = {}
    for route, path in _iter_api_routes(app.routes):
        dependant = getattr(route, "dependant", None)
        flagged = False
        if dependant is not None:
            for dep in getattr(dependant, "dependencies", []) or []:
                if getattr(dep, "call", None) in auth_callables:
                    flagged = True
                    break
        for method in route.methods:
            if method == "HEAD":
                continue
            route_auth[(method, path)] = flagged

    mismatches = []
    with MATRIX.open(newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            key = (r["method"], r["path"])
            expected = "Y" if route_auth.get(key, False) else "N"
            if r["auth_user"] != expected:
                mismatches.append((key, r["auth_user"], expected))
    assert not mismatches, (
        "auth_user flag drift vs get_current_user dependency "
        f"({len(mismatches)}): "
        + "; ".join(
            f"{m} {p}: matrix={have} route={want}"
            for (m, p), have, want in mismatches[:20]
        )
    )


def test_geoai_routes_require_auth_user():
    """Regression for #1379/#1417: /geoai/* must be auth_user=Y."""
    with MATRIX.open(newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if "/geoai/" in r["path"]]
    assert rows, "expected geoai rows in matrix"
    bad = [(r["method"], r["path"], r["auth_user"]) for r in rows if r["auth_user"] != "Y"]
    assert not bad, f"geoai routes must be auth_user=Y: {bad}"


def _write_scope_middleware():
    from app.main import app
    from app.core.scopes import _DeclaredWriteScopeMiddleware

    for mw in app.user_middleware:
        if mw.cls is _DeclaredWriteScopeMiddleware:
            return mw
    return None


def test_declared_write_scopes_are_wired_as_dependencies():
    """F-SEC-01：主应用安装了矩阵写 scope 中间件，且每个声明写端点可被匹配。"""
    from app.main import app
    from app.core.scopes import (
        ENFORCED_WRITE_SCOPES,
        iter_api_routes,
        load_endpoint_scope_matrix,
    )

    assert _write_scope_middleware() is not None, (
        "app 未安装 _DeclaredWriteScopeMiddleware"
    )
    matrix = load_endpoint_scope_matrix()
    routes = {}
    for route, path in iter_api_routes(app.routes):
        for method in route.methods or ():
            if method == "HEAD":
                continue
            routes[(method, path)] = route

    missing = []
    for (method, path), row in matrix.items():
        scope = row["scope"]
        if scope not in ENFORCED_WRITE_SCOPES:
            continue
        if (method, path) not in routes:
            missing.append((method, path, scope))
    assert not missing, (
        f"{len(missing)} 个写端点在 app 中无法匹配写守卫:\n"
        + "\n".join(f"  {m} {p} ({s})" for m, p, s in missing[:20])
    )


def test_enforced_write_routes_have_explicit_auth_or_exemption_shape():
    """F-18：强制写面不得存在「无认证形状且未显式公开例外」的路由。

    auth_user 只是矩阵评审标记（optional 变体也计 Y）；运行时必须按真实
    依赖树区分强制登录、匿名 owner 能力面、显式公开 webhook/纯函数 preview。
    """
    from app.main import app
    from app.core.scopes import (
        ENFORCED_WRITE_SCOPES,
        _POLICY_UNAUTHENTICATED,
        _write_scope_policy,
        iter_api_routes,
        load_endpoint_scope_matrix,
    )

    matrix = load_endpoint_scope_matrix()
    routes = {}
    for route, path in iter_api_routes(app.routes):
        for method in route.methods or ():
            if method != "HEAD":
                routes[(method, path)] = route

    unmarked = []
    for (method, path), row in matrix.items():
        if row["scope"] not in ENFORCED_WRITE_SCOPES:
            continue
        route = routes.get((method, path))
        if route is not None and _write_scope_policy(route) == _POLICY_UNAUTHENTICATED:
            unmarked.append((method, path, row["scope"]))
    assert not unmarked, (
        "强制写 scope 路由无认证形状且未显式标记公开例外: "
        + "; ".join(f"{m} {p} ({s})" for m, p, s in unmarked[:20])
    )


def test_f18_representative_write_scope_policies():
    """F-18 三个代表面：viewer 必拦、匿名 owner 能力放行到体内守卫、
    HMAC webhook 显式公开例外。"""
    from app.main import app
    from app.core.scopes import (
        _POLICY_ANONYMOUS_OWNER,
        _POLICY_PUBLIC_EXEMPT,
        _POLICY_USER_REQUIRED,
        _write_scope_policy,
        iter_api_routes,
    )

    by_path = {}
    for route, path in iter_api_routes(app.routes):
        by_path.setdefault(path, route)
    expectations = {
        "/api/v1/spatial-events/watches": _POLICY_USER_REQUIRED,
        "/api/v1/skill-jobs/runs/{job_id}/cancel": _POLICY_ANONYMOUS_OWNER,
        "/api/v1/spatial-events/webhook": _POLICY_PUBLIC_EXEMPT,
        "/api/v1/hooks/workflows/{token}": _POLICY_PUBLIC_EXEMPT,
        "/api/v1/atlas/jobs/preview-grid": _POLICY_PUBLIC_EXEMPT,
        "/api/v1/atlas/jobs/preview-corridor": _POLICY_PUBLIC_EXEMPT,
    }
    actual = {
        path: _write_scope_policy(by_path[path])
        for path in expectations
        if path in by_path
    }
    missing = sorted(set(expectations) - set(actual))
    assert not missing, f"representative routes missing: {missing}"
    assert actual == expectations


def test_public_and_session_routes_are_not_write_gated():
    """公开面与 session:read/write 不得被强制写 scope 误伤。"""
    from app.main import app
    from app.core.scopes import (
        ENFORCED_WRITE_SCOPES,
        iter_api_routes,
        load_endpoint_scope_matrix,
        route_enforces_scope,
    )

    matrix = load_endpoint_scope_matrix()
    routes = {}
    for route, path in iter_api_routes(app.routes):
        for method in route.methods or ():
            if method == "HEAD":
                continue
            routes[(method, path)] = route

    leaked = []
    for (method, path), row in matrix.items():
        if row["scope"] in ENFORCED_WRITE_SCOPES:
            continue
        if row["scope"] not in {"public:read", "auth:write", "session:read", "session:write"}:
            continue
        route = routes.get((method, path))
        if route is None:
            continue
        for scope in ENFORCED_WRITE_SCOPES:
            # 同一 APIRoute 可能兼服务写方法；只在「本方法不是强制写」时检查
            # 方法感知守卫是允许的（GET 会放行），不能用 route_enforces_scope
            # 误判。纯读/公开路由不应挂 *单独的* require_scope(write)。
            from app.core.scopes import ENFORCED_WRITE_SCOPES as _e  # noqa: F401
        # If this route only serves non-enforced methods, it must not have
        # a dedicated require_scope(write) (the method-aware enforcer is ok
        # only when the same route also has a write method).
        methods = [m for m in (route.methods or ()) if m != "HEAD"]
        write_methods = [
            m for m in methods
            if matrix.get((m, path), {}).get("scope") in ENFORCED_WRITE_SCOPES
        ]
        if write_methods:
            continue
        for scope in ENFORCED_WRITE_SCOPES:
            # route_enforces_scope is true for method-aware enforcer too;
            # those should not be attached to read-only routes.
            if route_enforces_scope(route, scope):
                leaked.append((method, path, scope))
    assert not leaked, (
        "非写端点被挂了强制写 scope: "
        + "; ".join(f"{m} {p} ({s})" for m, p, s in leaked[:10])
    )


def _is_admin_scope(scope: str) -> bool:
    return scope.startswith("admin:") or scope == "geocompute:admin"


def _admin_guards_in_dependency_tree(route) -> tuple[bool, set[str]]:
    """(依赖树含 require_admin, 依赖树中 require_scope 声明的 scope 集)。"""
    from app.core.auth import require_admin
    from app.core.scopes import _iter_dependency_calls

    has_require_admin = False
    declared: set[str] = set()
    for call in _iter_dependency_calls(route):
        if call is require_admin:
            has_require_admin = True
        single = getattr(call, "__require_scope__", None)
        # allow_anonymous_owner=True 的 require_scope 对匿名放行，不算 admin 守卫。
        if single and not getattr(call, "__allow_anonymous_owner__", False):
            declared.add(single)
        declared.update(getattr(call, "__require_scopes__", None) or ())
    return has_require_admin, declared


def test_admin_scoped_rows_enforce_admin_in_dependency_tree():
    """#2385：矩阵标 admin:* / geocompute:admin 的端点，运行时依赖树必须
    真正强制 admin —— 含 ``require_admin``，或含 ``require_scope(<admin scope>)``。

    声明式写 scope 中间件的 ``ENFORCED_WRITE_SCOPES`` 不含 admin 面，
    admin 守卫全靠路由依赖自觉挂载；本断言防止「矩阵说 admin、路由只
    ``get_current_user``」的权限模型漂移（drift-check 即此类）。
    """
    from app.main import app
    from app.core.scopes import load_endpoint_scope_matrix

    matrix = load_endpoint_scope_matrix()
    routes = {}
    for route, path in _iter_api_routes(app.routes):
        for method in route.methods or ():
            if method != "HEAD":
                routes[(method, path)] = route

    unenforced = []
    checked = 0
    for (method, path), row in sorted(matrix.items()):
        scope = row["scope"]
        if not _is_admin_scope(scope):
            continue
        route = routes.get((method, path))
        if route is None:
            continue  # 陈旧行由 test_matrix_has_no_stale_rows 负责
        checked += 1
        has_require_admin, declared = _admin_guards_in_dependency_tree(route)
        if has_require_admin:
            continue
        if any(_is_admin_scope(s) for s in declared):
            continue
        unenforced.append((method, path, scope))
    assert checked, "expected admin-scoped rows in matrix"
    assert not unenforced, (
        f"{len(unenforced)} 个矩阵 admin scope 端点的依赖树未强制 admin "
        "(缺 require_admin / require_scope(admin))：\n"
        + "\n".join(f"  {m} {p} ({s})" for m, p, s in unenforced[:20])
    )


def test_drift_check_is_admin_scope_in_matrix():
    """#2385 回归：drift-check 保持矩阵 geocompute:admin 标注。"""
    matrix = _matrix_rows()
    for prefix in ("/api/v1", "/api/v2"):
        assert matrix[("POST", f"{prefix}/geocompute/plans/drift-check")] == "geocompute:admin"


def test_m6_admin_matrix_scopes_are_enforced():
    """#2388 M6：矩阵 admin:* / geocompute:admin 必须落在 ENFORCED_WRITE_SCOPES。

    中间件兜底：即使路由漏挂 require_admin / require_scope，viewer/editor
    仍会被拦。auth_admin=Y ⇒ admin scope 的既有断言仍保留。
    """
    from app.core.scopes import ENFORCED_WRITE_SCOPES

    # 只钉写面：admin:read 是只读诊断面，不进 ENFORCED_WRITE_SCOPES。
    expected = {"admin:write", "geocompute:admin"}
    with MATRIX.open(newline="", encoding="utf-8") as f:
        adminish = {
            r["scope"]
            for r in __import__("csv").DictReader(f)
            if r["scope"] in expected
        }
    assert adminish == expected, f"矩阵缺少 admin 写 scope 行: {expected - adminish}"
    missing = sorted(expected - ENFORCED_WRITE_SCOPES)
    assert not missing, (
        "矩阵 admin 面 scope 未纳入 ENFORCED_WRITE_SCOPES 中间件兜底: "
        + ", ".join(missing)
    )

