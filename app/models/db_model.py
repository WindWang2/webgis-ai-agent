"""
PostgreSQL + PostGIS 数据库模型
B011 Fix: 使用统一的 Base 单例，避免重复定义冲突
"""
import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Boolean, BigInteger, ForeignKey, Index, UniqueConstraint, JSON, CheckConstraint, text as sa_text
)
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.core.owner_tokens import OwnerTokenColumn

class Organization(Base):
    """组织机构表"""
    __tablename__ = "organizations"
    
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    description = Column(Text)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

class User(Base):
    """用户表"""
    __tablename__ = "users"
    
    id = Column(String(255), primary_key=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"))
    username = Column(String(100), nullable=False, unique=True)
    email = Column(String(255), unique=True, nullable=False)
    password_hash = Column(String(255))
    full_name = Column(String(255))
    avatar_url = Column(String(500))
    role = Column(String(20), default="viewer")
    is_active = Column(Boolean, default=True)
    email_verified = Column(Boolean, default=False)
    last_login = Column(DateTime)
    login_count = Column(Integer, default=0)
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    
    # #1745 4：``selectin`` 让底座依赖（auth.get_current_user_with_version
    # 的 select(User)）每次请求都多发一条 SELECT organizations，而它只消费
    # token_version/is_active/role/org_id 四个标量列。改惰性加载：认证路径
    # 零额外查询；确有组织信息需求的查询点自行 selectinload/joinedload
    # （仓库内无任何 User.organization 消费面）。
    organization = relationship("Organization", backref="users", lazy="select")

    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'editor', 'admin')", name="ck_user_role"),
    )

class Layer(Base):
    """图层表 - 支持 Vector/Raster/Tile 三种类型"""
    __tablename__ = "layers"
    
    # SQLite 只把「INTEGER PRIMARY KEY」当 rowid 别名（自增）；BIGINT 主键不
    # 自增，不显式给 id 的插入会 NOT NULL 失败（与 AnalysisTask.id 同款 variant）。
    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    creator_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(255), nullable=False, index=True)
    description = Column(Text)
    category = Column(String(50), index=True)
    layer_type = Column(String(20), nullable=False)
    geometry_type = Column(String(50))
    source_format = Column(String(50))
    source_url = Column(String(1000))
    crs = Column(String(100), default="EPSG:4326")
    bounds = Column(JSON)
    feature_count = Column(BigInteger, default=0)
    # style_config 充当当前图层套用的 template_id 指针（如 {"template_id": "tmpl_..."} 或直接存 ID 字符串）
    style_config = Column(JSON)
    visibility = Column(String(20), default="org")
    is_basemap = Column(Boolean, default=False)
    status = Column(String(20), default="pending")
    error_message = Column(Text)
    processing_progress = Column(Integer, default=0)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    
    __table_args__ = (
        UniqueConstraint("org_id", "name", name="uq_layer_org_name"),
        Index("idx_layer_status", "status"),
        Index("idx_layer_created", "created_at"),
        Index("idx_layer_org_status", "org_id", "status"),
        Index("idx_layer_org_category_status", "org_id", "category", "status"),
        CheckConstraint("layer_type IN ('vector', 'raster', 'tile')", name="ck_layer_type"),
        CheckConstraint("visibility IN ('org', 'public', 'private')", name="ck_layer_visibility"),
        CheckConstraint("status IN ('pending', 'processing', 'ready', 'error')", name="ck_layer_status"),
    )
    
    organization = relationship("Organization", backref="layers", lazy="selectin")
    creator = relationship("User", backref="layers", lazy="selectin")

class AnalysisTask(Base):
    """统一 durable job 表（ADR-0052）。

    原为「空间分析任务表」且无生产调用方。ADR-0052 把它演进成 Agent task /
    空间分析 job / Celery job 的统一持久化事实源，而不是新建第二套 Job 表 ——
    它已经具备 status CHECK、progress、retry_count、queued/started/completed
    时间戳、org/creator 归属与 JSON 载荷列，缺的只是关联与取消/租约字段。

    迁移：migrations/versions/0013_unified_durable_job_runtime.py（additive，
    老数据行不需要改写）。
    """
    __tablename__ = "analysis_tasks"
    
    # ADR-0052: SQLite 只把「INTEGER PRIMARY KEY」当 rowid 别名（即自增）；BIGINT 主键
    # 不自增，插入时会 NOT NULL 失败。durable job 现在是热路径，必须能在本地
    # SQLite 与生产 PostgreSQL 上都自增，故用 dialect variant。
    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    # 归属由 creator_id + owner_token + session_id 三元组证明。
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    creator_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    layer_id = Column(BigInteger, ForeignKey("layers.id", ondelete="SET NULL"), nullable=True)
    result_layer_id = Column(BigInteger, ForeignKey("layers.id", ondelete="SET NULL"), nullable=True)
    task_type = Column(String(50), nullable=False)
    parameters = Column(JSON, nullable=False)
    celery_task_id = Column(String(100), unique=True)
    # 注意：不要在这里加 index=True —— __table_args__ 里已有 idx_task_status，
    # 两者会在 create_all 下生成两个内容相同的索引（写放大且无收益）。
    status = Column(String(20), default="pending")
    progress = Column(Integer, default=0)
    progress_message = Column(String(255))
    result_summary = Column(JSON)
    error_trace = Column(Text)
    retry_count = Column(Integer, default=0)
    max_retries = Column(Integer, default=3)
    queued_at = Column(DateTime)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # ── ADR-0052 统一 durable job 字段 ──────────────────────────────
    #: 执行域：agent / analysis / workflow / explorer（JobKind）
    job_kind = Column(String(20), nullable=True, default="analysis")
    #: 展示名。前端任务中心的标题，不含用户原文（避免 §35 的原文泄漏面扩大）
    display_name = Column(String(200), nullable=True)
    #: 会话归属。匿名会话的权限证明链：session_id → Conversation.owner_token
    session_id = Column(String(255), nullable=True)
    #: Anonymous ownership verifier; SQL binds hash transport credentials.
    owner_token = Column(OwnerTokenColumn(), nullable=True)
    project_id = Column(String(255), nullable=True)
    #: Agent 侧关联（形成 Agent Turn → Tool Step → Durable Job 链）
    run_id = Column(String(64), nullable=True)
    turn_id = Column(String(64), nullable=True)
    tool_call_id = Column(String(128), nullable=True)
    agent_task_id = Column(String(64), nullable=True)
    agent_step_id = Column(String(32), nullable=True)
    #: 幂等键。同一逻辑提交重复到达（SSE 重连 / 双击 / API retry）时复用同一行
    idempotency_key = Column(String(128), nullable=True, unique=True)
    #: 当前尝试序号（从 1 开始）。retry 创建新 attempt 而不是覆盖失败证据
    attempt = Column(Integer, default=1)
    #: 执行者标识（hostname:pid 或 celery worker 名），用于 stale 归因
    worker_id = Column(String(128), nullable=True)
    #: 取消请求的持久事实源 —— 进程重启不丢
    cancel_requested_at = Column(DateTime, nullable=True)
    #: worker 心跳。running 且心跳超时 → stale（规范 §25）
    heartbeat_at = Column(DateTime, nullable=True)
    #: 结果指针（artifact id / 存储路径），巨型结果不入 result_summary（规范 §38）
    result_ref = Column(String(512), nullable=True)
    #: 重跑描述符 {task, args, kwargs}。retry 靠它忠实重新入队 —— parameters 是
    #: 脱敏+截断后的展示摘要，无法用于重跑。写入前经敏感键脱敏与体积上限校验，
    #: 且**绝不**通过任何 API 返回（JobView 里没有这个字段）。
    dispatch_spec = Column(JSON, nullable=True)
    
    __table_args__ = (
        Index("idx_task_status", "status"),
        Index("idx_task_org_status", "org_id", "status"),
        Index("idx_task_org_type_status", "org_id", "task_type", "status"),
        # ADR-0052: 任务中心的三条主查询路径
        Index("idx_task_session_created", "session_id", "created_at"),
        Index("idx_task_creator_created", "creator_id", "created_at"),
        # SEC-08: 匿名归属路径（_ownership_predicate 的 OR 分支）—— 无索引会全表扫描
        Index("idx_task_owner_token", "owner_token"),
        Index("idx_task_status_heartbeat", "status", "heartbeat_at"),
        Index("idx_task_agent_task", "agent_task_id"),
        CheckConstraint(
            "status IN ('pending', 'queued', 'running', 'cancelling', 'completed', 'failed', 'cancelled', 'stale')",
            name="ck_task_status",
        ),
        CheckConstraint("progress >= 0 AND progress <= 100", name="ck_task_progress"),
    )

