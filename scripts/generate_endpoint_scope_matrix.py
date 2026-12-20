#!/usr/bin/env python3
"""端点 scope 矩阵生成器（ADR-0139 P3/P5；tests/test_endpoint_scope_matrix.py）。

从 ``app.main.app`` 的 router 树枚举全部 HTTP 端点，推导
``docs/dev/endpoint-scope-matrix.csv``（列：method,path,scope,auth_admin,
auth_user）。矩阵 diff 即权限面变更的评审面；CI 校验三重保证
（100% 覆盖 / 词表封闭 / 无陈旧行）由 tests/test_endpoint_scope_matrix.py
强制，字节闸（--check）由 quality preflight 级联调用。

推导规则（优先级自上而下，命中即停）：

1. **显式声明**：端点直接依赖 ``require_scope("X")`` 闭包 → ``X``
   （闭包 cell 中命名词表 ``app.core.scopes.SCOPES`` 的字符串；
   参见 security_admin.py 的 admin 面）。
2. **require_admin**：端点直接依赖 ``require_admin`` → ``admin:{read|
   write}``（按方法；config / metrics / geocompute cluster / 根级
   /health 等权威守卫面）。
3. **OVERRIDES**：推导歧义项按「版本归一化路径 + 方法」钉住
   （v1/v2 共享后缀键，一条覆盖两版）。
4. **域路径规则（DOMAIN_RULES）**：版本归一化路径的首段 →
   ``(read_scope, write_scope)``（GET → read，其余 → write）或
   固定 scope；v1/v2 天然共享同一后缀规则。

flags 与 scope 同源、取端点**直接**依赖（不递归展开 require_* 的
内嵌依赖）：

- ``auth_admin=Y`` ⇔ 直接依赖含 ``require_admin``；
- ``auth_user=Y`` ⇔ 直接依赖含 ``get_current_user`` 的任一认证变体
  （含 ``_optional_with_version`` 组合）。

确定性：路由枚举走 FastAPI router 树（FastAPI 0.140+ 的
_IncludedRouter 不平铺进 app.routes）；排序键 ``(path, method)``
字典序。词汇表外 scope 或无规则可套的端点直接 fail-loud
（新端点必须显式声明或补规则，禁止静默默认值）。

用法::

    python scripts/generate_endpoint_scope_matrix.py           # 原地刷新矩阵
    python scripts/generate_endpoint_scope_matrix.py --check   # 字节闸（不一致 exit 1）
"""
from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUTPUT = REPO / "docs" / "dev" / "endpoint-scope-matrix.csv"

HEADER = ("method", "path", "scope", "auth_admin", "auth_user")

# ── 版本归一化（v1/v2 共享后缀规则）────────────────────────────────────

_VERSION_PREFIXES = ("/api/v1", "/api/v2")


def normalize_path(path: str) -> str:
    """剥掉 ``/api/v1`` / ``/api/v2`` 前缀（v2 是 v1 router 的重挂载面）。"""
    for prefix in _VERSION_PREFIXES:
        if path == prefix:
            return "/"
        if path.startswith(prefix + "/"):
            return path[len(prefix):]
    return path


# ── 推导规则表（规则要点见模块 docstring；新歧义项 → OVERRIDES）────────

#: 推导歧义项：版本归一化路径 + 方法 → scope（钉住，防推导漂移）。
OVERRIDES: dict[tuple[str, str], str] = {
    # /auth/me 走会话语义而非 auth 域（登录态自省，非认证动作）
    ("/auth/me", "GET"): "session:read",
    # drift-check 是 plan 校验器的 admin 投影（非提交动作）
    ("/geocompute/plans/drift-check", "POST"): "geocompute:admin",
    # mission-runtime liveness 探针：匿名可读（与 /health 同语义，无 org 数据）
    ("/mission-runtime/health", "GET"): "public:read",
    # cockpit liveness 探针：匿名可读（与 /health 同语义，无 org 数据）
    ("/cockpit/health", "GET"): "public:read",
    # spatial-events liveness 探针：匿名可读（与 /health 同语义，无 org 数据）
    ("/spatial-events/health", "GET"): "public:read",
    # Both POSTs can create a session-scoped selection handle.
    ("/linked-exploration/plan-preview", "POST"): "gis:write",
    ("/linked-exploration/drill", "POST"): "gis:write",
    ("/publications/preview", "POST"): "gis:read",
    # GOAL-20261201-02：readiness 投影是只读 POST（方法推导默认 write）。
    ("/dataset-readiness/preflight", "POST"): "gis:read",
    # 色带与分级编辑器（ADR-0346）：classify/validate/preview 是纯计算
    # 投影（零 mutation——preview 候选文档不落会话存储），只读 POST。
    ("/cartography/ramp-editor/classify", "POST"): "gis:read",
    ("/cartography/ramp-editor/validate", "POST"): "gis:read",
    ("/cartography/ramp-editor/preview", "POST"): "gis:read",
}

