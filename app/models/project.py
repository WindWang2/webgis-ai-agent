"""
Project Workspace, Dataset, Workflow, and Artifact SQLAlchemy ORM models.
"""
import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, BigInteger, ForeignKey, Index, JSON,
    CheckConstraint, UniqueConstraint, Float, Boolean, func, text
)
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.models.workflow_budget import WorkflowBudget, WorkflowBudgetEvent  # noqa: F401


class Project(Base):
    """项目工作空间表"""
    __tablename__ = "projects"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    owner_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="active")
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_project_org_id", "org_id"),
        Index("idx_project_owner_id", "owner_id"),
        Index("idx_project_status", "status"),
        CheckConstraint("status IN ('active', 'archived', 'deleted')", name="ck_project_status"),
    )

    organization = relationship("Organization", backref="projects", lazy="selectin")
    owner = relationship("User", backref="projects", lazy="selectin")
    datasets = relationship("ProjectDataset", back_populates="project", cascade="all, delete-orphan")
    workflows = relationship("Workflow", back_populates="project", cascade="all, delete-orphan")
    artifacts = relationship("Artifact", back_populates="project", cascade="all, delete-orphan")


class ProjectDataset(Base):
    """项目数据集关联表"""
    __tablename__ = "project_datasets"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    source_type = Column(String(50), nullable=False)
    source_ref = Column(String(255), nullable=True)
    schema_profile = Column(JSON, nullable=True)
    crs = Column(String(100), default="EPSG:4326")
    quality_status = Column(String(20), default="unchecked")
    # Deterministic content/identity fingerprint (computed, never random — see
    # app.services.provenance.fingerprint). Same immutable evidence ⇒ same
    # fingerprint; content/identity change ⇒ different fingerprint.
    version_fingerprint = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # Soft-detach tombstone (INV-DEL1). Detaching sets this instead of deleting
    # the row so historical lineage referencing the dataset stays resolvable.
    # List views filter detached_at IS NULL.
    detached_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_project_dataset_project_id", "project_id"),
        Index("idx_project_dataset_source_type", "source_type"),
        Index("idx_project_dataset_pid_created", "project_id", "created_at"),
        # Cheap "active datasets for a project" lookup that skips tombstones.
        Index("idx_project_dataset_pid_detached", "project_id", "detached_at"),
        CheckConstraint(
            # Wave-4（审计 08 §6.2.3）：quality_status 不再冻结在 "unchecked"
            # —— 摄入/剖析后的 compose_status 四态（valid/warning/repairable/
            # blocked）会回写；'repairable'/'blocked' 是 0028 追加值。
            "quality_status IN ('unchecked', 'valid', 'invalid', 'warning', 'unknown', 'pending', 'verified', 'repairable', 'blocked')",
            name="ck_project_dataset_quality_status",
        ),
    )

    project = relationship("Project", back_populates="datasets")


class Workflow(Base):
    """工作流定义表"""
    __tablename__ = "workflows"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    version = Column(Integer, nullable=False, default=1)
    graph_spec = Column(JSON, nullable=True)
    inputs_schema = Column(JSON, nullable=True)
    created_from_session = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    # Pointer to the latest immutable WorkflowRevision (INV-REV). The Workflow
    # row itself stays mutable for editing, but every published graph creates an
    # append-only revision row that runs snapshot against.
    current_revision_id = Column(String(255), nullable=True)
    # ── v5（ADR-0338 WP8）模板共享生命周期（仅模板哨兵行消费；普通工作流
    # 行恒 private/draft 语义空转）。词表与图集模板同口径。
    template_visibility = Column(String(16), nullable=True)
    template_status = Column(String(16), nullable=True)
    template_published_at = Column(DateTime, nullable=True)
    #: 订阅溯源（marketplace 订阅实例化时指向源模板行；本域创建为 NULL）。
    template_source_id = Column(String(255), nullable=True)

    __table_args__ = (
        Index("idx_workflow_project_id", "project_id"),
        Index("idx_workflow_session", "created_from_session"),
        Index("idx_workflow_current_revision", "current_revision_id"),
        CheckConstraint("version >= 1", name="ck_workflow_version_pos"),
    )

    project = relationship("Project", back_populates="workflows")
    runs = relationship("WorkflowRun", back_populates="workflow", cascade="all, delete-orphan")
    revisions = relationship(
        "WorkflowRevision",
        back_populates="workflow",
        cascade="all, delete-orphan",
        order_by="WorkflowRevision.revision_no",
    )
    # NOTE: no direct relationship to the current revision — current_revision_id
    # is a plain pointer column (no FK constraint, to avoid a circular-FK
    # create_alter dance). Load it explicitly via the revisions collection.


