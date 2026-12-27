"""工作流包（Workflow Bundle）导入 / 导出（ADR-0336 WP8，additive）。

``export_bundle`` / ``import_bundle``：项目内工作流面（定义 + 模板 +
调度 + Webhook 钩子元数据）的可迁移 JSON 包（``workflow_bundle.v1``）。

**红线（诚实性契约）**：
- Webhook 的 token/secret **只存 sha256 摘要，摘要即凭证**（webhooks.py
  验签用存储摘要作 HMAC 密钥）——摘要不导出；导入侧经既有
  ``create_hook`` 重建全新凭证并在响应中一次性返回明文（与创建语义同）；
- 调度的运行时状态（next_run_at / last_run_at / last_run_id）不导出；
  导入侧按导入时刻重算首次到期时刻；
- 冲突策略三选一（``skip`` / ``rename`` / ``overwrite``），冲突键 =
  目标项目内同名工作流；overwrite 原位改写（保留 id）；
- **WP7 幂等（ADR-0338）**：overwrite 下调度 / 钩子按稳定身份 upsert
  （调度 = (workflow, kind, expr, timezone, misfire)；钩子 =
  (workflow, algo)）——命中原位更新（调度 inputs/enabled；钩子仅
  enabled，**凭证摘要保留不迁移**），未命中新建；同一 bundle 连续两次
  overwrite 导入结果一致（往返测试钉扎）；skip/rename 语义不变；
- 往返一致性：graph_fingerprint = ``compute_graph_fingerprint(graph_spec)``
  （canonical-JSON sha256）——导出→导入→重算逐字节相等（测试钉扎）。
- 事务性（诚实披露）：导入全程**单事务一次 commit**——钩子段不走
  ``create_hook``（其自带 commit 会中途提交 + 失败 rollback 使回执与库态
  背离），而是 no-commit 内联创建（凭证生成/摘要 helper 单源复用）。
  校验失败的项在回执 ``schedules.skipped`` / ``imported[].action`` 逐条
  披露（校验先行、不入事务面），不做静默半包。

形状/语义先例参照 ``project_exchange`` 的有界投影与冲突语义（不复用其
ZIP 管线）；本模块不改 ``reuse.py`` / ``fingerprints.py`` 语义（只读调用
既有指纹函数）。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import (
    Workflow,
    WorkflowSchedule,
    WorkflowWebhookHook,
)
from app.services.project_service import ProjectService
from app.services.provenance.fingerprint import compute_graph_fingerprint
from app.services.workflow_runtime.schedules import (
    ScheduleError,
    compute_next_run,
    parse_schedule,
)
from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL, is_template
from app.services.workflow_runtime.webhooks import (
    ALGO as _HOOK_ALGO,
    generate_hook_credentials,
)
from app.services.workflow_runtime.webhooks import sha256_hex as _hook_sha256_hex

logger = logging.getLogger(__name__)

BUNDLE_SPEC_VERSION = "workflow_bundle.v1"
_CONFLICT_POLICIES = ("skip", "rename", "overwrite")
_MAX_BUNDLE_WORKFLOWS = 64
_MAX_NAME = 255


class PortableError(Exception):
    """typed 包错误（路由映射：PROJECT_NOT_WRITABLE/WORKFLOW_NOT_FOUND→404，
    其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ── 导出 ────────────────────────────────────────────────────────────────


