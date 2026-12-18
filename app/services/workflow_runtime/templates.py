"""Workflow Templates —— 工作流模板库（ADR-0324，additive）。

模板 = 既有 ``workflows`` 表的行 + ``created_from_session`` 哨兵
（零迁移；真实 session id 是 uuid 形态，哨兵值不会与之冲突；
INV-REV 照常成立——模板行同样发布不可变 revision）。语义：

- ``save_template``：把某 Workflow 当前图存为模板。校验参数已命名化
  （``inputs_schema.properties`` 非空）；含 ``ref:`` 的步骤**原样保留**
  并记入 ``ref_bindings``；溯源写入模板行 ``graph_spec.metadata.template``。
- ``list_templates``：项目内哨兵行 → 模板视图（工作流列表已排除哨兵行，
  模板不混入工作流）。
- ``instantiate_template``：模板图**逐字节复制**为新草稿（version=1、
  正常工作流行），graph_fingerprint 与模板一致（可复现性）；``ref:``
  游标原样继承。

纯 ORM + 既有 ``ProjectService`` 复用；不建新表族、不改既有语义。
"""
from __future__ import annotations

import copy
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Workflow
from app.schemas.project_schema import WorkflowCreate, WorkflowGraphSpec
from app.services.project_service import ProjectService

logger = logging.getLogger(__name__)

#: 模板行哨兵（``workflows.created_from_session``）；uuid 形态的真实
#: session id 不会命中该字面量。
WORKFLOW_TEMPLATE_SENTINEL = "workflow-template"

_MAX_NAME = 255
_MAX_DESCRIPTION = 16000
_MAX_REF_BINDINGS = 64
_MAX_PARAM_VALUES = 64

#: 参数类型词表（inputs_schema.properties[k].type 的受支持子集）。
_PARAM_TYPES = ("string", "number", "integer", "boolean")