#: 域路径规则：版本归一化路径首段 → (read, write) 或固定 scope。
DOMAIN_RULES: dict[str, tuple[str, str] | str] = {
    "admin": ("admin:read", "admin:write"),
    "auth": ("auth:read", "auth:write"),
    "chat": ("session:read", "session:write"),
    "config": ("admin:read", "admin:write"),
    "data-fabric": ("gis:read", "gis:write"),
    # G18 数据交付域：与 data-fabric 同族语义（ref/revision 数据面读 +
    # 交付任务/下载写；capabilities 为静态探测走读语义）
    "data-delivery": ("gis:read", "gis:write"),
    "data-lifecycle": ("gis:read", "gis:write"),
    "data-quality": ("gis:read", "gis:write"),
    # 数据准备域（inspect/plan/execute/bindings）：会话内数据面读写，
    # 与 data-quality 同族语义（上传同款 optional auth + 会话所有权检查）
    "data-preparation": ("gis:read", "gis:write"),
    # GOAL-20261201-02：会话级统一就绪投影（读语义证据；与 data-quality
    # 同族——POST 形态但只读投影，会话所有权另行校验）。
    "dataset-readiness": ("gis:read", "gis:write"),
    # 基线回填（GOAL-20261201-02 重生成时发现）：files 域在 master 已存在
    # 端点但缺域规则，矩阵因此 stale（print-layout 域规则已存在于下方）。
    # 数据面读写（与 data-delivery 同族），按方法分读写。
    "files": ("gis:read", "gis:write"),
    # ADR-0352 公开数据源健康与缓存统计只读观测面：全局基础设施状态
    # （非会话作用域），auth-enforcing get_current_user；按族与 data-fabric
    # 同标法（GET → 读语义）。
    "public-source-status": ("gis:read", "gis:write"),
    "task-data-supply": ("gis:read", "gis:write"),
    "diagram-symbols": ("gis:read", "gis:write"),
    # G19 类型化字段计算：与准备域同族（会话内数据面读写 + 会话所有权检查）
    "field-compute": ("gis:read", "gis:write"),
    # GOAL-20261128-02 统计支撑转换：会话内面→面面积插值。四个 POST 都走
    # require_owned_session，数据面读写与 field-compute 同族。
    "support-transform": ("gis:read", "gis:write"),
    "explorer": ("gis:read", "gis:write"),
    "export": ("gis:read", "gis:write"),
    # 批量图册发布（C15）：与 export 同域语义（地图制图产物读写）
    "atlas": ("gis:read", "gis:write"),
    # 色带与分级编辑器（ADR-0346）：制图表达读写（classify/validate 只读
    # 语义 POST 但按族标法同 atlas/export；templates 写面 = gis:write）
    "cartography": ("gis:read", "gis:write"),
    "extensions": ("extensions:read", "extensions:write"),
    # ADR-0198 GeoAI promptable 平台：数据面推理（models/status/preview 读，
    # prompt-segment/embed/refine 写）——与 data-fabric 的数据面标法同款
    "geoai": ("gis:read", "gis:write"),
    # geocompute 的写动作是「提交」而非「改配置」
    "geocompute": ("geocompute:read", "geocompute:submit"),
    "health": "public:read",
    # H04/ADR-0268 durable turn journal：会话级执行账本只读投影
    #（require_owned_session —— 与 chat sessions/{id} 同款会话所有权面）。
    "harness": ("session:read", "session:write"),
    "healthz": "public:read",
    "knowledge": ("gis:read", "gis:write"),
    "lakehouse": ("lakehouse:read", "lakehouse:write"),
    "layer-types": ("gis:read", "gis:write"),
    "layers": ("gis:read", "gis:write"),
    "local-data": ("gis:read", "gis:write"),
    "metrics": "metrics:read",
    # ADR-0197 mission runtime：org 域内诊断读 + 生命周期写
    "mission-runtime": ("mission:read", "mission:write"),
    # Agent Ops Cockpit：只读运维投影面（设计上无写端点；诊断读语义）
    "cockpit": "diag:read",
    # G04/ADR-0214 组合模板资产 REST 面：与 templates 域同族语义（制图
    # 模板资产的数据面读/写；鉴权纪律照抄 template_versions.py 的
    # get_current_user(_optional)，scope 由域推导，不引入 require_scope）。
    "composition-template-assets": ("gis:read", "gis:write"),
    # 任务组合控制面（只读项目聚合投影 —— projects 域读语义）
    "portfolio": "projects:read",
    # ADR 事件驱动空间作业面：org 域内事件读 + watch/ingest/webhook 写
    #（mission portfolio control plane 的消息面）
    "spatial-events": ("mission:read", "mission:write"),
    "pi-tools": ("session:read", "session:write"),
    "projects": ("projects:read", "projects:write"),
    "project-exchange": ("projects:read", "projects:write"),
    "publications": ("gis:read", "gis:write"),
    "ready": "public:read",
    "reports": ("gis:read", "gis:write"),
    "sessions": ("session:read", "session:write"),
    # ADR-0196 StoryMap：编译/导出是会话消息的派生产品（无状态端点也
    # 消费会话语义 —— 与 data-quality 的 stateless→域 write 同款标法）
    "storymap": ("session:read", "session:write"),
    "static": ("gis:read", "gis:write"),
    "status": ("gis:read", "gis:write"),
    "survey": ("gis:read", "gis:write"),
    "surveys": "gis:read",
    "tasks": ("jobs:read", "jobs:write"),
    # GOAL-20261130-05（ADR-0313）有界参数批次生产：durable job 的读/提交
    # 语义（plan 只读/submit 提交/children 读/retry 提交）—— 与 tasks 同族
    "batch-runs": ("jobs:read", "jobs:write"),
    # 栅格表达工作台（raster-authoring，master 既有域但规则缺失导致
    # 生成器对全仓中断）：与 data-preparation 同族（会话内数据面读写）
    "raster-authoring": ("gis:read", "gis:write"),
    "temporal-media": ("gis:read", "gis:write"),
    "briefs": ("gis:read", "gis:write"),
    "model-authoring": ("gis:read", "gis:write"),
    "cube-window": ("gis:read", "gis:write"),
    "topology-workbench": ("gis:read", "gis:write"),
    "georeferencing": ("gis:read", "gis:write"),
    "raster-sampling": ("gis:read", "gis:write"),
    "data-import": ("gis:read", "gis:write"),
    "skill-jobs": ("jobs:read", "jobs:write"),
    "series-production": ("jobs:read", "jobs:write"),
    "map-series": ("gis:read", "gis:write"),
    "design-specs": ("gis:read", "gis:write"),
    "method-experiment": ("gis:read", "gis:write"),
    "cartogram": ("gis:read", "gis:write"),
    "linked-exploration": ("gis:read", "gis:write"),
    "bivariate-reliability": ("gis:read", "gis:write"),
    "print-layout": ("gis:read", "gis:write"),
    # GOAL-20261212-P3（ADR-0340）年鉴与本地制图工作台：目录/查询/批量出图
    # （durable job 读/提交）/发布回滚 —— 数据面读写，与 atlas 同域语义。
    "yearbook": ("gis:read", "gis:write"),
    "goal-repair": ("gis:read", "gis:write"),
    "cartographic-assets": ("gis:read", "gis:write"),
    "coord-ops": ("gis:read", "gis:write"),
    "data-fusion-authoring": ("gis:read", "gis:write"),
    "data-join-authoring": ("gis:read", "gis:write"),
    "thematic-authoring": ("gis:read", "gis:write"),
    "templates": ("gis:read", "gis:write"),
    "upload": ("gis:read", "gis:write"),
    "uploads": ("gis:read", "gis:write"),
    "version": "public:read",
    "workflow-runtime": ("workflow:read", "workflow:write"),
    # ADR-0331 workflow webhook 触发面（POST /hooks/workflows/{token} 免
    # 登录——签名即凭证，语义上是「触发一次工作流运行」→ workflow:write；
    # auth_user 由依赖判 N，与 spatial-events webhook 同款标注法）。
    "hooks": ("workflow:read", "workflow:write"),
}

