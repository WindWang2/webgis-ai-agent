"""图集模板服务（ADR-0336 WP1）—— 保存 / 列出 / 应用提交预设。

职责边界（提交线程，无渲染，与 submit.py 同纪律）：

1. CRUD：归属谓词与 durable job 同款（created_by / owner_token 任一命中；
   无归属证明的调用方看不到任何行），查询恒带谓词；
2. 参数校验：复用 workflow templates 的 ``validate_param_values``（同一
   schema 形状与错误词表：required / type_* / enum / unknown）——
   图集模板参数与工作流模板参数是同一门方言，不做第二套词表；
3. 标记替换：policy 字符串值内的 ``{{param}}`` → 类型化参数值（整值标记
   按 schema 类型原样替换，字符串内标记做文本替换）；缺省值按 schema
   ``default`` 兜底；替换后残余标记 = typed 错误（拒绝把字面标记写进
   spec）；4. 应用：resolved policy → ``build_atlas_job_spec`` 语义校验
   （同一拒绝词表）→ 调用方拿 spec 走既有 dry-run 纯规划（本模块不做
   数据访问）。

红线：不渲染、不建 job、不做跨项目模板市场（模板归属创建者）。
"""
from __future__ import annotations

import re
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.models.atlas_template import AtlasTemplate
from app.services.workflow_runtime.templates import validate_param_values

#: 模板 policy 放行词表（与 routes/atlas_jobs.py ``_ALLOWED_POLICY_KEYS``
#: 同一提交请求块词表 + 提交级预设字段；单一词表，不引入别名）。
TEMPLATE_POLICY_KEYS = frozenset({
    "driver", "layerId", "categoryProperty", "featuresPerPage",
    "pageBudget", "includeCover", "includeIndex", "atlasTitle",
    "grid_sheeting", "grid_edits", "corridor_sheeting", "label_overrides",
    # 提交级预设（apply 时展开为对应提交参数，不进 atlas policy 本体）。
    "classification_scope", "target_dpi", "title",
})

_MAX_NAME = 160
_MAX_DESCRIPTION = 2000
_MAX_POLICY_DEPTH = 6
_MAX_POLICY_BYTES = 64 * 1024
_MAX_PARAM_VALUES = 64

_MARKER_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")
_WHOLE_MARKER_RE = re.compile(r"^\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}$")