class LayerPermission(Base):
    """图层权限细粒度控制"""
    __tablename__ = "layer_permissions"
    
    id = Column(Integer, primary_key=True)
    layer_id = Column(BigInteger, ForeignKey("layers.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    permission = Column(String(20), nullable=False)
    granted_by = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"))
    granted_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime)
    
    __table_args__ = (
        UniqueConstraint("layer_id", "user_id", name="uq_permission"),
        CheckConstraint("permission IN ('read', 'write', 'admin')", name="ck_permission"),
    )
    
    layer = relationship("Layer", backref="permissions", lazy="selectin")
    user = relationship("User", foreign_keys=[user_id], lazy="selectin")

def get_init_sql():
    """获取 PostGIS 初始化 SQL"""
    return """
    CREATE EXTENSION IF NOT EXISTS postgis;
    CREATE EXTENSION IF NOT EXISTS postgis_topology;
    """

class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(String(255), primary_key=True)
    # Nullable：兼容历史匿名会话；新认证会话写入 users.id；查询时按 owner 过滤
    # #1417: CASCADE so deleting a user does not leave owner_token-orphan sessions
    user_id = Column(String(255), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    title = Column(String(200), default="新对话")
    # SHA-256 anonymous credential verifier. NULL legacy rows fail closed.
    # Only the creating request receives the raw credential; subsequent
    # requests prove ownership with X-Session-Token, never the stored digest.
    owner_token = Column(OwnerTokenColumn(), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")

class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(255), ForeignKey("conversations.id", ondelete="CASCADE"))
    role = Column(String(20), nullable=False)  # user / assistant / tool
    content = Column(Text, default="")
    reasoning_content = Column(Text, nullable=True)  # reasoning/thinking process
    tool_calls = Column(JSON, nullable=True)  # FC tool calls
    tool_call_id = Column(String(255), nullable=True)
    tool_result = Column(JSON, nullable=True)  # tool execution result
    # G36（ADR-0291）：用户消息的视觉附件元数据（evidence refs + 回执摘要；
    # 只存有界元数据，绝不存 base64）。NULL = 无附件（存量行零改动）。
    attachments = Column(JSON, nullable=True)
    # G43（ADR-0295）：用户消息的本轮上下文装配回执摘要（receipt_id/turn_id/
    # digest/status/计数 —— 完整回执按 session+turn 查询 turn_context_receipts）。
    # NULL = 无回执（legacy 会话/早于本功能的 turn，UI 显示 coverage limited）。
    context_receipt = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    conversation = relationship("Conversation", back_populates="messages")

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant', 'tool')", name="ck_message_role"),
        # BUG-15: 按会话取消息列表（history load）几乎总是
        # WHERE conversation_id = ? ORDER BY created_at，原表无覆盖索引 → 全表扫描 + filesort。
        Index("idx_message_conversation_created", "conversation_id", "created_at"),
    )


class CartographyTemplate(Base):
    """地图制图模板表 - 支持 basemap / symbology / layout / thematic 四种类别"""
    __tablename__ = "cartography_templates"
    
    id = Column(String(255), primary_key=True)
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    creator_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind = Column(String(50), nullable=False, index=True)
    name = Column(String(255), nullable=False, index=True)
    category = Column(String(100), index=True)
    keywords = Column(JSON, nullable=False, default=list)
    description = Column(Text)
    payload = Column(JSON, nullable=False)
    is_builtin = Column(Boolean, nullable=False, default=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_template_builtin_kind", "is_builtin", "kind"),
        Index("idx_template_org_kind", "org_id", "kind"),
        CheckConstraint("kind IN ('basemap', 'symbology', 'layout', 'thematic')", name="ck_template_kind"),
    )

    organization = relationship("Organization", backref="templates", lazy="selectin")
    creator = relationship("User", backref="templates", lazy="selectin")


class GeoComputeNodeResult(Base):
    """GeoCompute V5 跨进程 checkpoint 复用索引（audit 06 §6.1 step 3）。

    durable 节点完成后把 ``{owner_scope, node_semantic_fingerprint,
    result_ref, session_id, upstream_fingerprints, created_at}`` 记入本表：
    下一次同 owner 同语义指纹的 durable 节点派发**之前**，执行器先查本表
    （上游输出指纹一致 + result_ref 仍可解析才复用），命中即跳过派发。

    边界（诚实声明）：
    - 这是**缓存索引**，不是第二任务状态机 —— 只在节点完成后 upsert 一次、
      无状态迁移；job 真相仍在 analysis_tasks（单一任务真相不变）。
    - ``result_ref`` 是 session ref；``session_id`` 随行存储（解析 ref 必需）。
    - owner 域沿用 ``executor.owner_scope_for`` 的哈希域（绝不明文身份，
      绝不跨 owner 共享）。
    - 有界：每 owner 仅保留最近 64 条（写入时按 created_at LRU 剪枝）；
      (owner_scope, node_fingerprint) 唯一 —— 重写即刷新。
    - 读取方 fail-open：表缺失/DB 不可用 → 视为未命中，重算（诚实但变慢）。
    """
    __tablename__ = "geocompute_node_results"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    #: ADR-0139 租户作用域（organizations.id 字符串原文；明文纪律同
    #: geocompute_runs.org_id——无 FK，跨库可移植）。查询级隔离的过滤键。
    org_id = Column(String(255), nullable=False)
    #: executor.owner_scope_for 输出（"u:<hash>" / "s:<hash>" / "anonymous"）
    owner_scope = Column(String(40), nullable=False)
    #: 节点语义指纹（plan.ExecutionNode.semantic_fingerprint，16 hex）
    node_fingerprint = Column(String(32), nullable=False)
    #: session ref 指针（解析会话存储里的特征载荷）
    result_ref = Column(String(512), nullable=False)
    #: ref 所属会话（session_data_manager.get(session_id, ref) 必需）
    session_id = Column(String(255), nullable=False)
    #: 完成时的上游输出指纹 {node_id: fp} —— 复用前的陈旧校验依据
    upstream_fingerprints = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("uq_gc_node_result_owner_fp", "owner_scope", "node_fingerprint", unique=True),
        Index("idx_gc_node_result_owner_created", "owner_scope", "created_at"),
        Index("idx_gc_node_result_org_created", "org_id", "created_at"),
    )