class WorkflowRevision(Base):
    """Immutable, append-only snapshot of a workflow's graph (INV-REV1/REV2).

    A run references a revision so the *exact* graph that executed can always be
    recovered even after the parent Workflow row is edited. graph_fingerprint is
    sha256 of the canonical graph_spec, so identical graphs collapse to the same
    revision identity.
    """
    __tablename__ = "workflow_revisions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String(255), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    revision_no = Column(Integer, nullable=False, default=1)
    graph_spec = Column(JSON, nullable=False)
    inputs_schema = Column(JSON, nullable=True)
    graph_fingerprint = Column(String(64), nullable=False)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        # A workflow has at most one revision per number.
        Index("idx_workflow_revision_wf_no", "workflow_id", "revision_no", unique=True),
        Index("idx_workflow_revision_wf_created", "workflow_id", "created_at"),
        Index("idx_workflow_revision_fingerprint", "graph_fingerprint"),
    )

    workflow = relationship("Workflow", foreign_keys=[workflow_id], back_populates="revisions")


class WorkflowRun(Base):
    """工作流执行实例记录表"""
    __tablename__ = "workflow_runs"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id = Column(String(255), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    workflow_version = Column(Integer, nullable=False, default=1)
    # Denormalized tenant column: lets compare/list filter by project without a
    # join and closes the _WR.project_id AttributeError latent bug (F10).
    project_id = Column(String(255), nullable=True)
    # Server-bound evidence scope. Old runs remain NULL and cannot claim that
    # expired/ref-only results are reconstructable.
    session_id = Column(String(255), nullable=True)
    # Exact immutable revision that executed (INV-SNAP1). The run is
    # self-describing via graph_snapshot even if this revision is later removed.
    workflow_revision_id = Column(String(255), nullable=True)
    graph_snapshot = Column(JSON, nullable=True)
    input_bindings = Column(JSON, nullable=True)
    # Fingerprints of input datasets captured at run start (INV-SNAP2). Resume
    # compares these against the current dataset fingerprints to detect staleness.
    input_dataset_fingerprints = Column(JSON, nullable=True)
    status = Column(String(20), nullable=False, default="pending")
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    execution_trace = Column(JSON, nullable=True)
    outputs = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    cost_perf_summary = Column(JSON, nullable=True)
    # step_ids that succeeded (INV-PART1/2/3). A failed run with populated
    # completed_steps is a partial run whose earlier artifacts are still valid.
    completed_steps = Column(JSON, nullable=True)
    # Canonical reproducibility manifest + its fingerprint (INV-MAN1/2).
    run_manifest = Column(JSON, nullable=True)
    run_fingerprint = Column(String(64), nullable=True)
    # Optional link to the unified durable job runtime (ADR-0052). Integration,
    # not a rewrite: a run MAY be backed by a durable AnalysisTask row.
    durable_job_id = Column(BigInteger, nullable=True)
    # 血缘指针（ADR-0334，无 FK —— 与 durable_job_id 同款指针惯例）：本 run
    # 由 parent run 续跑/差异重跑产生；resume_from_node 记录续跑锚点节点
    # （resume_run 语义为 NULL）。溯源用，不参与删除链（workflow 删除时
    # runs 已随 CASCADE 整体消失）。
    parent_run_id = Column(String(255), nullable=True)
    resume_from_node = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_workflow_run_workflow_id", "workflow_id"),
        Index("idx_workflow_run_status", "status"),
        Index("idx_workflow_run_wid_created", "workflow_id", "created_at"),
        # Tenant-scoped run list/compare without a Workflow join.
        Index("idx_workflow_run_project_created", "project_id", "created_at"),
        Index("idx_workflow_run_fingerprint", "run_fingerprint"),
        # ADR-0334 WP4 续跑幂等（review P1-3）：同 (parent, from_node) 至多
        # 一个非 failed/cancelled 子 run——DB 级守卫关闭 check-then-act 并发
        # 窗口（部分唯一索引；failed/cancelled 子 run 不占用键位，允许新一次
        # 可续跑请求）。两方言谓词等价。
        Index(
            "uq_workflow_run_resume_child", "parent_run_id", "resume_from_node",
            unique=True,
            sqlite_where=text(
                "resume_from_node IS NOT NULL "
                "AND status NOT IN ('failed', 'cancelled')"
            ),
            postgresql_where=text(
                "resume_from_node IS NOT NULL "
                "AND status NOT IN ('failed', 'cancelled')"
            ),
        ),
        Index("idx_workflow_run_parent", "parent_run_id"),
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_workflow_run_status",
        ),
    )

    workflow = relationship("Workflow", back_populates="runs")
    lineages = relationship("ArtifactLineage", back_populates="workflow_run")


