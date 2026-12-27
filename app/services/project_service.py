"""
Project Service: Handles Project Workspace lifecycle, Dataset attachment, Workflow persistence,
Artifact tracking, and tenant isolation (IDOR protection).
"""
import uuid
import logging
from typing import Optional, List, Dict, Any, Tuple
from datetime import datetime, timezone
from sqlalchemy.orm import Session
from sqlalchemy import select, and_, or_
from sqlalchemy.exc import IntegrityError

from app.models.project import (
    Project, ProjectDataset, Workflow, WorkflowRevision, WorkflowRun, Artifact,
)
from app.schemas.project_schema import ProjectUpdate, DatasetAttach, WorkflowCreate
from app.services.provenance import compute_dataset_fingerprint, compute_graph_fingerprint
from app.services.project_context_types import ProjectContextSummary, ProjectFingerprint

logger = logging.getLogger(__name__)


def _upload_record_id(source_ref: Optional[str]) -> Optional[int]:
    """UploadRecord 主键是可枚举整数。非整数 ref 不是这条 IDOR 面。"""
    text = str(source_ref or "").strip()
    if not text.isdigit():
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _caller_may_attach_upload(db: Session, upload_id: int, user_id: Optional[str]) -> bool:
    """上传必须属于调用者的会话，或与会话主人同一组织。匿名会话 fail closed。"""
    from app.models.db_model import Conversation, User
    from app.models.upload import UploadRecord

    if not user_id or user_id == "anonymous":
        return False
    row = db.get(UploadRecord, upload_id)
    if row is None or not row.session_id:
        return False
    conv = db.get(Conversation, row.session_id)
    if conv is None or not conv.user_id:
        return False
    if str(conv.user_id) == str(user_id):
        return True
    caller = db.get(User, str(user_id))
    owner = db.get(User, str(conv.user_id))
    if caller is None or owner is None or caller.org_id is None or owner.org_id is None:
        return False
    return caller.org_id == owner.org_id


def _caller_may_access_project(project: Project, user_id: Optional[str], org_id: Optional[int]) -> bool:
    """Tenant / owner gate shared by lookup, fingerprint, and context summary.

    Mirrors ``list_projects`` scoping:
      * an OWNED project is visible only to its owner or members of the
        project's org — never to another user and never to anonymous callers;
      * an OWNERLESS org-owned row (org_id set, owner_id NULL — e.g. after the
        owner was deleted) is visible to same-org callers only (security F-11);
      * a truly legacy public row (org_id AND owner_id NULL) is visible to
        everyone, matching the list query.

    The previous guard ``owner_id != user_id and not org_id`` skipped the owner
    check whenever the caller carried *any* org_id — so a different user in an
    org could read/mutate a NULL-org private project (org_id IS NULL) owned by
    someone else. The list query hides those rows; detail/update did not.
    """
    same_org = (
        project.org_id is not None
        and org_id is not None
        and project.org_id == org_id
    )
    if project.owner_id:
        # Owned row: owner or same-org member only.
        if user_id is not None and str(project.owner_id) == str(user_id):
            return True
        if same_org:
            return True
        logger.warning(
            "IDOR attempt: user %s (org %s) tried accessing project %s (owner %s, org %s)",
            user_id, org_id, project.id, project.owner_id, project.org_id,
        )
        return False
    # Ownerless row. security F-11: an org-owned ownerless row (typically an
    # org project whose owner was deleted → owner_id SET NULL) stays org-only;
    # only a truly legacy row (org_id IS NULL AND owner_id IS NULL) is public.
    if project.org_id is not None and not same_org:
        logger.warning(
            "IDOR attempt: user %s (org %s) tried accessing org project %s (org %s)",
            user_id, org_id, project.id, project.org_id,
        )
        return False
    return True


def _invalidate_project_context_cache(project_id: Optional[str]) -> None:
    """Best-effort invalidation of the project-context block cache.

    The cache is *also* correct without this call — the next round
    pays a fingerprint read which detects staleness — but invalidating
    on the mutation path lets the very next ``assemble()`` skip the
    fingerprint read entirely (it still pays one query, but no
    fingerprint read is needed because the entry is gone). The
    invalidation is wrapped in a try/except so a cache failure never
    blocks a write to the DB.
    """
    if not project_id:
        return
    try:
        from app.services.chat.project_context_cache import project_context_cache
        project_context_cache.invalidate(project_id)
    except Exception as ex:  # pragma: no cover - defensive
        logger.debug("project_context_cache invalidate failed: %s", ex)