class GeoComputeRunEvidence(Base):
    """GeoCompute V5 run 终态证据快照（audit 06 §6.1 step 2）。

    run 进入终态时把**有界（≤16KB）**的 ExecutionRun 摘要（status/evidence，
    绝无载荷）以 run_id 为主键写入一行；进程重启后 ``get_run`` 内存未命中
    时按 owner 域校验读本表回放，REST 读取不再 404。

    边界：append-once/upsert-on-terminal 的只读证据表 —— 没有状态迁移、
    不参与调度决策，绝不是第二 run 注册表（进程内注册表仍是运行期真相）。
    """
    __tablename__ = "geocompute_run_evidence"

    #: run id（"gexec-<hex12>"）
    run_id = Column(String(64), primary_key=True)
    #: ADR-0139 租户作用域（organizations.id 字符串原文；纪律同 geocompute_runs）
    org_id = Column(String(255), nullable=False)
    #: owner 域（owner_scope_for）；读取侧按它做隔离，他人一律 404
    owner_scope = Column(String(40), nullable=False)
    #: 终态：completed | failed | cancelled
    status = Column(String(20), nullable=False)
    #: 有界快照 JSON（≤16KB；{run, evidence, truncated?}）
    snapshot = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_gc_run_evidence_owner", "owner_scope"),
        Index("idx_gc_run_evidence_org_created", "org_id", "created_at"),
    )


class GeoComputeClusterRun(Base):
    """GeoCompute V6 run 级持久生命周期（cluster control plane 真相）。

    V5 的 run 注册表是进程内存态（executor._runs）—— 多副本下 cancel/
    get_run 只见本进程，进程崩溃后在飞 run 无任何记录。本表给 run 获得
    job 级（analysis_tasks）早已具备的语义：持久状态、lease/epoch fencing、
    心跳、取消旗标、attempt 计数。

    单一事实源边界（01-architecture.md）：
    - 本表 = run **生命周期**真相（状态/lease/取消/优先级/plan 快照）；
    - 节点 job 真相仍 = ``analysis_tasks``（绝不建第二任务状态机）；
    - 终态证据仍 = ``geocompute_run_evidence``（本表不复制 snapshot，
      ``terminal`` 后读取侧按 run_id 关联证据表）；
    - 载荷 = session ref（绝无 features/rows 进 DB 行）。
    """
    __tablename__ = "geocompute_runs"

    #: 自增提交序号（SQLite 需要 INTEGER PK 才有 autoincrement；fairness
    #: 的 submit seq / 列表排序都以它为准 —— 单调、无墙钟歧义）。
    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    #: run id（"gexec-<hex12>"，与 engine 内存注册表/证据表同一词表）
    run_id = Column(String(64), nullable=False)
    #: owner 域（executor.owner_scope_for）；读隔离与证据表同一纪律
    owner_scope = Column(String(40), nullable=False)
    #: cluster 状态机（cluster.contracts.ClusterRunStatus 词表）
    status = Column(String(20), nullable=False, default="queued")
    #: 计划指纹（graph_fingerprint）
    plan_fingerprint = Column(String(32), nullable=False)
    #: plan JSON 快照（ExecutionPlan.model_dump；≤256KB 上界在写入侧强制，
    #: coordinator 崩溃后据此重建计划 —— 恢复的唯一输入）
    plan_snapshot = Column(JSON, nullable=False)
    session_id = Column(String(255), nullable=True)
    #: 执行身份（coordinator 恢复执行所需的最小身份集）。与 analysis_tasks
    #: 同一**明文纪律**（但本表无 FK：org_id 存字符串原文，跨库可移植）——
    #: 绝不出现在任何用户面投影（get_run_internal 仅 coordinator 消费）。
    creator_id = Column(String(255), nullable=True)
    #: ADR-0139：V8 全表 org_id 落库（0033 引入为 nullable；0036 起回填后
    #: NOT NULL——租户作用域成为 run 行的硬约束）。
    org_id = Column(String(255), nullable=False)
    #: 原始 project_id（与 analysis_tasks.project_id 同一明文纪律）——
    #: 治理作用域命名与同步执行路径一致（project_key 哈希只做账本/公平键，
    #: 再哈希会造成 cluster 与同步路径 scope 不互通，round1 m3）
    project_id = Column(String(255), nullable=True)
    #: 身份域哈希（tenant ← org_id、project ← project_id；owner_scope 同款
    #: 哈希域 —— 账本/公平排序键绝不明文身份）
    tenant_key = Column(String(40), nullable=True)
    project_key = Column(String(40), nullable=True)
    #: 优先级（RunPriority 词表 0/5/10；抢占与公平排序键）
    priority = Column(Integer, nullable=False, default=5)
    #: lease 丢失（reclaim）次数（上界 DEFAULT_MAX_RUN_ATTEMPTS）
    attempts = Column(Integer, nullable=False, default=0)
    #: 被抢占次数（livelock 保险丝 MAX_PREEMPTS）
    preempts = Column(Integer, nullable=False, default=0)
    #: fencing epoch（每次认领 +1；所有写路径 CAS 校验）
    lease_epoch = Column(Integer, nullable=False, default=0)
    coordinator_id = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    #: 取消请求的持久事实源（任意进程可写；与 analysis_tasks.cancel_requested_at 同模式）
    cancel_requested_at = Column(DateTime, nullable=True)
    #: 抢占请求旗标（跨 coordinator；执行侧心跳循环观察后在节点边界让出）
    yield_requested_at = Column(DateTime, nullable=True)
    #: 最近一次派发序号（= 本行 id；fairness 的租户轮转状态可由
    #: MAX(dispatch_seq) GROUP BY tenant 重建 —— coordinator 无隐藏内存态）
    dispatch_seq = Column(Integer, nullable=True)
    #: 集群账本预留（reclaim 时按此精确归还 —— 与状态转移同事务）
    reserved_rows = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    reserved_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    reserved_units = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    #: V8：内存/GPU 维度预留（同 reserved_* 精确归还纪律）
    reserved_mem_mb = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    reserved_gpu = Column(Integer, nullable=False, default=0)
    #: 必需 profile 通道（["raster","heavy_cpu"]）；能力匹配的依据
    required_profiles = Column(JSON, nullable=True)
    #: V7：run 级资源 envelope（cluster.contracts.ResourceRequest 投影；
    #: ≤1KB 写入侧钳制）。可空 = V6 行为：只按 required_profiles 匹配。
    resource_request = Column(JSON, nullable=True)
    error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    started_at = Column(DateTime, nullable=True)
    terminal_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("run_id", name="uq_gc_run_run_id"),
        CheckConstraint(
            "status IN ('queued','leased','running','completed','failed',"
            "'cancelled','preempted')",
            name="ck_gc_run_status",
        ),
        CheckConstraint("priority IN (0,5,10)", name="ck_gc_run_priority"),
        Index("idx_gc_run_owner_id", "owner_scope", "id"),
        Index("idx_gc_run_org_created", "org_id", "created_at"),
        Index("idx_gc_run_status_priority", "status", "priority"),
        Index("idx_gc_run_lease_expiry", "status", "lease_expires_at"),
        Index("idx_gc_run_tenant_dispatch", "tenant_key", "dispatch_seq"),
    )


