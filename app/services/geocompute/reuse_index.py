"""durable 节点的跨进程 checkpoint 复用索引（audit 06 §6.1 step 3，V5）。

V4 的 NodeResultStore 是进程内 LRU —— durable 分支的产物（最贵的节点）
从不进入复用：跨 worker / 跨 restart 的 checkpoint 复用不存在。V5 在
durable 节点**完成后**把 ``{owner_scope, node_semantic_fingerprint,
result_ref, session_id, upstream_fingerprints, created_at}`` upsert 进
``geocompute_node_results``（表真相见 app/models/db_model.py，迁移 0029）；
执行器在**派发前**查本索引：命中 + 上游输出指纹一致 + result_ref 仍可
解析 → 复用，跳过派发。

边界（诚实声明）：
- **缓存，不是第二真相**：job 真相仍在 analysis_tasks；本表无状态迁移，
  写入方 fail-open（DB 不可用 → 视为未命中，重算 —— 诚实但变慢）；
- owner 域沿用 ``executor.owner_scope_for`` 的哈希域，绝不跨 owner 共享；
- 有界：(owner, fingerprint) 唯一（重写即刷新 created_at = LRU 触点），
  每 owner 只保留最近 ``MAX_RESULTS_PER_OWNER``（64）条（写入时剪枝）；
- result_ref 解析随行的 ``session_id`` —— ref 是会话存储指针，离开
  session_id 无法解析。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import select

logger = logging.getLogger(__name__)

#: 每 owner 的结果条目上限（写入时按 created_at LRU 剪枝，audit step 3）。
MAX_RESULTS_PER_OWNER = 64

#: 分区 tile 条目（键带 ``pt`` 前缀，GOAL-20261128-05 WP3）的独立每 owner
#: 预算 —— 与节点条目分桶剪枝，互不挤占。
TILE_RESULTS_PER_OWNER = 256

#: tile 键命名空间前缀（partition_cache.tile_cache_key 的写入侧镜像）。
_TILE_KEY_PREFIX = "pt"


def _default_session_factory():
    # 返回 **Session 实例**（jobs 层同一纪律；sessionmaker 在 SQLAlchemy 2.0
    # 无上下文协议，``with session_factory()`` 会 TypeError → 记录被
    # fail-open 静默丢弃 —— V6 round2 review C3 修复）。
    from app.core.database import SessionLocal

    return SessionLocal()


#: 可注入的会话工厂（测试替换为临时 SQLite 工厂）；用法与 durable.session_factory
#: 一致：``with session_factory() as db:``。
session_factory: Callable[[], Any] = _default_session_factory


def _utcnow() -> datetime:
    # 与 jobs/store.py 同一约定：naive UTC（DB 列是 naive DateTime）。
    return datetime.now(timezone.utc).replace(tzinfo=None)


def record_result(
    *,
    owner_scope: str,
    node_fingerprint: str,
    result_ref: str,
    session_id: str,
    upstream_fingerprints: Optional[dict[str, str]],
    max_per_owner: int = MAX_RESULTS_PER_OWNER,
    org_id: Optional[str] = None,
    tile: bool = False,
) -> bool:
    """记录（或刷新）一条复用索引；写入时把该 owner 剪枝到 ``max_per_owner``。

    fail-open：任何 DB 异常返回 False（调用方只当「索引没写上」，绝不影响
    执行结果）。

    #1724：并发守卫。真正的原子性由 (owner_scope, node_fingerprint) 唯一
    索引担保（db_model 声明 + 迁移侧修复，核心契约范围）；本函数在索引
    就位前/就位后都用 bulk delete 清掉该键的**全部**既有行（含历史竞态
    留下的重复行）再插入 —— read-one→delete-one 会漏删重复行，让它们
    永久驻留并被无 order_by 的读取方随机消费。

    GOAL-20261128-05：``tile=True``（分区 tile 条目，键带 ``pt`` 前缀）
    与节点条目在同一表内按命名空间分桶 —— LRU 剪枝互不可见，tile 命中
    流量不挤占节点级复用预算（tile 域独立 256/owner）。
    """
    if not owner_scope or not node_fingerprint or not result_ref or not session_id:
        return False
    # 无身份调用方共享字面量 "anonymous"。写入会让下一个匿名调用者
    # 复用别人的 result_ref/session_id。这类 scope 不进跨进程索引。
    if owner_scope == "anonymous":
        return False
    if tile:
        max_per_owner = TILE_RESULTS_PER_OWNER
    try:
        with session_factory() as db:
            from app.models.db_model import Conversation, User, GeoComputeNodeResult

            # Organization belongs to this operation/session, never the most
            # recent unrelated run performed by the same user.
            if org_id is None:
                identity = db.execute(select(Conversation.id, User.org_id).outerjoin(
                    User, User.id == Conversation.user_id).where(Conversation.id == session_id)).first()
                if identity is None:
                    return False
                org_id = str(identity[1]) if identity[1] is not None else None
                if org_id is None:
                    from app.core import tenancy
                    org_id = tenancy.get_or_create_default_org_id_sync(db)

            # 重写即刷新（LRU 触点 = created_at）：删除该键的全部行后插入
            # 新行（bulk delete 一并清掉竞态重复行）。
            db.query(GeoComputeNodeResult).filter(
                GeoComputeNodeResult.owner_scope == owner_scope[:40],
                GeoComputeNodeResult.node_fingerprint == node_fingerprint[:32],
            ).delete(synchronize_session=False)
            db.flush()
            db.add(GeoComputeNodeResult(
                org_id=org_id,
                owner_scope=owner_scope[:40],
                node_fingerprint=node_fingerprint[:32],
                result_ref=result_ref[:512],
                session_id=session_id[:255],
                upstream_fingerprints=_bounded_upstream(upstream_fingerprints),
                created_at=_utcnow(),
            ))
            db.flush()
            _prune_owner(db, owner_scope, max_per_owner,
                         key_prefix=_TILE_KEY_PREFIX if tile else None)
            db.commit()
            return True
    except Exception:  # noqa: BLE001 - 缓存写入绝不倒灌执行路径
        logger.debug("[geocompute] reuse index record failed", exc_info=True)
        return False


def find_result(owner_scope: str, node_fingerprint: str) -> Optional[dict[str, Any]]:
    """按 (owner, 节点语义指纹) 查最新条目；未命中/DB 不可用 → None。

    返回 ``{result_ref, session_id, upstream_fingerprints, created_at}``；
    上游一致性校验与 ref 存活探测由调用方（executor）执行 —— 本模块只寻址。

    #1724：「最新条目」必须显式 ``order_by(created_at.desc(), id.desc())``
    —— 裸 ``.first()`` 在无唯一索引（迁移修复前）/ 竞态重复行下语义不定，
    可能返回陈旧条目（错行被复用）。id 作为 created_at 同秒时的确定性
    决胜（与 _prune_owner 同一排序口径）。
    """
    if not owner_scope or not node_fingerprint or owner_scope == "anonymous":
        return None
    try:
        with session_factory() as db:
            from app.models.db_model import GeoComputeNodeResult

            row = (
                db.query(GeoComputeNodeResult)
                .filter(
                    GeoComputeNodeResult.owner_scope == owner_scope[:40],
                    GeoComputeNodeResult.node_fingerprint == node_fingerprint,
                )
                .order_by(
                    GeoComputeNodeResult.created_at.desc(),
                    GeoComputeNodeResult.id.desc(),
                )
                .first()
            )
            if row is None:
                return None
            return {
                "result_ref": row.result_ref,
                "session_id": row.session_id,
                "upstream_fingerprints": dict(row.upstream_fingerprints or {}),
                "created_at": row.created_at,
            }
    except Exception:  # noqa: BLE001 - 缓存读取 fail-open
        logger.debug("[geocompute] reuse index lookup failed", exc_info=True)
        return None


def delete_result(owner_scope: str, node_fingerprint: str) -> bool:
    """移除死条目（result_ref 探测未命中时的索引卫生）；fail-open。"""
    if not owner_scope or not node_fingerprint:
        return False
    try:
        with session_factory() as db:
            from app.models.db_model import GeoComputeNodeResult

            deleted = (
                db.query(GeoComputeNodeResult)
                .filter(
                    GeoComputeNodeResult.owner_scope == owner_scope[:40],
                    GeoComputeNodeResult.node_fingerprint == node_fingerprint,
                )
                .delete()
            )
            db.commit()
            return bool(deleted)
    except Exception:  # noqa: BLE001
        logger.debug("[geocompute] reuse index delete failed", exc_info=True)
        return False


def _bounded_upstream(upstream: Optional[dict[str, str]]) -> dict[str, str]:
    """有界投影：{node_id: fp}，≤64 项、值为字符串（与节点字段上限一致）。"""
    if not isinstance(upstream, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in list(upstream.items())[:64]:
        out[str(key)[:128]] = str(value)[:64]
    return out


def _prune_owner(
    db: Any, owner_scope: str, max_per_owner: int,
    *, key_prefix: Optional[str] = None,
) -> None:
    """按 created_at LRU 把该 owner 的条目剪到 ``max_per_owner``。

    ``key_prefix``（GOAL-20261128-05）：命名空间分桶 —— 给定时只对该前缀
    （``pt%``）/ 其补集（节点条目）剪枝，两个域的预算互不可见。
    """
    from sqlalchemy import select

    from app.models.db_model import GeoComputeNodeResult

    q = (
        select(GeoComputeNodeResult.id)
        .where(GeoComputeNodeResult.owner_scope == owner_scope[:40])
    )
    if key_prefix is None:
        q = q.where(~GeoComputeNodeResult.node_fingerprint.like(
            f"{_TILE_KEY_PREFIX}%"))
    else:
        q = q.where(GeoComputeNodeResult.node_fingerprint.like(
            f"{key_prefix}%"))
    stale_ids = list(
        db.execute(
            q.order_by(
                GeoComputeNodeResult.created_at.desc(),
                GeoComputeNodeResult.id.desc(),
            )
            .offset(max(0, int(max_per_owner)))
        ).scalars()
    )
    if stale_ids:
        db.query(GeoComputeNodeResult).filter(
            GeoComputeNodeResult.id.in_(stale_ids)
        ).delete(synchronize_session=False)