class WorkflowResumeAnchor(Base):
    """Harness V5 项目级 resume 锚点（ADR-0248 决策 D8）。

    chat turn 证据链此前只有 session TTL 半边的持久性（session store +
    24h ref spill）—— session 过期即无法继续。本表把「从哪里继续」的
    最小事实（plan 摘要 + workflow_instance/map_product 关键块 + trace
    游标）落 DB，项目/用户权限下可在新 session 中安全恢复。

    边界：锚点是**恢复指针**，不是第二 session 真相 —— 恢复后的新
    session 由既有 session store 承载，旧 session 过期不影响锚点有效性
    （ref 载荷不可恢复时在恢复结果中诚实披露 missing_refs）。
    """

    __tablename__ = "workflow_resume_anchors"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String(255), nullable=False)
    # 所有权/恢复授权：V5 严格 user 一致（匿名锚点不可恢复 —— 与
    # chat_resume 匿名拒绝同门）；project_id 记录项目归属供审计。
    user_id = Column(String(255), nullable=True)
    project_id = Column(String(255), nullable=True)
    # 有界锚点载荷（plan 摘要 + 关键 chapter 块 + trace 游标 + ref 清单）。
    anchor = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False,
                        server_default=func.now(),
                        default=lambda: datetime.now(timezone.utc))  # 对齐 0032 迁移（#2209）

    __table_args__ = (
        # 索引名对齐 0032 迁移（idx_resume_anchor_*，#2209 消除命名漂移；
        # index=True 会生成 ix_workflow_resume_anchors_* 造成 compare_metadata 漂移）。
        Index("idx_resume_anchor_session", "session_id"),
        Index("idx_resume_anchor_user", "user_id"),
        Index("idx_resume_anchor_project", "project_id"),
    )