class GeoComputeClusterWorker(Base):
    """GeoCompute V6 worker/coordinator 注册表（心跳 + 能力 + leadership）。

    coordinator 行复用本表（role='coordinator'）：leadership 就是它身上的
    lease epoch CAS —— 任一时刻仅一个 coordinator 持有调度权（脑裂时旧者
    的 CAS 全部失败）。celery worker 行声明其消费的 profile 队列与槽位，
    scheduler 据此做能力匹配（无对应通道的 run 留队，消除队头阻塞）。
    """
    __tablename__ = "geocompute_workers"

    worker_id = Column(String(128), primary_key=True)
    role = Column(String(20), nullable=False, default="worker")
    #: ADR-0139：控制面信任域列（NULL = 服务全部租户）。worker/coordinator
    #: 行不随 org 分裂（一个 worker 承载多租户 run），故保持 nullable、
    #: 不参与查询级隔离（见 docs/dev/security-tenancy-recon.md §3.2）。
    org_id = Column(String(255), nullable=True)
    #: {profile: slots}（coordinator 为空 dict）
    profiles = Column(JSON, nullable=True)
    #: V7：能力剖面（cluster.capabilities.WorkerCapabilityProfile 投影；
    #: ≤4KB 写入侧钳制。可空 = V6 语义：placement 只按 profiles 匹配）。
    capability = Column(JSON, nullable=True)
    heartbeat_at = Column(DateTime, nullable=False)
    lease_epoch = Column(Integer, nullable=False, default=0)
    lease_expires_at = Column(DateTime, nullable=True)
    started_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    info = Column(JSON, nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('coordinator','worker')", name="ck_gc_worker_role"),
        Index("idx_gc_worker_role_heartbeat", "role", "heartbeat_at"),
    )


class GeoComputeRunEvent(Base):
    """GeoCompute V7 分布式执行事件（有界 observability trace）。

    单一事实源边界（01-architecture.md §2.5）：
    - **终态证据 of record 仍是 ``geocompute_run_evidence``**（append-once，
      全文件无 delete）—— 本表是尽力而为的执行过程 trace，随 run 行
      retention 级联删除 + 独立 TTL 清理；
    - 写入方 = coordinator + worker 进程（run_id 经 task_kwargs 显式穿透，
      Celery 边界丢 contextvars）；append 独立短事务，任何失败 fail-open
      （丢弃 + metric），绝不抛进节点执行路径；
    - 有界：节点级事件 per-run ≤512（append 前 COUNT，超限丢弃 + metric）；
      run 级/终态/治理事件豁免预算（终态可见性不因节点事件洪泛丢失）；
    - per-run 单调序 = 全局自增 id（弃稠密 per-run seq，消除分配竞争面）；
      断点续读游标 = after_id。
    """
    __tablename__ = "geocompute_run_events"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    run_id = Column(String(64), nullable=False)
    #: ADR-0139 租户作用域（organizations.id 字符串原文）；写入侧由 run 行
    #: 传播（append 调用方持 run 上下文），隔离读按 run 归属 + org 双键。
    org_id = Column(String(255), nullable=False)
    #: 封闭词表（cluster.events.EVENT_VOCABULARY；≤32 字符）
    event = Column(String(32), nullable=False)
    node_id = Column(String(128), nullable=True)
    worker_id = Column(String(128), nullable=True)
    attempt = Column(Integer, nullable=True)
    status = Column(String(20), nullable=True)
    rows = Column(Integer, nullable=True)
    bytes_ = Column("bytes", BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_gc_event_run_id", "run_id", "id"),
        Index("idx_gc_event_created", "created_at"),
        Index("idx_gc_event_org_created", "org_id", "created_at"),
    )


class GeoComputeWorkerCache(Base):
    """GeoCompute V7 worker 对象缓存的位置**声明**注册表（非缓存本体）。

    - worker 本地盘是缓存本体；本表只回答「某 worker 是否声明持有某 owner
      域的某内容键」—— 一切不一致（TTL 竞态/prune 后复活/登记失败）的失败
      方向都是 miss → 走 session/BlobStore 重物化（性能损失非正确性损失）；
    - 跨 owner 不泄漏：cache_key = sha256(owner_scope + ":" + locality_key)，
      查找/登记/打分全部按 owner 派生键精确匹配；worker 本地缓存键同样绑定
      owner 域，每次复用均过 owner/digest 校验；
    - 有界：per-worker entries ≤64 / bytes ≤4GiB（写入侧 LRU 逐出）；TTL 由
      coordinator tick 批量清理；worker 注销/prune 同批删除其行。
    """
    __tablename__ = "geocompute_worker_cache"

    worker_id = Column(String(128), primary_key=True)
    cache_key = Column(String(64), primary_key=True)
    #: owner 域哈希（与 cache_key 一致来源；审计投影用，不参与寻址）
    owner_scope = Column(String(40), nullable=False)
    #: ADR-0139：控制面信任域列（NULL = 服务全部租户；本地缓存位置声明
    #: 由 worker 进程写入，跨租户承载，不参与查询级隔离）。
    org_id = Column(String(255), nullable=True)
    size_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    cached_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    last_hit_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_gc_wcache_worker_hit", "worker_id", "last_hit_at"),
        Index("idx_gc_wcache_cached_at", "cached_at"),
    )


class GeoComputeResourceUsage(Base):
    """GeoCompute V6 集群资源账本（tenant/project/global 三级，run 粒度）。

    记账全部是**单语句条件 UPDATE**（SQLite/PG 同语义）：
    - reserve：``usage + Δ <= limit`` 才生效（rowcount=0 → 拒绝）；
    - release：``MAX(0, usage - Δ)`` 钳零（与 reclaim 同事务，CAS 保证
      exactly-once）。
    ``limit`` 列 NULL = 不设限。这是集群层准入（防止 N coordinator 各自
    L1 governor 叠加成 N 倍全局限额）；进程内 L1 树（budgets.ResourceGovernor）
    在任何模式下仍是执行进程的权威 —— 两层各管一个爆炸半径。
    """
    __tablename__ = "geocompute_resource_usage"

    #: "global" | "t:<hash12>" | "p:<hash12>"
    scope_key = Column(String(80), primary_key=True)
    #: ADR-0139：控制面信任域列（NULL = global/历史哈希行不可逆推）。
    #: 新写入在调用方持真实 org_id 时打标（t: 作用域行），仅作审计投影。
    org_id = Column(String(255), nullable=True)
    usage_rows = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    usage_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    usage_units = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    limit_rows = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    limit_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    limit_units = Column(Integer, nullable=True)
    #: V8：内存（MiB）与 GPU 卡数计数维度（enforcing reserve 防超卖）。
    #: 0/NULL 缺省 = V7 语义逐字节兼容（不记账/不设限）。
    usage_mem_mb = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    limit_mem_mb = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    usage_gpu = Column(Integer, nullable=False, default=0)
    limit_gpu = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class GeoComputeArtifact(Base):
    """GeoCompute V8 artifact exchange 登记（内容寻址 BlobStore 的元数据投影）。

    事实源边界：载荷字节真相 = BlobStore（内容哈希寻址，put-if-absent）；
    本表只承载**元数据**（大小/编解码/run 归属/TTL）——cleanup 与可观测
    （transfer/spill 指标）的查询输入，绝不复制载荷。行丢失 = 孤儿字节
    （TTL 清扫兜底），绝不是数据丢失。
    """
    __tablename__ = "geocompute_artifacts"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    #: 内容哈希（sha256 hex 64；与 BlobStore 键同一词表）
    artifact_key = Column(String(64), nullable=False)
    #: 归属（cleanup 按 run retention 级联；owner 域隔离读）
    run_id = Column(String(64), nullable=True)
    owner_scope = Column(String(40), nullable=True)
    #: ADR-0139 租户作用域（organizations.id 字符串原文）；写入侧由 run 行
    #: 传播（_register 调用方持 run 上下文）。
    org_id = Column(String(255), nullable=False)
    #: payload | spill | export（封闭词表，exchange 写入侧校验）
    kind = Column(String(20), nullable=False, default="payload")
    #: raw | zlib（V8 内置两种；新编解码走词表扩展）
    codec = Column(String(10), nullable=False, default="raw")
    size_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=False, default=0)
    stored_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    last_hit_at = Column(DateTime, nullable=True)
    #: NULL = 不过期（跟随 run retention）；cleanup 只动 expires 过期行
    expires_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("artifact_key", name="uq_gc_artifact_key"),
        Index("idx_gc_artifact_run", "run_id", "id"),
        Index("idx_gc_artifact_org", "org_id", "stored_at"),
        Index("idx_gc_artifact_expiry", "expires_at"),
    )