def export_bundle(
    db: Session,
    project_id: str,
    *,
    workflow_ids: Optional[Iterable[str]] = None,
    include_templates: bool = True,
    include_schedules: bool = True,
    include_webhooks: bool = True,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Dict[str, object]:
    """导出工作流包（读守卫；幂等纯投影，无副作用）。

    ``workflow_ids`` 为 None = 全部非模板工作流；模板行（哨兵）按
    ``include_templates`` 随包。调度/钩子按导出的工作流集合过滤。
    """
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise PortableError("PROJECT_NOT_WRITABLE", "Project not found")

    stmt = select(Workflow).where(Workflow.project_id == project_id)
    ids = [str(i) for i in workflow_ids] if workflow_ids is not None else None
    if ids:
        stmt = stmt.where(Workflow.id.in_(ids))
    rows = list(db.execute(stmt).scalars().all())
    if ids:
        found = {r.id for r in rows}
        missing = [i for i in ids if i not in found]
        if missing:
            raise PortableError(
                "WORKFLOW_NOT_FOUND", f"workflow not in project: {', '.join(missing[:4])}")

    exported_rows = [r for r in rows if not is_template(r)]
    template_rows = [r for r in rows if is_template(r)] if include_templates else []
    if len(exported_rows) + len(template_rows) > _MAX_BUNDLE_WORKFLOWS:
        raise PortableError(
            "BUNDLE_TOO_LARGE",
            f"导出对象超过 {_MAX_BUNDLE_WORKFLOWS} 上限（请用 workflow_ids 选择）")

    keyed: List[Tuple[str, Workflow, bool]] = []
    for index, row in enumerate(exported_rows, start=1):
        keyed.append((f"wf-{index}", row, False))
    for index, row in enumerate(template_rows, start=1):
        keyed.append((f"tpl-{index}", row, True))

    workflows: List[Dict[str, object]] = []
    key_by_id: Dict[str, str] = {}
    for key, row, template in keyed:
        key_by_id[row.id] = key
        workflows.append({
            "key": key,
            "name": row.name,
            "description": row.description or "",
            "graph_spec": row.graph_spec,
            "inputs_schema": row.inputs_schema,
            "is_template": template,
            "graph_fingerprint": compute_graph_fingerprint(row.graph_spec),
        })

    exported_ids = set(key_by_id)
    schedules: List[Dict[str, object]] = []
    if include_schedules:
        sched_rows = list(db.execute(
            select(WorkflowSchedule).where(
                WorkflowSchedule.project_id == project_id,
                WorkflowSchedule.workflow_id.in_(exported_ids),
            )
        ).scalars().all())
        for row in sched_rows:
            schedules.append({
                "workflow_key": key_by_id[row.workflow_id],
                "kind": row.kind,
                "expr": row.expr,
                "timezone": row.timezone,
                "misfire": row.misfire,
                "inputs": dict(row.inputs_json or {}),
                "enabled": bool(row.enabled),
            })

    webhooks: List[Dict[str, object]] = []
    if include_webhooks:
        hook_rows = list(db.execute(
            select(WorkflowWebhookHook).where(
                WorkflowWebhookHook.project_id == project_id,
                WorkflowWebhookHook.workflow_id.in_(exported_ids),
            )
        ).scalars().all())
        for row in hook_rows:
            # 红线：token/secret 摘要不导出（摘要即凭证）——只带算法与开关。
            webhooks.append({
                "workflow_key": key_by_id[row.workflow_id],
                "algo": row.algo,
                "enabled": bool(row.enabled),
            })

    return {
        "spec_version": BUNDLE_SPEC_VERSION,
        "exported_at": _utcnow().isoformat(timespec="seconds"),
        "source_project_id": project_id,
        "workflows": workflows,
        "schedules": schedules,
        "webhooks": webhooks,
    }


# ── 导入 ────────────────────────────────────────────────────────────────


def _validate_graph_spec(key: str, graph_spec: Any) -> None:
    """F338：graph_spec 必须含非空 steps，且通过 WorkflowStepSpec + validate_dag。

    与 ``WorkflowCreate`` 的 ``WorkflowGraphSpec`` 口径一致，拒绝 null/空 steps
    被静默归一成零步骤工作流，也拒绝非法 steps 在运行期才抛 TypeError/500。
    """
    from pydantic import ValidationError

    from app.schemas.project_schema import WorkflowGraphSpec
    from app.services.workflow_engine import WorkflowEngine

    if not isinstance(graph_spec, dict) or not graph_spec:
        raise PortableError("BUNDLE_INVALID", f"workflow {key} 的 graph_spec 必须是非空对象")
    raw_steps = graph_spec.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise PortableError(
            "BUNDLE_INVALID", f"workflow {key} 的 graph_spec.steps 必须是非空数组")
    if len(raw_steps) > 200:
        raise PortableError("BUNDLE_INVALID", f"workflow {key} 的 steps 超过 200 上限")
    try:
        parsed = WorkflowGraphSpec.model_validate(graph_spec)
        for st in parsed.steps:
            if not st.step_id.strip() or not st.tool_name.strip():
                raise ValueError("step_id / tool_name 不能为空")
        WorkflowEngine.validate_dag(parsed.steps)
    except (ValidationError, ValueError, TypeError) as exc:
        raise PortableError(
            "BUNDLE_INVALID", f"workflow {key} 的 graph_spec 校验失败: {str(exc)[:200]}"
        ) from exc


def _validate_bundle(bundle: Any) -> Dict[str, object]:
    if not isinstance(bundle, dict):
        raise PortableError("BUNDLE_INVALID", "bundle 必须是对象")
    version = bundle.get("spec_version")
    if version != BUNDLE_SPEC_VERSION:
        raise PortableError(
            "BUNDLE_VERSION", f"spec_version {version!r} ≠ {BUNDLE_SPEC_VERSION}")
    workflows = bundle.get("workflows")
    if not isinstance(workflows, list) or not workflows:
        raise PortableError("BUNDLE_INVALID", "workflows 必须是非空数组")
    if len(workflows) > _MAX_BUNDLE_WORKFLOWS:
        raise PortableError("BUNDLE_TOO_LARGE", f"workflows 超过 {_MAX_BUNDLE_WORKFLOWS} 上限")
    seen_keys: set = set()
    for entry in workflows:
        if not isinstance(entry, dict):
            raise PortableError("BUNDLE_INVALID", "workflows 元素必须是对象")
        key = entry.get("key")
        name = entry.get("name")
        if not isinstance(key, str) or not key:
            raise PortableError("BUNDLE_INVALID", "workflow key 缺失")
        if key in seen_keys:
            raise PortableError("BUNDLE_INVALID", f"workflow key 重复: {key}")
        seen_keys.add(key)
        if not isinstance(name, str) or not name.strip() or len(name) > _MAX_NAME:
            raise PortableError("BUNDLE_INVALID", f"workflow {key} 的 name 非法")
        _validate_graph_spec(key, entry.get("graph_spec"))
    if not isinstance(bundle.get("workflows"), list):
        raise PortableError("BUNDLE_INVALID", "workflows 必须是数组")
    for entry in bundle["workflows"]:
        # P2-5（review）：is_template 必须是真 bool（任意 truthy 会把普通
        # 工作流升级成模板哨兵行）。
        if not isinstance(entry.get("is_template", False), bool):
            raise PortableError(
                "BUNDLE_INVALID", f"workflow {entry.get('key')} 的 is_template 必须是布尔")
    # P2-5（review）：调度/钩子段基数上界（防御畸形 bundle 的行洪泛）。
    for section, cap in (("schedules", 256), ("webhooks", 256)):
        entries = bundle.get(section, [])
        if not isinstance(entries, list):
            raise PortableError("BUNDLE_INVALID", f"{section} 必须是数组")
        if len(entries) > cap:
            raise PortableError("BUNDLE_TOO_LARGE", f"{section} 超过 {cap} 上限")
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("workflow_key") not in seen_keys:
                raise PortableError(
                    "BUNDLE_INVALID", f"{section} 引用了未导出的 workflow key")
    return bundle


def _find_existing(db: Session, project_id: str, name: str) -> Optional[Workflow]:
    return db.execute(
        select(Workflow).where(
            Workflow.project_id == project_id, Workflow.name == name
        ).order_by(Workflow.created_at.asc())
    ).scalars().first()


def _renamed_free(db: Session, project_id: str, base: str) -> str:
    candidate = f"{base} (imported)"
    suffix = 2
    while _find_existing(db, project_id, candidate) is not None:
        candidate = f"{base} (imported {suffix})"
        suffix += 1
        if suffix > 64:
            raise PortableError("BUNDLE_INVALID", f"rename 槽位耗尽: {base}")
    return candidate


def import_bundle(
    db: Session,
    project_id: str,
    bundle: Any,
    *,
    conflict_policy: str = "skip",
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Dict[str, object]:
    """导入工作流包（写守卫；三冲突策略；调度/钩子按导入侧重建）。"""
    if conflict_policy not in _CONFLICT_POLICIES:
        raise PortableError(
            "CONFLICT_POLICY_INVALID",
            f"conflict_policy 必须是 {'/'.join(_CONFLICT_POLICIES)}")
    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        raise PortableError("PROJECT_NOT_WRITABLE", "Project not found")
    _validate_bundle(bundle)

    imported: List[Dict[str, object]] = []
    id_by_key: Dict[str, str] = {}
    fingerprint_checks: List[Dict[str, object]] = []

    for entry in bundle["workflows"]:
        key = entry["key"]
        name = str(entry["name"]).strip()
        existing = _find_existing(db, project_id, name)
        action = "created"
        if existing is not None:
            if conflict_policy == "skip":
                imported.append({
                    "key": key, "id": existing.id, "name": name,
                    "action": "skipped",
                    "existing_id": existing.id,
                })
                # skip：不回填 id_by_key —— 该定义的调度/钩子段一并跳过
                # （不把包内调度附着到可能语义不同的既有行上）。
                continue
            if conflict_policy == "rename":
                name = _renamed_free(db, project_id, name)
                existing = None
                action = "renamed"
            else:  # overwrite：经 update_workflow / _publish_revision 发布修订，保留 id 与既有调度/钩子
                from app.services.workflow_runtime.templates import is_template as _is_tpl

                gs = entry.get("graph_spec")
                if not _is_tpl(existing):
                    updated_row = ProjectService.update_workflow(
                        db, project_id, existing.id,
                        description=entry.get("description") or "",
                        graph_spec=gs,
                        inputs_schema=entry.get("inputs_schema") or {},
                        user_id=user_id, org_id=org_id,
                        commit=False,  # 导入全程单事务一次 commit（包级原子性）
                    )
                    if updated_row is None:
                        raise PortableError(
                            "WORKFLOW_NOT_FOUND", f"workflow {existing.id} 覆盖更新失败")
                    existing = updated_row
                else:
                    existing.graph_spec = gs
                    existing.inputs_schema = entry.get("inputs_schema") or {}
                    existing.description = entry.get("description") or ""
                    existing.updated_at = _utcnow()
                    ProjectService._publish_revision(db, existing, user_id, commit=False)
                imported.append({
                    "key": key, "id": existing.id, "name": name,
                    "action": "overwritten", "existing_id": existing.id,
                })
                id_by_key[key] = existing.id
                fingerprint_checks.append(_fingerprint_check(key, entry, existing.graph_spec))
                continue
        row = Workflow(
            id=f"wf_{uuid.uuid4().hex[:20]}",
            project_id=project_id,
            name=name,
            description=entry.get("description") or "",
            version=1,
            graph_spec=entry.get("graph_spec"),
            inputs_schema=entry.get("inputs_schema"),
            created_from_session=(
                WORKFLOW_TEMPLATE_SENTINEL if entry.get("is_template") else None),
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        db.add(row)
        db.flush()  # 取 id（调度/钩子段引用）
        # 新建导入同样落不可变修订谱系（与 overwrite 同口径，避免 current_revision_id 悬空）
        ProjectService._publish_revision(db, row, user_id, commit=False)
        imported.append({"key": key, "id": row.id, "name": name, "action": action})
        id_by_key[key] = row.id
        fingerprint_checks.append(_fingerprint_check(key, entry, row.graph_spec))

    # 调度段：表达式经 parse_schedule 校验（非法披露不静默）；运行时状态
    # 按导入时刻重算（next_run_at；last_run_* 不迁移）。
    # P1-1（review）：目标为模板哨兵行时拒绝挂调度（与直连 create_schedule
    # 的 template_requires_instantiation 守卫同口径）——否则 schedule fire
    # 通路每个到期 tick 都会对模板行发起 run，绕过 POST run 的模板门。
    #
    # WP7（ADR-0338）：overwrite 策略下调度按**稳定身份** upsert——
    # 身份 = (workflow_id, kind, expr, timezone, misfire)（定义身份）。
    # 命中 → 原位更新 inputs/enabled（**不动 next_run_at/last_run_*/**
    # last_run_id 运行时状态**）；未命中 → 新建。同一导入内认领式匹配
    # （claimed 集合防重复认领同一行——bundle 内重复条目各自认领各自行）。
    # 往返语义：同一 bundle 连续两次 overwrite 导入，第二次零新增零改写
    # （除定义等值回写）。skip/rename 语义不变（rename 建新行，天然新建）。
    schedules_created: List[Dict[str, Any]] = []
    schedules_updated: List[Dict[str, Any]] = []
    schedules_skipped: List[Dict[str, Any]] = []
    claimed_schedule_ids: set = set()
    now = _utcnow()
    # 目标行中的模板哨兵集合（P1-1：模板行不可挂调度/钩子）。
    template_ids: set = set()
    if id_by_key:
        template_ids = set(db.execute(
            select(Workflow.id).where(
                Workflow.project_id == project_id,
                Workflow.id.in_(set(id_by_key.values())),
                Workflow.created_from_session == WORKFLOW_TEMPLATE_SENTINEL,
            )
        ).scalars().all())
    for entry in bundle.get("schedules") or []:
        key = entry["workflow_key"]
        target_id = id_by_key.get(key)
        if not target_id:
            schedules_skipped.append({
                "key": key, "reason": "目标工作流被 skip 策略跳过且不存在"})
            continue
        if target_id in template_ids:
            schedules_skipped.append({
                "key": key,
                "reason": "template_requires_instantiation: 模板行不可挂调度；请先实例化",
            })
            continue
        try:
            norm_kind, norm_expr, tz = parse_schedule(
                str(entry.get("kind")), str(entry.get("expr")),
                str(entry.get("timezone") or "UTC"))
            # P2-2（review）：永不匹配的表达式（如 `0 9 31 2 *`）会绕过
            # parse 校验、在首算处炸（ValueError/Overflow）——首算即披露。
            compute_next_run(norm_kind, norm_expr, tz.key, now)
        except (ScheduleError, ValueError) as exc:
            schedules_skipped.append({"key": key, "reason": str(exc)[:160]})
            continue
        misfire = entry.get("misfire")
        if misfire not in ("skip", "run_once"):
            schedules_skipped.append({"key": key, "reason": f"misfire 非法: {misfire!r}"})
            continue
        inputs = dict(entry.get("inputs") or {})
        enabled = bool(entry.get("enabled", True))
        matched: Optional[WorkflowSchedule] = None
        if conflict_policy == "overwrite":
            # WP7 upsert：按稳定身份找既有一行（created_at 升序认领）。
            for row in db.execute(
                select(WorkflowSchedule).where(
                    WorkflowSchedule.workflow_id == target_id,
                    WorkflowSchedule.kind == norm_kind,
                    WorkflowSchedule.expr == norm_expr,
                    WorkflowSchedule.timezone == tz.key,
                    WorkflowSchedule.misfire == misfire,
                ).order_by(WorkflowSchedule.created_at.asc(), WorkflowSchedule.id.asc())
            ).scalars().all():
                if row.id not in claimed_schedule_ids:
                    matched = row
                    break
        if matched is not None:
            matched.inputs_json = inputs
            matched.enabled = enabled
            claimed_schedule_ids.add(matched.id)
            schedules_updated.append({
                "key": key, "workflow_id": target_id, "schedule_id": matched.id})
            continue
        row = WorkflowSchedule(
            id=f"wsched_{uuid.uuid4().hex[:16]}",
            project_id=project_id,
            workflow_id=target_id,
            kind=norm_kind,
            expr=norm_expr,
            timezone=tz.key,
            misfire=misfire,
            inputs_json=inputs,
            enabled=enabled,
            next_run_at=compute_next_run(norm_kind, norm_expr, tz.key, now),
            created_by=user_id,
            created_at=now,
        )
        db.add(row)
        db.flush()  # 取 id（同导入内重复条目的认领集合需要可见 id）
        claimed_schedule_ids.add(row.id)
        schedules_created.append({"key": key, "workflow_id": target_id})

    # 钩子段：重建全新凭证（明文一次性随响应返回）。P1-2（review）：不用
    # create_hook（其自带 commit——中途提交 + 失败 rollback 会让回执与库态
    # 背离）；本段 no-commit 内联创建（凭证生成/摘要 helper 单源复用），
    # 全程与工作流/调度段共用一次 commit（见模块 docstring 事务性）。
    #
    # WP7（ADR-0338）：overwrite 策略下钩子按稳定身份 (workflow_id, algo)
    # upsert——命中 → **保留既有 token/secret 摘要（凭证不迁移红线）**，
    # 仅对齐 enabled；未命中 → 重建全新凭证（创建语义同款）。认领式匹配
    # 与调度段同款；往返两次导入钩子数量与凭证逐字节稳定。
    hooks_created: List[Dict[str, Any]] = []
    hooks_updated: List[Dict[str, Any]] = []
    claimed_hook_ids: set = set()
    credentials: List[Dict[str, Any]] = []
    for entry in bundle.get("webhooks") or []:
        key = entry["workflow_key"]
        target_id = id_by_key.get(key)
        if not target_id:
            continue
        if target_id in template_ids:
            schedules_skipped.append({
                "key": f"hook:{key}",
                "reason": "template_requires_instantiation: 模板行不可挂钩子",
            })
            continue
        algo = str(entry.get("algo") or _HOOK_ALGO)
        enabled = bool(entry.get("enabled", True))
        matched: Optional[WorkflowWebhookHook] = None
        if conflict_policy == "overwrite":
            for row in db.execute(
                select(WorkflowWebhookHook).where(
                    WorkflowWebhookHook.workflow_id == target_id,
                    WorkflowWebhookHook.algo == algo,
                ).order_by(WorkflowWebhookHook.created_at.asc(),
                           WorkflowWebhookHook.id.asc())
            ).scalars().all():
                if row.id not in claimed_hook_ids:
                    matched = row
                    break
        if matched is not None:
            matched.enabled = enabled
            claimed_hook_ids.add(matched.id)
            hooks_updated.append({
                "key": key, "workflow_id": target_id, "hook_id": matched.id})
            continue
        token, secret = generate_hook_credentials()
        row = WorkflowWebhookHook(
            id=f"whook_{uuid.uuid4().hex[:16]}",
            project_id=project_id,
            workflow_id=target_id,
            token_sha256=_hook_sha256_hex(token),
            secret_sha256=_hook_sha256_hex(secret),
            algo=algo,
            enabled=enabled,
            created_by=user_id,
            created_at=now,
        )
        db.add(row)
        db.flush()
        claimed_hook_ids.add(row.id)
        hooks_created.append({"key": key, "workflow_id": target_id})
        credentials.append({"key": key, "token": token, "secret": secret})

    db.commit()
    return {
        "spec_version": BUNDLE_SPEC_VERSION,
        "conflict_policy": conflict_policy,
        "imported": imported,
        "schedules": {
            "created": schedules_created,
            "updated": schedules_updated,
            "skipped": schedules_skipped,
        },
        "webhooks": {
            "created": hooks_created,
            "updated": hooks_updated,
            # 明文凭证只出现在本次响应（创建语义同款）；分发明文走安全通道。
            "credentials": credentials,
        },
        "fingerprints": fingerprint_checks,
    }


def _fingerprint_check(key: str, entry: Dict[str, object], graph_spec: Any) -> Dict[str, object]:
    exported = entry.get("graph_fingerprint")
    recomputed = compute_graph_fingerprint(graph_spec)
    return {
        "key": key,
        "exported": exported,
        "imported": recomputed,
        "match": (exported == recomputed) if exported else None,
    }


__all__ = [
    "BUNDLE_SPEC_VERSION",
    "PortableError",
    "export_bundle",
    "import_bundle",
]
