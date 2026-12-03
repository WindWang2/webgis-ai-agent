"""OAuth scopes 词汇表与角色映射（ADR-0139，foundation/security-tenancy-v9 P3）。

三层模型：

- **词汇表（封闭词表，append-only）**：``SCOPES`` —— 端点 scope 矩阵
  （``docs/dev/endpoint-scope-matrix.csv``）的唯一合法取值域，CI 校验
  （tests/test_endpoint_scope_matrix.py）保证 100% 覆盖 + 词表内。
- **角色 → 默认 scope 集**：既有 viewer/editor/admin 三角色平滑映射
  （``ROLE_SCOPES``）——不发新 token 的存量用户立刻获得等价权限面；
  JWT ``scopes`` claim 缺席时一律按角色默认集回退（back-compat）。
- **匿名最小集**：owner_token 会话隐式持有 ``ANON_SCOPES``（公开读 +
  自有会话读写），org 隔离桶内由既有 owner 过滤收口。

require_scope 与 require_admin 的关系：require_admin 仍是 admin 面
的权威守卫（role 实时读 DB）；require_scope 是细粒度声明层。矩阵中
``ENFORCED_WRITE_SCOPES``（projects:write / gis:write / lakehouse:write /
geocompute:submit）在应用启动时挂到对应路由的依赖上，viewer 不能再调
这些写接口。二者可在同一端点叠加。
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, status

# ── 封闭词表（append-only；新增必须同步矩阵生成器与 ADR-0139）────────
SCOPES: frozenset[str] = frozenset({
    "public:read",        # 匿名可读（liveness/version/静态面）
    "auth:write",         # register / login / refresh / logout
    "session:read",       # 会话/消息读（owner 域内）
    "session:write",      # 会话/消息写（owner 域内）
    "projects:read",
    "projects:write",
    "gis:read",           # layers / maps / exports / 数据面读
    "gis:write",
    "lakehouse:read",
    "lakehouse:write",
    "geocompute:read",
    "geocompute:submit",  # plan execute / cluster submit
    "geocompute:admin",   # cluster workers / stuck / ledger admin 面
    "jobs:read",
    "jobs:write",
    "mission:read",       # durable mission 诊断/读（ADR-0197，org 域内）
    "mission:write",      # mission 创建与生命周期（start/suspend/resume/cancel）
    "workflow:read",
    "workflow:write",
    "diag:read",          # status/detailed 等认证后诊断面
    "admin:read",
    "admin:write",
    "metrics:read",
    "extensions:read",
    "extensions:write",
})

# ── 角色兼容映射（viewer/editor/admin → 默认 scope 集）────────────────
_VIEWER_SCOPES = frozenset({
    "public:read", "session:read", "session:write",
    "projects:read", "gis:read", "lakehouse:read",
    "geocompute:read", "jobs:read", "mission:read", "workflow:read",
    "diag:read", "extensions:read",
})
_EDITOR_SCOPES = _VIEWER_SCOPES | {
    "projects:write", "gis:write", "lakehouse:write",
    "geocompute:submit", "jobs:write", "mission:write", "workflow:write",
    "extensions:write",
}
_ADMIN_SCOPES = _EDITOR_SCOPES | {
    "admin:read", "admin:write", "metrics:read", "geocompute:admin",
}

ROLE_SCOPES: dict[str, frozenset[str]] = {
    "viewer": _VIEWER_SCOPES,
    "editor": _EDITOR_SCOPES,
    "admin": _ADMIN_SCOPES,
}

#: 匿名 owner_token 会话的隐式最小集（P3 任务书语义）。
ANON_SCOPES: frozenset[str] = frozenset({
    "public:read", "session:read", "session:write",
})

#: scopes claim 的线格式（空格分隔，RFC 6749 风格）。
CLAIM_KEY = "scopes"


def scopes_for_role(role: Optional[str]) -> frozenset[str]:
    """角色 → 默认 scope 集；匿名哨兵 → ANON_SCOPES（最小集）；
    其余未知角色按 viewer（最小特权）。"""
    if role == "anonymous":
        return ANON_SCOPES
    return ROLE_SCOPES.get(role or "", _VIEWER_SCOPES)


def parse_scopes(payload_claim: Optional[str], role: Optional[str]) -> frozenset[str]:
    """JWT scopes claim → 有效集；claim 缺席按角色默认集回退。

    claim 内的未知词直接丢弃（防越权词注入；词汇表封闭性由 CI 保证）。
    """
    if not payload_claim:
        return scopes_for_role(role)
    granted = frozenset(
        s for s in str(payload_claim).split() if s in SCOPES
    )
    # claim 与角色集取交集基线：角色被降级时旧 claim 的宽词不复活。
    return granted & scopes_for_role(role)


def has_scope(user: Optional[dict], scope: str) -> bool:
    """auth 依赖 dict（含 ``scopes`` 集）上的单 scope 判定。"""
    if not user:
        return False
    granted = user.get("scopes")
    if isinstance(granted, frozenset):
        return scope in granted
    return scope in parse_scopes(None, user.get("role"))


#: 矩阵中必须在运行时强制的写 scope（viewer / anonymous 均不持有）。
#: 至少覆盖 F-SEC-01 要求的 projects:write / gis:write / lakehouse:write /
#: geocompute:submit。session:read/write 不在此列，避免误伤观众的合法会话面。
ENFORCED_WRITE_SCOPES: frozenset[str] = frozenset({
    "projects:write",
    "gis:write",
    "lakehouse:write",
    "geocompute:submit",
})

_MATRIX_PATH = (
    __import__("pathlib").Path(__file__).resolve().parents[2]
    / "docs" / "dev" / "endpoint-scope-matrix.csv"
)


def require_scope(scope: str, *, allow_anonymous_owner: bool = False):
    """FastAPI 依赖工厂：要求当前用户持有 ``scope``。

    基于 ``get_current_user_with_version``（ver 实时校验，logout 即时
    生效）。scope 缺失 → 403 ``INSUFFICIENT_SCOPE``（401 留给未认证，
    分类学与既有错误面一致）。词汇表外的 scope 是编程错误 → 直接抛。

    ``allow_anonymous_owner=True`` 时，无 JWT / anonymous 哨兵放行（会话
    属主仍由 ``require_owned_session`` 等守卫收口）；已登录用户（含
    viewer）仍必须持有该 scope。
    """
    if scope not in SCOPES:
        raise ValueError(f"require_scope: unknown scope {scope!r} "
                         "(not in ADR-0139 vocabulary)")

    if allow_anonymous_owner:
        from app.core.auth import get_current_user_optional_with_version
        auth_dep = get_current_user_optional_with_version
    else:
        from app.core.auth import get_current_user_with_version
        auth_dep = get_current_user_with_version

    async def _dependency(user: dict = Depends(auth_dep)) -> dict:
        if allow_anonymous_owner and _is_anonymous_principal(user):
            return user
        if not has_scope(user, scope):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "INSUFFICIENT_SCOPE", "scope": scope},
            )
        return user

    _dependency.__require_scope__ = scope  # type: ignore[attr-defined]
    _dependency.__allow_anonymous_owner__ = allow_anonymous_owner  # type: ignore[attr-defined]
    return _dependency


def _is_anonymous_principal(user: Optional[dict]) -> bool:
    if not user:
        return True
    if user.get("role") == "anonymous":
        return True
    return user.get("user_id") in (None, "", "anonymous")


def load_endpoint_scope_matrix(path=None) -> dict[tuple[str, str], dict[str, str]]:
    """``(method, path)`` → 矩阵行（至少含 ``scope`` / ``auth_user``）。"""
    import csv
    from pathlib import Path

    matrix = Path(path) if path is not None else _MATRIX_PATH
    with matrix.open(newline="", encoding="utf-8") as f:
        return {
            (r["method"], r["path"]): r
            for r in csv.DictReader(f)
        }


def iter_api_routes(routes, prefix: str = ""):
    """递归展开 FastAPI / 0.140+ ``_IncludedRouter`` 路由。"""
    from fastapi.routing import APIRoute

    for route in routes:
        if isinstance(route, APIRoute):
            if route.methods:
                yield route, prefix + route.path
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            ctx = getattr(route, "include_context", None)
            sub_prefix = prefix + (getattr(ctx, "prefix", "") or "")
            yield from iter_api_routes(original.routes, sub_prefix)
            continue
        sub = getattr(route, "routes", None)
        if sub is not None:
            yield from iter_api_routes(sub, prefix + (getattr(route, "path", "") or ""))


def route_enforces_scope(route, scope: str) -> bool:
    """该路由依赖树是否强制 ``scope``（显式 require_scope 或矩阵写守卫）。"""

    def _walk(dep) -> bool:
        call = getattr(dep, "call", None)
        if call is not None:
            if getattr(call, "__require_scope__", None) == scope:
                return True
            if scope in (getattr(call, "__require_scopes__", None) or ()):
                return True
            if getattr(call, "__enforces_matrix_write_scopes__", False):
                return True
        for child in getattr(dep, "dependencies", []) or []:
            if _walk(child):
                return True
        return False

    dependant = getattr(route, "dependant", None)
    return bool(dependant is not None and _walk(dependant))


def _attach_dependency(route, dependency) -> None:
    """把无参 FastAPI 依赖挂到已构造的 APIRoute 上并重建 dependant。"""
    from fastapi.dependencies.utils import get_parameterless_sub_dependant
    from fastapi.params import Depends as DependsParam

    depends = DependsParam(dependency)
    existing = getattr(route, "dependencies", None)
    if existing is None:
        route.dependencies = [depends]
    else:
        route.dependencies.append(depends)
    dependant = getattr(route, "dependant", None)
    if dependant is not None:
        dependant.dependencies.insert(
            0,
            get_parameterless_sub_dependant(depends=depends, path=route.path),
        )


def apply_declared_write_scopes(app, *, matrix_path=None) -> int:
    """在主应用上安装写 scope 中间件（F-SEC-01）。

    使用 HTTP 中间件而不是改写共享 ``APIRoute`` 对象，这样单测里自行
    ``include_router`` 的裸 FastAPI() 不会被主应用 import 污染。
    """
    from starlette.middleware.base import BaseHTTPMiddleware

    matrix = load_endpoint_scope_matrix(matrix_path)
    route_entries = _compile_route_entries(list(iter_api_routes(app.routes)))
    app.add_middleware(
        _DeclaredWriteScopeMiddleware,
        matrix=matrix,
        route_entries=route_entries,
    )
    return 1


def _compile_route_entries(route_entries: list) -> list:
    """Pre-compile full path templates (APIRoute.path may omit include prefix)."""
    from starlette.routing import compile_path

    compiled = []
    for route, path in route_entries:
        regex, _fmt, _conv = compile_path(path)
        compiled.append((route, path, regex))
    return compiled


def _lookup_matrix_row(request, matrix: dict, route_entries: list):
    method = request.method
    lookup_method = "GET" if method == "HEAD" else method
    path = request.url.path
    for item in route_entries:
        if len(item) == 3:
            route, template, regex = item
        else:
            from starlette.routing import compile_path
            route, template = item
            regex, _fmt, _conv = compile_path(template)
        methods = route.methods or ()
        if method not in methods and not (method == "HEAD" and "GET" in methods):
            continue
        if regex.match(path) is not None:
            return matrix.get((lookup_method, template))
    return None


async def _resolve_request_user(request):
    """Honor TestClient dependency_overrides, else run the optional-with-version path."""
    import inspect

    from fastapi.security import HTTPAuthorizationCredentials

    from app.core import auth as auth_mod

    overrides = getattr(request.app, "dependency_overrides", {}) or {}
    for fn in (
        auth_mod.get_current_user_optional_with_version,
        auth_mod.get_current_user_with_version,
        auth_mod.get_current_user,
        auth_mod.get_current_user_optional,
    ):
        if fn in overrides:
            result = overrides[fn]()
            if inspect.iscoroutine(result) or inspect.isawaitable(result):
                result = await result
            return result or {}

    header = request.headers.get("authorization") or ""
    creds = None
    if header.lower().startswith("bearer "):
        creds = HTTPAuthorizationCredentials(
            scheme="Bearer", credentials=header.split(" ", 1)[1],
        )
    get_db = overrides.get(None)
    from app.core.database import get_async_db

    db_factory = overrides.get(get_async_db, get_async_db)
    db_gen = db_factory()
    if inspect.isasyncgen(db_gen):
        db = await db_gen.__anext__()
        try:
            return await auth_mod.get_current_user_optional_with_version(
                credentials=creds, db=db,
            )
        finally:
            try:
                await db_gen.aclose()
            except Exception:
                pass
    if inspect.isgenerator(db_gen):
        db = next(db_gen)
        try:
            return await auth_mod.get_current_user_optional_with_version(
                credentials=creds, db=db,
            )
        finally:
            db_gen.close()
    return await auth_mod.get_current_user_optional_with_version(
        credentials=creds, db=db_gen,
    )


def _scope_error_response(request, exc: HTTPException):
    from fastapi.responses import JSONResponse

    from app.core.exception import (
        unified_error_envelope,
        wants_legacy_envelope,
    )

    headers = dict(exc.headers or {})
    if wants_legacy_envelope(request):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=headers,
        )
    envelope = unified_error_envelope(
        exc.status_code, exc.detail, request=request, exc=exc,
    )
    return JSONResponse(
        status_code=exc.status_code, content=envelope, headers=headers,
    )


class _DeclaredWriteScopeMiddleware:
    """Starlette-style middleware; only wraps the app it is installed on."""

    def __init__(self, app, matrix: dict, route_entries: list):
        from starlette.middleware.base import BaseHTTPMiddleware

        self._inner = BaseHTTPMiddleware(
            app, dispatch=self.dispatch,
        )
        # Keep references for tests / introspection.
        self.matrix = matrix
        self.route_entries = route_entries
        self.app = self._inner
        self.__enforces_matrix_write_scopes__ = True

    async def __call__(self, scope, receive, send):
        await self._inner(scope, receive, send)

    async def dispatch(self, request, call_next):
        row = _lookup_matrix_row(request, self.matrix, self.route_entries)
        if not row or row["scope"] not in ENFORCED_WRITE_SCOPES:
            return await call_next(request)
        scope = row["scope"]
        allow_anon = row.get("auth_user") != "Y"
        try:
            user = await _resolve_request_user(request)
        except HTTPException as exc:
            return _scope_error_response(request, exc)
        if _is_anonymous_principal(user):
            if allow_anon:
                return await call_next(request)
            return _scope_error_response(
                request,
                HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Not authenticated",
                    headers={"WWW-Authenticate": "Bearer"},
                ),
            )
        if not has_scope(user, scope):
            return _scope_error_response(
                request,
                HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "INSUFFICIENT_SCOPE", "scope": scope},
                ),
            )
        return await call_next(request)