class GeoComputeTaskQuarantine(Base):
    """GeoCompute V8 poison task quarantine（同指纹反复失败 → 有界隔离）。

    同一 owner 域内同一节点语义指纹在多个 run 反复非瞬态失败 → 记数并
    在窗口内快失败（``POISON_QUARANTINED``）—— 防「毒任务」反复占用
    集群槽位。窗口过期自动解封（查询侧惰性判定，无后台清扫依赖）。
    """
    __tablename__ = "geocompute_task_quarantine"

    #: owner 域隔离（与复用索引同纪律：毒是 per-owner 事实，不跨域传染）
    owner_scope = Column(String(40), primary_key=True)
    task_fingerprint = Column(String(64), primary_key=True)
    #: ADR-0139：控制面信任域列（NULL = 历史 owner_scope 哈希不可逆推；
    #: dispatch/quarantine 判定本身是 coordinator 信任域路径）。
    org_id = Column(String(255), nullable=True)
    failure_count = Column(Integer, nullable=False, default=0)
    last_error_code = Column(String(64), nullable=True)
    last_run_id = Column(String(64), nullable=True)
    #: 隔离窗截止（NULL = 未隔离，只记数）
    quarantined_until = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_gc_quarantine_until", "quarantined_until"),
    )


class OrgQuota(Base):
    """组织配额配置（ADR-0139 P5；admin scope 端点维护）。

    NULL 列 = 落到 env 默认值（``app/services/org_quota.py``）——显式
    NULL 语义是「跟随全局默认」而非「无限」。
    """
    __tablename__ = "org_quotas"

    #: organizations.id 字符串原文（与 V8 表 org_id 同一词表）
    org_id = Column(String(255), primary_key=True)
    max_storage_bytes = Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True)
    max_concurrent_tasks = Column(Integer, nullable=True)
    rate_limit_per_min = Column(Integer, nullable=True)
    updated_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc), nullable=False)


class AuditEvent(Base):
    """组织审计事件（ADR-0139 P7）：admin 动作 / 配额越限 / 安全事件。

    fail-open 纪律：写入失败只记结构化日志，绝不阻断主流程（服务层
    ``app/services/audit.py`` 单一入口）。
    """
    __tablename__ = "audit_events"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    #: actor 的 org（字符串原文；可空 = 系统级事件）
    org_id = Column(String(255), nullable=True)
    actor_id = Column(String(255), nullable=True)
    #: 封闭词表前缀（"admin." / "quota." / "auth."；词表见 audit 服务）
    action = Column(String(64), nullable=False)
    target_type = Column(String(40), nullable=True)
    target_id = Column(String(255), nullable=True)
    detail = Column(JSON, nullable=True)
    #: W3C traceparent 的 trace-id（32 hex；与请求中间件同一关联键）
    trace_id = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_audit_org_created", "org_id", "created_at"),
        Index("idx_audit_actor_created", "actor_id", "created_at"),
        Index("idx_audit_action", "action"),
    )


class RefreshTokenFamily(Base):
    """refresh token 家族（ADR-0139 P6：rotation + 重用检测）。

    - 登录/注册建家族（``fam`` claim 关联）；refresh 轮换前移
      ``current_jti``；
    - **重放检测**：携带旧 jti 的 refresh → ``reuse_detected=True``，
      整个家族失效（防令牌被盗后攻击者与合法用户互踢循环）；
    - 无 ``fam`` claim 的存量 token（部署窗口 ≤7d）走 soft rotation
      back-compat 路径（与迁移 g1109 同款披露纪律）。
    """
    __tablename__ = "refresh_token_families"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    user_id = Column(String(255), nullable=False)
    family_id = Column(String(32), nullable=False)
    #: 当前有效的 refresh jti（轮换即前移；旧 jti 出现 = 重放）
    current_jti = Column(String(32), nullable=False)
    reuse_detected = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    rotated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    expires_at = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("family_id", name="uq_refresh_family_id"),
        Index("idx_refresh_family_user", "user_id", "family_id"),
        Index("idx_refresh_family_jti", "current_jti"),
    )


# ═══════════════════════════════════════════════════════════════════════
# Workflow Runtime V5（Epic workflow-v5；架构见
# .agent-work/workflow-v5-executable-runtime/01-architecture.md §3）
#
# 事实源边界：
# - workflow_packages 是「包存在/发布态」的真相；包内容真相仍是 V4 编译器
#   （注册时 re-emit 比对指纹，不一致拒绝注册）；
# - workflow_instances/workflow_instance_nodes 是**执行面**运行态真相；
#   会话行状态写手仍是 SessionPlan._mark_progress，两域互不写；
# - workflow_node_reuse 是缓存索引（fail-open），不是第二 artifact registry
#   —— 载荷事实源仍是 session ref / ArtifactRegistry / DataObject。
# ═══════════════════════════════════════════════════════════════════════


class SkillJobPreset(Base):
    """G30 技能作业参数预设 —— 可复用配置引用（不是第二方法市场）。

    预设只保存：所选技能 id+版本+digest、参数值、数据绑定的**角色模板**
    （上次的 ref 仅作重绑定提示）。不复制原始私有数据、凭据、一次性下载
    地址；重用 = 重新绑定授权 refs + 重新 prepare + 重新资格校验（无任何
    缓存授权）。可见性随 org/project 归属（列表按请求者 org 过滤）。
    """
    __tablename__ = "skill_job_presets"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    creator_id = Column(String(255), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    project_id = Column(String(255), nullable=True, default="", index=True)
    session_id = Column(String(255), nullable=True, default="")
    name = Column(String(120), nullable=False)
    description = Column(String(400), nullable=True, default="")
    skill_id = Column(String(80), nullable=False)
    skill_version = Column(String(16), nullable=False)
    skill_digest = Column(String(64), nullable=False, default="")
    params = Column(JSON, nullable=False, default=dict)
    bindings_template = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_skill_preset_org_project", "org_id", "project_id"),
    )