class AtlasTemplateError(Exception):
    """typed 模板错误（路由映射：NOT_FOUND→404，其余→422/400）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ── 归属（jobs/store.py 同款：任一证明命中即拥有；无证明恒假）────────


def owner_predicate(
    user_id: Optional[str], owner_token: Optional[str]
) -> "ColumnElement[bool]":
    """归属谓词（jobs/store.py 同款 OR 证明链；无证明恒假）。

    公开导出：apply 路由在 AsyncSession 面复用同一谓词（同步 CRUD 走
    本模块 Session 面），两处单一事实源。
    """
    clauses = []
    if user_id:
        clauses.append(AtlasTemplate.created_by == user_id)
    if owner_token:
        clauses.append(AtlasTemplate.owner_token == owner_token)
    if not clauses:
        return AtlasTemplate.id.is_(None)
    return or_(*clauses)


# ── 校验 ────────────────────────────────────────────────────────────────


def _markers_in(value: Any) -> set:
    """递归收集值内全部 ``{{param}}`` 标记名（有界深度）。"""
    found: set = set()

    def walk(node: Any, depth: int) -> None:
        if depth > _MAX_POLICY_DEPTH:
            return
        if isinstance(node, str):
            found.update(_MARKER_RE.findall(node))
        elif isinstance(node, dict):
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    walk(value, 0)
    return found


def _schema_properties(param_schema: Optional[Dict[str, object]]) -> Dict[str, object]:
    if not isinstance(param_schema, dict):
        return {}
    props = param_schema.get("properties")
    return props if isinstance(props, dict) else {}


def validate_template_policy(
    policy: Any, param_schema: Optional[Dict[str, object]]
) -> Dict[str, object]:
    """保存期校验：policy 形状 + 词表 + 标记 ⊆ schema properties。

    返回规范化后的 policy dict；非法抛 ``AtlasTemplateError``。
    """
    if not isinstance(policy, dict) or not policy:
        raise AtlasTemplateError(
            "atlas_template_policy_invalid", "policy 必须是非空对象")
    import json

    if len(json.dumps(policy, ensure_ascii=False, default=str)) > _MAX_POLICY_BYTES:
        raise AtlasTemplateError(
            "atlas_template_policy_invalid", f"policy 超过 {_MAX_POLICY_BYTES} 字节上限")
    unknown = sorted(set(policy) - TEMPLATE_POLICY_KEYS)
    if unknown:
        raise AtlasTemplateError(
            "atlas_template_policy_invalid",
            f"policy 词表外键: {', '.join(unknown[:8])}")
    props = _schema_properties(param_schema)
    prop_names = set(props)
    markers = _markers_in(policy)
    undeclared = sorted(markers - prop_names)
    if undeclared:
        raise AtlasTemplateError(
            "atlas_template_marker_undeclared",
            f"标记未在 param_schema.properties 声明: {', '.join(undeclared[:8])}")
    return policy


def substitute_params(
    policy: Dict[str, object], values: Dict[str, object], param_schema: Optional[Dict[str, object]]
) -> Dict[str, object]:
    """类型化参数替换（apply 期）。

    - 整值标记 ``"{{x}}"``：按 schema 类型替换为原始值（number/integer/
      boolean 不落字符串——pageBudget 类数值字段直接可用）；
    - 字符串内标记 ``"前缀{{x}}后缀"``：文本替换（标题类字段）；
    - 缺省值：schema ``properties[x].default`` 兜底；
    - 替换后残余标记（无值无缺省）→ typed 错误，绝不把字面标记写进 spec。
    """
    props = _schema_properties(param_schema)
    resolved: Dict[str, object] = {}
    missing: List[str] = []

    def value_for(name: str) -> Optional[Any]:
        if name in values and values[name] is not None and values[name] != "":
            return values[name]
        spec = props.get(name) if isinstance(props.get(name), dict) else None
        if spec is not None and "default" in spec:
            return spec["default"]
        return None

    def walk(node: Any, depth: int) -> Any:
        if depth > _MAX_POLICY_DEPTH:
            return node
        if isinstance(node, dict):
            return {k: walk(v, depth + 1) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, depth + 1) for v in node]
        if isinstance(node, str):
            whole = _WHOLE_MARKER_RE.match(node.strip())
            if whole:
                name = whole.group(1)
                val = value_for(name)
                if val is None:
                    missing.append(name)
                    return node
                ptype = (props.get(name) or {}).get("type")
                if ptype in ("number", "integer") and isinstance(val, str):
                    # REST 面数值参数常以字符串到达：按 schema 类型转换；
                    # 转不动（非数字字符串）保留原字符串值。
                    with suppress(TypeError, ValueError):
                        val = int(val) if ptype == "integer" else float(val)
                return val
            def _sub(m: "re.Match[str]") -> str:
                val = value_for(m.group(1))
                if val is None:
                    # review P1-3：内嵌标记缺值同样计入 missing（typed
                    # 错误路径）——绝不把字面 {{param}} 留进 spec。
                    missing.append(m.group(1))
                    return m.group(0)
                return str(val)
            return _MARKER_RE.sub(_sub, node)
        return node

    resolved = walk(policy, 0)
    if missing:
        raise AtlasTemplateError(
            "atlas_template_marker_unresolved",
            f"参数缺省且无 default: {', '.join(sorted(set(missing))[:8])}")
    return resolved


# ── CRUD ────────────────────────────────────────────────────────────────


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def save_template(
    db: Session,
    *,
    name: str,
    policy: Dict[str, object],
    description: str = "",
    param_schema: Optional[Dict[str, object]] = None,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    project_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> AtlasTemplate:
    """保存模板（保存期校验：policy 词表 + 标记 ⊆ schema + schema 可选参数
    与词表自洽）。归属列由调用方传入（user_id / owner_token 至少其一）。

    v5（ADR-0338）：新行即版本族首版（``lineage_id=id``、``version=1``、
    ``is_latest=True``）；``project_id``/``org_id`` 为可选项目域（共享面
    前提，缺省 NULL = legacy 个人模板）。"""
    if not user_id and not owner_token:
        raise AtlasTemplateError(
            "atlas_template_owner_required", "模板归属需要认证用户或 owner_token")
    name = str(name or "").strip()
    if not name or len(name) > _MAX_NAME:
        raise AtlasTemplateError(
            "atlas_template_name_invalid", f"name 必须为 1..{_MAX_NAME} 字符")
    description = str(description or "")[:_MAX_DESCRIPTION]
    if param_schema is not None and not isinstance(param_schema, dict):
        raise AtlasTemplateError(
            "atlas_template_schema_invalid", "param_schema 必须是对象或 null")
    policy = validate_template_policy(policy, param_schema)
    row = AtlasTemplate(
        name=name,
        description=description,
        policy=policy,
        param_schema=param_schema,
        created_by=user_id or None,
        owner_token=owner_token or None,
        project_id=project_id or None,
        org_id=org_id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    # 版本族首版标识（lineage_id = 自身 id；DB 落定后再回填）。
    if not row.lineage_id:
        row.lineage_id = row.id
    row.version = 1
    row.is_latest = True
    db.commit()
    db.refresh(row)
    return row


def list_templates(
    db: Session,
    *,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
) -> List[AtlasTemplate]:
    """归属模板列表（created_at 倒序；无归属证明返回空列表——不 500）。"""
    return list(
        db.execute(
            select(AtlasTemplate)
            .filter(owner_predicate(user_id, owner_token))
            .order_by(AtlasTemplate.created_at.desc(), AtlasTemplate.id.desc())
        ).scalars().all()
    )


def get_template(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
) -> Optional[AtlasTemplate]:
    """归属下的单模板；查不到/不属于调用方 → None（404 不泄露存在性）。"""
    return db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.id == template_id,
            owner_predicate(user_id, owner_token),
        )
    ).scalar_one_or_none()


def delete_template(db: Session, row: AtlasTemplate) -> None:
    """删除模板（v5 家族语义，ADR-0338 review P2-5）。

    - 非 ``is_latest`` 历史版本：只读证据，typed 409 拒绝（词表与
      template_market.guard_read_only_version 同码；内联判定避免环导入）；
    - 多版本族的最新版 = 族管理柄：**整族原子删除**（一次 commit）。
      单纯拒删最新版（409）会让族不可清退——历史版本只读 + 最新版
      拒删 = 族悬空且永远无法删除；整族删除同时消除悬空与死锁。"""
    if row.is_latest is False:
        raise AtlasTemplateError(
            "atlas_template_version_read_only",
            f"v{row.version} 为只读历史版本（仅族内最新版可删除）")
    lineage_id = row.lineage_id or row.id
    family = list(
        db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.lineage_id == lineage_id)
        ).scalars().all()
    )
    for member in family:
        db.delete(member)
    db.commit()


def resolve_template(
    template: AtlasTemplate,
    param_values: Optional[Dict[str, object]],
) -> Tuple[Dict[str, object], Dict[str, object]]:
    """参数校验 → 标记替换 → (resolved_policy, spec_kwargs)。

    spec_kwargs = apply 路由组装 ``build_atlas_job_spec`` 的提交级参数
    （classification_scope / target_dpi / title），atlas policy 本体剥离
    这三键后回传。
    """
    values = dict(param_values or {})
    if len(values) > _MAX_PARAM_VALUES:
        raise AtlasTemplateError(
            "atlas_template_params_invalid", f"param_values 超过 {_MAX_PARAM_VALUES} 键上限")
    errors = validate_param_values(template.param_schema, values)
    if errors:
        raise AtlasTemplateParamsError(errors)
    policy = substitute_params(dict(template.policy or {}), values, template.param_schema)
    spec_kwargs = {
        "classification_scope": str(policy.pop("classification_scope", "shared")),
        "target_dpi": policy.pop("target_dpi", 300),
        "title": str(policy.pop("title", "") or ""),
    }
    try:
        spec_kwargs["target_dpi"] = int(spec_kwargs["target_dpi"])
    except (TypeError, ValueError):
        raise AtlasTemplateError(
            "atlas_template_policy_invalid", "target_dpi 预设非法") from None
    return policy, spec_kwargs


class AtlasTemplateParamsError(AtlasTemplateError):
    """参数字段级错误（路由映射 422 + ``fields`` 明细）。"""

    def __init__(self, fields: Dict[str, str]) -> None:
        detail = "; ".join(f"{k}={v}" for k, v in sorted(fields.items()))
        super().__init__("atlas_template_params_invalid", detail)
        self.fields = dict(fields)


__all__ = [
    "AtlasTemplateError",
    "AtlasTemplateParamsError",
    "TEMPLATE_POLICY_KEYS",
    "delete_template",
    "get_template",
    "list_templates",
    "owner_predicate",
    "resolve_template",
    "save_template",
    "substitute_params",
    "validate_template_policy",
]
