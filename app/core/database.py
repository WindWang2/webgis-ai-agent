"""Database Core Module"""
from contextlib import asynccontextmanager
from typing import AsyncIterator

import os
import sys

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from app.core.config import settings


class Base(DeclarativeBase):
    pass


def process_role() -> str:
    """api | worker. Celery 进程不建 AsyncEngine，sync 池更小（#1386 R03）。"""
    role = os.environ.get("WEBGIS_ROLE", "").strip().lower()
    if role in ("api", "worker"):
        return role
    joined = " ".join(sys.argv[:4]).lower()
    if "celery" in joined:
        return "worker"
    return "api"


def _to_sync_url(url: str) -> str:
    """裸 postgres URL 显式钉 psycopg2 驱动（#1592），asyncpg 同步侧改写（F234）。

    SQLAlchemy 2.1.x 起裸 postgresql:// 的默认方言从 psycopg2 改为 psycopg (v3)，
    而 requirements.lock 只有 psycopg2-binary，create_engine 会抛
    ModuleNotFoundError: No module named 'psycopg'。显式钉 psycopg2 驱动以
    恢复 2.0.x 行为。生产配置接受 ``postgresql+asyncpg://``（async 侧驱动），
    但同步 Engine 不能用 asyncpg 方言（首次连接即 ``MissingGreenlet``），
    故同步侧对称改写为 psycopg2；其余显式驱动后缀原样返回。
    """
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if url.startswith("postgres+asyncpg://"):
        return url.replace("postgres+asyncpg://", "postgresql+psycopg2://", 1)
    return url


def get_engine():
    connect_args = {}
    is_sqlite = settings.DATABASE_URL.startswith("sqlite")

    if is_sqlite:
        connect_args["check_same_thread"] = False
        # V7（cluster E2E / 多进程控制面）：busy timeout —— 跨进程并发写
        # （coordinator + worker 心跳/事件）下默认 0 等待会立即抛
        # 「database is locked」；30s 让短事务排队而非失败。
        connect_args["timeout"] = 30

    engine_kwargs = {
        "url": _to_sync_url(settings.DATABASE_URL),
        "connect_args": connect_args,
        "pool_pre_ping": True,
    }

    if not is_sqlite:
        connect_args["options"] = "-c timezone=UTC"
        worker = process_role() == "worker"
        engine_kwargs.update({
            "pool_size": 4 if worker else 10,
            "max_overflow": 4 if worker else 20,
            "pool_timeout": 30,
            "pool_recycle": 3600,
        })

    engine = create_engine(**engine_kwargs)

    if is_sqlite:
        # G44（dev/test lane 可靠性）：journal 模式切 WAL —— 读写不再互斥，
        # 请求内审计/任务心跳等短写事务与领域并发写（如 field_contracts 的
        # 后台评估）在 sqlite lane 下排队而非互相打 locked。仅 sqlite 生效，
        # 生产 Postgres 路径零改动。
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def _sqlite_wal(dbapi_connection, _record):  # noqa: ANN001
            try:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.close()
            except Exception:  # noqa: BLE001 — PRAGMA 失败不阻断连接
                pass

    return engine


Engine = get_engine()
SessionLocal = sessionmaker(bind=Engine)


# Async support
def _to_async_url(url: str) -> str:
    """Transform a sync DB URL into an async-compatible driver URL."""
    if url.startswith("sqlite:///"):
        return url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    if url.startswith("postgresql+psycopg2://"):
        # #1641：运维按「显式钉 psycopg2」写 DATABASE_URL 时，同步侧
        # （_to_sync_url）原样容忍、async 侧原样返回会让 create_async_engine
        # 抛 InvalidRequestError（asyncio 扩展需要 async 驱动）—— 对称改写
        # 为 asyncpg，与 _to_sync_url 的驱动钉扎行为一致。
        return url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    return url


def async_engine_uses_null_pool(database_url: str, env: str) -> bool:
    """sqlite 与 development/test 用 NullPool；production/staging 用 QueuePool。

    TestClient 在 threadpool 跑 async 路由，QueuePool 会把同一个 asyncpg
    连接并发派给多个 session。staging 是多 worker 部署面，NullPool 会让
    每个请求新建连接，和同步池叠加后容易打满 Postgres max_connections。
    """
    url = _to_async_url(database_url)
    if url.startswith("sqlite+aiosqlite"):
        return True
    return env.lower() not in {"production", "staging"}