class WorkflowPackageRow(Base):
    """durable WorkflowPackage registry（semver 发布态）。"""
    __tablename__ = "workflow_packages"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    package_id = Column(String(64), nullable=False)
    version = Column(String(16), nullable=False)
    schema_version = Column(String(16), nullable=False)
    compiler_version = Column(String(16), nullable=False)
    methodology_family = Column(String(40), nullable=False, default="")
    recipe_fingerprint = Column(String(64), nullable=False, default="")
    methodology_fingerprint = Column(String(64), nullable=False, default="")
    environment_fingerprint = Column(String(64), nullable=False, default="")
    compiled_form = Column(JSON, nullable=False)
    fingerprint = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, default="draft")
    owner_scope = Column(String(40), nullable=False)
    #: ADR-0139 租户作用域（organizations.id 字符串原文）；包注册/解析按
    #: org 隔离（唯一键仍以 owner_scope 分桶，org 是其上的硬边界）。
    org_id = Column(String(255), nullable=False)
    project_id = Column(String(255), nullable=False, default="", server_default="")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    published_at = Column(DateTime, nullable=True)

    __table_args__ = (
        # (owner, package_id, version) 唯一 [R2-B1]：package_id 是全局
        # recipe 常量且指纹含用户 query —— 全局唯一会让第二条消息永久
        # 409（attach 自失效）并构成跨租户注册投毒。
        UniqueConstraint("owner_scope", "project_id", "package_id", "version",
                         name="uq_wf_pkg_owner_project_id_ver"),
        CheckConstraint("status IN ('draft','published','deprecated')", name="ck_wf_pkg_status"),
        Index("idx_wf_pkg_owner", "owner_scope", "package_id"),
        Index("idx_wf_pkg_org_created", "org_id", "created_at"),
    )


class WorkflowInstanceRow(Base):
    """工作流运行实例（实例级；轻量聚合 + 决策环 + pending 变更）。"""
    __tablename__ = "workflow_instances"

    instance_id = Column(String(64), primary_key=True)
    package_id = Column(String(64), nullable=False)
    package_version = Column(String(16), nullable=False)
    package_fingerprint = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="running")
    revision = Column(Integer, nullable=False, default=1)
    owner_scope = Column(String(40), nullable=False)
    #: ADR-0139 租户作用域（organizations.id 字符串原文）；实例读/列表/
    #: 恢复扫描的租户过滤键（coordinator 恢复路径同样按 org 收敛）。
    org_id = Column(String(255), nullable=False)
    session_id = Column(String(255), nullable=True)
    project_id = Column(String(255), nullable=True)
    parent_instance_id = Column(String(64), nullable=True)
    parent_node_id = Column(String(64), nullable=True)
    #: H04 turn↔workflow 因果链接：创建实例时从环境 RuntimeContext 捕获
    #: （additive nullable；旧行/无 turn 上下文为 NULL，语义不变）。
    #: turn_events 账本按 turn_id 反查 workflow 实例的桥接列。
    turn_id = Column(String(80), nullable=True)
    run_id = Column(String(64), nullable=True)
    #: GOAL-20261130-05（ADR-0313）批次父子指针：产生该实例的批次 durable
    #: job 与批次内稳定 child key。可空 additive —— 非批次实例恒 NULL，
    #: 子实例状态权威仍在实例行本身；父批次只是这两个列的派生视图。
    batch_job_id = Column(String(64), nullable=True, default="")
    batch_child_key = Column(String(96), nullable=True, default="")
    run_lease_owner = Column(String(64), nullable=True)
    run_lease_expires_at = Column(DateTime, nullable=True)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    pending_changes = Column(JSON, nullable=False, default=list)
    decisions = Column(JSON, nullable=False, default=list)
    visited_packages = Column(JSON, nullable=False, default=list)
    error_code = Column(String(64), nullable=True)
    error_detail = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, onupdate=lambda: datetime.now(timezone.utc))
    started_at = Column(DateTime, nullable=True)
    terminal_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running','succeeded','failed','cancelled','superseded')",
            name="ck_wf_inst_status"),
        Index("idx_wf_inst_owner", "owner_scope", "instance_id"),
        Index("idx_wf_inst_session", "session_id", "status"),
        Index("idx_wf_inst_parent", "parent_instance_id"),
        Index("ix_workflow_instances_batch_job_id", "batch_job_id"),
        Index("idx_wf_inst_org_created", "org_id", "created_at"),
    )


class WorkflowInstanceNodeRow(Base):
    """工作流实例节点运行态（**每节点一行**：节点级 CAS 消除整行争用）。"""
    __tablename__ = "workflow_instance_nodes"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    instance_id = Column(String(64), nullable=False)
    #: ADR-0139 租户作用域——随 instance 行传播（create_instance/transition
    #: 写入侧从 instance 取），节点行自身无独立租户语义。
    org_id = Column(String(255), nullable=False)
    node_id = Column(String(64), nullable=False)
    state = Column(String(16), nullable=False, default="PENDING")
    state_revision = Column(Integer, nullable=False, default=1)
    claimed_by = Column(String(64), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    error_code = Column(String(64), nullable=True)
    bound_ref = Column(String(96), nullable=True)
    output_ref = Column(String(96), nullable=True)
    output_fingerprint = Column(String(64), nullable=True)
    binding = Column(JSON, nullable=False, default=dict)
    reuse = Column(JSON, nullable=False, default=dict)
    attempts_log = Column(JSON, nullable=False, default=list)
    transitions = Column(JSON, nullable=False, default=list)
    # Workflow V6 durable execution：节点级租约（分布式认领的生命周期真相，
    # 与 run 级租约独立 —— coordinator 存活不等于 worker 存活）、心跳、
    # 节点级取消旗标、重试退避门（下一次允许 READY 的时刻）。
    lease_expires_at = Column(DateTime, nullable=True)
    heartbeat_at = Column(DateTime, nullable=True)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    next_ready_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False,
                        default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))  # 对齐 0034 迁移（#2209）

    __table_args__ = (
        UniqueConstraint("instance_id", "node_id", name="uq_wf_node_inst_node"),
        CheckConstraint(
            "state IN ('PENDING','READY','RUNNING','SUCCEEDED','FAILED',"
            "'BLOCKED','SKIPPED','CANCELLED','STALE')",
            name="ck_wf_node_state"),
        Index("idx_wf_node_inst_state", "instance_id", "state"),
        Index("idx_wf_node_lease", "instance_id", "state", "lease_expires_at"),
        Index("idx_wf_node_org_updated", "org_id", "updated_at"),
    )


class WorkflowWorkerRow(Base):
    """Workflow V6 worker/driver 注册表（能力 + 负载 + 心跳活性）。

    workflow 调度域自有事实（与 geocompute cluster worker 表互不重复）：
    任何执行 workflow 节点的进程（API 内 driver / 独立 worker）在这里
    声明能力（CPU/内存/GPU/profile 槽位/IO）并维持心跳；调度面据此做
    准入与 local/durable 派发决策。心跳过期 → stale（worker 死亡；
    其在飞节点由节点租约独立接管 —— 两级真相解耦）。
    """
    __tablename__ = "workflow_workers"

    worker_id = Column(String(64), primary_key=True)
    role = Column(String(16), nullable=False, default="worker")
    status = Column(String(16), nullable=False, default="active")
    #: ADR-0139：控制面信任域列（NULL = 服务全部租户；workflow worker 与
    #: geocompute worker 同纪律——行不随 org 分裂，不参与查询级隔离）。
    org_id = Column(String(255), nullable=True)
    capabilities = Column(JSON, nullable=False, default=dict)
    load = Column(JSON, nullable=False, default=dict)
    runtime = Column(String(24), nullable=False, default="inprocess")
    locality = Column(JSON, nullable=False, default=dict)
    last_heartbeat_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('driver','worker')", name="ck_wf_worker_role"),
        CheckConstraint("status IN ('active','stale','retired')", name="ck_wf_worker_status"),
        Index("idx_wf_worker_status_hb", "status", "last_heartbeat_at"),
    )