#: 直接依赖中的用户鉴权函数（qualname 匹配；嵌套依赖不计 —— require_*
#: 内部都包着 get_current_user_with_version，递归会把所有行都标 Y）。
_USER_DEP_QUALNAMES = frozenset({
    "get_current_user",
    "get_current_user_optional",
    "get_current_user_with_version",
    # 组合变体：可选 + token_version 校验（uploads 面的访客上传语义）
    "get_current_user_optional_with_version",
    # cockpit 组合依赖：直接包 Depends(get_current_user) 并叠加 admin claim
    # 的 DB role 复核（深度评审：角色降级即时生效）—— 鉴权强度不低于
    # get_current_user，与 tests/test_endpoint_scope_matrix.py 同款白名单。
    "_user_with_db_role",
})
_ADMIN_DEP_QUALNAME = "require_admin"


# ── 路由枚举（与 tests/test_endpoint_scope_matrix.py 同一展开语义）────

def _iter_api_routes(routes, prefix=""):
    """递归展开（FastAPI 0.140+ 的 _IncludedRouter 不再平铺进 app.routes）。"""
    from fastapi.routing import APIRoute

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


def _load_app():
    sys.path.insert(0, str(REPO))
    from app.main import app  # noqa: E402 - 脚本入口，延迟导入

    return app