AsyncEngine = None  # type: ignore[misc,assignment]
AsyncSessionLocal = None  # type: ignore[misc,assignment]
if process_role() != "worker":
    try:
        from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
        from sqlalchemy.pool import NullPool

        _async_url = _to_async_url(settings.DATABASE_URL)
        _async_kwargs: dict = {"pool_pre_ping": True}
        if async_engine_uses_null_pool(settings.DATABASE_URL, settings.ENV) and _async_url.startswith("sqlite+aiosqlite"):
            # aiosqlite 在默认 QueuePool 下跨 asyncio loop 会泄露 WorkerThread 导致 pytest 挂起。
            # NullPool 确保 Session 关闭时立即销毁 aiosqlite 连接与后台线程。
            _async_kwargs["poolclass"] = NullPool
            # G42：busy timeout 与同步侧 get_engine 的 V7 对称 —— sync/async
            # 双引擎并发写同一 sqlite 文件时（durable job runner + 终验/
            # 章节写），异步侧默认 5s 等待会抛 database is locked；30s 让
            # 短事务排队而非失败（语义与同步侧注释一致）。
            _async_kwargs["connect_args"] = {
                "check_same_thread": False, "timeout": 30}
        elif not async_engine_uses_null_pool(settings.DATABASE_URL, settings.ENV):
            _async_kwargs["connect_args"] = {"server_settings": {"timezone": "UTC"}}
            # production/staging 用 QueuePool 复用连接（asyncpg 长生命周期高效）。
            _async_kwargs.update(
                pool_size=10,
                max_overflow=20,
                pool_timeout=30,
                pool_recycle=3600,
            )
        else:
            _async_kwargs["connect_args"] = {"server_settings": {"timezone": "UTC"}}
            # 开发/测试环境（含 CI）：NullPool 让每个 AsyncSession 拿独立连接并在关闭时立即归还。
            # TestClient 在 threadpool 跑 async 路由，QueuePool 会把同一个 asyncpg 连接并发派给
            # 多个 session，触发 'cannot perform operation: another operation is in progress'。
            _async_kwargs["poolclass"] = NullPool

        AsyncEngine = create_async_engine(_async_url, **_async_kwargs)
        AsyncSessionLocal = async_sessionmaker(bind=AsyncEngine, expire_on_commit=False)
    except ImportError:
        AsyncEngine = None  # type: ignore[misc,assignment]
        AsyncSessionLocal = None  # type: ignore[misc,assignment]


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@asynccontextmanager
async def async_db_session() -> AsyncIterator[AsyncSession]:
    """Async session 上下文管理器：auto commit/rollback/close（ADR-0216）。

    自 ``app/tools/_utils.async_db_session`` 归位本模块（实现只依赖
    AsyncSessionLocal，属 core 设施；core/auth 的 WS 守卫是消费方，
    core 不得反向 import tools）。``app/tools/_utils`` 保留同名
    re-export，既有消费方零改动。
    """
    if AsyncSessionLocal is None:
        raise RuntimeError("Async DB support not available (missing asyncpg or aiosqlite)")
    db = AsyncSessionLocal()
    try:
        yield db
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


async def get_async_db():
    """Async DB dependency; a synchronous Session cannot satisfy this contract."""
    if AsyncSessionLocal is None:
        raise RuntimeError("Async DB support not available (missing asyncpg or aiosqlite)")
    async with AsyncSessionLocal() as db:
        yield db


def init_db():
    """Create schema at startup.

    audit #839: create_all previously ran on EVERY engine including Postgres,
    silently creating tables outside Alembic's version control (the schema
    drift that migrations 0017-0020 later had to close proves the risk is
    real in this repo). Mirror the runtime-migration gate: create_all is a
    SQLite/dev convenience; Postgres deployments own their schema via Alembic
    (README deployment path). Set ALLOW_CREATE_ALL_ON_POSTGRES=1 to restore
    the old behavior explicitly (single-container experiments).
    """
    import logging

    log = logging.getLogger(__name__)
    is_sqlite = str(settings.DATABASE_URL).startswith("sqlite")
    if is_sqlite:
        from app.core.sqlite_schema import upgrade_sqlite_schema

        upgrade_sqlite_schema(Engine)
    if is_sqlite or os.environ.get("ALLOW_CREATE_ALL_ON_POSTGRES") == "1":
        if not is_sqlite:
            log.warning(
                "[init_db] ALLOW_CREATE_ALL_ON_POSTGRES=1 — create_all running "
                "against a non-sqlite database outside Alembic's control"
            )
        Base.metadata.create_all(bind=Engine)
    else:
        log.info(
            "[init_db] non-sqlite database — skipping create_all; schema is "
            "owned by Alembic (audit #839)"
        )


def _apply_runtime_migrations() -> None:
    """运行守卫式增量迁移：仅 SQLite。

    Base.metadata.create_all 只创建缺失的表，对已存在的表不会补字段。
    生产 schema 自 #476 起由 Alembic 唯一掌管（见 init_db：非 sqlite 明确
    跳过 create_all）；本函数仅是 SQLite（开发/测试）下的轻量幂等补丁，
    不是 Alembic 的替代品。Postgres 部署请用 Alembic，不会走到这里。
    """
    import logging
    from sqlalchemy import text
    log = logging.getLogger(__name__)
    if not str(settings.DATABASE_URL).startswith("sqlite"):
        return
    try:
        with Engine.begin() as conn:
            # conversations.user_id：A2 资源所有权改造，新增的字段
            cols = conn.execute(text("PRAGMA table_info(conversations)")).fetchall()
            names = {row[1] for row in cols}
            if "user_id" not in names:
                conn.execute(text(
                    "ALTER TABLE conversations ADD COLUMN user_id VARCHAR(255)"
                ))
                log.info("[Migration] added conversations.user_id")
                # SQLite 不在 ADD COLUMN 时自动建索引，单独建
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_conversations_user_id ON conversations(user_id)"
                ))
    except Exception as e:
        log.warning(f"[Migration] runtime migration skipped: {e}")