class WorkflowEventRow(Base):
    """Workflow V6 事件日志（append-only journal；replay/inspect/recovery 真相）。

    与节点行内嵌 ``transitions`` 环（上限 8 条，调度热路径快照）互补：
    journal 是**完整**历史 —— 状态转移、租约、取消、恢复、重试、补偿全部
    落一行。写路径与状态转移同事务（atomic truth）；读路径分页有界。
    """
    __tablename__ = "workflow_events"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    instance_id = Column(String(64), nullable=False)
    #: ADR-0139 租户作用域——随 instance 行传播（append 侧从 instance 取）。
    org_id = Column(String(255), nullable=False)
    node_id = Column(String(64), nullable=False, default="")
    kind = Column(String(40), nullable=False)
    from_state = Column(String(16), nullable=False, default="")
    to_state = Column(String(16), nullable=False, default="")
    reason = Column(String(96), nullable=False, default="")
    actor = Column(String(64), nullable=False, default="")
    attempt = Column(Integer, nullable=False, default=0)
    payload = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        Index("idx_wf_event_inst_id", "instance_id", "id"),
        Index("idx_wf_event_inst_kind", "instance_id", "kind"),
        Index("idx_wf_event_org_created", "org_id", "created_at"),
    )


class WorkflowNodeReuseRow(Base):
    """工作流节点复用索引（缓存，fail-open；每 owner LRU 剪枝）。

    eligibility 硬规则（架构 §6 [R1-M3]）：``fingerprint_level='shape'``
    只记录不复用；``content_revision`` 参与指纹 —— 同 ref 原地覆写必 miss。
    """
    __tablename__ = "workflow_node_reuse"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    owner_scope = Column(String(40), nullable=False)
    #: ADR-0139 租户作用域（organizations.id 字符串原文）；复用命中判定
    #: 先过 org 硬边界，再做 owner_scope 精确匹配。
    org_id = Column(String(255), nullable=False)
    reuse_fingerprint = Column(String(32), nullable=False)
    session_scope = Column(String(40), nullable=False, default="")
    node_id = Column(String(64), nullable=False)
    package_fingerprint = Column(String(64), nullable=False)
    artifact_ref = Column(String(96), nullable=False)
    artifact_session_id = Column(String(255), nullable=False)
    fingerprint_level = Column(String(24), nullable=False, default="shape")
    input_fingerprints = Column(JSON, nullable=False, default=dict)
    algorithm_id = Column(String(64), nullable=False, default="")
    params_fp = Column(String(64), nullable=False, default="")
    env_fp = Column(String(64), nullable=False, default="")
    source_instance_id = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    last_verified_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        UniqueConstraint("owner_scope", "reuse_fingerprint", name="uq_wf_reuse_owner_fp"),
        Index("idx_wf_reuse_owner_created", "owner_scope", "created_at"),
        Index("idx_wf_reuse_org_created", "org_id", "created_at"),
    )


# ── G37（会话模型运行配置）──────────────────────────────────────────

class ChatSessionModelPref(Base):
    """会话级模型 preference（G37 WP03）。

    键 = 既有 Conversation id（不引入第三个 session id 空间）；owner 校验
    在路由层（与 conversation 同一归属）。``revision`` 支撑 CAS —— 两个
    标签并发选择时以 expected_revision 原子竞争，失败方拿到明确冲突。
    ``mode='inherit'`` 表示继承管理员基础配置（此时 item/thinking 为空）。
    不保存任何凭证；thinking_level 只存用户请求档（实际生效以 turn 回执
    的 get_state 回读为准）。
    """
    __tablename__ = "chat_session_model_prefs"

    conversation_id = Column(
        String(255), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    mode = Column(String(16), nullable=False, default="inherit")
    catalog_item_id = Column(String(160), nullable=True)
    thinking_level = Column(String(16), nullable=True)
    # 用户自设会话 token 上限（input+output 累计，宿主账本口径）；NULL =
    # 未自设（回退 admin 默认）。写入路由钳制 ≤ settings.SESSION_MODEL_TOKEN_CAP_MAX。
    session_token_cap = Column(BigInteger, nullable=True)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        nullable=True)  # 对齐 g3701 迁移（#2209）
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=True,  # 对齐 g3701 迁移（#2209）
    )

    __table_args__ = (
        CheckConstraint(
            "mode IN ('inherit', 'explicit')", name="ck_csmp_mode"
        ),
        CheckConstraint("revision >= 1", name="ck_csmp_revision"),
    )


class ChatTurnRuntime(Base):
    """每个 Pi turn 的模型运行回执 + 用量汇总（G37 WP07/WP08）。

    ``turn_id`` 唯一；requested/effective 分列（set_model 请求 vs get_state
    回读）；``response_model`` 是供应商可选上报的物理模型（缺席≠失败）。
    用量列为账本聚合（明细在 ChatUsageRecord）；``complete`` 仅在
    agent_settled 边界 finalize 后为真 —— 持久化失败/中断缺口保持 False，
    UI 如实显示 incomplete。不含 key/原始请求头/完整 prompt。
    """
    __tablename__ = "chat_turn_runtime"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    session_id = Column(String(255), nullable=False)
    turn_id = Column(String(64), nullable=False, unique=True)
    run_id = Column(String(64), nullable=True)
    runtime_epoch = Column(String(64), nullable=False, default="")
    catalog_generation = Column(String(32), nullable=False, default="")
    config_generation = Column(String(32), nullable=False, default="")
    preference_revision = Column(Integer, nullable=True)
    mode = Column(String(16), nullable=False, default="inherit")
    requested_model = Column(String(160), nullable=False, default="")
    thinking_requested = Column(String(16), nullable=True)
    effective_provider = Column(String(64), nullable=True)
    effective_model = Column(String(160), nullable=True)
    thinking_effective = Column(String(16), nullable=True)
    response_model = Column(String(160), nullable=True)
    # applied | inherit_default | inherit_routed | degraded_inherit | failed | budget_rejected
    status = Column(String(24), nullable=False, default="pending")
    failure_reason = Column(String(255), nullable=True)
    # WP3（GOAL-20261127-01）：attempt 链有界关联 —— vendor auto-retry 次数、
    # inherit 路由理由码（| 分隔，≤8 条 ×64 字符）、本 turn 观察到的最后
    # provider 失败分类（provider.FailureKind 词表）。空 = 未观察到。
    provider_retry_attempts = Column(Integer, nullable=False, default=0)
    route_reason_codes = Column(String(255), nullable=False, default="")
    last_provider_failure_kind = Column(String(32), nullable=False, default="")
    tokens_input = Column(BigInteger, nullable=False, default=0)
    tokens_output = Column(BigInteger, nullable=False, default=0)
    tokens_cache_read = Column(BigInteger, nullable=False, default=0)
    tokens_cache_write = Column(BigInteger, nullable=False, default=0)
    tokens_total = Column(BigInteger, nullable=False, default=0)
    cost_total = Column(BigInteger, nullable=True)   # micro-USD（1e-6 USD）整数
    cost_source = Column(String(16), nullable=False, default="unknown")  # provider|estimated|unknown|mixed
    records_expected = Column(Integer, nullable=False, default=0)
    records_written = Column(Integer, nullable=False, default=0)
    complete = Column(Boolean, nullable=False, default=False)
    applied_at = Column(DateTime, nullable=True)
    settled_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        nullable=True)  # 对齐 g3701 迁移（#2209）

    __table_args__ = (
        # 与迁移 g3701 同名索引（create_all/alembic 两侧一致）
        Index("idx_ctr_session_created", "session_id", "created_at"),
        CheckConstraint(
            "status IN ('pending', 'applied', 'inherit_default', 'inherit_routed', "
            "'degraded_inherit', 'failed', 'budget_rejected')",
            name="ck_ctr_status",
        ),
    )