class Artifact(Base):
    """项目产物记录表"""
    __tablename__ = "artifacts"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False)
    artifact_type = Column(String(50), nullable=False)
    format = Column(String(50), nullable=True)
    # No Python default: CRS is derived from the real tool result. Unknown CRS is
    # persisted as NULL (truthful) rather than a fabricated "EPSG:4326" (INV-ART1).
    crs = Column(String(100), nullable=True)
    storage_ref = Column(String(500), nullable=True)
    upload_record_id = Column(Integer, ForeignKey("uploads.id", ondelete="SET NULL"), nullable=True)
    layer_id = Column(BigInteger, ForeignKey("layers.id", ondelete="SET NULL"), nullable=True)
    metadata_json = Column(JSON, nullable=True)
    # Truthful content/descriptor fingerprint extracted from the tool result
    # (INV-ART1). Ref_id + feature_count + bbox when available, else a stable
    # hash of the result descriptor. Never fabricated.
    content_fingerprint = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_artifact_project_id", "project_id"),
        Index("idx_artifact_type", "artifact_type"),
        Index("idx_artifact_layer_id", "layer_id"),
        Index("idx_artifact_upload_record_id", "upload_record_id"),
        Index("idx_artifact_content_fingerprint", "content_fingerprint"),
    )

    project = relationship("Project", back_populates="artifacts")
    upload_record = relationship("UploadRecord", foreign_keys=[upload_record_id], lazy="selectin")
    layer = relationship("Layer", foreign_keys=[layer_id], lazy="selectin")
    lineages = relationship(
        "ArtifactLineage",
        foreign_keys="[ArtifactLineage.artifact_id]",
        back_populates="artifact",
        cascade="all, delete-orphan",
    )
    parent_lineages = relationship(
        "ArtifactLineage",
        foreign_keys="[ArtifactLineage.parent_artifact_id]",
        back_populates="parent_artifact",
    )


class ArtifactLineage(Base):
    """产物血缘关系追踪表"""
    __tablename__ = "artifact_lineages"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    artifact_id = Column(String(255), ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    parent_artifact_id = Column(String(255), ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=True)
    producing_tool = Column(String(100), nullable=True)
    tool_version = Column(String(50), nullable=True)
    # ADR-0092 A4: capability/algorithm semantics on the lineage edge. The
    # chain Dataset → Capability → Algorithm → Tool → Artifact becomes
    # expressible without a second graph; NULL = legacy/pre-promotion edge.
    producing_capability = Column(String(100), nullable=True)
    producing_algorithm = Column(String(100), nullable=True)
    # MapSpec generation the producing run finalized against (desired-state
    # provenance); NULL for artifacts produced outside a map product context.
    mapspec_fingerprint = Column(String(80), nullable=True)
    workflow_run_id = Column(String(255), ForeignKey("workflow_runs.id", ondelete="SET NULL"), nullable=True)
    parameters = Column(JSON, nullable=True)
    # Input-dataset provenance (INV-LIN4 / §26). A root artifact (no parent
    # artifact) can still record the input dataset + its frozen fingerprint that
    # seeded this branch of the lineage, without fabricating a synthetic artifact.
    source_dataset_id = Column(String(255), nullable=True)
    source_dataset_fingerprint = Column(String(64), nullable=True)
    # Denormalized content fingerprint of the child artifact for cheap duplicate
    # detection along the lineage edge.
    content_fingerprint = Column(String(64), nullable=True)
    # Wave-4 bounded repair evidence (audit 08 §6.2.2): digest-only facts about
    # an executed repair — {plan_id, ops_applied[], op_evidence[],
    # issue_codes_addressed[], before/after feature_count + content digest}.
    # Links stay links: NO feature payloads ever land here. NULL = edge was
    # not produced by a repair execution.
    repair_evidence = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_lineage_artifact_id", "artifact_id"),
        Index("idx_lineage_parent_artifact_id", "parent_artifact_id"),
        Index("idx_lineage_workflow_run_id", "workflow_run_id"),
        Index("idx_lineage_source_dataset_id", "source_dataset_id"),
    )

    artifact = relationship("Artifact", foreign_keys=[artifact_id], back_populates="lineages", lazy="selectin")
    parent_artifact = relationship("Artifact", foreign_keys=[parent_artifact_id], back_populates="parent_lineages", lazy="selectin")
    workflow_run = relationship("WorkflowRun", foreign_keys=[workflow_run_id], back_populates="lineages", lazy="selectin")