def _explicit_scope(call) -> str | None:
    """require_scope(scope) 闭包的 scope 字符串（词表内 str cell）。"""
    from app.core import scopes

    for cell in getattr(call, "__closure__", None) or ():
        try:
            value = cell.cell_contents
        except ValueError:  # 空 cell
            continue
        if isinstance(value, str) and value in scopes.SCOPES:
            return value
    return None


def _read_or_write(method: str) -> str:
    return "read" if method in ("GET", "HEAD", "OPTIONS") else "write"


def derive_row(method: str, path: str, route) -> tuple[str, str, str]:
    """(method, path, route) → (scope, auth_admin, auth_user)。"""
    from app.core import scopes

    dep_calls = [dep.call for dep in route.dependant.dependencies]
    auth_admin = "N"
    auth_user = "N"
    explicit: str | None = None
    for call in dep_calls:
        qualname = getattr(call, "__qualname__", repr(call))
        if qualname == _ADMIN_DEP_QUALNAME:
            auth_admin = "Y"
        if qualname in _USER_DEP_QUALNAMES:
            auth_user = "Y"
        if explicit is None:
            explicit = _explicit_scope(call)

    normalized = normalize_path(path)
    segment = normalized.strip("/").split("/", 1)[0]
    rw = _read_or_write(method)

    scope = explicit
    if scope is None and auth_admin == "Y":
        scope = f"admin:{rw}"
    if scope is None:
        scope = OVERRIDES.get((normalized, method))
    if scope is None:
        rule = DOMAIN_RULES.get(segment)
        if rule is None:
            raise SystemExit(
                f"no scope rule for {method} {path}（域 '{segment}' 不在 "
                f"DOMAIN_RULES）—— 新端点必须 require_scope 显式声明，"
                f"或在本生成器补 OVERRIDES/DOMAIN_RULES"
            )
        scope = rule if isinstance(rule, str) else (
            rule[0] if rw == "read" else rule[1]
        )
    if scope not in scopes.SCOPES:
        raise SystemExit(
            f"{method} {path}: derived scope {scope!r} 不在词表 "
            f"app.core.scopes.SCOPES —— 禁止矩阵引入词表外 scope"
        )
    return scope, auth_admin, auth_user


def build_matrix() -> str:
    """生成整个 CSV 文本（表头 + (path, method) 字典序数据行，LF 结尾）。"""
    rows: list[tuple[str, str, str, str, str]] = []
    for route, path in _iter_api_routes(_load_app().routes):
        for method in sorted(route.methods):
            if method == "HEAD":
                continue
            scope, auth_admin, auth_user = derive_row(method, path, route)
            rows.append((method, path, scope, auth_admin, auth_user))
    rows.sort(key=lambda r: (r[1], r[0]))

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(rows)
    return buf.getvalue()


def main() -> int:
    check = "--check" in sys.argv
    rendered = build_matrix()
    if check:
        if not OUTPUT.exists():
            print(f"[scope-matrix] MISSING {OUTPUT}", file=sys.stderr)
            return 1
        current = OUTPUT.read_bytes()
        if current != rendered.encode("utf-8"):
            print(
                "[scope-matrix] DRIFT: 端点 scope 矩阵与 app 不一致；"
                "run `python scripts/generate_endpoint_scope_matrix.py` "
                "to regenerate",
                file=sys.stderr,
            )
            return 1
        print("[scope-matrix] ok")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(rendered.encode("utf-8"))
    print(f"[scope-matrix] wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