class ChatUsageRecord(Base):
    """单次原生 message_end 的终态 usage 记录（G37 WP08/WP09）。

    ``(turn_id, call_seq)`` 唯一 —— 宿主事件重放/重复回调不重复计费；两
    次文字完全相同的真实调用是两个 call_seq（内容 hash 不作唯一性）。
    ``kind='tool_result'`` 是原生已合计的 nested usage（只计一次，绝不与
    父 assistant 再相加）。usage_json 有界（token 分项），不含工具输出。
    """
    __tablename__ = "chat_usage_records"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    session_id = Column(String(255), nullable=False)
    turn_id = Column(String(64), nullable=False)
    call_seq = Column(Integer, nullable=False)
    kind = Column(String(16), nullable=False)
    provider = Column(String(64), nullable=True)
    model = Column(String(160), nullable=True)
    response_model = Column(String(160), nullable=True)
    usage_json = Column(JSON, nullable=False, default=dict)
    cost_total = Column(BigInteger, nullable=True)   # micro-USD 整数；NULL = 无价格事实
    cost_from_provider = Column(Boolean, nullable=True)
    stop_reason = Column(String(24), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        nullable=True)  # 对齐 g3701 迁移（#2209）

    __table_args__ = (
        UniqueConstraint("turn_id", "call_seq", name="uq_cur_turn_seq"),
        # 与迁移 g3701 同名索引（create_all/alembic 两侧一致）
        Index("idx_cur_session", "session_id"),
        Index("idx_cur_turn", "turn_id"),
        CheckConstraint(
            "kind IN ('assistant', 'tool_result', 'other')", name="ck_cur_kind"
        ),
    )


class TurnContextReceiptRow(Base):
    """每个 Pi turn 的实际上下文装配回执（G43，ADR-0295）。

    ``turn_id`` 唯一 —— 重复事件/迟到回执按 turn 幂等归属，绝不串轮。
    状态语义（诚实面，绝不伪造已发送）：
    - ``assembled``：typed 装配完成（legacy 回退路径 mode=legacy 时也立行，
      coverage 有限如实标注）；
    - ``not_sent``：装配后未发出（模型/预算门拒绝、发送前异常），reason 记
      闭集码；
    - ``submitted``：prompt RPC 已返回，disposition ∈ started/queued/handled
      独立记录（handled ≠ provider 消费；queued ≠ 已运行）；
    - ``unknown``：进程中断/socket 写失败/回执落盘失败等无法确证的状态。
    ``turn_outcome`` 独立记录 turn 终态（completed/failed/cancelled）。
    payload 只存有界投影（指纹/计数/源去向），绝无全文、秘密、图片字节。
    """
    __tablename__ = "turn_context_receipts"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    session_id = Column(String(255), nullable=False)
    turn_id = Column(String(64), nullable=False, unique=True)
    run_id = Column(String(64), nullable=True)
    org_id = Column(String(64), nullable=False, default="")
    project_id = Column(String(255), nullable=False, default="")
    user_id = Column(String(255), nullable=False, default="")
    assembly_mode = Column(String(16), nullable=False, default="typed")  # typed / legacy / unknown
    policy_version = Column(Integer, nullable=False, default=0)         # 冻结的本轮策略 CAS 版本
    digest = Column(String(64), nullable=False, default="")
    # assembled | not_sent | submitted | unknown
    status = Column(String(16), nullable=False, default="assembled")
    not_sent_reason = Column(String(48), nullable=True)   # model_budget_rejected / model_apply_error / pi_send_error / image_gate_rejected
    disposition = Column(String(16), nullable=True)       # started / queued / handled
    turn_outcome = Column(String(16), nullable=True)      # completed / failed / cancelled
    user_message_id = Column(Integer, nullable=True)      # 关联用户消息（C04 历史读取）
    payload = Column(JSON, nullable=False, default=dict)  # 有界回执投影（as_bounded_dict）
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        nullable=True)  # 对齐迁移（#2209 漂移簇同形）
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=True,  # 对齐迁移（#2209 漂移簇同形）
    )

    __table_args__ = (
        Index("idx_tcr_session_created", "session_id", "created_at"),
        CheckConstraint(
            "status IN ('assembled', 'not_sent', 'submitted', 'unknown')",
            name="ck_tcr_status",
        ),
        CheckConstraint(
            "disposition IN ('started', 'queued', 'handled')",
            name="ck_tcr_disposition",
        ),
        CheckConstraint(
            "turn_outcome IN ('completed', 'failed', 'cancelled')",
            name="ck_tcr_turn_outcome",
        ),
    )


class SessionSourcePolicyRow(Base):
    """会话级可选资料选择策略（G43；policy_version 为 CAS 令牌）。

    只存服务端铸造的源 id（pk:/cm:/gm:block），绝不存源正文。默认无行 =
    auto（全部可选资料按既有 builder 语义装配）。
    """
    __tablename__ = "session_source_policies"

    session_id = Column(String(255), primary_key=True)
    org_id = Column(String(64), nullable=False, default="")
    project_id = Column(String(255), nullable=False, default="")
    user_id = Column(String(255), nullable=False, default="")
    mode = Column(String(16), nullable=False, default="auto")   # auto | explicit
    preferred = Column(JSON, nullable=False, default=list)
    excluded = Column(JSON, nullable=False, default=list)
    policy_version = Column(Integer, nullable=False, default=1)
    updated_by_user_id = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        nullable=True)  # 对齐迁移（#2209 漂移簇同形）
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=True,  # 对齐迁移（#2209 漂移簇同形）
    )

    __table_args__ = (
        CheckConstraint("mode IN ('auto', 'explicit')", name="ck_ssp_mode"),
    )


__all__ = [
    "Base", "Organization", "User", "Layer", "AnalysisTask", "LayerPermission",
    "Conversation", "Message", "CartographyTemplate", "GeoComputeNodeResult",
    "GeoComputeRunEvidence", "GeoComputeClusterRun", "GeoComputeClusterWorker",
    "GeoComputeRunEvent", "GeoComputeWorkerCache", "GeoComputeResourceUsage",
    "GeoComputeArtifact", "GeoComputeTaskQuarantine", "OrgQuota", "AuditEvent",
    "RefreshTokenFamily", "WorkflowPackageRow", "WorkflowInstanceRow",
    "WorkflowInstanceNodeRow", "WorkflowEventRow", "WorkflowWorkerRow",
    "WorkflowNodeReuseRow", "ChatSessionModelPref", "ChatTurnRuntime",
    "ChatUsageRecord", "TurnContextReceiptRow", "SessionSourcePolicyRow",
    "ProductExpressionAudit", "get_init_sql",
]


class ProductExpressionAudit(Base):
    """产品表达治理审计（#qa25 组 A / 迁移 0133，append-only）。

    事件：density_opt_in_skipped / cluster_semantics_heatmap_suppressed /
    design_overlay_closed。审计只增不改；无删除通道（与生成文件交付线
    「不新增 GC」同纪律）。失败不阻断产品组装（best-effort 写入）。
    """

    __tablename__ = "product_expression_audit"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True,
                autoincrement=True)
    session_id = Column(String(128), nullable=False)
    event_type = Column(String(64), nullable=False)
    detail = Column(JSON, nullable=False, server_default=sa_text("'{}'"))
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("idx_product_expression_audit_session",
              "session_id", "created_at"),
    )