class ProjectService:
    @staticmethod
    def create_project(
        db: Session,
        name: str,
        description: Optional[str] = None,
        org_id: Optional[int] = None,
        owner_id: Optional[str] = None,
        metadata_json: Optional[Dict[str, Any]] = None,
        commit: bool = True,
    ) -> Project:
        project_id = f"proj_{uuid.uuid4().hex[:16]}"
        project = Project(
            id=project_id,
            org_id=org_id,
            owner_id=owner_id,
            name=name,
            description=description,
            status="active",
            metadata_json=metadata_json or {},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(project)
        if commit:
            db.commit()
            db.refresh(project)
        return project

    @staticmethod
    def get_project_with_auth(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[Project]:
        """Tenant & Owner safe project lookup (IDOR protection)"""
        stmt = select(Project).where(Project.id == project_id, Project.status != "deleted")
        project = db.execute(stmt).scalar_one_or_none()
        if not project:
            return None
        if not _caller_may_access_project(project, user_id, org_id):
            return None
        return project

    @staticmethod
    def get_project_for_write(
        db: Session, project_id: str, user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[Project]:
        """Live owner/editor authority; public legacy rows remain read-only."""
        from app.models.db_model import User
        if not user_id or user_id == "anonymous":
            return None
        identity = db.execute(select(User.role, User.org_id, User.is_active).where(User.id == str(user_id))).first()
        if identity is None or not identity[2]:
            return None
        project = db.execute(select(Project).where(Project.id == project_id, Project.status != "deleted")).scalar_one_or_none()
        if project is None:
            return None
        if project.owner_id is not None and str(project.owner_id) == str(user_id):
            return project
        if project.org_id is not None and project.org_id == identity[1] and identity[0] in ("editor", "admin"):
            return project
        return None

    @staticmethod
    def get_project_context_summary(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional["ProjectContextSummary"]:
        """Slim read of the project state used by the chat context block.

        Returns ``None`` if the project is missing or the caller is not
        authorised. Otherwise returns a ``ProjectContextSummary`` whose
        ``fingerprint`` is a deterministic hash of the live aggregates:
        the same DB state ⇒ the same fingerprint, and any mutation
        (project update, dataset attach/detach, workflow create/update)
        necessarily bumps at least one of the aggregates ⇒ the
        fingerprint changes ⇒ the cache invalidates implicitly.

        The method only ever reads scalar columns (no relationship loads,
        no JSON columns, no joins). It costs at most 6 small queries
        and serves as the source of truth for the LRU cache.
        """
        from sqlalchemy import func
        from sqlalchemy.orm import noload

        # 1. Project scalar + auth check. The project row is read with
        # ``noload`` on the ``organization`` / ``owner`` ``selectin``
        # eager loads, which we do not need here.
        proj = db.execute(
            select(Project)
            .where(Project.id == project_id, Project.status != "deleted")
            .options(noload(Project.organization), noload(Project.owner))
        ).scalar_one_or_none()
        if proj is None:
            return None

        if not _caller_may_access_project(proj, user_id, org_id):
            return None

        # 2. Dataset aggregate: the max(COALESCE(detached_at, created_at))
        # bumps on every attach (new created_at) but not on a detach
        # (the row is filtered out of this aggregate). The COUNT(*)
        # drops on detach. Together they form the dataset half of
        # the fingerprint.
        ds_row = db.execute(
            select(
                func.count(ProjectDataset.id),
                func.max(func.coalesce(ProjectDataset.detached_at, ProjectDataset.created_at)),
            ).where(
                ProjectDataset.project_id == project_id,
                ProjectDataset.detached_at.is_(None),
            )
        ).one()
        dataset_count = int(ds_row[0] or 0)
        dataset_max_modified = ds_row[1]

        # 3. Workflow aggregate: Workflow.updated_at is bumped on every
        # save_workflow and every update_workflow (also on _publish_revision).
        # ADR-0324：模板哨兵行（created_from_session）不属工作流面，排除
        # —— 与 list_project_workflows 同谓词（NULL 三值逻辑显式放行）。
        from sqlalchemy import or_ as _or

        wf_row = db.execute(
            select(
                func.count(Workflow.id),
                func.max(Workflow.updated_at),
            ).where(
                Workflow.project_id == project_id,
                _or(
                    Workflow.created_from_session != "workflow-template",
                    Workflow.created_from_session.is_(None),
                ),
            )
        ).one()
        workflow_count = int(wf_row[0] or 0)
        workflow_max_updated = wf_row[1]

        # 4. Top-5 dataset names (only id + name scalars).
        ds_names = list(
            db.execute(
                select(ProjectDataset.name)
                .where(
                    ProjectDataset.project_id == project_id,
                    ProjectDataset.detached_at.is_(None),
                )
                .order_by(ProjectDataset.created_at.desc())
                .limit(5)
            ).scalars().all()
        )

        # 5. Top-5 workflow names (only id + name scalars)——同样排除模板哨兵行。
        wf_names = list(
            db.execute(
                select(Workflow.name)
                .where(
                    Workflow.project_id == project_id,
                    _or(
                        Workflow.created_from_session != "workflow-template",
                        Workflow.created_from_session.is_(None),
                    ),
                )
                .order_by(Workflow.updated_at.desc())
                .limit(5)
            ).scalars().all()
        )

        from app.services.project_context_types import ProjectContextSummary

        return ProjectContextSummary(
            project_id=proj.id,
            project_name=proj.name,
            dataset_count=dataset_count,
            workflow_count=workflow_count,
            dataset_names=tuple(ds_names),
            workflow_names=tuple(wf_names),
            project_updated_at=proj.updated_at,
            dataset_max_modified=dataset_max_modified,
            workflow_max_updated=workflow_max_updated,
        )

    @staticmethod
    def get_project_fingerprint(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional["ProjectFingerprint"]:
        """Read just enough to compute the cache key.

        Returns ``None`` if the project is missing or unauthorised. Does
        not pull the top-5 name lists — the full summary is only
        computed on a cache miss. The project row is read with
        ``noload()`` to suppress the ``organization`` / ``owner``
        ``selectin`` eager loads, which we do not need to compute the
        fingerprint.
        """
        from sqlalchemy import func
        from sqlalchemy.orm import noload

        # Slim project read: only the columns we need, no relationships.
        proj = db.execute(
            select(Project)
            .where(Project.id == project_id, Project.status != "deleted")
            .options(noload(Project.organization), noload(Project.owner))
        ).scalar_one_or_none()
        if proj is None:
            return None

        if not _caller_may_access_project(proj, user_id, org_id):
            return None

        ds_row = db.execute(
            select(
                func.count(ProjectDataset.id),
                func.max(func.coalesce(ProjectDataset.detached_at, ProjectDataset.created_at)),
            ).where(
                ProjectDataset.project_id == project_id,
                ProjectDataset.detached_at.is_(None),
            )
        ).one()
        wf_row = db.execute(
            select(
                func.count(Workflow.id),
                func.max(Workflow.updated_at),
            ).where(Workflow.project_id == project_id)
        ).one()

        from app.services.project_context_types import ProjectFingerprint

        return ProjectFingerprint(
            project_id=project_id,
            project_updated_at=proj.updated_at,
            dataset_count=int(ds_row[0] or 0),
            dataset_max_modified=ds_row[1],
            workflow_count=int(wf_row[0] or 0),
            workflow_max_updated=wf_row[1],
        )

    @staticmethod
    def list_projects(
        db: Session,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        status: str = "active",
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Project], int]:
        """List projects with DB-level pagination.

        Returns ``(rows, total)`` so the route can serialize a Page envelope.
        The full ORM rows are returned (caller picks full DTO or summary).
        """
        from sqlalchemy import func
        from sqlalchemy.orm import defer

        base = select(Project).where(Project.status == status)
        if org_id:
            base = base.where(or_(Project.org_id == org_id, and_(Project.owner_id == user_id, Project.org_id.is_(None))) if user_id else Project.org_id == org_id)
        elif user_id:
            # security F-11: ownerless rows only when they are also org-less
            # (legacy public) — org-owned ownerless rows stay org-only.
            base = base.where(or_(
                Project.owner_id == user_id,
                and_(Project.owner_id.is_(None), Project.org_id.is_(None)),
            ))
        else:
            # Anonymous: only unowned/public rows. Unfiltered list was a
            # universal project IDOR when routes passed user.get("id") (always None).
            base = base.where(Project.owner_id.is_(None), Project.org_id.is_(None))

        count_stmt = select(func.count()).select_from(base.subquery())
        total = int(db.execute(count_stmt).scalar_one() or 0)

        # Defer the large metadata_json column for list views — it's kB-scale
        # per row and the list UI never renders it. The detail endpoint
        # already triggers a fresh row load.
        page_stmt = (
            base.options(defer(Project.metadata_json))
            .order_by(Project.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list(db.execute(page_stmt).scalars().all())
        return rows, total

    @staticmethod
    def update_project(
        db: Session,
        project_id: str,
        data: ProjectUpdate,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[Project]:
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            return None

        if data.name is not None:
            project.name = data.name
        if data.description is not None:
            project.description = data.description
        if data.status is not None:
            project.status = data.status
        if data.metadata_json is not None:
            existing_meta = project.metadata_json or {}
            project.metadata_json = {**existing_meta, **data.metadata_json}

        project.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(project)
        _invalidate_project_context_cache(project_id)
        return project

    @staticmethod
    def attach_dataset(
        db: Session,
        project_id: str,
        attach_data: DatasetAttach,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[ProjectDataset]:
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            return None
        upload_id = _upload_record_id(attach_data.source_ref) if attach_data.source_type == "upload" else None
        if upload_id is not None and not _caller_may_attach_upload(db, upload_id, user_id):
            return None

        dataset_id = f"ds_{uuid.uuid4().hex[:16]}"
        # Deterministic content/identity fingerprint (INV-FP1/2/3) — never random.
        # Same immutable evidence ⇒ same fingerprint; a content/identity change
        # (different source_ref / schema) ⇒ different fingerprint.
        version_fingerprint = compute_dataset_fingerprint(
            source_type=attach_data.source_type,
            source_ref=attach_data.source_ref,
            crs=attach_data.crs,
            schema_profile=attach_data.schema_profile,
        )

        dataset = ProjectDataset(
            id=dataset_id,
            project_id=project_id,
            name=attach_data.name,
            source_type=attach_data.source_type,
            source_ref=attach_data.source_ref or "",
            schema_profile=attach_data.schema_profile or {},
            crs=attach_data.crs,
            quality_status="unchecked",
            version_fingerprint=version_fingerprint,
            created_at=datetime.now(timezone.utc),
        )
        db.add(dataset)
        db.commit()
        db.refresh(dataset)
        _invalidate_project_context_cache(project_id)
        return dataset

    @staticmethod
    def record_dataset_quality(
        db: Session,
        project_id: str,
        dataset_id: str,
        report: Any,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[str]:
        """Wave-4 质量状态回写（audit 08 §6.2 建议 3）：把质量报告的结论
        ``compose_status`` 写回 ``ProjectDataset.quality_status`` —— 该列此前
        冻结在创建默认值 "unchecked"（孤儿状态，§6.1.1d）。

        Tenant-checked：项目级 auth（``get_project_with_auth``）+ 数据集行
        必须属于该项目。返回写入的状态值；``None`` = 诚实跳过（无权限 /
        无该数据集行 / 报告无可用结论）—— 绝不虚构结论。

        报告状态取自 ``report.status``（run_quality_checks 已经是
        ``compose_status`` 的输出）；鸭子类型兜底：缺 ``status`` 时按
        ``compose_status(report.issues)`` 现算。仅接受封闭词表
        （unchecked/valid/warning/repairable/blocked）内的值。
        """
        from app.lib.data.vocabulary import QualityStatus

        project = ProjectService.get_project_for_write(
            db, project_id, user_id=user_id, org_id=org_id
        )
        if not project:
            return None
        row = db.execute(
            select(ProjectDataset).where(
                and_(
                    ProjectDataset.id == dataset_id,
                    ProjectDataset.project_id == project_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None

        status = getattr(report, "status", None)
        value = getattr(status, "value", None) if status is not None else None
        if value is None:
            from app.lib.data.quality import compose_status

            value = getattr(
                compose_status(list(getattr(report, "issues", None) or [])),
                "value",
                None,
            )
        writable = {
            QualityStatus.UNCHECKED.value,
            QualityStatus.VALID.value,
            QualityStatus.WARNING.value,
            QualityStatus.REPAIRABLE.value,
            QualityStatus.BLOCKED.value,
        }
        if value not in writable:
            return None
        row.quality_status = value
        db.commit()
        return value

    @staticmethod
    def detach_dataset(
        db: Session,
        project_id: str,
        dataset_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> bool:
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            return False

        stmt = select(ProjectDataset).where(
            and_(ProjectDataset.id == dataset_id, ProjectDataset.project_id == project_id)
        )
        dataset = db.execute(stmt).scalar_one_or_none()
        if not dataset:
            return False

        # INV-DEL1: soft-detach (tombstone) instead of a hard delete. The row is
        # preserved so historical lineage referencing the dataset stays resolvable;
        # list views filter it out via detached_at IS NULL.
        dataset.detached_at = datetime.now(timezone.utc)
        db.commit()
        _invalidate_project_context_cache(project_id)
        return True

    @staticmethod
    def list_project_datasets(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ProjectDataset], int]:
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return [], 0

        from sqlalchemy import func

        base = select(ProjectDataset).where(
            ProjectDataset.project_id == project_id,
            ProjectDataset.detached_at.is_(None),
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int(db.execute(count_stmt).scalar_one() or 0)

        # `schema_profile` is kB-scale per row and the list UI never renders
        # it; defer to keep the response slim. The detail endpoint returns
        # the full row.
        page_stmt = (
            base.order_by(ProjectDataset.created_at.desc())
            .execution_options(populate_existing=True)
        ).limit(limit).offset(offset)
        rows = list(db.execute(page_stmt).scalars().all())
        return rows, total

    @staticmethod
    def list_project_artifacts(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Artifact], int]:
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return [], 0

        from sqlalchemy import func
        from sqlalchemy.orm import noload

        # NOTE: list views emit ArtifactSummary (no storage_ref / metadata_json),
        # so the upload_record / layer lazy="selectin" eager loads are dead
        # weight here — every batch would fire up to 4 extra IN-queries (layers
        # → organization/creator) that are discarded. noload suppresses them.
        base = select(Artifact).where(Artifact.project_id == project_id)
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int(db.execute(count_stmt).scalar_one() or 0)

        page_stmt = (
            base.order_by(Artifact.created_at.desc())
            .options(noload(Artifact.upload_record), noload(Artifact.layer))
            .limit(limit).offset(offset)
        )
        rows = list(db.execute(page_stmt).scalars().all())
        return rows, total

    @staticmethod
    def save_workflow(
        db: Session,
        project_id: str,
        workflow_data: WorkflowCreate,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[Workflow]:
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            return None

        workflow_id = f"wf_{uuid.uuid4().hex[:16]}"
        workflow = Workflow(
            id=workflow_id,
            project_id=project_id,
            name=workflow_data.name,
            description=workflow_data.description,
            version=1,
            graph_spec=workflow_data.graph_spec.model_dump(),
            inputs_schema=workflow_data.inputs_schema or {},
            created_from_session=workflow_data.created_from_session,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(workflow)
        # #618-11: workflow row + first revision must commit together. Flush
        # so the client-assigned PK is visible to the revision FK; commit only
        # after _publish_revision succeeds. A revision failure rolls back the
        # insert so current_revision_id is never empty on a persisted workflow.
        try:
            db.flush()
            ProjectService._publish_revision(db, workflow, user_id)
        except Exception:
            db.rollback()
            raise
        _invalidate_project_context_cache(project_id)
        return workflow

    @staticmethod
    def _publish_revision(
        db: Session, workflow: Workflow, user_id: Optional[str],
        *, commit: bool = True,
    ) -> WorkflowRevision:
        """Append an immutable revision for the workflow's current graph.

        Reuses the latest revision when its graph fingerprint already matches
        (idempotent); otherwise creates revision_no = max+1 and advances the
        workflow's current_revision_id + version. Mirrors the engine's
        ``_ensure_revision`` for the edit path.
        """
        graph_spec = workflow.graph_spec or {"steps": []}
        graph_fp = compute_graph_fingerprint(graph_spec)
        if workflow.current_revision_id:
            existing = db.execute(
                select(WorkflowRevision).where(WorkflowRevision.id == workflow.current_revision_id)
            ).scalar_one_or_none()
            if existing and existing.graph_fingerprint == graph_fp:
                return existing
        latest_no = db.execute(
            select(WorkflowRevision.revision_no)
            .where(WorkflowRevision.workflow_id == workflow.id)
            .order_by(WorkflowRevision.revision_no.desc())
        ).scalars().first() or 0
        # Concurrent runs/edits on the same workflow may both compute latest_no=N
        # and race to insert revision_no=N+1. The unique index
        # idx_workflow_revision_wf_no prevents duplicate numbers (no corruption),
        # but the loser would raise IntegrityError. Retry once: re-read the max
        # and reuse the winner's revision if its fingerprint matches, else bump.
        try:
            revision = WorkflowRevision(
                id=f"wfrev_{uuid.uuid4().hex[:16]}",
                workflow_id=workflow.id,
                revision_no=latest_no + 1,
                graph_spec=graph_spec,
                inputs_schema=workflow.inputs_schema,
                graph_fingerprint=graph_fp,
                created_by=user_id,
                created_at=datetime.now(timezone.utc),
            )
            db.add(revision)
            workflow.current_revision_id = revision.id
            workflow.version = max(workflow.version or 1, revision.revision_no)
            workflow.updated_at = datetime.now(timezone.utc)
            if commit:
                db.commit()
            else:
                db.flush()
            db.refresh(workflow)
            db.refresh(revision)
            return revision
        except IntegrityError:
            if not commit:
                raise
            db.rollback()
            # A concurrent publish won the race: reuse its revision if the graph
            # matches, otherwise publish the next number.
            winner = db.execute(
                select(WorkflowRevision)
                .where(WorkflowRevision.workflow_id == workflow.id)
                .order_by(WorkflowRevision.revision_no.desc())
            ).scalars().first()
            if winner and winner.graph_fingerprint == graph_fp:
                workflow = db.merge(workflow)
                workflow.current_revision_id = winner.id
                workflow.version = max(workflow.version or 1, winner.revision_no)
                db.commit()
                return winner
            return ProjectService._publish_revision(db, db.merge(workflow), user_id)

    @staticmethod
    def update_workflow(
        db: Session,
        project_id: str,
        workflow_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        graph_spec: Optional[Dict[str, Any]] = None,
        inputs_schema: Optional[Dict[str, Any]] = None,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        commit: bool = True,
    ) -> Optional[Workflow]:
        """Edit a workflow's mutable fields and publish a new revision if the
        graph changed (INV-REV2). Prior revisions stay immutable, so historical
        runs remain accurately replayable after an edit.
        """
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            return None
        workflow = db.execute(
            select(Workflow).where(
                and_(Workflow.id == workflow_id, Workflow.project_id == project_id)
            )
        ).scalar_one_or_none()
        if not workflow:
            return None
        # F296：普通编辑器 PUT 不得绕过模板发布角色与会签审批直接改已发布模板图
        # （与 workflow_templates.py 条件修订保存 is_template -> 404 守卫对称）。
        from app.services.workflow_runtime.templates import is_template
        if is_template(workflow):
            return None

        prev_fp = compute_graph_fingerprint(workflow.graph_spec or {})
        if name is not None:
            workflow.name = name
        if description is not None:
            workflow.description = description
        if graph_spec is not None:
            workflow.graph_spec = graph_spec
        if inputs_schema is not None:
            workflow.inputs_schema = inputs_schema
        workflow.updated_at = datetime.now(timezone.utc)

        # #618-11: field updates + revision publish are one transaction when
        # the graph changed. Commit only after the revision succeeds so a
        # failed publish cannot leave graph_spec advanced with an empty
        # current_revision_id.
        try:
            new_fp = compute_graph_fingerprint(workflow.graph_spec or {})
            if new_fp != prev_fp:
                ProjectService._publish_revision(db, workflow, user_id, commit=commit)
            elif commit:
                db.commit()
            else:
                db.flush()
            if commit:
                db.refresh(workflow)
        except Exception:
            if commit:
                db.rollback()
            raise
        # Every update bumps ``updated_at`` and therefore the
        # workflow_max_updated aggregate; the cache will miss on the
        # next lookup. We also invalidate explicitly so the fingerprint
        # read is not even needed.
        _invalidate_project_context_cache(project_id)
        return workflow

    @staticmethod
    def page_workflow_revisions(
        db: Session, project_id: str, workflow_id: str,
        user_id: Optional[str] = None, org_id: Optional[int] = None,
        *, limit: int = 50, offset: int = 0,
    ) -> Optional[Tuple[List[WorkflowRevision], int]]:
        if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
            return None
        from app.services.workflow_revision_queries import revision_page
        return revision_page(db, project_id, workflow_id, min(200, max(1, limit)), max(0, offset))

    @staticmethod
    def get_workflow_revision(
        db: Session, project_id: str, workflow_id: str, revision_id: str,
        user_id: Optional[str] = None, org_id: Optional[int] = None,
    ) -> Optional[WorkflowRevision]:
        if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
            return None
        from app.services.workflow_revision_queries import revision_by_id
        return revision_by_id(db, project_id, workflow_id, revision_id)

    @staticmethod
    def list_workflow_revisions(
        db: Session,
        project_id: str,
        workflow_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[List[WorkflowRevision]]:
        """List immutable revisions for a workflow (tenant-scoped).

        The ``workflow_id`` from the URL is verified to belong to ``project_id``
        via a join — without it, a caller with access to project A could
        enumerate revisions of a workflow owned by project B (IDOR).
        """
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return None
        rows = db.execute(
            select(WorkflowRevision)
            .join(Workflow, Workflow.id == WorkflowRevision.workflow_id)
            .where(
                WorkflowRevision.workflow_id == workflow_id,
                Workflow.project_id == project_id,
            )
            .order_by(WorkflowRevision.revision_no.desc())
        ).scalars().all()
        return list(rows)

    @staticmethod
    def get_workflow_run(
        db: Session,
        project_id: str,
        run_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
    ) -> Optional[WorkflowRun]:
        """Fetch a single run (with manifest) scoped to the caller's project."""
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return None
        return db.execute(
            select(WorkflowRun).where(
                and_(WorkflowRun.id == run_id, WorkflowRun.project_id == project_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    def list_project_workflows(
        db: Session,
        project_id: str,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[Workflow], int]:
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return [], 0

        from sqlalchemy import func, or_

        # ADR-0324：模板库复用 workflows 表（created_from_session 哨兵），
        # 工作流列表不混入模板行（模板有自己的列表端点）。NULL 语义：
        # SQL 三值逻辑下 NULL != 'x' 不为真，须显式放行 NULL 行。
        base = select(Workflow).where(
            Workflow.project_id == project_id,
            or_(
                Workflow.created_from_session != "workflow-template",
                Workflow.created_from_session.is_(None),
            ),
        )
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int(db.execute(count_stmt).scalar_one() or 0)

        # graph_spec is the heaviest column; defer it for the list view (the
        # detail endpoint returns the full row). The list returns
        # WorkflowSummary which never references graph_spec.
        page_stmt = base.order_by(Workflow.updated_at.desc()).limit(limit).offset(offset)
        rows = list(db.execute(page_stmt).scalars().all())
        return rows, total

    @staticmethod
    def list_workflow_runs(
        db: Session,
        project_id: str,
        workflow_id: Optional[str] = None,
        user_id: Optional[str] = None,
        org_id: Optional[int] = None,
        limit: int = 50,
        offset: int = 0,
        q: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Tuple[List[WorkflowRun], int]:
        project = ProjectService.get_project_with_auth(db, project_id, user_id, org_id)
        if not project:
            return [], 0

        from sqlalchemy import func, or_

        base = select(WorkflowRun).join(Workflow).where(Workflow.project_id == project_id)
        if workflow_id:
            base = base.where(WorkflowRun.workflow_id == workflow_id)
        # ADR-0331 对比 peer 扩展：q 搜索（run id 前缀 / workflow 名模糊，
        # LIKE 通配符转义防注入式全表匹配）+ status 词表过滤（词表校验在
        # 路由层 422；服务层对未知值按不过滤处理以保持幂等）。
        needle = (q or "").strip()
        if needle:
            escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            # 显式 escape（review P2-8）：PG 默认反斜杠转义成立，SQLite 无
            # 默认转义符——不显式声明则测试/生产行为分叉。
            base = base.where(
                or_(
                    WorkflowRun.id.ilike(f"{escaped}%", escape="\\"),
                    Workflow.name.ilike(f"%{escaped}%", escape="\\"),
                )
            )
        if status:
            base = base.where(WorkflowRun.status == status)
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int(db.execute(count_stmt).scalar_one() or 0)

        # No eager loading: the summary DTO never references workflow.graph_spec
        # or the lineage table. detail endpoint still loads them.
        page_stmt = base.order_by(WorkflowRun.created_at.desc()).limit(limit).offset(offset)
        rows = list(db.execute(page_stmt).scalars().all())
        return rows, total