class TemplateError(Exception):
    """typed 模板错误（路由映射：NOT_WRITABLE/NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def is_template(workflow: Workflow) -> bool:
    return (workflow.created_from_session or "") == WORKFLOW_TEMPLATE_SENTINEL


def validate_param_values(
    inputs_schema: Optional[Dict[str, object]],
    param_values: Optional[Dict[str, object]],
) -> Dict[str, str]:
    """模板参数 schema 校验（WP7 的**服务端权威判定**；前端同规则做即时文案）。

    规则：``required`` 列表缺值 → 必填错误；``properties[k].type`` ∈
    {string, number, integer, boolean} 按类型判值；``enum`` 限定取值成员；
    schema 未声明的键 → unknown 错误（拒绝静默丢弃）。返回
    ``{field: error_code}``（空 dict = 合法）。error_code 词表：
    required / type_string / type_number / type_integer / type_boolean /
    enum / unknown。
    """
    errors: Dict[str, str] = {}
    values = dict(param_values or {})
    schema = inputs_schema if isinstance(inputs_schema, dict) else {}
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = schema.get("required") if isinstance(schema.get("required"), list) else []
    for key in required:
        if isinstance(key, str) and (key not in values or values[key] is None or values[key] == ""):
            errors[key] = "required"
    for key, value in values.items():
        spec = properties.get(key) if isinstance(properties.get(key), dict) else None
        if spec is None:
            errors[key] = "unknown"
            continue
        ptype = spec.get("type")
        if value is None or (isinstance(value, str) and value.strip() == ""):
            continue  # 缺省语义由 required 承担（前端同口径：空串视为缺省）
        if ptype == "string" and not isinstance(value, str):
            errors[key] = "type_string"
        elif ptype == "number" and not isinstance(value, (int, float)) or (
            ptype == "number" and isinstance(value, bool)
        ):
            errors[key] = "type_number"
        elif ptype == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            errors[key] = "type_integer"
        elif ptype == "boolean" and not isinstance(value, bool):
            errors[key] = "type_boolean"
        enum = spec.get("enum")
        if isinstance(enum, list) and enum:
            # 类型感知成员判定（review P2）：Python `in` 用 ==，True 命中
            # [1]、1 命中 [True]——与前端 === 语义对齐需区分 bool/int。
            matched = any(
                value == e and (isinstance(value, bool) == isinstance(e, bool))
                for e in enum
            )
            if not matched:
                errors.setdefault(key, "enum")
    return errors


def parameter_schema_compatibility(
    old_schema: Optional[Dict[str, object]],
    new_schema: Optional[Dict[str, object]],
) -> Dict[str, object]:
    """两版模板参数 schema 的**升级兼容性判定**（ADR-0341 WP1）。

    breaking 词表（升级拒绝面）：``field_removed``（新 schema 删了旧
    字段）/ ``type_changed``（字段类型变化）/ ``enum_narrowed``（枚举
    收窄，旧合法值不再合法）/ ``required_added``（新增必填——既有调用
    方不供给即断）。新增可选字段兼容（不拒）。返回
    ``{compatible, reasons: [{field, code}]}``（compat 借 api_compat
    diff 思路；非 HTTP 层错误形状）。
    """
    old_props = (old_schema or {}).get("properties") \
        if isinstance((old_schema or {}).get("properties"), dict) else {}
    new_props = (new_schema or {}).get("properties") \
        if isinstance((new_schema or {}).get("properties"), dict) else {}
    old_required = (old_schema or {}).get("required") \
        if isinstance((old_schema or {}).get("required"), list) else []
    new_required = (new_schema or {}).get("required") \
        if isinstance((new_schema or {}).get("required"), list) else []
    reasons: List[Dict[str, str]] = []
    for key, old_spec in old_props.items():
        if not isinstance(key, str):
            continue
        if key not in new_props:
            reasons.append({"field": key, "code": "field_removed"})
            continue
        new_spec = new_props.get(key)
        old_type = old_spec.get("type") if isinstance(old_spec, dict) else None
        new_type = new_spec.get("type") if isinstance(new_spec, dict) else None
        if old_type and new_type and old_type != new_type:
            reasons.append({"field": key, "code": "type_changed"})
            continue
        old_enum = old_spec.get("enum") \
            if isinstance(old_spec, dict) and isinstance(old_spec.get("enum"), list) else None
        new_enum = new_spec.get("enum") \
            if isinstance(new_spec, dict) and isinstance(new_spec.get("enum"), list) else None
        if old_enum and new_enum:
            narrowed = [v for v in old_enum if v not in new_enum]
            if narrowed:
                reasons.append({"field": key, "code": "enum_narrowed"})
    for key in new_required:
        if isinstance(key, str) and key not in old_required and key in new_props:
            reasons.append({"field": key, "code": "required_added"})
    return {"compatible": not reasons, "reasons": reasons}


def instantiate_template(
    db: Session,
    project_id: str,
    template_id: str,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    param_values: Optional[Dict[str, Any]] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Workflow:
    """模板 → 新草稿（version=1 正常工作流；图逐字节复制 → 指纹一致）。

    ``param_values``（WP7）：按模板 ``inputs_schema`` 校验（非法 →
    TEMPLATE_PARAMS_INVALID + 字段级错误），合法值落到草稿
    ``graph_spec.metadata.param_values``（实例参数默认值；编译器与引擎
    不读取该键——运行时输入仍以 POST run 的 input_bindings 为准）。
    """
    project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
    if not project:
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    template = db.execute(
        select(Workflow).where(
            Workflow.id == template_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if template is None or not is_template(template):
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")

    param_errors: Dict[str, str] = {}
    if param_values is not None:
        if not isinstance(param_values, dict) or len(param_values) > _MAX_PARAM_VALUES:
            raise TemplateError(
                "TEMPLATE_PARAMS_INVALID", "param_values must be an object (<=64 keys)")
        param_errors = validate_param_values(template.inputs_schema, param_values)
        if param_errors:
            raise TemplateError(
                "TEMPLATE_PARAMS_INVALID",
                "template parameter validation failed: " + ", ".join(
                    f"{k}={v}" for k, v in sorted(param_errors.items())
                ),
            )

    graph_spec = WorkflowGraphSpec.model_validate(template.graph_spec or {"steps": []})
    if param_values:
        spec_dict = graph_spec.model_dump()
        metadata = dict(spec_dict.get("metadata") or {})
        metadata["param_values"] = dict(param_values)
        spec_dict["metadata"] = metadata
        graph_spec = WorkflowGraphSpec.model_validate(spec_dict)
    draft = ProjectService.save_workflow(
        db,
        project_id,
        WorkflowCreate(
            name=(name or "").strip()[:_MAX_NAME] or template.name,
            description=(description or "").strip()[:_MAX_DESCRIPTION] or template.description,
            graph_spec=graph_spec,
            inputs_schema=template.inputs_schema or {},
            created_from_session=None,
        ),
        user_id=user_id,
        org_id=org_id,
    )
    if draft is None:
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    return draft


def scan_ref_bindings(graph_spec: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """步骤 args 里的 ``ref:`` 游标投影（原样保留语义的机器可读清单）。"""
    out: List[Dict[str, str]] = []
    if not isinstance(graph_spec, dict):
        return out
    for step in graph_spec.get("steps") or []:
        if not isinstance(step, dict):
            continue
        args = step.get("args_template")
        if not isinstance(args, dict):
            continue
        for arg, value in args.items():
            if isinstance(value, str) and value.startswith("ref:"):
                out.append({
                    "step_id": str(step.get("step_id", ""))[:128],
                    "arg": str(arg)[:64],
                    "ref": value[:255],
                })
                if len(out) >= _MAX_REF_BINDINGS:
                    return out
    return out


def _template_metadata(
    graph_spec: Optional[Dict[str, Any]],
    source: Workflow,
) -> Dict[str, Any]:
    """模板溯源注入 metadata.template（保留既有 metadata，如编译溯源）。"""
    spec = dict(graph_spec or {})
    metadata = dict(spec.get("metadata") or {}) if isinstance(spec.get("metadata"), dict) else {}
    metadata["template"] = {
        "source_workflow_id": str(source.id)[:255],
        "source_version": int(source.version or 1),
        "ref_bindings": scan_ref_bindings(graph_spec),
    }
    spec["metadata"] = metadata
    return spec


def save_template(
    db: Session,
    project_id: str,
    workflow_id: str,
    *,
    name: str,
    description: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Workflow:
    """把某 Workflow 当前图存为模板（写守卫 → 命名化校验 → 建行+revision）。"""
    project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
    if not project:
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    source = db.execute(
        select(Workflow).where(
            Workflow.id == workflow_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if source is None or is_template(source):
        raise TemplateError("WORKFLOW_NOT_FOUND", "Workflow not found")

    inputs_schema = source.inputs_schema or {}
    properties = inputs_schema.get("properties") if isinstance(inputs_schema, dict) else None
    if not isinstance(properties, dict) or not properties:
        raise TemplateError(
            "PARAMS_NOT_NAMED",
            "workflow parameters must be named (inputs_schema.properties)",
        )

    clean_name = (name or "").strip()[:_MAX_NAME]
    if not clean_name:
        raise TemplateError("TEMPLATE_NAME_REQUIRED", "template name is required")
    clean_description = (description or "").strip()[:_MAX_DESCRIPTION] or None

    template = Workflow(
        id=f"wf_{uuid.uuid4().hex[:16]}",
        project_id=project_id,
        name=clean_name,
        description=clean_description,
        version=1,
        # 深拷贝（review P3-3）：模板图/输入 schema 与源行解除结构共享，
        # 防御未来同请求内的意外突变。
        graph_spec=_template_metadata(copy.deepcopy(source.graph_spec), source),
        inputs_schema=copy.deepcopy(inputs_schema),
        created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(template)
    try:
        db.flush()
        ProjectService._publish_revision(db, template, user_id)
    except Exception:
        db.rollback()
        raise
    return template


def list_templates(
    db: Session,
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[Workflow]:
    """项目内模板行（created_at 倒序；读守卫）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    return list(
        db.execute(
            select(Workflow)
            .where(
                Workflow.project_id == project_id,
                Workflow.created_from_session == WORKFLOW_TEMPLATE_SENTINEL,
            )
            .order_by(Workflow.created_at.desc(), Workflow.id.desc())
            .limit(100)
        ).scalars().all()
    )


def get_template(
    db: Session,
    project_id: str,
    template_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Workflow]:
    """读守卫下的单模板（哨兵 + 同项目；否则 None → 404 不泄漏）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        return None
    row = db.execute(
        select(Workflow).where(
            Workflow.id == template_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if row is None or not is_template(row):
        return None
    return row


__all__ = [
    "WORKFLOW_TEMPLATE_SENTINEL",
    "TemplateError",
    "is_template",
    "parameter_schema_compatibility",
    "scan_ref_bindings",
    "save_template",
    "list_templates",
    "get_template",
    "instantiate_template",
    "validate_param_values",
]
