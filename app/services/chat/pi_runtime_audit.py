"""Pi 运行时审计事件（GOAL-20261230-P 组 B / ADR-0366）。

catalog 中毒自愈（PR #2568）与回合预算终态此前只有 logger + 进程内计数
—— 重启即失忆。本模块提供**可持久化审计事件**：追加写
``pi_runtime_audit_events`` 表（迁移 0134；kind 封闭词表 CHECK），fire-
and-forget 独立短事务（``spawn_out_of_band_persist`` 同机制），失败只留
debug 日志、绝不打断调用方（表缺席的开发库 = 诚实降级，进程内指标仍在）。

脱敏纪律（零凭据/零绝对路径）：detail 只收决策元数据；写入前对字符串值
做两道处理 —— 凭据形键名（key/token/secret/password/authorization/api）
整键丢弃；绝对路径形态（``/…``、``\\…``、盘符）整值红划。session_id/
turn_id 截 64。

kind 封闭词表与迁移 0134 的 CHECK 同一真值，扩词表须走迁移。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 与 migrations/versions/0134_pi_runtime_audit_events.py 的 CHECK 同一真值。
_KINDS = frozenset({
    "catalog_heal_worker_missing",
    "catalog_heal_cooldown_skip",
    "catalog_heal_respawn",
    "catalog_heal_failed",
    "turn_budget_exhausted",
    "turn_stall_exhausted",
    "turn_empty_settled_with_progress",
})

_CRED_KEY_RE = re.compile(
    r"(key|token|secret|password|authorization|credential|api_?key)", re.IGNORECASE,
)
_ABS_PATH_RE = re.compile(r"(?:/[^/\s]+)+|(?:[A-Za-z]:)?(?:\\[^\\\s]+)+")

#: 在途落库任务集合（spawn 后自清理，防任务对象被 GC 中途取消）。
_audit_tasks: set[asyncio.Task] = set()


def _sanitize_value(key: str, v: Any, depth: int = 0) -> Any:
    """单值脱敏：凭据形键丢弃由调用方判定；此处红划/截断/递归（深度有界 3）。"""
    if depth >= 3:
        return str(v)[:80]
    if isinstance(v, str):
        return _ABS_PATH_RE.sub("[path]", v)[:160]
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, dict):
        return _sanitize_detail(v, depth=depth + 1)
    if isinstance(v, (list, tuple)):
        return [_sanitize_value(key, item, depth + 1) for item in v[:16]]
    return str(v)[:80]


def _sanitize_detail(detail: Optional[dict], depth: int = 0) -> dict:
    """凭据形键丢弃（任意层）+ 绝对路径值红划 + 字符串截断
    （有界 16 键 × 160 字符；嵌套 dict/list 递归脱敏，深度有界）。"""
    if not isinstance(detail, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in list(detail.items())[:16]:
        key = str(k)[:48]
        if _CRED_KEY_RE.search(key):
            continue
        out[key] = _sanitize_value(key, v, depth)
    return out


def record_pi_runtime_audit_event(
    kind: str,
    *,
    session_id: str = "",
    turn_id: str = "",
    detail: Optional[dict] = None,
) -> None:
    """记录一条运行时审计事件（never-raise；fire-and-forget 独立短事务）。

    kind 不在封闭词表 → 拒绝（不打折成泛化 kind —— 封闭词表纪律优先）。
    """
    if kind not in _KINDS:
        logger.debug("[pi-audit] unknown audit kind refused: %s", kind)
        return
    row = {
        "session_id": str(session_id or "")[:64],
        "turn_id": str(turn_id or "")[:64],
        "kind": kind,
        "detail_json": _sanitize_detail(detail),
        "client_ts": time.time(),
    }
    try:
        task = asyncio.create_task(_persist_audit_row(row))
        _audit_tasks.add(task)
        task.add_done_callback(_audit_tasks.discard)
    except Exception:  # noqa: BLE001 — 无运行事件循环时诚实放弃
        logger.debug("[pi-audit] audit spawn failed (no loop)", exc_info=True)


#: catalog 自愈 outcome → 审计 kind（封闭映射；桥内四分支共用）。
_HEAL_OUTCOME_KIND = {
    "triggered": "catalog_heal_worker_missing",
    "cooldown_skipped": "catalog_heal_cooldown_skip",
    "respawned": "catalog_heal_respawn",
    "failed": "catalog_heal_failed",
}


def emit_catalog_heal_observability(
    outcome: str,
    *,
    session_id: str = "",
    turn_id: str = "",
    model: str = "",
    detail: Optional[dict[str, Any]] = None,
) -> None:
    """catalog 自愈分支双写观测（进程内指标 + 持久化审计；never-raise）。

    outcome 封闭词表：triggered / cooldown_skipped / respawned / failed。
    桥内只留薄调用（god_modules 棘轮纪律）。
    """
    try:
        from app.services.chat.pi_surface_metrics import record_catalog_heal

        record_catalog_heal(
            outcome, model=model, detail=str(detail or "")[:160])
    except Exception:  # noqa: BLE001 — 观测绝不阻断
        pass
    kind = _HEAL_OUTCOME_KIND.get(outcome)
    if kind is None:
        return
    payload = dict(detail or {})
    if model:
        payload["model"] = model
    record_pi_runtime_audit_event(
        kind, session_id=session_id, turn_id=turn_id, detail=payload)


async def _persist_audit_row(row: dict) -> bool:
    """独立短事务插入一行审计事件；失败只留 debug（诚实降级）。"""
    try:
        from sqlalchemy import insert

        from app.core.database import async_db_session

        table = _audit_table()
        if table is None:
            return False
        payload = {
            "session_id": row["session_id"],
            "turn_id": row["turn_id"],
            "kind": row["kind"],
            "detail_json": json.dumps(row["detail_json"], ensure_ascii=False),
        }
        async with async_db_session() as session:
            async with session.begin():
                await session.execute(insert(table), payload)
        return True
    except Exception:  # noqa: BLE001 — 表缺席/库不可达 = 诚实降级（debug 留痕）
        logger.debug("[pi-audit] audit row not persisted", exc_info=True)
        return False


def _audit_table():
    """insert-only 轻量表构造（不进 ORM metadata；迁移 0134 负责物理表）。"""
    import sqlalchemy as sa

    return sa.Table(
        "pi_runtime_audit_events",
        sa.MetaData(),
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(64)),
        sa.Column("turn_id", sa.String(64)),
        sa.Column("kind", sa.String(48)),
        sa.Column("detail_json", sa.JSON),
    )


async def recent_pi_runtime_audit_events(
    session_id: str, limit: int = 8,
) -> list[dict]:
    """会话过滤的最近审计事件投影（观测端点消费；只读、never-raise）。

    表缺席/库不可达 → 空表（调用方给 typed available=false，不产假值由
    端点层决定）—— 本函数返回空列表即「无事件」。
    """
    if not session_id:
        return []
    try:
        from sqlalchemy import select

        from app.core.database import async_db_session

        table = _audit_table()
        if table is None:
            return []
        out: list[dict] = []
        async with async_db_session() as session:
            stmt = (
                select(
                    table.c.created_at,
                    table.c.kind,
                    table.c.turn_id,
                    table.c.detail_json,
                )
                .where(table.c.session_id == str(session_id)[:64])
                .order_by(table.c.id.desc())
                .limit(max(1, min(int(limit), 16)))
            )
            rows = (await session.execute(stmt)).all()
        for created_at, kind, turn_id, detail_json in rows:
            try:
                detail = json.loads(detail_json) if isinstance(detail_json, str) else {}
            except (TypeError, ValueError):
                detail = {}
            out.append({
                "created_at": str(created_at) if created_at is not None else "",
                "kind": str(kind or ""),
                "turn_id": str(turn_id or ""),
                "detail": detail if isinstance(detail, dict) else {},
            })
        return out
    except Exception:  # noqa: BLE001 — 投影绝不阻断端点
        logger.debug("[pi-audit] audit projection unavailable", exc_info=True)
        return []