class ArtifactRevision(Base):
    """产物内容版本账本（Wave 1 durable artifact store，append-only）。

    每次晋升物化的内容记为一行不可变修订：content_sha256 是**载荷摘要**
    （payload digest，主键语义），content_location 指向 BlobStore（唯一
    内容持久后端）中的 blob。同 (artifact_id, content_sha256) 幂等复用
    同一行 —— 重晋升不产生重复修订。``Artifact.metadata_json`` 里的
    content_status/content_location 仍是 head 指针（向后兼容），本表是
    append-only 的完整历史与 GC 引用计数真相。
    """
    __tablename__ = "artifact_revisions"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    artifact_id = Column(String(255), ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    # 同 artifact 内单调递增（1 起）；新修订 = head_revision().revision_no + 1
    revision_no = Column(Integer, nullable=False, default=1)
    # 载荷 sha256（= BlobStore 键）；同内容跨 artifact 共享同一 blob
    content_sha256 = Column(String(64), nullable=False)
    # BlobStore 内相对位置（如 <shard4>/<sha256>.json / <shard4>/<sha256>.bin）
    content_location = Column(String(500), nullable=False)
    # json | binary（有界集合，见 CheckConstraint）
    content_type = Column(String(20), nullable=False, default="json")
    byte_size = Column(Integer, nullable=False, default=0)
    # 产生该内容的 run（可空：REST 重晋升等无 run 上下文路径）。无 FK ——
    # 修订是持久证据，run 行删除不连带销毁内容历史。
    workflow_run_id = Column(String(255), nullable=True)
    # 用户 pin（置为 UTC now；unpin 清空）。pinned 的修订所引用的 blob
    # 绝不参与 GC（无论引用计数）。
    pinned_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # 有界投影（≤16 键约定）：content_fingerprint 等次级索引证据。
    # DB 列名 "metadata"；属性名 revision_metadata —— `metadata` 是
    # SQLAlchemy Declarative 保留字（与 Artifact.metadata_json 同款处理）。
    revision_metadata = Column("metadata", JSON, nullable=True)

    @property
    def pinned(self) -> bool:
        return self.pinned_at is not None

    __table_args__ = (
        # 内容身份幂等：同 artifact 同内容只有一行（重晋升复用，不 bump）。
        # 唯一组合索引同时服务 artifact 前缀扫描（0020 约定：不建冗余
        # 左前缀单列索引）。
        Index("uq_artifact_revision_content", "artifact_id", "content_sha256", unique=True),
        # 修订号单调唯一（0030）：并发不同内容修订读到同一 head 时不得产生
        # 重复 revision_no —— record_revision 撞此约束重读 head 重试一次。
        Index("uq_artifact_revision_no", "artifact_id", "revision_no", unique=True),
        Index("idx_artifact_revision_sha", "content_sha256"),
        Index("idx_artifact_revision_run", "workflow_run_id"),
        # round-1 review PERF MAJOR-2：GC / 保留扫描的三条覆盖索引（0031 同步
        # 建，存在性守卫）—— content_location = 引用计数 IN 扫描；
        # created_at = 保留策略超龄 cutoff 谓词（裸列，无函数包裹）；
        # pinned_at = pin 保护扫描（PG 部分索引只含未 pin 为 NULL 的行；
        # SQLite 退化普通索引 —— 列元组一致，漂移守卫按列元组比对）。
        Index("idx_artifact_revision_content_location", "content_location"),
        Index("idx_artifact_revision_created_at", "created_at"),
        Index(
            "idx_artifact_revision_pinned_at",
            "pinned_at",
            postgresql_where=text("pinned_at IS NOT NULL"),
        ),
        CheckConstraint("revision_no >= 1", name="ck_artifact_revision_no_pos"),
        CheckConstraint(
            "content_type IN ('json', 'binary')", name="ck_artifact_revision_content_type"
        ),
    )


class CartoProjectFact(Base):
    """项目级制图事实账本（ADR-0069 / cartographic-quality-rules-and-memory-spec P2）。

    记忆是**先验而非证据**：每一行只影响下一次作图的起点（默认色带、共享
    分类方案、偏好），永不参与 verdict 计算，也永不让某条规则跳过评审
    （ADR-0069 决策 2）。``validity_tier`` 是"当时那次评审的结论"的历史标签，
    不是本次的通行证。

    作用域严格是 project（ADR-0069 决策 1）：查询恒带 project 谓词，不存在
    跨项目的全局制图手艺库。
    """

    __tablename__ = "carto_project_facts"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(
        String(255), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    # preference | recipe_outcome | data_profile | shared_classification
    kind = Column(String(32), nullable=False)
    # 事实主体：偏好键 / recipe 名 / 数据集标识 / 分类方案的主题字段
    subject = Column(String(255), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    # 分类/分布指纹：shared_classification 与 data_profile 的漂移判定锚点
    fingerprint = Column(String(64), nullable=True)
    validity_tier = Column(String(32), nullable=True)
    evidence_digest = Column(String(64), nullable=True)
    # active | stale | conflicted | retired —— 只有 active 会被注入
    status = Column(String(16), nullable=False, default="active")
    # V11 W1.4（ADR-0161）只增列：记忆项置信度 [0,1]（None = 既有行为 1.0）
    # 与过期时间（None = 不过期）。get_active_facts 过滤 expires_at。
    confidence = Column(Float, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    last_verified_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        # 同一项目内 (kind, subject) 即事实身份：写入是 upsert 而非追加，
        # 否则同一条偏好会随 turn 数无界增长。
        UniqueConstraint("project_id", "kind", "subject", name="uq_carto_fact_identity"),
        # 注入查询的唯一形态：project + status + kind。
        Index("idx_carto_fact_project_status", "project_id", "status", "kind"),
        # LRU 淘汰按 last_verified_at 取最旧。
        Index("idx_carto_fact_project_verified", "project_id", "last_verified_at"),
        CheckConstraint(
            "kind IN ('preference', 'recipe_outcome', 'data_profile', "
            "'shared_classification')",
            name="ck_carto_fact_kind",
        ),
        CheckConstraint(
            "status IN ('active', 'stale', 'conflicted', 'retired')",
            name="ck_carto_fact_status",
        ),
    )

    project = relationship("Project", backref="carto_facts", lazy="selectin")


class MapProductVersion(Base):
    """Map Product 版本账本（ADR-0092 A6）。

    每次项目地图成品的实质落地（workflow run 产物集 + MapSpec 世代）记为一
    个不可变版本行，支持"数周后还能解释这张图是怎么来的"。diff_summary 由
    MapProductService 相对上一版本计算：data / algorithm / parameter /
    style / output 五个维度各自是否变化 —— style-only 变化不得触发分析重算，
    数据变化必须失效下游，这个判定就是版本对比的机器读面。
    """

    __tablename__ = "map_products"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # server_default mirrors migration 0022 (raw-SQL inserts also get 1).
    version_no = Column(Integer, nullable=False, default=1, server_default="1")
    # Product identity: canonical hash over (input fingerprints, workflow run
    # manifest compute plan, mapspec fingerprint, artifact content set).
    product_fingerprint = Column(String(64), nullable=True)
    input_dataset_fingerprints = Column(JSON, nullable=True)
    # Bounded compute-plan snapshot (step_id/capability/algorithm/tool + args)
    # so the version diff can compare algorithms/parameters against the
    # previous version without re-joining the run.
    compute_plan = Column(JSON, nullable=True)
    # Content fingerprints of the version's artifacts (bounded) — the
    # output_changed dimension of the version diff.
    output_fingerprints = Column(JSON, nullable=True)
    workflow_id = Column(String(255), nullable=True)
    workflow_run_id = Column(String(255), nullable=True)
    mapspec_fingerprint = Column(String(80), nullable=True)
    mapspec_revision = Column(Integer, nullable=True)
    recipe_id = Column(String(100), nullable=True)
    artifact_ids = Column(JSON, nullable=True)
    # {data_changed, algorithm_changed, parameter_changed, style_changed,
    #  output_changed, vs_version_no} — machine-readable diff vs previous row.
    diff_summary = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    # ── Lifecycle V2（ADR-0236，migration 0024；全部可空新增列）─────────
    # 版本定稿时的 MapSpec 文档快照（有界）。open/restore(style-only) 的
    # 授权依据；旧行无快照 = 诚实的 open 降级（可对比、不可回放）。
    mapspec_snapshot = Column(JSON, nullable=True)
    # 人可读标记（"report-final"/fork 名）与操作者（审计）。
    label = Column(String(200), nullable=True)
    actor = Column(String(255), nullable=True)
    # 谱系边：fork/restore/merge/rerun 的来源版本。版本行不可变 —— 生命
    # 周期操作永远是新增行（append-only 证据），绝不改写历史。
    parent_version_no = Column(Integer, nullable=True)
    # linear（缺省/旧行 NULL）| fork | restore | merge | rerun | auto
    lineage_kind = Column(String(20), nullable=True)

    @property
    def snapshot_available(self) -> bool:
        """ADR-0236：快照在场性（response 投影用；旧行 = False 诚实缺省）。"""
        return bool(self.mapspec_snapshot)

    __table_args__ = (
        UniqueConstraint("project_id", "version_no", name="uq_map_product_version"),
        # No left-prefix project_id index duplicates (0020 write-amplification
        # convention): the UNIQUE backing index serves project-scoped scans.
        Index("idx_map_product_run", "workflow_run_id"),
        CheckConstraint("version_no >= 1", name="ck_map_product_version_pos"),
    )


class WorkflowSchedule(Base):
    """工作流定时调度（ADR-0331）。

    一行 = 一个工作流的「何时运行」声明：cron 表达式或固定间隔 +
    IANA 时区 + misfire 策略。执行器（``workflow_runtime.schedules.tick``）
    以 ``(enabled, next_run_at)`` 轮询到期行并以 ``FOR UPDATE SKIP LOCKED``
    认领（多 worker 下同一到期行只触发一次；SQLite 方言忽略锁子句，
    可观察的只触发一次语义由「先提交者推进 next_run_at」保证）。
    触发产物是既有 ``WorkflowRun``（复用 WorkflowEngine，无第二执行器）；
    ``last_run_id`` 是调度→运行的溯源指针。
    """

    __tablename__ = "workflow_schedules"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), nullable=False)
    workflow_id = Column(String(255), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(16), nullable=False)
    #: cron: 5 字段表达式（分 时 日 月 周）；interval: 正整数秒（字符串承载）。
    expr = Column(String(255), nullable=False)
    timezone = Column(String(64), nullable=False, default="UTC")
    misfire = Column(String(16), nullable=False, default="skip")
    inputs_json = Column(JSON, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    next_run_at = Column(DateTime, nullable=True)
    last_run_at = Column(DateTime, nullable=True)
    last_run_id = Column(String(255), nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_workflow_schedule_due", "enabled", "next_run_at"),
        Index("idx_workflow_schedule_workflow", "workflow_id"),
        CheckConstraint(
            "kind IN ('cron', 'interval')", name="ck_workflow_schedule_kind",
        ),
        CheckConstraint(
            "misfire IN ('skip', 'run_once')", name="ck_workflow_schedule_misfire",
        ),
    )


class WorkflowScheduleRun(Base):
    """调度执行历史台账（ADR-0334 WP3）。

    tick / run-now 每次实际触发写一行：``slot`` = 被认领的到期时刻
    （naive UTC ISO），``(schedule_id, slot)`` 唯一约束即 durable 投递的
    幂等锁（ADR-0334 D1/D3）——同一到期时刻重复投递只可能存在一行，
    第二次插入撞约束即视为重复投递并跳过。``status`` 生命周期：
    pending（tick 已认领、durable job 待建/在途）→ triggered（run 已创建）/
    failed（投递失败或重试耗尽）；``running`` = run_now 同步在途（不建
    durable job，也不参与 orphan pending 补偿扫描，F374）；``skipped`` =
    misfire 收敛的诚实披露（ADR-0336 WP6 实装：status=skipped +
    error_code=misfire_skipped，无 run_id）。词表由库级 CHECK
    ``ck_workflow_schedule_run_status`` 约束（迁移 0131 加入 running）。
    """

    __tablename__ = "workflow_schedule_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    schedule_id = Column(String(255), ForeignKey("workflow_schedules.id", ondelete="CASCADE"), nullable=False)
    slot = Column(String(64), nullable=False)
    run_id = Column(String(255), nullable=True)
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    triggered_at = Column(DateTime, nullable=False)
    error_code = Column(String(64), nullable=True)

    __table_args__ = (
        Index("uq_workflow_schedule_run_slot", "schedule_id", "slot", unique=True),
        Index("idx_workflow_schedule_run_history", "schedule_id", "triggered_at"),
        CheckConstraint(
            "status IN ('pending', 'running', 'triggered', 'failed', 'skipped')",
            name="ck_workflow_schedule_run_status",
        ),
    )


class WorkflowWebhookHook(Base):
    """工作流 Webhook 钩子（ADR-0331）。

    token/secret 只存 sha256 摘要；明文在创建响应中一次性返回，此后
    不可再取（丢失即轮换：删钩子重建）。触发入口
    ``POST /api/v1/hooks/workflows/{token}`` 免登录——签名即凭证。
    """

    __tablename__ = "workflow_webhook_hooks"

    id = Column(String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String(255), nullable=False)
    workflow_id = Column(String(255), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False)
    token_sha256 = Column(String(64), nullable=False)
    secret_sha256 = Column(String(64), nullable=False)
    # 密钥轮换宽限（ADR-0334）：轮换把旧摘要移入 grace 字段并盖 grace_until
    # 戳——宽限期内旧签名仍接受（调用方平滑换钥），到期后只认新摘要。
    # 惰性失效：不主动清列，验签读路径按时间判定（无清扫任务）。
    grace_secret_sha256 = Column(String(64), nullable=True)
    grace_until = Column(DateTime, nullable=True)
    algo = Column(String(32), nullable=False, default="hmac-sha256")
    enabled = Column(Boolean, nullable=False, default=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("uq_workflow_webhook_hook_token", "token_sha256", unique=True),
        Index("idx_workflow_webhook_hook_workflow", "workflow_id"),
    )


class WorkflowWebhookDelivery(Base):
    """Webhook 投递流水（ADR-0331 防重放台账）。

    ``delivery_id`` 唯一约束即防重放锁：先插入后触发，撞约束 = 重放
    （409），无检查-再插入竞态窗口。
    """

    __tablename__ = "workflow_webhook_deliveries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    delivery_id = Column(String(255), nullable=False)
    hook_id = Column(String(255), ForeignKey("workflow_webhook_hooks.id", ondelete="CASCADE"), nullable=False)
    received_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    status = Column(String(32), nullable=False, default="accepted")
    #: 触发产物（WorkflowRun.id）；触发失败时为 NULL，detail 记原因。
    run_id = Column(String(255), nullable=True)
    detail = Column(String(255), nullable=True)
    #: review P1-1：签名摘要（sha256(hook_id + v1 签名)）——与 hook 组成
    #: 唯一约束，改 delivery id 重放同一签名同样 409（防重放绑定已签名
    #: 材料，而非仅信任未签名的 header id）。
    sig_sha256 = Column(String(64), nullable=False, default="")

    __table_args__ = (
        Index("uq_workflow_webhook_delivery_id", "delivery_id", unique=True),
        Index("uq_workflow_webhook_delivery_sig", "hook_id", "sig_sha256", unique=True),
        Index("idx_workflow_webhook_delivery_hook", "hook_id"),
    )


__all__ = [
    "Project",
    "ProjectDataset",
    "Workflow",
    "WorkflowRevision",
    "WorkflowRun",
    "WorkflowSchedule",
    "WorkflowScheduleRun",
    "WorkflowWebhookHook",
    "WorkflowWebhookDelivery",
    "Artifact",
    "ArtifactRevision",
    "ArtifactLineage",
    "CartoProjectFact",
    "MapProductVersion",
    "WorkflowBudget",
    "WorkflowBudgetEvent",
]
